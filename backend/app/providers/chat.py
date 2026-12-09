"""LangChain chat models for the agent loop. Domain code asks for a role, never a vendor."""

from typing import Literal

import httpx
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from app.providers.errors import ProviderError
from app.shared.config import Settings

Role = Literal["agent", "vision", "summarizer"]


def chat_model(
    settings: Settings, role: Role, *, transport: httpx.AsyncBaseTransport | None = None
) -> BaseChatModel:
    """OpenAI chat completions for agent and summarizer; the Gemma endpoint for vision.

    `stream_usage=True` asks the API for the usage chunk at the end of a streamed reply. ChatOpenAI
    only turns that on by itself when no base URL is given, and without it a turn's tokens and cost
    read zero. `transport` is for tests.
    """
    client = httpx.AsyncClient(transport=transport) if transport is not None else None
    if role == "vision":
        if not settings.gemma_base_url.strip():
            raise ProviderError("GEMMA_BASE_URL is empty", retryable=False)
        token = settings.gemma_bearer_token.get_secret_value()
        return ChatOpenAI(
            model=settings.gemma_model,
            base_url=settings.gemma_base_url,
            api_key=SecretStr(token or "missing"),
            use_responses_api=False,
            stream_usage=True,
            http_async_client=client,
            # The vision subagent binds tools. gpt-5.4 accepts that on chat
            # completions when reasoning effort is none.
            reasoning_effort="none",
        )
    if not settings.openai_api_key.get_secret_value():
        raise ProviderError("OPENAI_API_KEY is empty", retryable=False)
    return ChatOpenAI(
        model=settings.openai_chat_model,
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
        use_responses_api=False,
        stream_usage=True,
        http_async_client=client,
        # gpt-6-luna rejects function tools unless effort is none.
        reasoning_effort="none",
    )
