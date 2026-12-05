"""Apply one validated batch to an isolated copy of the edit document."""

from collections.abc import Callable
from typing import Protocol
from uuid import uuid4

from app.contracts import editdoc as e
from app.contracts.errors import InvalidOp
from app.edits.schemas import Conflict, Created
from app.shared.errors import ApiProblem


class _Item(Protocol):
    @property
    def id(self) -> str: ...


def _find[T: _Item](items: list[T], id_: str, kind: str) -> T:
    for item in items:
        if item.id == id_:
            return item
    raise ValueError(f"no {kind} {id_}")


def _span(src: e.SrcSpan, duration: float, kind: str) -> None:
    if not 0 <= src[0] < src[1] <= duration:
        raise ValueError(f"{kind} must have 0 <= start < end <= {duration:g}s")


def _no_overlap(src: e.SrcSpan, items: list[e.Clip] | list[e.Zoom], kind: str, exclude: str | None) -> None:
    for item in items:
        if item.id != exclude and src[0] < item.src[1] and item.src[0] < src[1]:
            raise ValueError(f"overlaps {kind} {item.id} in the source")


def _put[T: _Item](items: list[T], item: T, existing: T | None) -> None:
    if existing is None:
        items.append(item)
    else:
        items[items.index(existing)] = item


def _apply(doc: e.EditDoc, op: e.Op, duration: float, allocate: Callable[[str], str]) -> list[str]:
    match op:
        case e.ClipTrim():
            clip = _find(doc.clips, op.clip_id, "clip")
            src = (clip.src[0] if op.start is None else op.start, clip.src[1] if op.end is None else op.end)
            _span(src, duration, "trimmed clip")
            _no_overlap(src, doc.clips, "clip", clip.id)
            clip.src = src
            return [clip.id]
        case e.ClipSplit():
            clip = _find(doc.clips, op.clip_id, "clip")
            if not clip.src[0] < op.at < clip.src[1]:
                raise ValueError(f"split point must be inside the clip ({clip.src[0]:g}–{clip.src[1]:g}s)")
            id_ = allocate("c")
            first_len = (op.at - clip.src[0]) / clip.speed
            right = e.Clip(
                id=id_, src=(op.at, clip.src[1]), speed=clip.speed, freeze_s=clip.freeze_s, label=clip.label
            )
            clip.src = (clip.src[0], op.at)
            clip.freeze_s = 0
            doc.clips.insert(doc.clips.index(clip) + 1, right)
            changed_lines: list[str] = []
            for line in doc.lines:
                if line.clip_id == clip.id and line.offset >= first_len:
                    line.clip_id = id_
                    line.offset = round(line.offset - first_len, 3)
                    changed_lines.append(line.id)
            return [clip.id, id_, *changed_lines]
        case e.ClipDelete():
            doc.clips.remove(_find(doc.clips, op.clip_id, "clip"))
            removed = [line.id for line in doc.lines if line.clip_id == op.clip_id]
            doc.lines = [line for line in doc.lines if line.clip_id != op.clip_id]
            return [op.clip_id, *removed]
        case e.ClipMove():
            clip = _find(doc.clips, op.clip_id, "clip")
            if op.index >= len(doc.clips):
                raise ValueError(f"index must be 0 to {len(doc.clips) - 1}")
            doc.clips.remove(clip)
            doc.clips.insert(op.index, clip)
            return [clip.id]
        case e.ClipAdd():
            _span(op.src, duration, "clip")
            _no_overlap(op.src, doc.clips, "clip", None)
            if op.index > len(doc.clips):
                raise ValueError(f"index must be 0 to {len(doc.clips)}")
            id_ = allocate("c")
            doc.clips.insert(op.index, e.Clip(id=id_, src=op.src))
            return [id_]
        case e.ClipSpeed():
            clip = _find(doc.clips, op.clip_id, "clip")
            clip.speed, clip.freeze_s = op.speed, op.freeze_s
            return [clip.id]
        case e.ClipRename():
            clip = _find(doc.clips, op.clip_id, "clip")
            clip.label = op.label.strip()
            return [clip.id]
        case e.LineSet():
            line = _find(doc.lines, op.line_id, "line")
            line.text = op.text
            return [line.id]
        case e.LineAdd():
            _find(doc.clips, op.clip_id, "clip")
            id_ = allocate("l")
            doc.lines.append(e.Line(id=id_, clip_id=op.clip_id, offset=op.offset, text=op.text))
            return [id_]
        case e.LineMove():
            line = _find(doc.lines, op.line_id, "line")
            _find(doc.clips, op.clip_id, "clip")
            line.clip_id, line.offset = op.clip_id, op.offset
            return [line.id]
        case e.LineDelete():
            doc.lines.remove(_find(doc.lines, op.line_id, "line"))
            return [op.line_id]
        case e.VoiceSet():
            doc.voice = e.VoiceSettings(mode=op.mode, voice_id=op.voice_id or doc.voice.voice_id)
            return ["voice"]
        case e.CaptionsSet():
            doc.captions = doc.captions.model_copy(update=op.model_dump(exclude={"op"}, exclude_none=True))
            return ["captions"]
        case e.AudioSet():
            doc.audio = doc.audio.model_copy(update=op.model_dump(exclude={"op"}, exclude_none=True))
            return ["audio"]
        case e.ZoomUpsert():
            _span(op.src, duration, "zoom")
            items = doc.effects.zooms
            existing = _find(items, op.id, "zoom") if op.id else None
            _no_overlap(op.src, items, "zoom", op.id)
            id_ = op.id or allocate("z")
            _put(
                items, e.Zoom(id=id_, src=op.src, x=op.x, y=op.y, scale=op.scale, ease_s=op.ease_s), existing
            )
            items.sort(key=lambda item: item.src[0])
            return [id_]
        case e.ZoomDelete():
            doc.effects.zooms.remove(_find(doc.effects.zooms, op.id, "zoom"))
            return [op.id]
        case e.BlurUpsert():
            _span(op.src, duration, "blur")
            blurs = doc.effects.blurs
            previous = _find(blurs, op.id, "blur") if op.id else None
            id_ = op.id or allocate("b")
            _put(blurs, e.Blur(id=id_, src=op.src, rect=op.rect, strength=op.strength), previous)
            blurs.sort(key=lambda item: item.src[0])
            return [id_]
        case e.BlurDelete():
            doc.effects.blurs.remove(_find(doc.effects.blurs, op.id, "blur"))
            return [op.id]
        case e.CropSet():
            doc.effects.crop = op.rect
            return ["crop"]
        case e.StyleSet():
            changed: list[str] = []
            if op.cursor is not None:
                doc.effects.cursor = doc.effects.cursor.model_copy(
                    update=op.cursor.model_dump(exclude_none=True)
                )
                changed.append("cursor")
            if op.background is not None:
                doc.effects.background = doc.effects.background.model_copy(
                    update=op.background.model_dump(exclude_none=True)
                )
                changed.append("background")
            return changed
        case e.TitleUpsert():
            if not op.text.strip():
                raise ValueError("title text cannot be empty")
            cards = doc.effects.title_cards
            card = _find(cards, op.id, "title card") if op.id else None
            if any(item.at == op.at and item.id != op.id for item in cards):
                raise ValueError(f"there is already a {op.at} title card")
            id_ = op.id or allocate("t")
            _put(cards, e.TitleCard(id=id_, at=op.at, text=op.text, dur=op.dur), card)
            return [id_]
        case e.TitleDelete():
            doc.effects.title_cards.remove(_find(doc.effects.title_cards, op.id, "title card"))
            return [op.id]


def apply_ops(
    doc: e.EditDoc, ops: list[e.Op], duration: float, *, dry_run: bool
) -> tuple[e.EditDoc, list[str], list[Created]]:
    next_doc = doc.model_copy(deep=True)
    changed: dict[str, None] = {}
    created: list[Created] = []
    temps: dict[str, str] = {}
    for index, op in enumerate(ops):
        try:
            temp_id = getattr(op, "temp_id", None)
            if temp_id and temp_id in temps:
                raise ValueError(f"temp_id {temp_id} is already used in this batch")
            if temp_id and getattr(op, "id", None):
                raise ValueError("temp_id names a new item; leave it out when id is set")

            def allocate(prefix: str, temp_id: str | None = temp_id, index: int = index) -> str:
                id_ = f"new:{len(created)}" if dry_run else f"{prefix}{uuid4().hex}"
                created.append(Created(temp_id=temp_id or f"op:{index}", id=id_))
                if temp_id:
                    temps[temp_id] = id_
                return id_

            refs = {
                key: temps[value]
                for key, value in op.model_dump(include={"clip_id", "line_id", "id"}).items()
                if isinstance(value, str) and value in temps
            }
            for id_ in _apply(next_doc, op.model_copy(update=refs), duration, allocate):
                changed[id_] = None
            if len(next_doc.clips) > 500 or len(next_doc.lines) > 1000:
                raise ValueError("a document can have at most 500 clips and 1000 lines")
            if len(next_doc.effects.zooms) > 200 or len(next_doc.effects.blurs) > 100:
                raise ValueError("a document can have at most 200 zooms and 100 blurs")
        except ValueError as exc:
            raise ApiProblem(422, InvalidOp(index=index, message=f"op {index}: {exc}")) from exc
    return next_doc, list(changed), created


def _resources(doc: e.EditDoc) -> dict[str, object]:
    return {
        **{
            item.id: item
            for item in [
                *doc.clips,
                *doc.lines,
                *doc.effects.zooms,
                *doc.effects.blurs,
                *doc.effects.title_cards,
            ]
        },
        "clip_order": [clip.id for clip in doc.clips],
        "voice": doc.voice,
        "audio": doc.audio,
        "captions": doc.captions,
        "crop": doc.effects.crop,
        "cursor": doc.effects.cursor,
        "background": doc.effects.background,
    }


def conflicts_for(base: e.EditDoc | None, current: e.EditDoc, ops: list[e.Op]) -> list[Conflict]:
    if base is None:
        return [Conflict(id="draft")]
    before, now = _resources(base), _resources(current)
    touched: dict[str, None] = {}
    for op in ops:
        touched.update(
            dict.fromkeys(
                value
                for value in op.model_dump(include={"clip_id", "line_id", "id"}).values()
                if isinstance(value, str)
            )
        )
        if isinstance(op, e.ClipAdd | e.ClipSplit | e.ClipDelete | e.ClipMove):
            touched["clip_order"] = None
        if isinstance(op, e.ClipSplit | e.ClipDelete):
            touched.update(
                dict.fromkeys(line.id for line in [*base.lines, *current.lines] if line.clip_id == op.clip_id)
            )
        if isinstance(op, e.StyleSet):
            if op.cursor is not None:
                touched["cursor"] = None
            if op.background is not None:
                touched["background"] = None
        elif isinstance(op, e.VoiceSet | e.CaptionsSet | e.AudioSet | e.CropSet):
            touched[op.op.partition(".")[0]] = None
        if isinstance(op, e.TitleUpsert):
            touched.update(
                dict.fromkeys(
                    card.id
                    for card in [*base.effects.title_cards, *current.effects.title_cards]
                    if card.at == op.at
                )
            )
    return [Conflict(id=id_) for id_ in touched if before.get(id_) != now.get(id_)]
