from harness.map import map_units, span_plays

from app.runs.timeline import Piece, Unit


def test_freeze_lengthens_output_and_does_not_play_new_source() -> None:
    mapped = map_units(
        [
            Unit(pieces=[Piece(src=(0.0, 2.0), freeze_s=1.5)], audio="silence"),
            Unit(pieces=[Piece(src=(10.0, 11.0))], audio="silence"),
        ]
    )
    assert mapped[0].src == (0.0, 2.0)
    assert mapped[0].out_start == 0.0
    assert mapped[0].out_end == 3.5
    assert mapped[1].out_start == 3.5
    # Output 2.0–3.5 is the held frame. That source interval was never played.
    assert span_plays(mapped, (2.0, 3.5), 30.0) is False
    assert span_plays(mapped, (0.0, 2.0), 30.0) is True
