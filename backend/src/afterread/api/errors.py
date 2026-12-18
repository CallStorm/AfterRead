import logging
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)


def problem(status: int, code: str, request_id: str) -> dict:
    return {
        "type": "/problems/" + code.lower().replace("_", "-"),
        "status": status,
        "title": "请求未完成",
        "code": code,
        "request_id": request_id,
    }


def problem_response(status: int, code: str, headers=None) -> JSONResponse:
    request_id = str(uuid4())
    logger.warning("status=%s code=%s request_id=%s", status, code, request_id)
    return JSONResponse(
        problem(status, code, request_id),
        status_code=status,
        media_type="application/problem+json",
        headers={"Cache-Control": "no-store", **(headers or {})},
    )


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return problem_response(exc.status_code, f"HTTP_{exc.status_code}", exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        return problem_response(422, "INVALID_REQUEST")

    # Handle failures before Starlette forwards raw tracebacks to the ASGI server.
    @app.middleware("http")
    async def unexpected_error(request: Request, call_next):
        try:
            return await call_next(request)
        except Exception:
            return problem_response(500, "INTERNAL_ERROR")
