import os
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient


class PreviewHTML(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.inputs = {}
        self.nonces = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input":
            self.inputs[attrs["id"]] = attrs
        if tag in {"script", "style"}:
            self.nonces.append(attrs["nonce"])


def test_demo_preview_route(tmp_path):
    # The PostgreSQL smoke fixture configures the app before its first import. Isolate the
    # preview test so it does not initialize that fixture's engine in the pytest process.
    path = Path(__file__).resolve()
    result = subprocess.run(
        [sys.executable, str(path)], cwd=tmp_path, text=True, capture_output=True, timeout=90,
        env={**os.environ, "PYTHONPATH": str(path.parents[1]), "DEMO_PREVIEW_ENABLED": "false"},
    )
    assert result.returncode == 0, result.stderr


def check_route():
    from app.core.config import settings
    from app.main import app

    assert not type(settings).model_fields["demo_preview_enabled"].default
    # No context manager: requesting static HTML does not require lifespan or a database.
    client = TestClient(app)
    assert client.get("/demo").status_code == 404
    assert "/demo" not in client.get("/openapi.json").json()["paths"]

    token = "test-only-token-not-for-page-output"
    settings.demo_preview_enabled = True
    settings.user_token = token
    response = client.get("/demo")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert token not in response.text
    assert "__DEMO_NONCE__" not in response.text

    page = PreviewHTML(response.text)
    assert page.inputs["token"]["type"] == "password"
    assert "value" not in page.inputs["token"]
    assert "name" not in page.inputs["token"]
    assert page.inputs["capture-image"]["type"] == "file"
    assert "required" not in page.inputs["reported-name"]
    nonce, script_nonce = page.nonces
    assert nonce and script_nonce == nonce
    csp = response.headers["content-security-policy"]
    assert f"script-src 'nonce-{nonce}'" in csp
    assert f"style-src 'nonce-{nonce}'" in csp
    assert "connect-src 'self'" in csp
    assert "form-action 'none'" in csp
    assert nonce not in client.get("/demo").headers["content-security-policy"]


if __name__ == "__main__":
    check_route()
