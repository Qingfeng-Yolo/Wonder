import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import boto3
from botocore.config import Config
from fastapi import HTTPException

from app.core.config import settings
from app.db.models import Media


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _s3_client():
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url or None,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key_id or None,
        aws_secret_access_key=settings.s3_secret_access_key or None,
        config=Config(s3={"addressing_style": "virtual"}),
    )


def issue_upload_url(media: Media) -> tuple[str, str | None, datetime]:
    expires = datetime.now(timezone.utc) + timedelta(seconds=settings.upload_url_ttl_seconds)
    if settings.storage_backend == "s3":
        if not settings.s3_bucket:
            raise HTTPException(status_code=503, detail="Object storage is not configured")
        url = _s3_client().generate_presigned_url(
            "put_object",
            Params={"Bucket": settings.s3_bucket, "Key": media.object_key, "ContentType": media.content_type},
            ExpiresIn=settings.upload_url_ttl_seconds,
        )
        return url, None, expires

    token = secrets.token_urlsafe(32)
    base_url = settings.public_api_base_url.rstrip("/")
    url = f"{base_url}/api/v1/media/{media.media_id}/content?upload_token={token}"
    return url, _digest(token), expires


def save_local_upload(media: Media, upload_token: str, chunks) -> int:
    if settings.storage_backend != "local":
        raise HTTPException(status_code=404, detail="Local upload endpoint is disabled")
    if not media.upload_token_hash or not hmac.compare_digest(_digest(upload_token), media.upload_token_hash):
        raise HTTPException(status_code=403, detail="Invalid upload token")
    expires_at = media.upload_expires_at
    if expires_at and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if not expires_at or expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="Upload URL expired")

    root = Path(settings.local_media_dir).resolve()
    target = (root / media.object_key).resolve()
    if root not in target.parents:
        raise HTTPException(status_code=400, detail="Invalid media key")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    total = 0
    try:
        with temporary.open("wb") as output:
            for chunk in chunks:
                total += len(chunk)
                if total > min(media.size_bytes, settings.max_media_bytes):
                    raise HTTPException(status_code=413, detail="Media exceeds declared size")
                output.write(chunk)
        if total != media.size_bytes:
            raise HTTPException(status_code=400, detail="Uploaded size does not match declaration")
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return total


def verify_uploaded(media: Media) -> None:
    if settings.storage_backend == "s3":
        try:
            response = _s3_client().head_object(Bucket=settings.s3_bucket, Key=media.object_key)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Media object was not uploaded") from exc
        if response.get("ContentLength", 0) != media.size_bytes:
            raise HTTPException(status_code=400, detail="Uploaded size does not match declaration")
        return

    path = Path(settings.local_media_dir).resolve() / media.object_key
    if not path.is_file() or path.stat().st_size != media.size_bytes:
        raise HTTPException(status_code=400, detail="Media object was not uploaded or has the wrong size")


def public_object_url(media: Media) -> str | None:
    if settings.storage_backend != "s3" or not settings.s3_endpoint_url or not settings.s3_bucket:
        return None
    host = settings.s3_endpoint_url.split("://", 1)[1].rstrip("/")
    return f"https://{settings.s3_bucket}.{host}/{media.object_key}"


def issue_read_url(media: Media) -> str:
    if settings.storage_backend == "s3":
        return media.image_url or public_object_url(media) or _s3_client().generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.s3_bucket, "Key": media.object_key},
            ExpiresIn=settings.read_url_ttl_seconds,
        )

    expires = int(time.time()) + settings.read_url_ttl_seconds
    message = f"{media.media_id}:{expires}".encode("utf-8")
    token = f"{expires}.{hmac.new(settings.media_url_signing_secret.encode('utf-8'), message, hashlib.sha256).hexdigest()}"
    base_url = settings.public_api_base_url.rstrip("/")
    return f"{base_url}/api/v1/media/{media.media_id}/content?read_token={token}"


def read_local_media(media: Media, read_token: str) -> Path:
    if settings.storage_backend != "local":
        raise HTTPException(status_code=404, detail="Local media endpoint is disabled")
    try:
        expires_text, signature = read_token.split(".", 1)
        expires = int(expires_text)
    except (ValueError, TypeError):
        raise HTTPException(status_code=403, detail="Invalid media URL")
    message = f"{media.media_id}:{expires}".encode("utf-8")
    expected = hmac.new(settings.media_url_signing_secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    if expires < int(time.time()) or not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=403, detail="Invalid media URL")
    path = Path(settings.local_media_dir).resolve() / media.object_key
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Media not found")
    return path
