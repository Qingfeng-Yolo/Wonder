from datetime import datetime, timezone
from pathlib import Path
from unicodedata import normalize
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.api_response import Success, error_responses, ok
from app.core.config import settings
from app.core.security import require_device, require_user
from app.db.models import AgentMessage, GardenEntry, Media, Observation
from app.db.session import get_db
from app.db.upsert import insert_on_conflict
from app.schemas.observations import (
    DecisionRequest,
    GardenListResponse,
    MediaUrlResponse,
    ObservationCreate,
    ObservationDecisionResponse,
    ObservationListResponse,
    ObservationResponse,
    ObservationStatusResponse,
    UploadRequest,
    UploadResponse,
)
from app.storage.service import (
    issue_read_url, issue_upload_url, public_object_url, read_local_media, save_local_upload, verify_uploaded,
)
from app.workers.tasks import process_observation_task
from app.workflows.observation.chinese import to_simplified

router = APIRouter()
ALLOWED_CONTENT_TYPES = {
    "image/jpeg", "image/png", "image/webp", "audio/wav", "audio/mpeg",
    "audio/mp4", "audio/aac", "video/mp4", "video/quicktime",
}


def _display_knowledge(knowledge: dict | None) -> dict | None:
    if knowledge is None:
        return None
    display = {**knowledge}
    if isinstance(summary := display.get("summary"), str):
        display["summary"] = to_simplified(summary)
    if isinstance(habits := display.get("habits"), dict):
        display["habits"] = {key: to_simplified(text) for key, text in habits.items()}
    return display


def _observation_dict(db: Session, observation: Observation) -> dict:
    media = db.scalars(select(Media).where(Media.observation_id == observation.observation_id)).all()
    agent_state = observation.agent_state or {}
    knowledge = agent_state.get("knowledge")
    if knowledge is not None and observation.species and "summary" not in knowledge:
        knowledge = {**knowledge, "summary": observation.species.summary or ""}
        agent_state = {**agent_state, "knowledge": knowledge}
    return {
        "observation_id": observation.observation_id,
        "status": observation.status,
        "captured_at": observation.captured_at,
        "location": observation.location,
        "species_id": observation.species_id,
        "common_name": observation.common_name,
        "scientific_name": observation.scientific_name,
        "confidence": observation.confidence,
        "visible_evidence": observation.visible_evidence,
        "summary": observation.summary,
        "prompt": observation.prompt,
        "recognizer_provider": observation.recognizer_provider,
        "agent_state": agent_state if observation.agent_state is not None else None,
        "reported_name": observation.reported_name,
        "recognition_status": observation.recognition_status,
        "knowledge": _display_knowledge(knowledge),
        "error_message": observation.error_message,
        "created_at": observation.created_at,
        "updated_at": observation.updated_at,
        "media": [
            {
                "media_id": item.media_id,
                "media_type": item.media_type,
                "content_type": item.content_type,
                "url": issue_read_url(item),
                "expires_in": settings.read_url_ttl_seconds,
            }
            for item in media
        ],
    }


def _enqueue_observation(observation_id: str) -> None:
    process_observation_task.delay(observation_id)


def _create_upload(payload: UploadRequest, device_id: str, db: Session):
    if payload.size_bytes > settings.max_media_bytes:
        raise HTTPException(status_code=413, detail="Media exceeds configured size limit")
    content_type = payload.content_type.lower()
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported media content type")
    media = db.scalar(
        select(Media).where(
            Media.device_id == device_id,
            Media.capture_id == payload.capture_id,
            Media.media_type == payload.media_type,
        )
    )
    if media:
        if media.size_bytes != payload.size_bytes or media.content_type != content_type:
            raise HTTPException(status_code=409, detail="Capture ID was already used with different media metadata")
        if media.uploaded_at:
            # A client may have lost the response after uploading the object.
            # Return the existing media identity so it can continue creating
            # the observation without uploading the same bytes again.
            return {
                "media_id": media.media_id,
                "upload_url": "",
                "image_url": media.image_url or public_object_url(media),
                "expires_in": 0,
                "method": "PUT",
                "already_uploaded": True,
            }
    else:
        suffix = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "audio/wav": ".wav", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/aac": ".aac", "video/mp4": ".mp4", "video/quicktime": ".mov"}[content_type]
        media = Media(
            device_id=device_id,
            capture_id=payload.capture_id,
            object_key=f"{device_id}/{datetime.now(timezone.utc):%Y/%m/%d}/{uuid4().hex}{suffix}",
            media_type=payload.media_type,
            content_type=content_type,
            size_bytes=payload.size_bytes,
        )
        db.add(media)
        db.flush()

    upload_url, token_hash, expires_at = issue_upload_url(media)
    media.image_url = public_object_url(media)
    media.upload_token_hash = token_hash
    media.upload_expires_at = expires_at
    db.commit()
    return {"media_id": media.media_id, "upload_url": upload_url, "image_url": media.image_url, "expires_in": settings.upload_url_ttl_seconds, "method": "PUT"}


@router.post(
    "/device/uploads",
    status_code=status.HTTP_201_CREATED,
    response_model=Success[UploadResponse],
    responses=error_responses(401, 403, 409, 413, 415, 422, 500, 503),
)
def request_upload(
    payload: UploadRequest,
    authorized_device_id: str = Depends(require_device),
    db: Session = Depends(get_db),
):
    if payload.device_id != authorized_device_id:
        raise HTTPException(status_code=403, detail="Device ID does not match credentials")
    return ok(_create_upload(payload, authorized_device_id, db))


@router.post(
    "/demo/uploads",
    status_code=status.HTTP_201_CREATED,
    response_model=Success[UploadResponse],
    responses=error_responses(401, 409, 413, 415, 422, 500, 503),
)
def request_demo_upload(
    payload: UploadRequest,
    current_user: str = Depends(require_user),
    db: Session = Depends(get_db),
):
    # The authenticated account owns the upload; the client cannot claim another device.
    device_id = f"mobile_{current_user}"
    if payload.device_id is not None and payload.device_id != device_id:
        raise HTTPException(status_code=403, detail="Device ID does not match credentials")
    return ok(_create_upload(payload, device_id, db))


@router.put(
    "/media/{media_id}/content",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(400, 403, 404, 410, 413, 422, 500),
)
async def upload_local_media(
    media_id: str,
    request: Request,
    upload_token: str = Query(...),
    db: Session = Depends(get_db),
):
    media = db.get(Media, media_id)
    if not media:
        raise HTTPException(status_code=404, detail="Media not found")
    length = request.headers.get("content-length")
    if length and int(length) != media.size_bytes:
        raise HTTPException(status_code=400, detail="Content-Length does not match declaration")
    body = await request.body()
    if len(body) != media.size_bytes:
        raise HTTPException(status_code=400, detail="Uploaded size does not match declaration")
    save_local_upload(media, upload_token, [body])
    media.uploaded_at = datetime.now(timezone.utc)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _name_key(name: str | None) -> str | None:
    return " ".join(normalize("NFKC", name).casefold().split()) if name is not None else None


def _create_observation(payload: ObservationCreate, device_id: str, user_id: str, db: Session):
    if payload.device_id != device_id:
        raise HTTPException(status_code=403, detail="Device ID does not match credentials")
    has_recognition = "recognition_result" in payload.model_fields_set
    existing = db.scalar(
        select(Observation).where(
            Observation.device_id == device_id,
            Observation.capture_id == payload.capture_id,
        )
    )
    if existing:
        if existing.user_id != user_id:
            raise HTTPException(status_code=409, detail="Capture ID already belongs to another observation")
        submitted_ids = set(payload.media_ids)
        stored_ids = set(db.scalars(select(Media.media_id).where(Media.observation_id == existing.observation_id)).all())
        if submitted_ids != stored_ids:
            raise HTTPException(status_code=409, detail="Capture ID already belongs to another media set")
        if has_recognition:
            hardware = existing.recognition_status not in {None, "mock"} or "recognition_input" in (existing.agent_state or {})
            if not hardware or _name_key(existing.reported_name) != _name_key(payload.recognition_result):
                raise HTTPException(status_code=409, detail="Capture ID already belongs to another recognition result")
        if existing.status == "failed":
            existing.status = "queued"
            existing.error_message = None
            db.commit()
            try:
                _enqueue_observation(existing.observation_id)
            except Exception as exc:
                existing.status = "failed"
                existing.error_message = "任务队列暂不可用，请稍后重试。"
                db.commit()
                raise HTTPException(status_code=503, detail="Task queue is unavailable") from exc
        return {"observation_id": existing.observation_id, "status": existing.status}

    media_items = db.scalars(select(Media).where(Media.media_id.in_(payload.media_ids))).all()
    if len(media_items) != len(set(payload.media_ids)):
        raise HTTPException(status_code=404, detail="One or more media IDs do not exist")
    for media in media_items:
        if media.device_id != device_id or media.capture_id != payload.capture_id:
            raise HTTPException(status_code=403, detail="Media does not belong to this device capture")
        if not media.uploaded_at:
            verify_uploaded(media)
            media.uploaded_at = datetime.now(timezone.utc)

    observation = Observation(
        user_id=user_id,
        device_id=device_id,
        capture_id=payload.capture_id,
        status="queued",
        captured_at=payload.captured_at,
        location=payload.location.model_dump() if payload.location else None,
        reported_name=payload.recognition_result,
        recognition_status="pending" if has_recognition else None,
    )
    db.add(observation)
    db.flush()
    for media in media_items:
        media.observation_id = observation.observation_id
    db.add(AgentMessage(observation_id=observation.observation_id, speaker="system", content="收到一个新发现，正在辨认。"))
    db.commit()
    try:
        _enqueue_observation(observation.observation_id)
    except Exception as exc:
        observation.status = "failed"
        observation.error_message = "任务队列暂不可用，请稍后重试。"
        db.commit()
        raise HTTPException(status_code=503, detail="Task queue is unavailable") from exc
    return {"observation_id": observation.observation_id, "status": observation.status}


@router.post(
    "/device/observations",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Success[ObservationStatusResponse],
    responses=error_responses(400, 401, 403, 404, 409, 422, 500, 503),
)
def create_observation(
    payload: ObservationCreate,
    authorized_device_id: str = Depends(require_device),
    db: Session = Depends(get_db),
):
    return ok(_create_observation(payload, authorized_device_id, "demo_user", db))


@router.post(
    "/demo/observations",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Success[ObservationStatusResponse],
    responses=error_responses(400, 401, 403, 404, 409, 422, 500, 503),
)
def create_demo_observation(
    payload: ObservationCreate,
    current_user: str = Depends(require_user),
    db: Session = Depends(get_db),
):
    device_id = f"mobile_{current_user}"
    if payload.device_id is not None and payload.device_id != device_id:
        raise HTTPException(status_code=403, detail="Device ID does not match credentials")
    payload.device_id = device_id
    return ok(_create_observation(payload, device_id, current_user, db))


@router.get("/observations", response_model=Success[ObservationListResponse], responses=error_responses(401, 422, 500))
def list_observations(
    current_user: str = Depends(require_user),
    db: Session = Depends(get_db),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=30, ge=1, le=100),
):
    statement = select(Observation).where(Observation.user_id == current_user).order_by(Observation.created_at.desc()).limit(limit)
    if status_filter:
        statement = statement.where(Observation.status == status_filter)
    observations = db.scalars(statement).all()
    return ok({"items": [_observation_dict(db, observation) for observation in observations]})


@router.get("/observations/{observation_id}", response_model=Success[ObservationResponse], responses=error_responses(401, 404, 422, 500))
def get_observation(
    observation_id: str,
    current_user: str = Depends(require_user),
    db: Session = Depends(get_db),
):
    observation = db.get(Observation, observation_id)
    if not observation or observation.user_id != current_user:
        raise HTTPException(status_code=404, detail="Observation not found")
    return ok(_observation_dict(db, observation))


@router.post(
    "/observations/{observation_id}/decision",
    response_model=Success[ObservationDecisionResponse],
    response_model_exclude_unset=True,
    responses=error_responses(401, 404, 409, 422, 500),
)
def decide_observation(
    observation_id: str,
    payload: DecisionRequest,
    current_user: str = Depends(require_user),
    db: Session = Depends(get_db),
):
    observation = db.scalar(select(Observation).where(Observation.observation_id == observation_id).with_for_update())
    if not observation or observation.user_id != current_user:
        raise HTTPException(status_code=404, detail="Observation not found")
    if observation.status == "added_to_garden" and payload.action == "add_to_garden":
        entry = db.scalar(select(GardenEntry).where(GardenEntry.user_id == current_user, GardenEntry.species_id == observation.species_id))
        return ok({"observation_id": observation_id, "garden_entry_id": entry.garden_entry_id if entry else None, "status": observation.status})
    if observation.status not in {"awaiting_user", "deferred"}:
        raise HTTPException(status_code=409, detail=f"Observation cannot accept a decision in state {observation.status}")

    if payload.action == "later":
        observation.status = "deferred"
        db.add(AgentMessage(observation_id=observation_id, speaker="child", content="稍后再看"))
        db.commit()
        return ok({"observation_id": observation_id, "status": observation.status})
    if payload.action == "ignore":
        observation.status = "dismissed"
        db.add(AgentMessage(observation_id=observation_id, speaker="child", content="忽略这次发现"))
        db.commit()
        return ok({"observation_id": observation_id, "status": observation.status})
    if not observation.species_id or not observation.common_name:
        raise HTTPException(status_code=409, detail="This observation has no confirmed species candidate")

    claimed = db.scalar(update(Observation).where(
        Observation.observation_id == observation_id,
        Observation.user_id == current_user,
        Observation.status.in_(("awaiting_user", "deferred")),
        Observation.species_id == observation.species_id,
    ).values(status="added_to_garden").returning(Observation.observation_id))
    if claimed is None:
        db.refresh(observation)
        if observation.status == "added_to_garden":
            entry_id = db.scalar(select(GardenEntry.garden_entry_id).where(
                GardenEntry.user_id == current_user, GardenEntry.species_id == observation.species_id,
            ))
            return ok({"observation_id": observation_id, "garden_entry_id": entry_id, "status": observation.status})
        raise HTTPException(status_code=409, detail=f"Observation cannot accept a decision in state {observation.status}")

    now = datetime.now(timezone.utc)
    statement = insert_on_conflict(db, GardenEntry).values(
        user_id=current_user,
        species_id=observation.species_id,
        common_name=observation.common_name,
        scientific_name=observation.scientific_name,
        zone_id=payload.zone_id,
        x=payload.x,
        y=payload.y,
        first_observation_id=observation_id,
        observation_count=1,
        added_at=now,
        last_observed_at=now,
    )
    entry_id = db.execute(statement.on_conflict_do_update(
        index_elements=[GardenEntry.user_id, GardenEntry.species_id],
        set_={"observation_count": GardenEntry.observation_count + 1, "last_observed_at": now},
    ).returning(GardenEntry.garden_entry_id)).scalar_one()
    db.add(AgentMessage(observation_id=observation_id, speaker="child", content="确认带它回花园"))
    db.commit()
    return ok({"observation_id": observation_id, "garden_entry_id": entry_id, "status": "added_to_garden"})


@router.get("/garden", response_model=Success[GardenListResponse], responses=error_responses(401, 422, 500))
def list_garden(current_user: str = Depends(require_user), db: Session = Depends(get_db)):
    entries = db.scalars(select(GardenEntry).where(GardenEntry.user_id == current_user).order_by(GardenEntry.added_at)).all()
    return ok({
        "items": [
            {
                "garden_entry_id": item.garden_entry_id,
                "species_id": item.species_id,
                "common_name": item.common_name,
                "scientific_name": item.scientific_name,
                "zone_id": item.zone_id,
                "x": item.x,
                "y": item.y,
                "observation_count": item.observation_count,
                "first_observation_id": item.first_observation_id,
                "added_at": item.added_at,
                "last_observed_at": item.last_observed_at,
            }
            for item in entries
        ]
    })


@router.get("/media/{media_id}/url", response_model=Success[MediaUrlResponse], responses=error_responses(401, 404, 422, 500))
def get_media_url(
    media_id: str,
    current_user: str = Depends(require_user),
    db: Session = Depends(get_db),
):
    media = db.get(Media, media_id)
    if not media or not media.observation_id:
        raise HTTPException(status_code=404, detail="Media not found")
    observation = db.get(Observation, media.observation_id)
    if not observation or observation.user_id != current_user:
        raise HTTPException(status_code=404, detail="Media not found")
    url = issue_read_url(media)
    db.commit()
    return ok({"media_id": media_id, "media_type": media.media_type, "content_type": media.content_type, "url": url, "expires_in": settings.read_url_ttl_seconds})


@router.get(
    "/media/{media_id}/content",
    response_class=FileResponse,
    responses={
        200: {
            "description": "Media bytes in the file's content type",
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        },
        206: {
            "description": "Partial media bytes for a Range request",
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
                "multipart/byteranges": {"schema": {"type": "string", "format": "binary"}},
            },
        },
        400: {"description": "Malformed Range header", "content": {"text/plain": {"schema": {"type": "string"}}}},
        416: {"description": "Requested range is not satisfiable"},
        **error_responses(403, 404, 422, 500),
    },
)
def read_local_media_content(
    media_id: str,
    read_token: str = Query(...),
    db: Session = Depends(get_db),
):
    media = db.get(Media, media_id)
    if not media:
        raise HTTPException(status_code=404, detail="Media not found")
    path: Path = read_local_media(media, read_token)
    return FileResponse(path, media_type=media.content_type)
