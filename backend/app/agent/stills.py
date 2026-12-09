"""JPEG frames and contact sheets for the editor and the vision subagent."""

import tempfile
from pathlib import Path

from app.contracts.editdoc import PlaybackPlan
from app.contracts.effects import view_rect
from app.shared.ffmpeg import MediaError, _ffmpeg


def source_time(plan: PlaybackPlan, out_t: float) -> float | None:
    """Source second under an output time, after the draft's cuts and speed."""
    for unit in plan.units:
        if unit.out_start <= out_t < unit.out_end:
            return min(unit.src[1], unit.src[0] + (out_t - unit.out_start) * unit.speed)
    return None


async def grab(source: Path, t: float, crop: tuple[float, float, float, float] | None = None) -> bytes:
    """One JPEG from a local recording. `crop` is x, y, w, h in 0..1 of the frame."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "frame.jpg"
        vf = "scale=640:-2"
        if crop is not None:
            x, y, w, h = crop
            vf = f"crop=iw*{w}:ih*{h}:iw*{x}:ih*{y}:exact=1,{vf}"
        await _ffmpeg(
            "-ss",
            f"{max(0.0, t):.3f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-vf",
            vf,
            "-q:v",
            "4",
            str(out),
        )
        return out.read_bytes()


async def contact_sheet(tiles: list[tuple[bytes, str]]) -> bytes:
    """One JPEG, at most four columns, with each tile's label when drawtext is available."""
    if not tiles:
        raise MediaError("a contact sheet needs at least one frame")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        paths = []
        for index, (image, _label) in enumerate(tiles):
            path = work / f"{index}.jpg"
            path.write_bytes(image)
            paths.append(path)
        out = work / "sheet.jpg"
        try:
            await _tile(paths, [label for _image, label in tiles], out, labeled=True)
        except MediaError:
            await _tile(paths, [], out, labeled=False)
        return out.read_bytes()


async def _tile(paths: list[Path], labels: list[str], out: Path, *, labeled: bool) -> None:
    cols = min(4, len(paths))
    parts: list[str] = []
    for index, _path in enumerate(paths):
        label = labels[index].replace(":", r"\:").replace("'", "") if labeled else ""
        text = f",drawtext=text='{label}':x=8:y=8:fontsize=22:fontcolor=white:borderw=2" if label else ""
        parts.append(f"[{index}:v]scale=320:180,setsar=1{text}[s{index}]")
    layout = []
    for index in range(len(paths)):
        col, row = index % cols, index // cols
        x = "+".join(["w0"] * col) or "0"
        y = "+".join(["h0"] * row) or "0"
        layout.append(f"{x}_{y}")
    stacked = "".join(f"[s{index}]" for index in range(len(paths)))
    graph = ";".join(parts) + f";{stacked}xstack=inputs={len(paths)}:layout={'|'.join(layout)}[v]"
    args: list[str] = []
    for path in paths:
        args.extend(["-i", str(path)])
    await _ffmpeg(*args, "-filter_complex", graph, "-map", "[v]", "-q:v", "4", str(out))


def frame_window(plan: PlaybackPlan, out_t: float) -> tuple[float, float, float, float] | str:
    """The source crop at an output time, or the title-card text when a card covers that time."""
    for card in plan.effects.title_cards:
        if card.out_start <= out_t < card.out_end:
            return card.text
    crop = plan.effects.crop
    box = (crop.x, crop.y, crop.w, crop.h) if crop is not None else None
    zoom = next(
        (
            (item.out_start, item.out_end, item.x, item.y, item.scale, item.ease_s)
            for item in plan.effects.zooms
            if item.out_start <= out_t < item.out_end
        ),
        None,
    )
    view = view_rect(box, zoom, out_t)
    return (view.x, view.y, view.w, view.h)


def _safe(text: str) -> str:
    return text.replace("\\", "").replace("'", "").replace(":", " ")[:80]


async def output_frame(source: Path, plan: PlaybackPlan, out_t: float) -> bytes:
    """One JPEG of the edit at an output time: zoom, crop, blur, caption, or a title card."""
    window = frame_window(plan, out_t)
    if isinstance(window, str):
        return await _card(window)
    src = source_time(plan, out_t)
    if src is None:
        raise ValueError("that output time is not in a clip")
    image = await grab(source, src, window)
    return await _decorate(image, plan, out_t, window)


async def _card(text: str) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "card.jpg"
        draw = f"drawtext=text='{_safe(text)}':fontcolor=white:fontsize=28:x=(w-text_w)/2:y=(h-text_h)/2"
        try:
            await _ffmpeg(
                "-f",
                "lavfi",
                "-i",
                "color=c=0x111317:s=640x360:d=0.04",
                "-vf",
                draw,
                "-frames:v",
                "1",
                str(out),
            )
        except MediaError:
            await _ffmpeg(
                "-f",
                "lavfi",
                "-i",
                "color=c=0x111317:s=640x360:d=0.04",
                "-frames:v",
                "1",
                str(out),
            )
        return out.read_bytes()


async def _decorate(
    image: bytes,
    plan: PlaybackPlan,
    out_t: float,
    window: tuple[float, float, float, float],
) -> bytes:
    caption = next(
        (item.text for item in plan.captions if item.out_start <= out_t < item.out_end),
        "",
    )
    blurs = [item for item in plan.effects.blurs if item.out_start <= out_t < item.out_end]
    if not caption and not blurs:
        return image
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        src = work / "in.jpg"
        out = work / "out.jpg"
        src.write_bytes(image)
        filters: list[str] = []
        current = "0:v"
        wx, wy, ww, wh = window
        for index, blur in enumerate(blurs):
            rx = (blur.rect.x - wx) / ww
            ry = (blur.rect.y - wy) / wh
            rw = blur.rect.w / ww
            rh = blur.rect.h / wh
            if rx >= 1 or ry >= 1 or rx + rw <= 0 or ry + rh <= 0:
                continue
            rx, ry = max(0.0, rx), max(0.0, ry)
            rw, rh = min(rw, 1 - rx), min(rh, 1 - ry)
            sigma = 8 + 16 * blur.strength
            crop = f"crop=iw*{rw:.4f}:ih*{rh:.4f}:iw*{rx:.4f}:ih*{ry:.4f}"
            blur = f"gblur=sigma={sigma:.2f}"
            filters.append(
                f"[{current}]split[base{index}][crop{index}];"
                f"[crop{index}]{crop},{blur}[redacted{index}];"
                f"[base{index}][redacted{index}]overlay=main_w*{rx:.4f}:main_h*{ry:.4f}[v{index}]"
            )
            current = f"v{index}"
        if caption:
            filters.append(
                f"[{current}]drawtext=text='{_safe(caption)}':x=(w-text_w)/2:y=h-40:"
                "fontsize=22:fontcolor=white[cap]"
            )
            current = "cap"
        if not filters:
            return image
        graph = ";".join(filters)
        try:
            await _ffmpeg(
                "-i", str(src), "-filter_complex", graph, "-map", f"[{current}]", "-q:v", "4", str(out)
            )
        except MediaError:
            return image
        return out.read_bytes()
