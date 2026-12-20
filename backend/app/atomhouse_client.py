"""Minimal server-side client for the AtomHouse application REST API."""

import json
import os
import uuid
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


class AtomHouseError(RuntimeError):
    pass


def _config() -> tuple[str, str, str]:
    base_url = os.getenv("ATOMHOUSE_BASE_URL", "https://atomhouse.cn").rstrip("/")
    workspace = os.getenv("ATOMHOUSE_WORKSPACE", "b7lfqxvl")
    app = os.getenv("ATOMHOUSE_APP", "wonder")
    return base_url, workspace, app


def _request(path: str, token: str, method: str = "GET", payload: dict | None = None, *, app_scope: bool = True) -> dict:
    base_url, workspace, app = _config()
    prefix = f"/api/v1/workspaces/{workspace}/apps/{app}" if app_scope else "/api/v1"
    url = f"{base_url}{prefix}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=15) as response:
            body = response.read()
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AtomHouseError(f"AtomHouse returned HTTP {exc.code}: {detail}") from exc
    except (URLError, TimeoutError) as exc:
        raise AtomHouseError(f"Could not reach AtomHouse: {exc}") from exc
    if not body:
        return {}
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise AtomHouseError("AtomHouse returned a non-JSON response") from exc


def check_connection(token: str) -> dict:
    _, workspace, app = _config()
    account = _request("/auth/me", token, app_scope=False)
    access = _request(f"/access", token)
    return {"status": "ok", "workspace": workspace, "app": app, "account": account, "access": access}


def read_users(token: str, limit: int = 20) -> dict:
    return _request(f"/tables/users/rows?limit={limit}", token)


def insert_user_profile(token: str, values: dict) -> dict:
    return _request("/tables/users/rows", token, method="POST", payload={"values": values})


def upload_private_object(token: str, key: str, content: bytes, content_type: str) -> dict:
    base_url, workspace, app = _config()
    boundary = f"----WonderUpload{uuid.uuid4().hex}"
    filename = key.rsplit("/", 1)[-1].replace('"', "")
    parts = [
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode(),
        f"Content-Type: {content_type}\r\n\r\n".encode(),
        content,
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    body = b"".join(parts)
    query = urlencode({"key": key, "visibility": "private"})
    url = f"{base_url}/api/v1/workspaces/{workspace}/apps/{app}/objects?{query}"
    request = Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=60) as response:
            response_body = response.read()
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AtomHouseError(f"AtomHouse object upload returned HTTP {exc.code}: {detail}") from exc
    except (URLError, TimeoutError) as exc:
        raise AtomHouseError(f"Could not upload object to AtomHouse: {exc}") from exc
    try:
        return json.loads(response_body)
    except json.JSONDecodeError as exc:
        raise AtomHouseError("AtomHouse object upload returned a non-JSON response") from exc


def insert_media(token: str, values: dict) -> dict:
    return _request("/tables/media/rows", token, method="POST", payload={"values": values})


def delete_private_object(token: str, key: str) -> dict:
    return _request(f"/objects/{quote(key, safe='/')}", token, method="DELETE")


def store_image_for_user(
    token: str,
    capture_id: str,
    content_type: str,
    content: bytes,
    observation_id: str | None = None,
) -> dict:
    identity = check_connection(token)["account"]
    account = identity.get("user") or identity.get("account") or identity
    user_id = account.get("id") or account.get("user_id") or account.get("atom_id")
    if not user_id:
        raise AtomHouseError("AtomHouse identity response did not include a user ID")

    suffixes = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
    suffix = suffixes.get(content_type)
    if not suffix:
        raise AtomHouseError("Only JPEG, PNG, and WebP images are supported")

    media_id = f"med_{uuid.uuid4().hex[:20]}"
    object_key = f"observations/{user_id}/{capture_id}/{media_id}{suffix}"
    uploaded = upload_private_object(token, object_key, content, content_type)
    saved_key = uploaded.get("key") or object_key
    object_url = uploaded.get("url")
    if not object_url:
        try:
            delete_private_object(token, saved_key)
        except AtomHouseError:
            pass
        raise AtomHouseError("AtomHouse upload response did not include an object URL")

    timestamp = datetime.now(timezone.utc).isoformat()
    row = {
        "media_id": media_id,
        "user_id": str(user_id),
        "device_id": f"mobile_{user_id}",
        "observation_id": observation_id,
        "capture_id": capture_id,
        "object_key": saved_key,
        "object_url": object_url,
        "media_type": "image",
        "content_type": content_type,
        "size_bytes": len(content),
        "uploaded_at": timestamp,
        "created_at": timestamp,
    }
    try:
        insert_media(token, row)
    except AtomHouseError:
        try:
            delete_private_object(token, saved_key)
        except AtomHouseError:
            pass
        raise
    return {"media_id": media_id, "object_key": saved_key, "url": object_url, "size_bytes": len(content)}
