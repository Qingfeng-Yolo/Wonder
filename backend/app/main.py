from contextlib import asynccontextmanager
from pathlib import Path
from secrets import token_urlsafe

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from sqlalchemy import inspect

from app.api.v1.router import api_router
from app.core.api_response import API_PREFIX, install_api_error_handlers
from app.core.config import settings
from app.core.request_logging import RequestLogMiddleware
from app.db.base import Base
from app.db import models  # noqa: F401 - register model metadata before create_all
from app.db.session import engine


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Create fresh tables only. Existing FastAPI databases must be migrated explicitly.
    schema = inspect(engine)
    if schema.has_table("observations"):
        columns = {column["name"] for column in schema.get_columns("observations")}
        if not {"observation_id", "user_id", "reported_name", "recognition_status"} <= columns or not schema.has_table("species"):
            raise RuntimeError("Unsupported observation schema. See doc/FastAPI数据库结构与迁移.md before starting.")
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="Wonder Observation API", version="0.1.0", lifespan=lifespan)
app.add_middleware(RequestLogMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["X-Request-ID"],
)
install_api_error_handlers(app)
app.include_router(api_router, prefix=API_PREFIX)


@app.get("/demo", response_class=HTMLResponse, include_in_schema=False)
def demo_preview():
    if not settings.demo_preview_enabled:
        raise HTTPException(status_code=404)
    nonce = token_urlsafe(24)
    html = Path(__file__).with_name("demo_preview.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("__DEMO_NONCE__", nonce), headers={
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "connect-src 'self'; img-src blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        ),
    })


@app.get("/health")
def health():
    return {"status": "ok", "service": "wonder-api"}
