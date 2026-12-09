"""Vision subagent tools. They describe frames; they do not edit the draft."""

from collections.abc import Callable
from dataclasses import dataclass

from langchain_core.tools import BaseTool, tool


@dataclass(frozen=True)
class VisionDeps:
    sample: Callable[[float, float, float], list[str]]
    filmstrip: Callable[[float, float, int], str]
    save_note: Callable[[float, float, str], None]


def _span(src: list[float]) -> tuple[float, float]:
    if len(src) != 2 or src[0] > src[1]:
        raise ValueError("src is [start, end] in source seconds")
    return src[0], src[1]


def vision_tools(deps: VisionDeps) -> list[BaseTool]:
    @tool(
        description="Sample frames in one source range at up to 4 fps. "
        "Ask for a narrower range instead of a higher rate."
    )
    def sample_frames(src: list[float], fps: float = 1) -> list[str]:
        start, end = _span(src)
        if fps <= 0 or fps > 4:
            raise ValueError("fps must be greater than 0 and at most 4")
        return deps.sample(start, end, fps)

    @tool(
        description="One tiled image of a source range with each tile's source time. "
        "At most 16 tiles; ask for a narrower range rather than a denser strip."
    )
    def filmstrip(src: list[float], count: int | None = None, every: float | None = None) -> str:
        start, end = _span(src)
        tiles = count
        if tiles is None:
            if every is None or every <= 0:
                raise ValueError("pass count or every")
            tiles = int((end - start) / every) + 1
        if tiles < 1 or tiles > 16:
            raise ValueError("at most 16 tiles; ask for a narrower range rather than a denser strip")
        return deps.filmstrip(start, end, tiles)

    @tool(description="Cache the answer for a source range in notes.json. One answer per range.")
    def save_note(src: list[float], answer: str) -> str:
        start, end = _span(src)
        if not answer.strip():
            raise ValueError("answer is empty")
        deps.save_note(start, end, answer.strip())
        return "noted"

    return [sample_frames, filmstrip, save_note]
