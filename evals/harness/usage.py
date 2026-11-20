"""Record provider ``usage`` objects from JSON responses. Other bodies are not kept.

Each row is ``{"model": str, "usage": dict}`` so ``metrics.cost.provider_calls`` can price it.
The model is the response's ``model`` field, else the request's JSON or multipart ``model``.
"""

import json
import re
from typing import Any

import httpx

_FORM_MODEL = re.compile(rb'name="model"\r\n(?:[^\r\n]+\r\n)*\r\n([^\r\n]+)')


def _request_model(request: httpx.Request) -> str:
    try:
        body = request.content
    except httpx.RequestNotRead:
        return ""
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        match = _FORM_MODEL.search(body)
        return match.group(1).decode("utf-8", "replace") if match else ""
    model = payload.get("model") if isinstance(payload, dict) else None
    return model if isinstance(model, str) else ""


class UsageTransport(httpx.BaseTransport):
    """Delegate to ``transport`` and append each JSON ``usage`` object to ``usage``."""

    def __init__(self, transport: httpx.BaseTransport, usage: list[dict[str, Any]] | None = None) -> None:
        self._transport = transport
        self._closed = False
        self.usage: list[dict[str, Any]] = [] if usage is None else usage

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self._transport.handle_request(request)
        self._capture(request, response)
        return response

    def _capture(self, request: httpx.Request, response: httpx.Response) -> None:
        try:
            payload = json.loads(response.read())
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(payload, dict):
            return
        usage = payload.get("usage")
        if not isinstance(usage, dict):
            return
        model = payload.get("model")
        if not isinstance(model, str) or not model:
            model = _request_model(request)
        self.usage.append({"model": model, "usage": usage})

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._transport.close()
