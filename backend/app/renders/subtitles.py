"""Encode plain playback cues and render overlays as subtitles."""

from pathlib import Path
from textwrap import fill

from app.contracts.editdoc import CaptionSettings, PlaybackCaption, PlaybackPlan, PlaybackTitleCard


def _clock(seconds: float, *, decimals: int, separator: str) -> str:
    scale = 10**decimals
    seconds_int, fraction = divmod(round(seconds * scale), scale)
    minutes, seconds_int = divmod(seconds_int, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds_int:02}{separator}{fraction:0{decimals}d}"


def write_srt(path: Path, captions: list[PlaybackCaption]) -> None:
    cues = sorted((cue for cue in captions if cue.out_end > cue.out_start), key=lambda cue: cue.out_start)
    path.write_text(
        "\n".join(
            f"{i}\n{_clock(cue.out_start, decimals=3, separator=',')} --> "
            f"{_clock(cue.out_end, decimals=3, separator=',')}\n{' '.join(cue.text.split())}\n"
            for i, cue in enumerate(cues, start=1)
        ),
        encoding="utf-8",
    )


def _color(hex_color: str) -> str:
    red, green, blue = hex_color[1:3], hex_color[3:5], hex_color[5:7]
    alpha = 255 - int(hex_color[7:] or "ff", 16)
    return f"&H{alpha:02X}{blue}{green}{red}"


def _text(value: str, width: int) -> str:
    # ASS recognizes backslash commands and brace overrides inside dialogue.
    escaped = " ".join(value.split()).replace("\\", "\\\u2060").replace("{", r"\{").replace("}", r"\}")
    return fill(escaped, width=width).replace("\n", r"\N")


def _dialogue(start: float, end: float, text: str) -> str:
    first, last = _clock(start, decimals=2, separator="."), _clock(end, decimals=2, separator=".")
    return f"Dialogue: 0,{first},{last},Main,,0,0,0,,{text}"


STYLE_FORMAT = (
    "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,"
    "Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,"
    "MarginL,MarginR,MarginV,Encoding"
)


def _write_ass(path: Path, width: int, height: int, style: str, cues: list[str]) -> bool:
    if not cues:
        return False
    path.write_text(
        f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
{STYLE_FORMAT}
Style: {style}

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
        + "\n".join(cues)
        + "\n",
        encoding="utf-8",
    )
    return True


def write_captions(
    path: Path,
    plan: PlaybackPlan,
    settings: CaptionSettings,
    width: int,
    height: int,
    start: float,
    end: float,
    card: PlaybackTitleCard | None,
) -> bool:
    model = plan.effects.model
    if card:
        layout = model.title_card
        color, size, weight = _color(layout.color), round(layout.font_size * height), layout.font_weight
        return _write_ass(
            path,
            width,
            height,
            f"Main,DejaVu Sans,{size},{color},{color},&HFF000000,&HFF000000,{int(weight >= 600) * -1},"
            "0,0,0,100,100,0,0,1,0,0,5,0,0,0,1",
            [_dialogue(0, end - start, _text(card.text, 32))],
        )

    cap = getattr(model.captions, settings.style)
    size = round(cap.font_size * height)
    font = _color(cap.color)
    outline = _color(cap.background or cap.outline or "#00000000")
    border = 3 if cap.background else 1
    alignment = 8 if settings.position == "top" else 2
    style = (
        f"Main,DejaVu Sans,{size},{font},{font},{outline},&HFF000000,{int(cap.font_weight >= 600) * -1},"
        f"0,0,0,100,100,0,0,{border},{max(1, round(size * (0.20 if cap.background else 0.06)))},0,"
        f"{alignment},{round(width * 0.05)},{round(width * 0.05)},{round(height * 0.06)},1"
    )
    cues = [
        _dialogue(
            max(0, cue.out_start - start),
            min(end, cue.out_end) - start,
            _text(cue.text.upper() if cap.uppercase else cue.text, cap.max_chars_per_line),
        )
        for cue in plan.captions
        if min(end, cue.out_end) > max(start, cue.out_start)
    ]
    return _write_ass(path, width, height, style, cues)


def write_clicks(path: Path, plan: PlaybackPlan, width: int, height: int, start: float, end: float) -> bool:
    if not plan.effects.cursor.highlight:
        return False
    ring = plan.effects.model.click_ring
    radius = max(2, round(ring.radius * height / 2))
    thickness = max(1, round(height * 0.004))
    style = (
        f"Main,DejaVu Sans,20,&HFF000000,&HFF000000,{_color(ring.color)},&HFF000000,0,0,0,0,"
        f"100,100,0,0,1,{thickness},0,5,0,0,0,1"
    )
    control = round(radius * 0.55)
    circle = (
        f"m 0 {-radius} b {control} {-radius} {radius} {-control} {radius} 0 "
        f"{radius} {control} {control} {radius} 0 {radius} "
        f"{-control} {radius} {-radius} {control} {-radius} 0 "
        f"{-radius} {-control} {-control} {-radius} 0 {-radius}"
    )
    cues = []
    for click in plan.effects.clicks:
        ring_end = click.out_t + ring.dur_s
        first, last = max(start, click.out_t), min(end, ring_end)
        if last <= first:
            continue
        initial_scale = round(100 + 100 * (first - click.out_t) / ring.dur_s)
        alpha = round(255 * (first - click.out_t) / ring.dur_s)
        duration = round((ring_end - first) * 1000)
        cues.append(
            _dialogue(
                first - start,
                last - start,
                rf"{{\pos({click.x * width:.2f},{click.y * height:.2f})\p1"
                rf"\fscx{initial_scale}\fscy{initial_scale}\3a&H{alpha:02X}&"
                rf"\t(0,{duration},\fscx200\fscy200\3a&HFF&)}}{circle}",
            )
        )
    return _write_ass(path, width, height, style, cues)
