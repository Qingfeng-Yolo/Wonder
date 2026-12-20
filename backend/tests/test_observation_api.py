"""Observation API integration tests; only run against an explicitly enabled PostgreSQL target."""

import base64
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

API = "/api/v1"
DEVICE = "api_smoke_camera"
MOBILE = "mobile_demo_user"
USER = {"Authorization": "Bearer smoke-user"}
CAMERA = {"Authorization": "Bearer smoke-camera"}
IMAGE = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAIAAAUAAen63NgAAAAASUVORK5CYII=")
CAPTURED_AT = datetime.now(timezone.utc).isoformat()


@pytest.fixture(scope="module")
def api(tmp_path_factory):
    if os.environ.get("WONDER_RUN_PG_SMOKE") != "1":
        pytest.skip("Set WONDER_RUN_PG_SMOKE=1 to enable the PostgreSQL integration tests")
    target = os.environ.get("WONDER_TEST_DATABASE_URL") or dotenv_values(".env").get("DATABASE_URL")
    if not target:
        pytest.fail("Run from backend/ with .env configured or set WONDER_TEST_DATABASE_URL")
    url = make_url(target)
    if url.get_backend_name() != "postgresql" or url.query:
        pytest.fail("Use a PostgreSQL URL without query options for the integration tests")
    url = url.set(drivername="postgresql+psycopg")
    schema = "api_smoke_" + uuid4().hex
    admin = create_engine(url, connect_args={"connect_timeout": 6})
    created = False
    app_engine = None
    try:
        with admin.begin() as conn:
            conn.execute(CreateSchema(schema))
        created = True
        with pytest.MonkeyPatch.context() as env:
            envvars = {
                "DATABASE_URL": url.render_as_string(hide_password=False),
                "PGOPTIONS": f"-c search_path={schema} -c statement_timeout=10000",
                "PGCONNECT_TIMEOUT": "6",
                "REDIS_URL": "redis://127.0.0.1:1/0",
                "STORAGE_BACKEND": "local",
                "LOCAL_MEDIA_DIR": str(tmp_path_factory.mktemp("api-smoke-media")),
                "PUBLIC_API_BASE_URL": "http://testserver",
                "MEDIA_URL_SIGNING_SECRET": uuid4().hex,
                "RECOGNIZER_PROVIDER": "mock",
                "USER_TOKEN": "smoke-user",
                "DEVICE_TOKEN": "smoke-camera",
                "DEVICE_ID": DEVICE,
                "MAX_MEDIA_BYTES": "1024",
                "CELERY_TASK_ALWAYS_EAGER": "true",
            }
            for name, value in envvars.items():
                env.setenv(name, value)
            from app.db.session import engine
            from app.main import app
            from app.workers.celery_app import celery_app

            app_engine = engine
            with engine.connect() as conn:
                assert conn.execute(text("SELECT current_schema()")).scalar_one() == schema
                assert conn.execute(text("SELECT current_schemas(false)")).scalar_one() == [schema]
            env.setitem(celery_app.conf, "broker_url", "memory://")
            env.setitem(celery_app.conf, "result_backend", "cache+memory://")
            env.setitem(celery_app.conf, "task_store_eager_result", False)
            assert celery_app.conf.task_always_eager
            with TestClient(app) as client:
                with engine.connect() as conn:
                    tables = set(conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = :schema"), {"schema": schema}).scalars())
                assert tables == {"media", "observations", "garden_entries", "agent_messages", "species"}
                yield client
    finally:
        if app_engine is not None:
            app_engine.dispose()
        try:
            if created:
                with admin.begin() as conn:
                    conn.execute(DropSchema(schema, cascade=True))
                    assert conn.execute(text("SELECT to_regnamespace(:schema) IS NULL"), {"schema": schema}).scalar_one()
        finally:
            admin.dispose()


def assert_status(response, status):
    assert response.status_code == status, (response.request.method, response.request.url.path, response.status_code)
    if status == 204:
        assert response.content == b""
    elif status >= 400:
        body = response.json()
        assert body == {"code": status, "message": body["message"], "data": None}
        assert isinstance(body["message"], str) and body["message"].strip()
    return response


def success_data(response, status):
    body = assert_status(response, status).json()
    assert body == {"code": 0, "message": "OK", "data": body["data"]}
    return body["data"]


def capture():
    return "api-smoke-" + uuid4().hex


def upload_payload(capture_id, *, device=MOBILE, **overrides):
    return {
        "device_id": device, "capture_id": capture_id, "captured_at": CAPTURED_AT,
        "media_type": "image", "content_type": "image/png", "size_bytes": len(IMAGE),
        **overrides,
    }


def upload(api, capture_id, *, route="demo", device=MOBILE, headers=USER):
    grant = success_data(api.post(f"{API}/{route}/uploads", json=upload_payload(capture_id, device=device), headers=headers), 201)
    assert grant["method"] == "PUT" and grant["expires_in"] > 0
    assert_status(api.put(grant["upload_url"], content=IMAGE, headers={"Content-Type": "image/png"}), 204)
    return grant["media_id"]


def observation_payload(capture_id, media, device=MOBILE):
    return {"device_id": device, "capture_id": capture_id, "media_ids": [media], "captured_at": CAPTURED_AT}


def observe(api, capture_id=None, *, route="demo", device=MOBILE, headers=USER):
    capture_id = capture_id or capture()
    media = upload(api, capture_id, route=route, device=device, headers=headers)
    payload = observation_payload(capture_id, media, device=device)
    response = success_data(api.post(f"{API}/{route}/observations", json=payload, headers=headers), 202)
    return response["observation_id"], media


def detail(api, obs_id):
    return success_data(api.get(f"{API}/observations/{obs_id}", headers=USER), 200)


def decide(api, obs_id, action, status=200, **overrides):
    response = api.post(f"{API}/observations/{obs_id}/decision", json={"action": action, **overrides}, headers=USER)
    if status >= 400:
        assert_status(response, status)
        return None
    return success_data(response, status)


def garden(api):
    return success_data(api.get(f"{API}/garden", headers=USER), 200)["items"]


def test_system_and_required_credentials(api):
    assert assert_status(api.get("/health"), 200).json() == {"status": "ok", "service": "wonder-api"}
    assert success_data(api.get(f"{API}/connectivity"), 200)["database"] == "ok"
    assert_status(api.get(f"{API}/observations"), 401)
    assert_status(api.get(f"{API}/garden"), 401)
    assert_status(api.post(f"{API}/device/uploads", json=upload_payload(capture(), device=DEVICE)), 401)


@pytest.mark.parametrize("route,device,headers", [("demo", MOBILE, USER), ("device", DEVICE, CAMERA)])
def test_upload_to_mock_recognition(api, route, device, headers):
    obs_id, media = observe(api, route=route, device=device, headers=headers)
    found = detail(api, obs_id)
    assert found["status"] == "awaiting_user"
    assert found["recognizer_provider"] == "mock" and found["common_name"] == "白头鹎"
    assert "演示" in found["summary"]
    assert set(found["prompt"]["choices"]) == {"add_to_garden", "later", "ignore"}
    assert found["media"][0]["media_id"] == media


@pytest.mark.parametrize("overrides,expected", [({"content_type": "text/plain"}, 415), ({"size_bytes": 1025}, 413), ({"size_bytes": 0}, 422)])
def test_upload_validation(api, overrides, expected):
    assert_status(api.post(f"{API}/demo/uploads", headers=USER, json=upload_payload(capture(), **overrides)), expected)


def test_upload_metadata_and_size(api):
    capture_id = capture()
    path = f"{API}/demo/uploads"
    original = success_data(api.post(path, headers=USER, json=upload_payload(capture_id)), 201)
    retry = success_data(api.post(path, headers=USER, json=upload_payload(capture_id)), 201)
    assert retry["media_id"] == original["media_id"]
    assert_status(api.post(path, headers=USER, json=upload_payload(capture_id, size_bytes=len(IMAGE) + 1)), 409)
    assert_status(api.put(retry["upload_url"], content=IMAGE[:-1]), 400)
    assert_status(api.put(retry["upload_url"], content=IMAGE), 204)
    assert_status(api.post(path, headers=USER, json=upload_payload(capture_id)), 409)


def test_observation_requires_uploaded_media(api):
    capture_id = capture()
    grant = success_data(api.post(f"{API}/demo/uploads", json=upload_payload(capture_id), headers=USER), 201)
    path = f"{API}/demo/observations"
    assert_status(api.post(path, json=observation_payload(capture_id, "missing-media"), headers=USER), 404)
    assert_status(api.post(path, json=observation_payload(capture_id, grant["media_id"]), headers=USER), 400)


def test_observation_idempotency_and_query(api):
    capture_id = capture()
    obs_id, media = observe(api, capture_id)
    path = f"{API}/demo/observations"
    same = success_data(api.post(path, json=observation_payload(capture_id, media), headers=USER), 202)
    assert same["observation_id"] == obs_id
    assert_status(api.post(path, json=observation_payload(capture_id, "different-media"), headers=USER), 409)
    result = success_data(api.get(f"{API}/observations", params={"status": "awaiting_user", "limit": 100}, headers=USER), 200)
    assert sum(item["observation_id"] == obs_id for item in result["items"]) == 1
    assert all(item["status"] == "awaiting_user" for item in result["items"])
    for limit in (0, 101):
        assert_status(api.get(f"{API}/observations", params={"limit": limit}, headers=USER), 422)
    assert_status(api.get(f"{API}/observations/missing-observation", headers=USER), 404)


def test_media_url_and_download(api):
    _, media = observe(api)
    url = success_data(api.get(f"{API}/media/{media}/url", headers=USER), 200)
    assert url["media_id"] == media and url["expires_in"] > 0
    downloaded = assert_status(api.get(url["url"]), 200)
    assert downloaded.content == IMAGE and downloaded.headers["Content-Type"] == "image/png"
    assert_status(api.get(f"{API}/media/missing-media/url", headers=USER), 404)


def test_queue_unavailable_then_retry(api, monkeypatch):
    from app.api.v1.endpoints import observations

    capture_id = capture()
    media = upload(api, capture_id)
    payload = observation_payload(capture_id, media)
    path = f"{API}/demo/observations"

    def unavailable(_observation_id):
        raise RuntimeError("Mock queue unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(observations, "_enqueue_observation", unavailable)
        assert_status(api.post(path, headers=USER, json=payload), 503)
        failed = success_data(api.get(f"{API}/observations", params={"status": "failed"}, headers=USER), 200)["items"]
        failed_id, = [item["observation_id"] for item in failed if item["media"][0]["media_id"] == media]
    retried = success_data(api.post(path, headers=USER, json=payload), 202)
    assert retried["observation_id"] == failed_id
    assert detail(api, failed_id)["status"] == "awaiting_user"


def test_recognition_failure_then_retry(api, monkeypatch):
    from app.workflows.observation.recognizer import BirdRecognizer

    def unavailable(_self, _media_ids):
        raise RuntimeError("Mock recognition unavailable")

    capture_id = capture()
    with monkeypatch.context() as patch:
        patch.setattr(BirdRecognizer, "recognize", unavailable)
        obs_id, media = observe(api, capture_id)
        failed = detail(api, obs_id)
        assert failed["status"] == "failed" and failed["agent_state"]["step"] == "failed"
        assert failed["error_message"]
        decide(api, obs_id, "add_to_garden", status=409)
    retried = success_data(api.post(f"{API}/demo/observations", headers=USER, json=observation_payload(capture_id, media)), 202)
    assert retried["observation_id"] == obs_id
    assert detail(api, obs_id)["status"] == "awaiting_user"


def test_decisions_and_garden_deduplication(api):
    before = {entry["species_id"]: entry["observation_count"] for entry in garden(api)}
    obs_id, _ = observe(api)
    assert decide(api, obs_id, "later")["status"] == "deferred"
    assert detail(api, obs_id)["status"] == "deferred"
    decide(api, obs_id, "add_to_garden", status=422, x=1.01)
    added = decide(api, obs_id, "add_to_garden", zone_id="forest", x=0.25, y=0.75)
    assert added["status"] == "added_to_garden"
    assert decide(api, obs_id, "add_to_garden")["garden_entry_id"] == added["garden_entry_id"]
    second, _ = observe(api)
    assert decide(api, second, "add_to_garden")["garden_entry_id"] == added["garden_entry_id"]
    ignored, _ = observe(api)
    assert decide(api, ignored, "ignore")["status"] == "dismissed"
    assert detail(api, ignored)["status"] == "dismissed"
    decide(api, ignored, "add_to_garden", status=409)
    entry, = [item for item in garden(api) if item["species_id"] == "bird_001"]
    assert entry["observation_count"] == before.get("bird_001", 0) + 2
    assert (entry["zone_id"], entry["x"], entry["y"]) == ("forest", 0.25, 0.75)
