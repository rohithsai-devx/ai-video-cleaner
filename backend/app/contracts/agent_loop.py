"""Issues and draft history shared by agent retries and review."""

from typing import Any, Literal

from pydantic import BaseModel

Span = tuple[float, float]  # (start_s, end_s) on the source timeline

IssueSource = Literal["check", "reviewer", "user"]


class Issue(BaseModel):
    issue_id: str = ""  # stable id for Fix with AI requests (code assigns it; never shown)
    where: str  # item id: "block_1", "seg_02" (never shown to the user)
    span: Span  # source time range; the UI shows this, e.g. 0:10–0:24
    problem: str  # plain words: "5 s of narration for 7–9.8 s of picture"
    evidence: str = ""  # from the scene packet: what is said / done / on screen there
    fix: str = ""  # "add ~6 words about the hero headline and the offices"
    source: IssueSource
    check: str | None = None  # check name when source == "check"
    structural: bool = False  # needs regrouping / adding items: full redraft, not a patch


class Attempt(BaseModel):
    n: int
    draft: dict[str, Any]  # full merged draft as JSON (Script / EditPlan / …)
    issues: list[Issue]
    score: float  # share of checks passed; reviewer p_yes breaks ties


__all__ = ["Attempt", "Issue", "IssueSource", "Span"]
