"""Black-box response contract checks against the main FastAPI application."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient


API = "/api/v1"


@pytest.mark.parametrize("check", ["scope", "auth", "openapi"])
def test_api_response_contract(tmp_path, check):
    # A fresh working directory and process keep both the deployment .env and
    # the cached PostgreSQL smoke-test engine out of these tests.
    path = Path(__file__).resolve()
    result = subprocess.run(
        [sys.executable, str(path), check], cwd=tmp_path, text=True, encoding="utf-8", capture_output=True, timeout=90,
        env={**os.environ, "PYTHONPATH": str(path.parents[1]), "PYTHONIOENCODING": "utf-8",
             "DATABASE_URL": "sqlite://", "DEMO_PREVIEW_ENABLED": "false"},
    )
    assert result.returncode == 0, result.stdout + result.stderr


def assert_error(response, status):
    assert response.status_code == status, response.text
    body = response.json()
    assert body == {"code": status, "message": body["message"], "data": None}
    assert isinstance(body["message"], str) and body["message"].strip()
    return body["message"]


def assert_success(response, status):
    assert response.status_code == status, response.text
    body = response.json()
    assert body == {"code": 0, "message": "OK", "data": body["data"]}
    return body["data"]


def check_scope(client):
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "service": "wonder-api"}

    data = assert_success(client.get(f"{API}/connectivity"), 200)
    assert set(data) == {"status", "service", "database", "checked_at"}
    assert (data["status"], data["service"], data["database"]) == ("ok", "wonder-api", "ok")
    assert isinstance(data["checked_at"], str) and data["checked_at"]

    for path in (API, f"{API}/missing"):
        assert_error(client.get(path), 404)
    for path in ("/demo", "/api/v10/missing", "/api/v1-extra/missing"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json() == {"detail": "Not Found"}

    wrong_method = client.post(f"{API}/connectivity")
    assert_error(wrong_method, 405)
    assert "GET" in wrong_method.headers["Allow"]


def check_auth(client):
    from app.api.v1.endpoints import auth
    from app.db.session import get_db

    email = "response-test@example.com"
    password = "fixture-password-123"
    db = Mock()
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(client.app.dependency_overrides, get_db, lambda: db)
        short = "aB3xY"
        response = client.post(f"{API}/auth/register", json={"email": email, "password": short})
        assert assert_error(response, 422) == "密码至少需要 6 个字符"
        assert short not in response.text

        wrong_type = "not-a-password-string"
        response = client.post(f"{API}/auth/register", json={"email": email, "password": {"value": wrong_type}})
        assert_error(response, 422)
        assert wrong_type not in response.text

        malformed = "malformed-json-private-password"
        response = client.post(f"{API}/auth/login", content=f'{{"email":"{email}","password":"{malformed}",}}',
                               headers={"Content-Type": "application/json"})
        assert_error(response, 422)
        assert malformed not in response.text and email not in response.text
        db.execute.assert_not_called()

        response = client.get(f"{API}/auth/me")
        assert_error(response, 401)
        assert response.headers["WWW-Authenticate"] == "Bearer"
        db.execute.assert_not_called()

        credential = SimpleNamespace(account_id=17, email=email, password_hash="fixture-hash")
        db.execute.side_effect = [Mock(one_or_none=Mock(return_value=credential)), Mock()]
        verifier = Mock()
        verifier.check_needs_rehash.return_value = False
        patch.setattr(auth, "passwords", verifier)
        response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
        data = assert_success(response, 200)
        assert set(data) == {"access_token", "token_type", "expires_in", "account_id", "email"}
        assert (data["account_id"], data["email"]) == (17, email)
        assert isinstance(data["access_token"], str) and data["access_token"]
        assert data["token_type"] == "bearer" and data["expires_in"] > 0
        assert response.headers["Cache-Control"] == "no-store"
        assert password not in response.text
        verifier.verify.assert_called_once_with(credential.password_hash, password)
        db.commit.assert_called_once_with()

        db.execute.side_effect = None
        db.execute.return_value.one_or_none.return_value = None
        response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
        assert_error(response, 401)
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert password not in response.text
        db.commit.assert_called_once_with()

        from app.core import security
        from fastapi import HTTPException
        session_token = "A" * 43
        db.reset_mock()
        db.execute.return_value.scalar_one_or_none.return_value = 42
        assert security.require_user(authorization="Bearer " + session_token, db=db) == "42"
        db.execute.assert_called_once()
        assert security.require_user(authorization="Bearer demo-user-token", db=db) == "demo_user"
        db.reset_mock()
        db.execute.return_value.scalar_one_or_none.return_value = None
        with pytest.raises(HTTPException) as caught:
            security.require_user(authorization="Bearer " + session_token, db=db)
        assert caught.value.status_code == 401
        assert caught.value.headers["WWW-Authenticate"] == "Bearer"

        db.commit.reset_mock()
        db.execute.side_effect = None
        db.execute.return_value.scalar_one.return_value = 17
        db.execute.return_value.scalar_one_or_none.return_value = 17
        for accepted_password in ("aB3xY7", password):
            db.reset_mock()
            db.execute.return_value.scalar_one.return_value = 17
            db.execute.return_value.scalar_one_or_none.return_value = 17
            verifier.hash.return_value = "fixture-hash"
            response = client.post(f"{API}/auth/register", json={"email": email, "password": accepted_password})
            assert assert_success(response, 201) == {"account_id": 17, "email": email}
            assert accepted_password not in response.text
            verifier.hash.assert_called_with(accepted_password)
            db.commit.assert_called_once_with()


def check_openapi(client):
    document = client.get("/openapi.json").json()

    def resolve(schema):
        if "$ref" in schema:
            ref = schema["$ref"]
            assert ref.startswith("#/components/schemas/")
            return document["components"]["schemas"][ref.rsplit("/", 1)[-1]]
        return schema

    def response_schema(path, method, status):
        return resolve(document["paths"][path][method]["responses"][str(status)]["content"]["application/json"]["schema"])

    paths = document["paths"]
    register_body = paths[f"{API}/auth/register"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    password_schema = resolve(register_body)["properties"]["password"]
    assert (password_schema["minLength"], password_schema["maxLength"]) == (6, 128)
    assert "code" not in response_schema("/health", "get", 200).get("properties", {})
    for path, method, status in [
        (f"{API}/auth/login", "post", 200),
        (f"{API}/auth/register", "post", 201),
        (f"{API}/demo/uploads", "post", 201),
        (f"{API}/demo/observations", "post", 202),
    ]:
        schema = response_schema(path, method, status)
        assert set(schema["properties"]) == set(schema["required"]) == {"code", "message", "data"}
        assert schema["properties"]["message"]["type"] == "string"
        assert schema["properties"]["code"]["const"] == 0
    login_data = resolve(response_schema(f"{API}/auth/login", "post", 200)["properties"]["data"])
    assert set(login_data["properties"]) == {"access_token", "token_type", "expires_in", "account_id", "email"}

    for path, method, status in [
        (f"{API}/auth/login", "post", 401),
        (f"{API}/auth/login", "post", 422),
        (f"{API}/auth/register", "post", 409),
        (f"{API}/auth/register", "post", 422),
        (f"{API}/demo/uploads", "post", 422),
        (f"{API}/observations", "get", 422),
        (f"{API}/observations", "get", 500),
    ]:
        schema = response_schema(path, method, status)
        assert set(schema["properties"]) == set(schema["required"]) == {"code", "message", "data"}
        assert schema["properties"]["code"]["type"] == "integer"
        assert schema["properties"]["message"]["type"] == "string"
        assert schema["properties"]["data"]["type"] == "null"

    media_path = paths[f"{API}/media/{{media_id}}/content"]
    assert "content" not in media_path["put"]["responses"]["204"]
    assert "application/json" not in media_path["get"]["responses"]["200"].get("content", {})


if __name__ == "__main__":
    from app.main import app

    with TestClient(app) as client:
        {"scope": check_scope, "auth": check_auth, "openapi": check_openapi}[sys.argv[1]](client)
