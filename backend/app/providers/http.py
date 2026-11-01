"""Shared provider HTTP error handling. A call sends one request, with no retry."""

from typing import Any

import httpx

from app.providers.errors import ProviderError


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
        raise ProviderError("provider timed out", retryable=True) from exc
    except httpx.RequestError as exc:
        raise ProviderError("provider request failed", retryable=True) from exc
    if response.status_code == 429 or response.status_code >= 500:
        raise ProviderError(f"provider returned {response.status_code}", retryable=True)
    if response.status_code >= 400:
        raise ProviderError(f"provider returned {response.status_code}", retryable=False)
    return response
