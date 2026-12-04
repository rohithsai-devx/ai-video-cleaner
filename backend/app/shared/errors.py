"""HTTP errors: every non-2xx body is `{ code, message }` (app.contracts.errors, design §10)."""

from typing import Any

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.contracts.errors import ApiError, ErrorCode, FieldError, InvalidOp, InvalidRequest


class ApiProblem(StarletteHTTPException):
    """Raise to answer with a typed `{ code, message, ... }` body (app.main registers the handler). It is an
    HTTPException so an app without that handler still answers the right status."""

    def __init__(self, status_code: int, body: ApiError, headers: dict[str, str] | None = None) -> None:
        super().__init__(status_code, body.message, headers)
        self.body = body


def problem(
    status_code: int, code: ErrorCode, message: str, headers: dict[str, str] | None = None
) -> ApiProblem:
    return ApiProblem(status_code, ApiError(code=code, message=message), headers)


def not_found(what: str = "video") -> ApiProblem:
    return problem(status.HTTP_404_NOT_FOUND, "not_found", f"{what} not found")


def unauthorized(message: str) -> ApiProblem:
    return problem(status.HTTP_401_UNAUTHORIZED, "unauthorized", message, {"WWW-Authenticate": "Bearer"})


def not_built() -> ApiProblem:
    """The editor routes exist as typed contracts first; their handlers land in build step 3."""
    return problem(
        status.HTTP_501_NOT_IMPLEMENTED,
        "not_implemented",
        "This endpoint is a contract only; it is not built yet.",
    )


async def api_problem_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiProblem)
    return JSONResponse(exc.body.model_dump(mode="json"), status_code=exc.status_code, headers=exc.headers)


_STATUS_CODES: dict[int, ErrorCode] = {
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    422: "invalid_request",
    501: "not_implemented",
}


async def http_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    """Framework-raised HTTP errors (unknown route, wrong method, a missing bearer token) in the envelope."""
    assert isinstance(exc, StarletteHTTPException)
    code = _STATUS_CODES.get(exc.status_code, "internal")
    message = exc.detail if isinstance(exc.detail, str) else "request failed"
    body = ApiError(code=code, message=message).model_dump(mode="json")
    return JSONResponse(body, status_code=exc.status_code, headers=getattr(exc, "headers", None))


async def validation_handler(request: Request, exc: Exception) -> JSONResponse:
    """422 in the envelope. A draft write whose ops failed answers `invalid_op` with the first bad index."""
    assert isinstance(exc, RequestValidationError)
    fields = [
        FieldError(
            loc=[p for p in e.get("loc", ()) if isinstance(p, str | int)], message=str(e.get("msg", ""))
        )
        for e in exc.errors()
    ]
    for f in fields:
        if len(f.loc) >= 3 and f.loc[:2] == ["body", "ops"] and isinstance(f.loc[2], int):
            at = ".".join(str(p) for p in f.loc[3:]) or "op"
            body: ApiError = InvalidOp(index=f.loc[2], message=f"op {f.loc[2]}: {at}: {f.message}")
            return JSONResponse(body.model_dump(mode="json"), status_code=422)
    first = fields[0] if fields else None
    message = f"{'.'.join(str(p) for p in first.loc)}: {first.message}" if first else "invalid request"
    body = InvalidRequest(message=message, fields=fields)
    return JSONResponse(body.model_dump(mode="json"), status_code=422)


# A route's `responses=` entries, typed the way FastAPI's signature expects.
Responses = dict[int | str, dict[str, Any]]

NOT_BUILT: Responses = {status.HTTP_501_NOT_IMPLEMENTED: {"model": ApiError, "description": "Not built yet"}}
