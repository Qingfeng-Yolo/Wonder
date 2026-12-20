import hashlib
import secrets

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def _session_account_id(db: Session, token: str) -> str | None:
    if len(token) != 43:
        return None
    digest = hashlib.sha256(token.encode("utf-8")).digest()
    account_id = db.execute(
        text("SELECT account_id FROM wonder.auth_sessions WHERE token_digest = :digest AND expires_at > now()"),
        {"digest": digest},
    ).scalar_one_or_none()
    return str(account_id) if account_id is not None else None


def require_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> str:
    token = _bearer_token(authorization)
    if not token:
        raise _unauthorized("Invalid user credentials")
    if secrets.compare_digest(token, settings.user_token):
        # Development/demo token keeps the preview page and tests working.
        return "demo_user"
    account_id = _session_account_id(db, token)
    if account_id is None:
        raise _unauthorized("Invalid user credentials")
    return account_id


def require_device(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> str:
    token = _bearer_token(authorization)
    if not token or not secrets.compare_digest(token, settings.device_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid device credentials")
    return settings.device_id
