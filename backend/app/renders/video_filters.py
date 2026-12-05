"""Map source-space effects to an FFmpeg segment's output clock."""

from app.contracts.editdoc import PlaybackPlan

FPS = 30


def picture_filters(
    chains: list[str],
    plan: PlaybackPlan,
    start: float,
    end: float,
    width: int,
    height: int,
    source_w: int,
    source_h: int,
    clicks: bool,
) -> None:
    picture = "picture"
    for index, blur in enumerate(plan.effects.blurs):
        since, until = max(start, blur.out_start) - start, min(end, blur.out_end) - start
        if until <= since:
            continue
        rect = blur.rect
        sigma = plan.effects.model.blur.max_radius * source_h * blur.strength
        # 4:4:4 before the masks keeps small or odd-pixel redactions from being rounded away.
        chains.extend(
            [
                f"[{picture}]split[plain{index}][patch{index}]",
                f"[patch{index}]crop={max(1, round(rect.w * source_w))}:{max(1, round(rect.h * source_h))}"
                f":{round(rect.x * source_w)}:{round(rect.y * source_h)}"
                f",gblur=sigma={sigma:.4f}[redacted{index}]",
                f"[plain{index}][redacted{index}]overlay=x={round(rect.x * source_w)}"
                f":y={round(rect.y * source_h)}:format=yuv444:"
                f"enable='gte(t,{since:.6f})*lt(t,{until:.6f})'[blur{index}]",
            ]
        )
        picture = f"blur{index}"

    filters = ["ass=click.ass"] if clicks else []
    crop = plan.effects.crop
    x, y, w, h = (crop.x, crop.y, crop.w, crop.h) if crop else (0, 0, 1, 1)
    if crop:
        filters.append(f"crop=iw*{w}:ih*{h}:iw*{x}:ih*{y}:exact=1")

    background = plan.effects.background
    inset_w, inset_h = width, height
    if background.enabled:
        inset_w = _even(width * (1 - 2 * background.padding))
        inset_h = _even(height * (1 - 2 * background.padding))

    zooms = [zoom for zoom in plan.effects.zooms if zoom.out_start < end and zoom.out_end > start]
    if zooms:
        scale = cx = cy = "0"
        clock = f"(on/{FPS}+{start:.6f})"
        for zoom in reversed(zooms):
            first, last = zoom.out_start, zoom.out_end
            ramp = min(zoom.ease_s, (last - first) / 2)
            progress = f"clip(min({clock}-{first:.6f},{last:.6f}-{clock})/{ramp:.6f},0,1)"
            ease = f"({progress}*{progress}*(3-2*{progress}))"
            active = f"gte({clock},{first:.6f})*lt({clock},{last:.6f})"
            scale = f"if({active},{zoom.scale - 1:.6f}*{ease},{scale})"
            cx = f"if({active},{(zoom.x - x) / w - 0.5:.6f}*{ease},{cx})"
            cy = f"if({active},{(zoom.y - y) / h - 0.5:.6f}*{ease},{cy})"
        filters.append(
            f"zoompan=z='1+{scale}':x='clip(iw*(0.5+{cx}-0.5/zoom),0,iw-iw/zoom)'"
            f":y='clip(ih*(0.5+{cy}-0.5/zoom),0,ih-ih/zoom)':d=1:s={inset_w}x{inset_h}:fps={FPS}"
        )
    else:
        filters.append(f"scale={inset_w}:{inset_h}:flags=lanczos")

    if not background.enabled:
        chains.append(f"[{picture}]{','.join(filters)}[layout]")
        return

    radius = min(round(background.radius * height / 1080), inset_w // 2, inset_h // 2)
    pad = f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={background.fill}"
    if not radius:
        chains.append(f"[{picture}]{','.join(filters)},{pad}[layout]")
        return
    # Blend the inset against the same pad color at its rounded corners.
    corner_x = f"max(0,max({radius}-X,X-(W-1-{radius})))"
    corner_y = f"max(0,max({radius}-Y,Y-(H-1-{radius})))"
    alpha = f"255*clip({radius}+0.5-hypot({corner_x},{corner_y}),0,1)"
    filters.extend(["format=yuva444p", f"geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='{alpha}'"])
    chains.append(f"[{picture}]{','.join(filters)}[rounded]")
    chains.append(f"color=c={background.fill}:s={width}x{height}:r={FPS}[background]")
    chains.append("[background][rounded]overlay=(W-w)/2:(H-h)/2:format=yuv444:shortest=1[layout]")


def _even(size: float) -> int:
    return max(2, round(size / 2) * 2)
