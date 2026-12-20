"""Local API proxy for AtomHouse identity and the Wonder.users table.

Account registration and password handling stay with AtomHouse. This service
accepts the caller's AtomHouse personal token and never persists it.
"""

from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.atomhouse_client import (
    AtomHouseError,
    check_connection,
    insert_user_profile,
    read_users,
    store_image_for_user,
)

MAX_IMAGE_BYTES = 15 * 1024 * 1024
IMAGE_SUFFIXES = {"image/jpeg", "image/png", "image/webp"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield


app = FastAPI(title="Wonder AtomHouse API Proxy", version="0.2.0", lifespan=lifespan)


class UserProfile(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    user_type: str = Field(pattern="^(child|guardian|teacher)$")
    age_group: str | None = Field(default=None, max_length=40)
    guardian_user_id: str | None = Field(default=None, max_length=200)


def get_bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Provide your AtomHouse token as a Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Bearer token is empty")
    return token


def atomhouse_call(callable_, *args, **kwargs):
    try:
        return callable_(*args, **kwargs)
    except AtomHouseError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/health")
def health():
    return {"status": "ok", "service": "wonder-atomhouse-proxy"}


@app.get("/api/v1/atomhouse/connectivity")
def atomhouse_connectivity(authorization: str | None = Header(default=None)):
    token = get_bearer_token(authorization)
    return atomhouse_call(check_connection, token)


@app.get("/api/v1/auth/me")
def me(authorization: str | None = Header(default=None)):
    token = get_bearer_token(authorization)
    result = atomhouse_call(check_connection, token)
    return result["account"]


@app.get("/api/v1/users")
def list_users(authorization: str | None = Header(default=None), limit: int = 20):
    token = get_bearer_token(authorization)
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    return atomhouse_call(read_users, token, limit)


@app.post("/api/v1/users/profile", status_code=201)
def create_user_profile(payload: UserProfile, authorization: str | None = Header(default=None)):
    token = get_bearer_token(authorization)
    identity = atomhouse_call(check_connection, token)["account"]
    user = identity.get("user") or identity.get("account") or identity
    user_id = user.get("id") or user.get("user_id") or user.get("atom_id")
    if not user_id:
        raise HTTPException(status_code=502, detail="AtomHouse identity response did not include a user ID")
    now = datetime.now(timezone.utc).isoformat()
    values = {
        "user_id": str(user_id),
        "display_name": payload.display_name,
        "user_type": payload.user_type,
        "age_group": payload.age_group,
        "guardian_user_id": payload.guardian_user_id,
        "status": "active",
        "created_at": now,
        "updated_at": now,
    }
    return atomhouse_call(insert_user_profile, token, values)


@app.post("/api/v1/media/upload", status_code=201)
async def upload_image(
    request: Request,
    authorization: str | None = Header(default=None),
    capture_id: str = Query(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_-]+$"),
    observation_id: str | None = Query(default=None, max_length=100),
):
    """Accept raw image bytes, upload privately to AtomHouse, then save its URL in Wonder.media."""
    token = get_bearer_token(authorization)
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in IMAGE_SUFFIXES:
        raise HTTPException(status_code=415, detail="Use image/jpeg, image/png, or image/webp")
    chunks = []
    total_bytes = 0
    async for chunk in request.stream():
        total_bytes += len(chunk)
        if total_bytes > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Image exceeds 15 MiB")
        chunks.append(chunk)
    content = b"".join(chunks)
    if not content:
        raise HTTPException(status_code=400, detail="Image body is empty")
    return atomhouse_call(store_image_for_user, token, capture_id, content_type, content, observation_id)
