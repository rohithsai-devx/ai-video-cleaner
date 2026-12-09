"""Error bodies: every non-2xx answer from every route is `{ code, message }` with a typed code (design §10).

Routes list the specific subclasses in `responses=` so the generated TypeScript types know every error
shape; app.main maps FastAPI's own errors (validation, unknown routes) onto the same envelope.
"""

from typing import Literal

from app.contracts.model import ApiModel

ErrorCode = Literal[
    # generic
    "invalid_request",  # the body or query failed validation
    "unauthorized",
    "forbidden",
    "not_found",
    "method_not_allowed",
    "not_implemented",  # a contract whose handler is not built yet
    "internal",
    "unavailable",  # the web app's proxy could not reach the API
    # auth
    "email_taken",
    "invalid_credentials",
    # videos and uploads
    "no_workspace",
    "upload_missing",
    "wrong_status",
    "too_long",
    "invalid_cursor",
    # shares
    "cleaned_not_available",
    "raw_not_available",
    # editor
    "stale_rev",
    "invalid_op",
    "unsaved_changes",
    "turn_running",
    "not_cancellable",
]


class ApiError(ApiModel):
    code: ErrorCode
    message: str


class FieldError(ApiModel):
    loc: list[str | int]
    message: str


class InvalidRequest(ApiError):
    """422 for a body, path or query that failed validation; `fields` says where."""

    code: Literal["invalid_request"] = "invalid_request"  # pyright: ignore[reportIncompatibleVariableOverride]
    fields: list[FieldError]


class InvalidOp(ApiError):
    """Op `index` of a draft write failed validation; nothing was applied."""

    code: Literal["invalid_op"] = "invalid_op"  # pyright: ignore[reportIncompatibleVariableOverride]
    index: int


class UnsavedChanges(ApiError):
    code: Literal["unsaved_changes"] = "unsaved_changes"  # pyright: ignore[reportIncompatibleVariableOverride]


class TurnRunning(ApiError):
    """A turn is queued or running for this video, and the message was not a steer or was sent to
    another chat. `chat_id` is the chat that owns the running turn; only that chat can steer it."""

    code: Literal["turn_running"] = "turn_running"  # pyright: ignore[reportIncompatibleVariableOverride]
    turn_id: str
    chat_id: str | None = None


class NotCancellable(ApiError):
    """The job has finished or passed the point where it can stop; `status` is its current status."""

    code: Literal["not_cancellable"] = "not_cancellable"  # pyright: ignore[reportIncompatibleVariableOverride]
    status: Literal["queued", "running", "done", "failed", "cancelled"]
