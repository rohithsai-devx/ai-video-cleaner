"""Map an edit document into the output timeline shared by preview and export."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, Field

from app.contracts import editdoc as e
from app.contracts.effects import EFFECT_MODEL
from app.contracts.pipeline import Word
from app.shared.config import VOICES

_WPS = {voice["id"]: voice["wps"] for voice in VOICES}


class _Utterance(BaseModel):
    start: float
    end: float


class _Click(BaseModel):
    t: float
    x: float
    y: float
    kind: Literal["click"] = "click"
    source: e.ClickSource


class PlaybackContext(BaseModel):
    words: list[Word] = Field(default_factory=list)
    utterances: list[_Utterance] = Field(default_factory=list)
    clicks: list[_Click] = Field(default_factory=list)


def _length(unit: e.Clip | e.PlaybackUnit) -> float:
    return (unit.src[1] - unit.src[0]) / unit.speed + unit.freeze_s


def _out(unit: e.PlaybackUnit, t: float) -> float:
    return round(unit.out_start + (t - unit.src[0]) / unit.speed, 3)


def build_playback(
    doc: e.EditDocView,
    *,
    mezz_url: str,
    context: PlaybackContext | None = None,
    loudness_lufs: float | None = None,
) -> e.PlaybackPlan:
    context = context or PlaybackContext()
    by_clip: dict[str, list[e.LineView]] = defaultdict(list)
    for line in doc.lines:
        by_clip[line.clip_id].append(line)

    t = 0.0
    units: list[e.PlaybackUnit] = []
    lines: list[e.PlaybackLine] = []
    captions: list[e.PlaybackCaption] = []
    titles: list[e.PlaybackTitleCard] = []
    for card in doc.effects.title_cards:
        if card.at == "start":
            titles.append(
                e.PlaybackTitleCard(id=card.id, at=card.at, text=card.text, out_start=t, out_end=t + card.dur)
            )
            t += card.dur
    for clip in doc.clips:
        base = _length(clip)
        line_items = sorted(by_clip[clip.id], key=lambda line: line.offset)
        speech_end = 0.0
        for line in line_items:
            audio = line.audio if line.audio is not None and line.audio.status == "ready" else None
            dur = (
                audio.dur
                if audio and audio.dur is not None
                else round(max(0.4, len(line.text.split()) / _WPS[doc.voice.voice_id]), 3)
            )
            start = round(t + line.offset, 3)
            correction = 0.0
            if doc.voice.mode == "ai" and doc.audio.normalize and audio and audio.loudness_lufs is not None:
                loudness = EFFECT_MODEL.loudness
                correction = max(
                    -loudness.max_gain_db,
                    min(loudness.max_gain_db, loudness.target_lufs - audio.loudness_lufs),
                )
            lines.append(
                e.PlaybackLine(
                    line_id=line.id,
                    out_start=start,
                    dur=dur,
                    audio_url=audio.url if audio else None,
                    gain=10 ** (correction / 20),
                )
            )
            if doc.voice.mode == "ai":
                speech_end = max(speech_end, line.offset + dur)
                captions.append(
                    e.PlaybackCaption(out_start=start, out_end=round(start + dur, 3), text=line.text)
                )
            elif doc.voice.mode == "none":
                captions.append(
                    e.PlaybackCaption(
                        out_start=start,
                        out_end=max(start, round(min(start + len(line.text.split()) / 2.5, t + base), 3)),
                        text=line.text,
                    )
                )
        hold = max(0.0, speech_end - base)
        unit = e.PlaybackUnit(
            clip_id=clip.id,
            src=clip.src,
            speed=clip.speed,
            freeze_s=clip.freeze_s,
            hold_s=round(hold, 3),
            out_start=round(t, 3),
            out_end=round(t + base + hold, 3),
        )
        units.append(unit)
        t += base + hold
    for card in doc.effects.title_cards:
        if card.at == "end":
            titles.append(
                e.PlaybackTitleCard(
                    id=card.id,
                    at=card.at,
                    text=card.text,
                    out_start=round(t, 3),
                    out_end=round(t + card.dur, 3),
                )
            )
            t += card.dur
    if doc.voice.mode == "original" and doc.captions.enabled:
        captions = _source_captions(context, units)
    elif doc.voice.mode == "none":
        captions.sort(key=lambda caption: caption.out_start)
        for current, following in pairwise(captions):
            current.out_end = min(current.out_end, following.out_start)

    zooms: list[e.PlaybackZoom] = []
    blurs: list[e.PlaybackBlur] = []
    for zoom in doc.effects.zooms:
        overlaps = _visible_spans(zoom.src, units)
        if overlaps:
            unit, a, b = max(overlaps, key=lambda span: span[2] - span[1])
            zooms.append(
                e.PlaybackZoom(
                    id=zoom.id,
                    out_start=_out(unit, a),
                    out_end=_out(unit, b),
                    x=zoom.x,
                    y=zoom.y,
                    scale=zoom.scale,
                    ease_s=zoom.ease_s,
                )
            )
    for blur in doc.effects.blurs:
        for unit, a, b in _visible_spans(blur.src, units):
            # A blur that reaches a clip's source endpoint must stay active while the clip holds its
            # final frame (freeze_s or narration hold). The rounded unit out_end is authoritative.
            if b >= unit.src[1]:
                out_end = round(unit.out_end, 3)
            else:
                out_end = _out(unit, b)
            blurs.append(
                e.PlaybackBlur(
                    id=blur.id,
                    out_start=_out(unit, a),
                    out_end=out_end,
                    rect=blur.rect,
                    strength=blur.strength,
                )
            )
    clicks = [
        e.PlaybackClick(out_t=_out(unit, click.t), x=click.x, y=click.y, source=click.source)
        for click in context.clicks
        for unit in units
        if unit.src[0] <= click.t < unit.src[1]
    ]

    correction = 0.0
    if doc.audio.normalize and loudness_lufs is not None:
        loudness = EFFECT_MODEL.loudness
        correction = max(
            -loudness.max_gain_db, min(loudness.max_gain_db, loudness.target_lufs - loudness_lufs)
        )
    return e.PlaybackPlan(
        mezz_url=mezz_url,
        duration=round(t, 3),
        units=units,
        lines=lines,
        captions=captions if doc.captions.enabled else [],
        audio=e.PlaybackAudio(
            source_gain=10 ** ((doc.audio.source_gain_db + correction) / 20),
            narration_gain=10 ** (doc.audio.narration_gain_db / 20),
        ),
        effects=e.PlaybackEffects(
            zooms=sorted(zooms, key=lambda zoom: zoom.out_start),
            blurs=blurs,
            crop=doc.effects.crop,
            cursor=doc.effects.cursor,
            background=doc.effects.background,
            title_cards=titles,
            clicks=sorted(clicks, key=lambda click: click.out_t),
            model=EFFECT_MODEL,
        ),
    )


def _visible_spans(src: e.SrcSpan, units: list[e.PlaybackUnit]) -> list[tuple[e.PlaybackUnit, float, float]]:
    spans: list[tuple[e.PlaybackUnit, float, float]] = []
    for unit in units:
        a, b = max(src[0], unit.src[0]), min(src[1], unit.src[1])
        if a < b:
            spans.append((unit, a, b))
    return spans


def _source_captions(context: PlaybackContext, units: list[e.PlaybackUnit]) -> list[e.PlaybackCaption]:
    words = sorted(context.words, key=lambda word: word.start)
    starts = [word.start for word in words]
    captions: list[e.PlaybackCaption] = []
    for unit in units:
        for utt in context.utterances:
            first = bisect_left(starts, max(utt.start, unit.src[0]))
            stop = min(bisect_right(starts, utt.end), bisect_left(starts, unit.src[1]))
            if first < stop:
                captions.append(
                    e.PlaybackCaption(
                        out_start=_out(unit, words[first].start),
                        out_end=_out(unit, min(words[stop - 1].end, unit.src[1])),
                        text=" ".join(word.w for word in words[first:stop]),
                    )
                )
    return sorted(captions, key=lambda caption: caption.out_start)


def issues_for(doc: e.EditDocView, plan: e.PlaybackPlan) -> list[e.Issue]:
    issues: list[e.Issue] = []
    units = {unit.clip_id: unit for unit in plan.units}
    timing = {line.line_id: line for line in plan.lines}
    for unit in plan.units:
        if _length(unit) < 0.3:
            issues.append(
                e.Issue(
                    rule="clip_short",
                    severity="warning",
                    ids=[unit.clip_id],
                    src=unit.src,
                    out=(unit.out_start, unit.out_end),
                    message="This clip is under 0.3 seconds. Extend or remove it.",
                    fix=[e.ClipDelete(clip_id=unit.clip_id)],
                )
            )
    for line in doc.lines:
        unit = units[line.clip_id]
        dur = timing[line.id].dur or 0.0
        ids = [line.id, unit.clip_id]
        out = (unit.out_start + line.offset, unit.out_start + line.offset + dur)
        if line.offset >= _length(unit):
            issues.append(
                e.Issue(
                    rule="line_past_clip",
                    severity="warning",
                    ids=ids,
                    src=unit.src,
                    out=out,
                    message="This line starts past the end of its clip. Move it earlier.",
                    fix=[e.LineMove(line_id=line.id, clip_id=unit.clip_id, offset=0)],
                )
            )
        elif doc.voice.mode == "ai" and line.offset + dur > _length(unit) + 0.001:
            issues.append(
                e.Issue(
                    rule="line_overrun",
                    severity="warning",
                    ids=ids,
                    src=unit.src,
                    out=out,
                    message="Narration holds the last frame. Shorten the line or extend the clip.",
                )
            )
        if line.audio and line.audio.status == "pending":
            issues.append(
                e.Issue(
                    rule="audio_pending",
                    severity="info",
                    ids=ids,
                    src=unit.src,
                    out=out,
                    message="Voice audio is being prepared.",
                )
            )
        if line.audio and line.audio.status == "failed":
            issues.append(
                e.Issue(
                    rule="audio_failed",
                    severity="error",
                    ids=ids,
                    src=unit.src,
                    out=out,
                    message="Voice audio failed. Save the line to retry.",
                    fix=[e.LineSet(line_id=line.id, text=line.text)],
                )
            )
    zooms = {zoom.id for zoom in plan.effects.zooms}
    blurs = {blur.id for blur in plan.effects.blurs}
    for zoom in doc.effects.zooms:
        if zoom.id not in zooms:
            issues.append(
                e.Issue(
                    rule="zoom_unused",
                    severity="warning",
                    ids=[zoom.id],
                    src=zoom.src,
                    message="This zoom lies outside the kept clips. Remove it or include its source range.",
                    fix=[e.ZoomDelete(id=zoom.id)],
                )
            )
    for blur in doc.effects.blurs:
        if blur.id not in blurs:
            issues.append(
                e.Issue(
                    rule="blur_unused",
                    severity="warning",
                    ids=[blur.id],
                    src=blur.src,
                    message="This blur lies outside the kept clips. Remove it or include its source range.",
                    fix=[e.BlurDelete(id=blur.id)],
                )
            )
    return issues
