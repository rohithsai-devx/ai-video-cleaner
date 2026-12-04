"""One effect model for preview and export (docs/design/stepwise-editor.md §15).

Zoom easing, caption styles, click rings and title-card layout are data, sent to the browser inside every
PlaybackPlan (`effects.model`), so the preview never hard-codes its own copy. `zoom_rect` is the one timing
function for zoom and `view_rect` composes it with the crop; tests/fixtures/zoom_vectors.json holds golden
vectors that the Python and TypeScript implementations both must reproduce.
"""

from typing import Literal

from app.contracts.model import ApiModel


class ZoomEasing(ApiModel):
    ease_s: float = 0.4  # ramp in and ramp out, each
    curve: Literal["smoothstep"] = "smoothstep"  # 3p^2 - 2p^3, an ease-in-out


class CaptionStyleSpec(ApiModel):
    # Sizes are fractions of the output height so they scale with the frame.
    font_size: float
    font_weight: int
    uppercase: bool
    color: str
    background: str | None  # a box behind the text, or none
    outline: str | None  # text outline color, or none
    max_chars_per_line: int


class ClickRing(ApiModel):
    radius: float = 0.03  # fraction of the output height at full size
    dur_s: float = 0.5
    color: str = "#ffffff"


class TitleCardLayout(ApiModel):
    font_size: float = 0.07
    font_weight: int = 600
    color: str = "#ffffff"
    background: str = "#111317"


class CaptionStyles(ApiModel):
    box: CaptionStyleSpec
    bold: CaptionStyleSpec
    minimal: CaptionStyleSpec


class BlurLook(ApiModel):
    # Gaussian radius at strength 1, as a fraction of the output height; strength scales it linearly.
    max_radius: float = 0.03
    corner_radius: float = 0.004  # rounded corners of the box, fraction of the output height


class Loudness(ApiModel):
    # `audio.normalize` brings the mix to this integrated loudness (render: ffmpeg loudnorm; the plan's
    # gains: target minus the measured loudness, clamped to +-max_gain_db).
    target_lufs: float = -14.0
    max_gain_db: float = 12.0


class EffectModel(ApiModel):
    zoom: ZoomEasing
    captions: CaptionStyles
    click_ring: ClickRing
    title_card: TitleCardLayout
    blur: BlurLook
    loudness: Loudness


EFFECT_MODEL = EffectModel(
    zoom=ZoomEasing(),
    captions=CaptionStyles(
        box=CaptionStyleSpec(
            font_size=0.042,
            font_weight=500,
            uppercase=False,
            color="#ffffff",
            background="#000000b3",
            outline=None,
            max_chars_per_line=42,
        ),
        bold=CaptionStyleSpec(
            font_size=0.055,
            font_weight=800,
            uppercase=True,
            color="#ffffff",
            background=None,
            outline="#000000",
            max_chars_per_line=28,
        ),
        minimal=CaptionStyleSpec(
            font_size=0.036,
            font_weight=400,
            uppercase=False,
            color="#ffffff",
            background=None,
            outline="#00000099",
            max_chars_per_line=48,
        ),
    ),
    click_ring=ClickRing(),
    title_card=TitleCardLayout(),
    blur=BlurLook(),
    loudness=Loudness(),
)


class ViewRect(ApiModel):
    """The part of the source frame shown at one instant, normalized 0..1 (x, y = top-left corner)."""

    x: float
    y: float
    w: float
    h: float


def _smoothstep(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return p * p * (3 - 2 * p)


def zoom_amount(out_start: float, out_end: float, out_t: float, ease_s: float) -> float:
    """0 outside the zoom, 1 at full zoom, eased over `ease_s` at each end (shorter zooms ease faster)."""
    if out_t <= out_start or out_t >= out_end:
        return 0.0
    ramp = min(ease_s, (out_end - out_start) / 2)
    if ramp <= 0:
        return 1.0
    return _smoothstep(min(out_t - out_start, out_end - out_t) / ramp)


def zoom_rect(
    out_start: float, out_end: float, x: float, y: float, scale: float, out_t: float, ease_s: float
) -> ViewRect:
    """Crop rect for one zoom at output time `out_t`: scale grows 1 → `scale` and the center moves from
    the frame center toward (x, y), clamped so the rect stays inside the frame."""
    e = zoom_amount(out_start, out_end, out_t, ease_s)
    s = 1 + (scale - 1) * e
    size = 1 / s
    half = size / 2
    cx = min(max(0.5 + (x - 0.5) * e, half), 1 - half)
    cy = min(max(0.5 + (y - 0.5) * e, half), 1 - half)
    return ViewRect(x=round(cx - half, 6), y=round(cy - half, 6), w=round(size, 6), h=round(size, 6))


def view_rect(
    crop: tuple[float, float, float, float] | None,
    zoom: tuple[float, float, float, float, float, float] | None,
    out_t: float,
) -> ViewRect:
    """What the output shows at `out_t`: the crop (x, y, w, h on the source frame, default the whole frame)
    with the active zoom (out_start, out_end, x, y, scale, ease_s) applied inside it. The zoom target is a
    source point, so it is first mapped into the crop's own 0..1 space. The output keeps the crop's aspect."""
    cx, cy, cw, ch = crop or (0.0, 0.0, 1.0, 1.0)
    if zoom is None:
        return ViewRect(x=round(cx, 6), y=round(cy, 6), w=round(cw, 6), h=round(ch, 6))
    out_start, out_end, x, y, scale, ease_s = zoom
    r = zoom_rect(out_start, out_end, (x - cx) / cw, (y - cy) / ch, scale, out_t, ease_s)
    return ViewRect(
        x=round(cx + r.x * cw, 6), y=round(cy + r.y * ch, 6), w=round(r.w * cw, 6), h=round(r.h * ch, 6)
    )
