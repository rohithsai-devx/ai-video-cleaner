"""A revise patch that empties a block goes back to the writer as a repair (R3), never to TTS."""

from typing import Any

import pytest

from app.agent.nodes.script_writer import SCRIPT_WRITER
from app.agent.revise import ScriptPatch, merge_script, run_node
from app.contracts.pipeline import Attempt, BlockPatch, Script
from app.providers.errors import InvalidResponse
from tests.agent.test_graph import clip, good_script
from tests.agent.test_revise import _issue, _runtime, _state  # pyright: ignore[reportPrivateUsage]


class _Answers:
    """Returns each scripted answer in turn and records the messages it was sent."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.messages: list[list[dict[str, str]]] = []

    def complete(self, call: Any, messages: list[Any], schema: type[Any], tools: Any = None) -> Any:
        del call, schema, tools
        self.messages.append(messages)
        return self.answers.pop(0)


@pytest.mark.parametrize("text", ["", "  "])
def test_merge_refuses_a_patch_that_empties_a_block(text: str) -> None:
    script = good_script(clip())
    with pytest.raises(InvalidResponse, match="empty text"):
        merge_script(script, ScriptPatch(blocks=[BlockPatch(block_id="b1", text=text)]))


def test_merge_keeps_a_block_that_was_already_empty() -> None:
    script = good_script(clip())
    empty = script.model_copy(update={"blocks": [script.blocks[0].model_copy(update={"text": ""})]})
    merged = merge_script(empty, ScriptPatch(blocks=[BlockPatch(block_id="b1", text="")]))
    assert merged == empty


def test_the_repair_loop_returns_an_emptied_block_to_the_writer() -> None:
    draft = good_script(clip())
    log = [Attempt(n=1, draft=draft.model_dump(mode="json"), issues=[_issue("b1", "too long")], score=0.5)]
    bundle = _Answers(
        ScriptPatch(blocks=[BlockPatch(block_id="b1", text="")]),
        ScriptPatch(blocks=[BlockPatch(block_id="b1", text="a shorter line")]),
    )
    result = run_node(SCRIPT_WRITER, _state(attempts_log={"script_writer": log}), _runtime(bundle))
    assert isinstance(result, Script) and result.blocks[0].text == "a shorter line"
    assert len(bundle.messages) == 2
    assert "empty text" in bundle.messages[1][-1]["content"]
