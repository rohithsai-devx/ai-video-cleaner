"""The zoom timing function against golden vectors shared with the TypeScript preview (design §15)."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.contracts.effects import EFFECT_MODEL, view_rect, zoom_amount, zoom_rect

VECTORS = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "zoom_vectors.json").read_text())


def test_vectors_use_the_model_easing() -> None:
    assert VECTORS["ease_s"] == EFFECT_MODEL.zoom.ease_s


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda c: f"{c['zoom']['out_start']}@{c['out_t']}")
def test_zoom_rect_matches_golden_vectors(case: dict[str, Any]) -> None:
    z = case["zoom"]
    rect = zoom_rect(
        z["out_start"], z["out_end"], z["x"], z["y"], z["scale"], case["out_t"], VECTORS["ease_s"]
    )
    assert rect.model_dump() == pytest.approx(case["rect"])


def test_full_zoom_mid_span_is_one_over_scale_and_clamped_inside_the_frame() -> None:
    r = zoom_rect(10, 14, 0.83, 0.14, 2.5, 12, 0.4)
    assert r.w == pytest.approx(0.4) and r.h == pytest.approx(0.4)
    assert r.y == pytest.approx(0.0)  # 0.14 - 0.2 < 0: clamped to the top edge
    assert r.x == pytest.approx(0.6)  # center 0.83 clamped to 0.8 so the 0.4-wide rect stays inside


def test_outside_the_zoom_shows_the_whole_frame() -> None:
    for t in (9.0, 10.0, 14.0, 20.0):
        assert zoom_rect(10, 14, 0.83, 0.14, 2.5, t, 0.4).model_dump() == {"x": 0, "y": 0, "w": 1, "h": 1}


def test_short_zoom_eases_over_half_its_length() -> None:
    assert zoom_amount(0, 0.5, 0.25, 0.4) == pytest.approx(1.0)
    assert 0 < zoom_amount(0, 0.5, 0.1, 0.4) < 1


@pytest.mark.parametrize("case", VECTORS["view_cases"], ids=lambda c: f"{c['crop']}/{c['zoom']}@{c['out_t']}")
def test_view_rect_matches_golden_vectors(case: dict[str, Any]) -> None:
    c, z = case["crop"], case["zoom"]
    crop = None if c is None else (c["x"], c["y"], c["w"], c["h"])
    zoom = None if z is None else (z["out_start"], z["out_end"], z["x"], z["y"], z["scale"], z["ease_s"])
    assert view_rect(crop, zoom, case["out_t"]).model_dump() == pytest.approx(case["rect"])


def test_zoom_inside_a_crop_targets_the_same_source_point() -> None:
    # Crop away an 8% tab bar. Full zoom 2.5x at source (0.83, 0.14): in crop space y = 0.06 / 0.92, so
    # the 0.4-high rect clamps to the crop's top edge, which is source y 0.08; height 0.4 * 0.92.
    r = view_rect((0.0, 0.08, 1.0, 0.92), (10, 14, 0.83, 0.14, 2.5, 0.4), 12)
    assert (r.x, r.y, r.w, r.h) == pytest.approx((0.6, 0.08, 0.4, 0.368))
    assert view_rect((0.1, 0.1, 0.5, 0.6), None, 3).model_dump() == pytest.approx(
        {"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.6}
    )
