from fastapi import APIRouter

from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.atomhouse_media import router as atomhouse_media_router
from app.api.v1.endpoints.observations import router as observations_router
from app.api.v1.endpoints.system import router as system_router
from app.core.api_response import error_responses

api_router = APIRouter(responses=error_responses(500))
api_router.include_router(auth_router)
api_router.include_router(observations_router, tags=["observations"])
api_router.include_router(system_router, tags=["system"])
api_router.include_router(atomhouse_media_router, tags=["media"])
