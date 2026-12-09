"""The draft scorer checks kept spans, removed spans, and narration terms."""

from agent_eval import score_draft


def test_score_draft_accepts_a_cut_that_keeps_the_work_and_says_the_term() -> None:
    result = score_draft(
        {"clips": [{"src": [40, 80]}], "lines": [{"text": "Press export when the frame is ready."}]},
        {"must_keep": [[40, 70]], "must_go": [[0, 20]], "must_say": ["export"]},
    )
    assert result == {"keep": True, "cut": True, "said": True, "missed_keep": [], "left_in": [], "missed_say": []}


def test_score_draft_reports_a_kept_waiting_span() -> None:
    result = score_draft(
        {"clips": [{"src": [0, 30]}], "lines": []},
        {"must_keep": [[0, 10]], "must_go": [[0, 20]], "must_say": ["export"]},
    )
    assert result["cut"] is False
    assert result["said"] is False
