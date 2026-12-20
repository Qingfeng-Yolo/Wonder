import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient


def test_request_logs(tmp_path):
    # Isolate app import from the PostgreSQL smoke fixture and local deployment settings.
    path = Path(__file__).resolve()
    result = subprocess.run(
        [sys.executable, str(path)], cwd=tmp_path, text=True, encoding="utf-8", capture_output=True, timeout=90,
        env={**os.environ, "PYTHONPATH": str(path.parents[1]), "PYTHONIOENCODING": "utf-8",
             "DATABASE_URL": "sqlite://", "USER_TOKEN": "request-log-test-user"},
    )
    assert result.returncode == 0, result.stderr


def check_request_logs():
    from app.core.request_logging import logger
    from app.db.session import get_db
    from app.main import app

    app.dependency_overrides[get_db] = lambda: SimpleNamespace(get=lambda *_: None)

    @app.post("/api/v1/_test/fail/{item_id}")
    @app.post("/_test/fail/{item_id}")
    def fail(item_id: str):
        raise RuntimeError("secret-exception-contents")

    @app.get("/api/v1/_test/busy")
    @app.get("/_test/busy")
    def busy():
        from fastapi import HTTPException

        raise HTTPException(status_code=503, detail="secret-upstream-error", headers={"Retry-After": "30"})

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    records = []
    handler = Capture()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        # The media lookup is stubbed, so startup and DB access are not needed.
        with TestClient(app, raise_server_exceptions=False) as client:
            headers = {"Authorization": "Bearer secret-auth", "Cookie": "name=secret-cookie",
                       "X-Request-ID": "untrusted-client-id"}
            cases = [
                (client.get("/health", headers=headers), "GET", "/health", 200),
                (client.get("/api/v1/observations", headers=headers), "GET", "/api/v1/observations", 401),
                (client.get("/secret-route", headers=headers), "GET", "<unmatched>", 404),
                (client.get("/api/v1/secret-route", headers=headers), "GET", "<unmatched>", 404),
                (client.get("/api/v1/media/secret-media/content?read_token=secret-signature", headers=headers),
                 "GET", "/api/v1/media/{media_id}/content", 404),
                (client.post("/_test/fail/secret-path?upload_token=secret-signature", headers=headers,
                             content="secret-body"), "POST", "/_test/fail/{item_id}", 500),
                (client.post("/api/v1/_test/fail/secret-path?upload_token=secret-signature", headers=headers,
                             content="secret-body"), "POST", "/api/v1/_test/fail/{item_id}", 500),
                (client.get("/_test/busy", headers=headers), "GET", "/_test/busy", 503),
                (client.get("/api/v1/_test/busy", headers=headers), "GET", "/api/v1/_test/busy", 503),
            ]
        assert len(records) == len(cases)
        ids = set()
        for (response, method, route, status), record in zip(cases, records, strict=True):
            assert response.status_code == status
            if response.request.url.path.startswith("/api/v1/"):
                body = response.json()
                assert body == {"code": status, "message": body["message"], "data": None}
                assert isinstance(body["message"], str) and body["message"].strip()
                assert "secret-" not in response.text
                if status == 500:
                    assert body["message"] == "Internal server error"
            elif status >= 400:
                legacy_messages = {404: "Not Found", 500: "Internal server error", 503: "secret-upstream-error"}
                assert response.json() == {"detail": legacy_messages[status]}
            if status == 503:
                assert response.headers["Retry-After"] == "30"
            request_id = response.headers["X-Request-ID"]
            assert re.fullmatch(r"[0-9a-f]{32}", request_id) and request_id not in ids
            ids.add(request_id)
            line = record.getMessage()
            fields = dict(part.split("=", 1) for part in line.split())
            assert fields["method"] == method and fields["status"] == str(status)
            # FastAPI versions expose either the original route or the prefixed template.
            assert fields["route"] in {route, route.removeprefix("/api/v1")}
            assert float(fields["duration_ms"]) >= 0 and fields["request_id"] == request_id
            assert "secret-" not in line and "untrusted-client-id" not in line
            assert record.exc_info is None
            assert record.levelno == (logging.ERROR if status >= 500 else logging.INFO)
    finally:
        logger.removeHandler(handler)


if __name__ == "__main__":
    check_request_logs()
