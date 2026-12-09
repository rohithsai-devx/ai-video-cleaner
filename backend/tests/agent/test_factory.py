"""The first agent slice runs one tool turn against an injected model. No network."""

from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field, SecretStr

from app.agent.factory import TurnContext, build_editor_agent
from app.agent.files import ContextFiles
from app.agent.tools import EditorDeps
from app.contracts.editdoc import EditDocView, MediaView, SourceMedia, VoiceProgress
from app.contracts.jobs import Job
from app.edits.playback import build_playback
from app.edits.schemas import DraftView
from app.providers.chat import chat_model
from app.providers.errors import ProviderError
from app.shared.config import Settings


class Scripted(BaseChatModel):
    replies: list[AIMessage]
    seen: int = 0
    bound: list[str] = Field(default_factory=list)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        message = self.replies[self.seen]
        self.seen += 1
        return ChatResult(generations=[ChatGeneration(message=message)])

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "Scripted":
        self.bound = [str(getattr(tool, "name", "")) for tool in tools]
        return self


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "database_url_api": "postgresql://app_api@localhost/avc",
        "jwt_secret": SecretStr("x" * 16),
        "openai_api_key": SecretStr("sk-test"),
        "openai_chat_model": "gpt-test",
        "gemma_base_url": "https://gemma.example/v1",
        "gemma_api_key": SecretStr("gemma-key"),
        "gemma_model": "gemma-test",
    }
    base.update(overrides)
    return Settings(**base)  # pyright: ignore[reportArgumentType]


def test_chat_model_roles_pick_the_configured_endpoint() -> None:
    settings = _settings()
    agent = chat_model(settings, "agent")
    summary = chat_model(settings, "summarizer")
    vision = chat_model(settings, "vision")
    assert agent.model_name == "gpt-test"  # type: ignore[attr-defined]
    assert summary.model_name == "gpt-test"  # type: ignore[attr-defined]
    assert vision.model_name == "gemma-test"  # type: ignore[attr-defined]
    assert agent.openai_api_base == "https://api.openai.com/v1"  # type: ignore[attr-defined]
    assert agent.reasoning_effort == "none"  # type: ignore[attr-defined]
    assert str(vision.openai_api_base).rstrip("/") == "https://gemma.example/v1"  # type: ignore[attr-defined]
    assert vision.reasoning_effort == "none"  # type: ignore[attr-defined]


def test_chat_model_fails_closed_without_credentials() -> None:
    try:
        chat_model(_settings(openai_api_key=SecretStr("")), "agent")
    except ProviderError as exc:
        assert "OPENAI_API_KEY" in str(exc)
    else:
        raise AssertionError("expected a missing key to fail closed")
    try:
        chat_model(_settings(gemma_base_url=""), "vision")
    except ProviderError as exc:
        assert "GEMMA_BASE_URL" in str(exc)
    else:
        raise AssertionError("expected an empty vision URL to fail closed")


def test_agent_reads_the_draft_then_stops() -> None:
    doc = EditDocView(clips=[])
    draft = DraftView(
        rev=3,
        base_version_id=None,
        dirty=False,
        can_undo=False,
        can_redo=False,
        doc=doc,
        playback=build_playback(doc, mezz_url=""),
        media=MediaView(
            source=SourceMedia(duration=1, w=1920, h=1080),
            voice=VoiceProgress(lines_ready=0, lines_pending=0, lines_failed=0),
        ),
        issues=[],
    )
    calls = {"n": 0}

    def read_draft() -> DraftView:
        calls["n"] += 1
        return draft

    model = Scripted(
        replies=[
            AIMessage(
                content="",
                tool_calls=[{"name": "get_draft", "args": {}, "id": "call-1", "type": "tool_call"}],
            ),
            AIMessage(content="Read the draft. Nothing to change yet."),
        ]
    )
    deps = EditorDeps(
        read_draft=read_draft,
        apply=lambda patch: None,  # pyright: ignore[reportArgumentType]
        look=lambda times, sheet: [],
        speak=lambda text, voice: 1.0,
        utterances=lambda: [],
        focus=lambda event: None,
        job_status=lambda id: Job(
            id=id, kind="voice", subject_id="vid", status="done", pct=100, cancellable=False
        ),
        cancel_job=lambda id: "not_cancellable",
    )
    files = ContextFiles(lambda: '{"frames": {}}', lambda: "{}", lambda name: None, lambda: doc)
    agent = build_editor_agent(model, deps, files)
    result = agent.invoke(
        {"messages": [{"role": "user", "content": "Make the first draft of this recording"}]},
        context=TurnContext(  # pyright: ignore[reportArgumentType]
            workspace_id="ws",
            video_id="vid",
            chat_id="chat",
            turn_id="turn",
            base_rev=3,
        ),
        config={"configurable": {"thread_id": "turn"}},
    )
    assert calls["n"] == 1
    assert result["messages"][-1].content == "Read the draft. Nothing to change yet."
    assert "get_draft" in model.bound
    assert {
        "apply_ops",
        "check_draft",
        "look",
        "list_voices",
        "speak_test",
        "map_time",
        "find_speech",
        "focus",
        "job_status",
        "cancel_job",
        "read_file",
        "task",
    } <= set(model.bound)
    assert "sample_frames" not in model.bound
