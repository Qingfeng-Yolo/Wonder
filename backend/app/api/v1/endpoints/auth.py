import hashlib
import secrets
from typing import Annotated, Literal

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field, SecretStr
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.api_response import Success, error_responses, ok
from app.db.session import get_db

router = APIRouter(prefix="/auth", tags=["auth"])
bearer = HTTPBearer(auto_error=False)
passwords = PasswordHasher()
dummy_password_hash = passwords.hash(secrets.token_urlsafe(32))
SESSION_TTL_SECONDS = 3600


class RegisterRequest(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=6, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=128)


class AccountResponse(BaseModel):
    account_id: int
    email: EmailStr


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    account_id: int
    email: EmailStr


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def _token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


@router.post("/register", status_code=status.HTTP_201_CREATED, responses=error_responses(409, 422, 500))
def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> Success[AccountResponse]:
    email = payload.email.lower()
    password_hash = passwords.hash(payload.password.get_secret_value())
    account_id = db.execute(text("INSERT INTO wonder.accounts DEFAULT VALUES RETURNING id")).scalar_one()
    added = db.execute(
        text("""
            INSERT INTO wonder.auth_credentials (account_id, email, password_hash)
            VALUES (:id, :email, :password_hash)
            ON CONFLICT (email) DO NOTHING
            RETURNING account_id
        """),
        {"id": account_id, "email": email, "password_hash": password_hash},
    ).scalar_one_or_none()
    if added is None:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email is already registered")
    db.commit()
    return ok(AccountResponse(account_id=account_id, email=email))


@router.post("/login", responses=error_responses(401, 422, 500))
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> Success[LoginResponse]:
    credential = db.execute(
        text("SELECT account_id, email, password_hash FROM wonder.auth_credentials WHERE email = :email"),
        {"email": payload.email.lower()},
    ).one_or_none()
    secret = payload.password.get_secret_value()
    stored_hash = credential.password_hash if credential else dummy_password_hash
    try:
        passwords.verify(stored_hash, secret)
    except (VerificationError, InvalidHashError):
        raise _unauthorized("Invalid email or password") from None
    if credential is None:
        raise _unauthorized("Invalid email or password")
    if passwords.check_needs_rehash(stored_hash):
        db.execute(
            text("UPDATE wonder.auth_credentials SET password_hash = :new WHERE account_id = :id AND password_hash = :old"),
            {"id": credential.account_id, "new": passwords.hash(secret), "old": stored_hash},
        )
    token = secrets.token_urlsafe(32)
    db.execute(
        text("""
            INSERT INTO wonder.auth_sessions (token_digest, account_id, expires_at)
            VALUES (:digest, :id, now() + make_interval(secs => :ttl))
        """),
        {"digest": _token_digest(token), "id": credential.account_id, "ttl": SESSION_TTL_SECONDS},
    )
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return ok(LoginResponse(
        access_token=token, expires_in=SESSION_TTL_SECONDS,
        account_id=credential.account_id, email=credential.email,
    ))


@router.get("/me", responses=error_responses(401, 500))
def me(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Session = Depends(get_db),
) -> Success[AccountResponse]:
    if credentials is None or len(credentials.credentials) != 43:
        raise _unauthorized("Invalid or expired token")
    account = db.execute(
        text("""
            SELECT session.account_id, credentials.email
            FROM wonder.auth_sessions AS session
            JOIN wonder.auth_credentials AS credentials USING (account_id)
            WHERE session.token_digest = :digest AND session.expires_at > now()
        """),
        {"digest": _token_digest(credentials.credentials)},
    ).one_or_none()
    if account is None:
        raise _unauthorized("Invalid or expired token")
    return ok(AccountResponse(account_id=account.account_id, email=account.email))
