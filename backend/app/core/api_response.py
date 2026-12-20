from collections.abc import Mapping
from http import HTTPStatus
from typing import Generic, Literal, TypeVar

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.types import Scope

T = TypeVar("T")
API_PREFIX = "/api/v1"


class Success(BaseModel, Generic[T]):
    code: Literal[0]
    message: str
    data: T


class Failure(BaseModel):
    code: int
    message: str
    data: None


def ok(data: T) -> Success[T]:
    return Success(code=0, message="OK", data=data)


def failure(status_code: int, message: str, headers: Mapping[str, str] | None = None) -> JSONResponse:
    body = Failure(code=status_code, message=message, data=None)
    return JSONResponse(body.model_dump(), status_code=status_code, headers=headers)


def _status_message(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return "Request failed"


def error_responses(*status_codes: int) -> dict:
    return {code: {"model": Failure, "description": _status_message(code)} for code in status_codes}


def is_api_request(scope: Scope) -> bool:
    path = scope.get("path", "")
    root = scope.get("root_path", "")
    if root and path.startswith(f"{root}/"):
        path = path[len(root):]
    return path == API_PREFIX or path.startswith(f"{API_PREFIX}/")


def _validation_message(exc: RequestValidationError) -> str:
    for error in exc.errors():
        kind = error.get("type")
        if kind == "json_invalid":
            return "请求体不是有效的 JSON"
        field = tuple(error.get("loc", ()))
        if field == ("body", "email"):
            return "请输入邮箱地址" if kind == "missing" else "邮箱地址格式不正确"
        if field == ("body", "password"):
            if kind == "missing":
                return "请输入密码"
            # Use only the server-side constraint, never the supplied value or its length.
            context = error.get("ctx") or {}
            if kind in {"too_short", "string_too_short"}:
                minimum = context.get("min_length")
                if type(minimum) is int and 1 <= minimum <= 128:
                    return f"密码至少需要 {minimum} 个字符"
            if kind in {"too_long", "string_too_long"}:
                maximum = context.get("max_length")
                if type(maximum) is int and 1 <= maximum <= 128:
                    return f"密码最多允许 {maximum} 个字符"
            return "密码格式不正确"
    return "请求参数有误，请检查后重试"


def install_api_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, exc: HTTPException) -> Response:
        if not is_api_request(request.scope) or not 400 <= exc.status_code <= 599:
            return await http_exception_handler(request, exc)
        # These messages come from application-controlled HTTPExceptions, not raw errors.
        message = exc.detail if isinstance(exc.detail, str) and exc.status_code < 500 else _status_message(exc.status_code)
        return failure(exc.status_code, message, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> Response:
        if not is_api_request(request.scope):
            return await request_validation_exception_handler(request, exc)
        return failure(422, _validation_message(exc))
