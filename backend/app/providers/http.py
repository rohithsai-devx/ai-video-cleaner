"""Shared provider HTTP error handling. A call sends one request; ``retry`` waits out transport errors.

A failure is logged with the exception type, or the status and the start of the error body; never
the request, which carries prompts, audio and keys. Users only see ``stages._fail``'s generic text.
"""

import logging
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.providers.errors import ProviderError, TransportError

log = logging.getLogger(__name__)

BODY_CHARS = 500  # of an error response's body, in the log


def post(
    client: httpx.Client,
    url: str,
    *,
    json: dict[str, Any] | None = None,
    data: dict[str, str] | None = None,
    files: dict[str, tuple[str, bytes, str]] | None = None,
    timeout: float | None = None,
) -> httpx.Response:
    extra: dict[str, Any] = {} if timeout is None else {"timeout": timeout}
    try:
        response = client.post(url, json=json, data=data, files=files, **extra)
    except httpx.TimeoutException as exc:
        log.warning("provider %s timed out: %s", _host(url), type(exc).__name__)
        raise TransportError(f"provider timed out ({type(exc).__name__})") from exc
    except httpx.RequestError as exc:
        log.warning("provider %s request failed: %s", _host(url), type(exc).__name__)
        raise TransportError(f"provider request failed ({type(exc).__name__})") from exc
    status = response.status_code
    if status >= 400:
        log.warning("provider %s returned %d: %s", _host(url), status, error_body(response))
    if status == 429 or status >= 500:
        raise TransportError(f"provider returned {status}", retry_after=retry_after(response))
    if status >= 400:
        raise ProviderError(f"provider returned {status}", retryable=False)
    return response


def error_body(response: httpx.Response) -> str:
    """The start of an error response's body, on one line."""
    try:
        text = " ".join(response.text.split())
    except (UnicodeDecodeError, httpx.ResponseNotRead):
        return "<unreadable body>"
    return text if len(text) <= BODY_CHARS else f"{text[:BODY_CHARS]}..."


def retry_after(response: httpx.Response) -> float | None:
    """Retry-After in seconds (delta-seconds or an HTTP date), or None when absent or unreadable."""
    value = response.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _host(url: str) -> str:
    """The provider's host only: a query string could carry a key."""
    try:
        return httpx.URL(url).host or "?"
    except httpx.InvalidURL:
        return "?"
