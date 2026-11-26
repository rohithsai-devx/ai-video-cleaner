"""A card's Fix with AI rewords only the blocks its cards are on, unless a hard check fails elsewhere.

Graph level with a scripted bundle: the writer always tries to reword every block, and the reviewer
asks for another block, so only the scope rule keeps the rest of the script as it was.
"""

from typing import Any

from app.agent.agent import initial_state, to_output
from app.agent.revise import keep_out_of_scope
from app.agent.run import fix_scope, fix_state, widened
from app.contracts.pipeline import (
    EditPlan,
    EDLEntry,
    Issue,
    IssueItem,
    Keyframe,
    PreprocessResult,
    Proposal,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    TranscriptContext,
    Word,
)
from tests.agent.test_graph import REF, Scripted, _run

B1 = "alpha beta gamma delta"
B2 = "epsilon zeta eta theta"


def _pre() -> PreprocessResult:
    return PreprocessResult(
        mezz_uri="gs://b/m.mp4",
        audio_uri="gs://b/a.wav",
        duration=8.0,
        fps=1.0,
        width=8,
        height=8,
        words=[
            *(Word(w=w, start=0.2 + i * 0.5, end=0.6 + i * 0.5) for i, w in enumerate(B1.split())),
            *(Word(w=w, start=4.2 + i * 0.5, end=4.6 + i * 0.5) for i, w in enumerate(B2.split())),
        ],
        keyframes=[
            Keyframe(frame_id="f1", t=0.2, uri="gs://b/f1.jpg", diff=0.42),
            Keyframe(frame_id="f2", t=4.2, uri="gs://b/f2.jpg", diff=0.42),
        ],
        segments=[
            Segment(seg_id="s1", start=0.0, end=4.0, frame_ids=["f1"], active=True),
            Segment(seg_id="s2", start=4.0, end=8.0, frame_ids=["f2"], active=True),
        ],
    )


def _context(seg_id: str) -> SegContext:
    return SegContext(
        seg_id=seg_id,
        label="shown",
        reasoning="shown",
        cuttable=False,
        min_dur=0.3,
        max_dur=10.0,
        max_speed=2.0,
        by="vlm",
    )


def _block(block_id: str, seg_id: str, text: str, start: float) -> ScriptBlock:
    return ScriptBlock(
        block_id=block_id,
        text=text,
        seg_ids=[seg_id],
        source_span=(start, start + 4.0),
        target_min=0.5,
        target_max=4.0,
        est_dur=len(text.split()) / 2.0,
    )


def _proposal(b2: str = B2) -> Proposal:
    plan = EditPlan(
        entries=[
            EDLEntry(seg_id="s1", src=(0.0, 4.0), action="keep", block_id="b1", reasoning="kept"),
            EDLEntry(seg_id="s2", src=(4.0, 8.0), action="keep", block_id="b2", reasoning="kept"),
        ]
    )
    return Proposal(
        run_id=str(REF.id),
        version=1,
        source="agent",
        script=Script(blocks=[_block("b1", "s1", B1, 0.0), _block("b2", "s2", b2, 4.0)]),
        edit_plan=plan,
        seg_contexts=[_context("s1"), _context("s2")],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=[],
        flags=[],
    )


def _card(where: str) -> Issue:
    return Issue(
        issue_id=f"card-{where}",
        where=where,
        span=(0.0, 4.0),
        problem="Shorten this line.",
        source="reviewer",
    )


class _Writer(Scripted):
    """Rewords every block it is asked for; the reviewer first wants block 2 changed, then accepts."""

    def __init__(self, proposal: Proposal, rewrites: dict[str, str]) -> None:
        super().__init__(script=proposal.script, plan=proposal.edit_plan, p_yes=0.9)
        self.rewrites = rewrites
        self.reviews = 0

    def complete(self, call: Any, messages: list[Any], schema: type[Any], tools: Any = None) -> Any:
        if schema.__name__ == "ScriptPatch":
            self.log.append("Script")
            return schema(blocks=[{"block_id": k, "text": v} for k, v in self.rewrites.items()])
        if schema.__name__ == "Script":
            self.log.append("Script")
            blocks = [
                block.model_copy(update={"text": self.rewrites.get(block.block_id, block.text)})
                for block in self.script.blocks
            ]
            return Script(blocks=blocks)
        if schema.__name__ == "Verdict" and call.stage == "reviewer:script_writer":
            self.reviews += 1
            self.log.append("yes_no:script_writer")
            if self.reviews == 1:
                return schema(p_yes=0.3, issues=[{"where": "b2", "problem": "say more here"}])
            return schema(p_yes=0.9, issues=[])
        return super().complete(call, messages, schema, tools)


def _fix(
    proposal: Proposal, issues: list[Issue], rewrites: dict[str, str]
) -> tuple[Script, list[str], _Writer]:
    pre = _pre()
    state = fix_state(REF, pre, proposal, issues, voice="ai", fix_options=initial_state(REF, pre).fix_options)
    bundle = _Writer(proposal, rewrites)
    _, raw = _run(bundle, state)
    script = to_output(raw).script
    return script, widened(proposal, script, state.fix_scope), bundle


def test_a_card_fix_on_block_one_leaves_block_two_identical() -> None:
    proposal = _proposal()
    script, wide, bundle = _fix(proposal, [_card("b1")], {"b1": "alpha beta", "b2": "epsilon zeta"})

    assert script.blocks[0].text == "alpha beta"
    assert script.blocks[1] == proposal.script.blocks[1]
    assert wide == []
    assert bundle.reviews == 1  # the reviewer's point on block 2 is out of scope: no second writer turn


def test_a_structural_card_fix_cannot_reword_another_block_either() -> None:
    proposal = _proposal()
    card = _card("b1").model_copy(update={"structural": True})
    script, _wide, _bundle = _fix(proposal, [card], {"b1": "alpha beta", "b2": "epsilon zeta"})

    assert script.blocks[0].text == "alpha beta"
    assert script.blocks[1] == proposal.script.blocks[1]


def test_a_hard_failure_on_block_two_after_the_fix_widens_to_it_and_reports_it() -> None:
    # Block 2 says a number nobody said or showed: nothing_invented (hard) fails there after the fix.
    proposal = _proposal(b2="epsilon zeta 99")
    script, wide, _bundle = _fix(proposal, [_card("b1")], {"b1": "alpha beta", "b2": "epsilon zeta"})

    assert script.blocks[0].text == "alpha beta"
    assert script.blocks[1].text == "epsilon zeta"
    assert wide == ["b2"]


def test_free_text_with_no_card_keeps_the_whole_script_scope() -> None:
    proposal = _proposal()
    ask = Issue(issue_id="user-instruction", where="video", span=(0.0, 8.0), problem="Tighten", source="user")
    assert fix_scope(proposal, [ask]) is None
    script, wide, _bundle = _fix(proposal, [ask], {"b1": "alpha beta", "b2": "epsilon zeta"})
    # Unscoped as today: the reviewer's point on block 2 is acted on.
    assert script.blocks[1].text == "epsilon zeta"
    assert wide == []


def test_the_scope_is_the_blocks_the_cards_name_including_a_grouped_cards_items() -> None:
    proposal = _proposal()
    grouped = Issue(
        issue_id="kt",
        where="script",
        span=(0.0, 8.0),
        problem="The narration drops terms.",
        source="check",
        check="key_terms_kept",
        items=[IssueItem(where="b2", span=(4.0, 8.0), detail="Ledger")],
    )
    assert fix_scope(proposal, [_card("b1")]) == ["b1"]
    assert fix_scope(proposal, [_card("s2")]) == ["b2"]  # a card on a scene names its block
    assert fix_scope(proposal, [grouped]) == ["b2"]
    assert fix_scope(proposal, [_card("draft")]) is None
    everywhere = Issue(
        issue_id="user-instruction", where="video", span=(0.0, 8.0), problem="x", source="user"
    )
    assert fix_scope(proposal, [_card("b1"), _card("b2"), everywhere]) is None  # cards + whole-video ask


def test_a_regrouped_block_is_not_restored_onto_a_scene_another_block_now_claims() -> None:
    draft = _proposal().script
    b1, b2 = draft.blocks
    out = Script(
        blocks=[
            b1.model_copy(update={"seg_ids": ["s1", "s2"], "text": "merged"}),
            b2.model_copy(update={"seg_ids": [], "text": ""}),
        ]
    )
    kept = keep_out_of_scope(draft, out, {"b1"})
    assert kept.blocks[1].seg_ids == []  # regrouped: left as the redraft made it

    reworded = Script(blocks=[b1, b2.model_copy(update={"text": "changed"})])
    assert keep_out_of_scope(draft, reworded, {"b1"}).blocks[1] == b2
