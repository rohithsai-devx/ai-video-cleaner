"""Map rendered pieces back onto clip time. Freeze lengthens the output only."""

from collections.abc import Sequence
from dataclasses import dataclass

from app.contracts.pipeline import Span
from app.runs.timeline import Unit


@dataclass(frozen=True)
class MappedPiece:
    """One piece as it lands on the output timeline. ``src`` is clip time."""

    src: Span
    out_start: float
    out_end: float


def map_units(units: Sequence[Unit]) -> list[MappedPiece]:
    """Walk units and pieces in order. Output advances by ``piece.seconds``."""
    out = 0.0
    mapped: list[MappedPiece] = []
    for unit in units:
        for piece in unit.pieces:
            seconds = piece.seconds
            mapped.append(MappedPiece(src=piece.src, out_start=out, out_end=out + seconds))
            out += seconds
    return mapped


def span_plays(mapped: Sequence[MappedPiece], span: Span, fps: float) -> bool:
    """True when some source span overlaps ``span`` by more than one frame."""
    if fps <= 0:
        raise ValueError("fps must be positive")
    frame = 1.0 / fps
    start, end = span
    for record in mapped:
        src_start, src_end = record.src
        overlap = min(end, src_end) - max(start, src_start)
        if overlap > frame:
            return True
    return False
