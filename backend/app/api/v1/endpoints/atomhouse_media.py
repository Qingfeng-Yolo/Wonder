from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.atomhouse_client import AtomHouseError, store_image_for_user
from app.core.api_response import Success, error_responses, ok

router = APIRouter()
MAX_IMAGE_BYTES = 15 * 1024 * 1024
ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}


class AtomHouseMediaResponse(BaseModel):
    media_id: str
    object_key: str
    url: str
    size_bytes: int


@router.post(
    "/media/upload",
    status_code=201,
    response_model=Success[AtomHouseMediaResponse],
    responses=error_responses(400, 401, 413, 415, 422, 500, 502),
)
async def upload_image_to_atomhouse(
    request: Request,
    authorization: str | None = Header(default=None),
    capture_id: str = Query(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_-]+$"),
    observation_id: str | None = Query(default=None, max_length=100),
):
    """Proxy raw image bytes to AtomHouse private object storage and save its metadata."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Provide an AtomHouse Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Bearer token is empty")

    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=415, detail="Use image/jpeg, image/png, or image/webp")

    chunks: list[bytes] = []
    size_bytes = 0
    async for chunk in request.stream():
        size_bytes += len(chunk)
        if size_bytes > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Image exceeds 15 MiB")
        chunks.append(chunk)
    content = b"".join(chunks)
    if not content:
        raise HTTPException(status_code=400, detail="Image body is empty")

    try:
        stored = await run_in_threadpool(store_image_for_user, token, capture_id, content_type, content, observation_id)
    except AtomHouseError as exc:
        raise HTTPException(status_code=502, detail="AtomHouse media upload failed") from exc
    return ok(stored)
