"""One Deep Agents definition for turn 0 and later chat turns.

Vision is a subagent of this editor. The library's general-purpose subagent stays
off, so a turn never runs a second editor.
"""

from collections.abc import Sequence
from typing import Any

from deepagents import (
    FilesystemPermission,
    GeneralPurposeSubagentProfile,
    HarnessProfile,
    create_deep_agent,
    register_harness_profile,
)
from deepagents._models import get_model_identifier, get_model_provider
from deepagents.middleware.subagents import SubAgent
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.memory import MemorySaver
from pydantic import BaseModel

from app.agent.files import ContextFiles
from app.agent.tools import EditorDeps, editor_tools
from app.agent.vision import VisionDeps, vision_tools

SYSTEM = (
    "You are Stepwise's editor. The draft changes only through apply_ops. "
    "Read /context/index.json and /edit/doc.json, then decide the next edit. "
    "Use context_slice for one source range instead of loading the whole index. "
    "There is no code interpreter. Checks are advice. After an edit, call focus once. "
    "For what the recording shows, call the vision subagent with one question about one source range. "
    "Reply in a short sentence that says what changed."
)

_VISION = (
    "You look at one source range of a screen recording and answer one question. "
    "Read /context/notes.json before sampling frames. "
    "Return a short answer and save it with save_note."
)


class TurnContext(BaseModel):
    workspace_id: str
    video_id: str
    chat_id: str
    turn_id: str
    intent: str | None = None
    cleanup: dict[str, bool] = {}
    base_rev: int


_ONE_EDITOR = HarnessProfile(
    general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
)


def _keep_one_editor(model: BaseChatModel) -> None:
    """Register this model so `create_deep_agent` does not add its default second agent.

    Lookup is `provider:model`, then the provider. A model-level profile can turn the
    general-purpose subagent back on, so the exact key is registered when the model
    has an identifier.
    """
    provider = get_model_provider(model)
    if not provider:
        raise ValueError("chat model must report a provider so the editor stays one agent")
    identifier = get_model_identifier(model)
    if identifier:
        register_harness_profile(f"{provider}:{identifier}", _ONE_EDITOR)
    register_harness_profile(provider, _ONE_EDITOR)


def build_editor_agent(
    model: BaseChatModel,
    deps: EditorDeps,
    files: ContextFiles,
    vision_model: BaseChatModel | None = None,
    vision: VisionDeps | None = None,
    middleware: Sequence[Any] = (),
) -> Any:
    """One editor. Vision is its only subagent, and the general-purpose subagent stays off."""
    _keep_one_editor(model)
    _keep_one_editor(vision_model or model)
    eyes = vision or VisionDeps(
        sample=lambda _start, _end, _fps: [],
        filmstrip=lambda _start, _end, _count: "",
        save_note=lambda _start, _end, _answer: None,
    )
    subagent: SubAgent = {
        "name": "vision",
        "description": ("Answer one concrete question about one source range. Answers are cached in notes."),
        "system_prompt": _VISION,
        "model": vision_model or model,
        "tools": vision_tools(eyes),
    }
    return create_deep_agent(
        model=model,
        tools=editor_tools(deps),
        system_prompt=SYSTEM,
        middleware=tuple(middleware),
        backend=files,
        skills=["/skills/"],
        subagents=[subagent],
        permissions=[FilesystemPermission(operations=["write"], paths=["/**"], mode="deny")],
        context_schema=TurnContext,
        checkpointer=MemorySaver(),
        name="stepwise-editor",
    )
