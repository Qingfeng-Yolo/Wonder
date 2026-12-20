from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.api_response import Success, error_responses, ok
from app.db.session import get_db

router = APIRouter()


class ConnectivityResponse(BaseModel):
    status: str
    service: str
    database: str
    checked_at: datetime


@router.get("/connectivity", response_model=Success[ConnectivityResponse], responses=error_responses(500))
def connectivity(db: Session = Depends(get_db)):
    """Return service and database connectivity for local verification."""
    db.execute(text("SELECT 1"))
    return ok({
        "status": "ok",
        "service": "wonder-api",
        "database": "ok",
        "checked_at": datetime.now(timezone.utc),
    })
