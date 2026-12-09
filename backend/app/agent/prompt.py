"""Turn a chat message into the text the editor model actually reads."""

from app.agent.tools import _map_output
from app.chats.schemas import ChatView, ItemSelection, Mention, RangeMention, RangeSelection
from app.contracts.editdoc import PlaybackPlan


def _mention(mention: Mention) -> str:
    if isinstance(mention, RangeMention):
        return f"source range {mention.src[0]:.3f}–{mention.src[1]:.3f}s"
    return f"{mention.kind} {mention.id}"


def _selection(selection: ItemSelection | RangeSelection) -> str:
    if isinstance(selection, RangeSelection):
        return f"output range {selection.range[0]:.3f}–{selection.range[1]:.3f}s"
    return f"{selection.kind} {', '.join(selection.ids)}"


def render_user_turn(
    text: str,
    mentions: list[Mention],
    view: ChatView | None,
    plan: PlaybackPlan | None,
) -> str:
    """Include mentions as words and map the playhead onto a source second and clip."""
    parts = [text]
    if mentions:
        parts.append("Mentions: " + "; ".join(_mention(mention) for mention in mentions))
    if view is not None and plan is not None:
        mapped = _map_output(plan, view.playhead_out_t)
        where = f"playhead {view.playhead_out_t:.3f}s output"
        if mapped.src_t is not None and mapped.clip_id is not None:
            where += f" is source {mapped.src_t:.3f}s on clip {mapped.clip_id}"
        else:
            where += " is not inside a clip"
        if view.selection is not None:
            where += f"; selection {_selection(view.selection)}"
        if view.panel is not None:
            where += f"; panel {view.panel}"
        parts.append("View: " + where)
    elif view is not None:
        parts.append(f"View: playhead {view.playhead_out_t:.3f}s output")
    return "\n".join(parts)
