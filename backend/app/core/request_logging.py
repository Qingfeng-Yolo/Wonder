import logging
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.api_response import failure, is_api_request

logger = logging.getLogger("uvicorn.error.wonder.access")
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"})


class RequestLogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        started = perf_counter()
        status = None
        failed = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            failed = True
            if status is not None:
                # Preserve streaming failure semantics without exposing the original error.
                raise RuntimeError("Response interrupted") from None
            if is_api_request(scope):
                response = failure(500, "Internal server error")
            else:
                response = JSONResponse({"detail": "Internal server error"}, status_code=500)
            await response(scope, receive, send_with_request_id)
        finally:
            method = scope.get("method")
            route = getattr(scope.get("route"), "path", None) or "<unmatched>"
            level = logging.ERROR if failed or (status is not None and status >= 500) else logging.INFO
            logger.log(
                level, "method=%s route=%s status=%s duration_ms=%.1f request_id=%s%s",
                method if method in _METHODS else "OTHER", route, status if status is not None else "-",
                (perf_counter() - started) * 1000, request_id, " interrupted" if failed and status != 500 else "",
            )
