"""Score narration-to-picture sync on rendered videos. Calls speech-to-text and a vision model.

    cd backend && uv run python ../evals/sync_eval.py OUT_DIR VIDEO.mp4 [VIDEO.mp4 ...]
    cd backend && uv run python ../evals/sync_eval.py OUT_DIR --renders   # every evals/renders/*/out.mp4

Each video gets ``OUT_DIR/<name>/`` with cached words, frame labels, mentions and per-mention
visibility (delete one to redo that step), ``score.json`` and ``check.md``. A second run with those
caches recomputes the score with no network. ``OUT_DIR/summary.md`` lists every video.
"""

import argparse
import base64
import json
import math
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from pydantic import BaseModel

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent / "backend")]

from metrics.sync import WINDOW_S, FrameLabel, Mention, Placed, Sentence, said_at, score  # noqa: E402

from app.contracts.pipeline import Word  # noqa: E402
from app.providers.errors import ProviderError  # noqa: E402
from app.providers.openai import chat, open_client  # noqa: E402
from app.shared.config import get_settings  # noqa: E402

BATCH = 10
_SHEET = 10

LABEL_PROMPT = """You label frames of a screen recording, one per second, in order.
For each frame give:
- screen: a short, stable name for the page, view or dialog shown (e.g. "Careers page", "Blog index",
  "About page", "Export dialog"). Reuse a name from KNOWN SCREENS when it is the same screen, even if
  scrolled; make a new name only when the page, view or dialog really changed.
- visible: up to 12 readable things a narrator could name: headings, menu items, buttons, tabs,
  selected items, figure titles, numbers shown. Copy their text. No browser or OS chrome.
- change: what visibly changed since the previous frame that a narrator could name
  ("Export dialog opened", "switched to the Brush tool"), or "" when nothing a narrator would name
  changed. The first frame is "" unless the picture itself is the change."""

MENTION_PROMPT = """You list what a narration names on screen.
SENTENCES are numbered. For each sentence, list every on-screen thing it names (a page, menu,
button, heading, panel, tool, selection, item, figure, or a number shown). For each give:
- sentence: its number
- phrase: the words in the sentence that name it, copied exactly
Skip generic words ("the page", "it") and anything not about the screen. Do not decide when it is visible."""

FRAME_W = 1280  # toolbar text (Photoshop "Add", "Subtract") is unreadable at 768

VIS_PROMPT = """You look at frames of a screen recording, each labelled with its second.
For every frame, answer whether the named thing is visible in that frame, and in seen say what in
the frame shows it. Judge each frame on its own. The name may be in another language or script than
the screen (a Hindi word for an English label); match it by meaning.
- Text (a label, button, menu item, heading, number): visible when that text is legible in the
  frame, even if small (a toolbar or options bar counts). seen quotes it. A different number or
  label is not the named one.
- A visual thing (a selection or highlighted area, a shape, a part of an image, a drawn edge):
  visible when you can see it. seen says where it is and what it looks like.
- Not visible when only nearby text refers to it, or when you cannot point at it; then seen is
  empty."""


class _Frame(BaseModel):
    screen: str
    visible: list[str] = []
    change: str = ""


class _Frames(BaseModel):
    frames: list[_Frame]


class _Mention(BaseModel):
    sentence: int
    phrase: str


class _Mentions(BaseModel):
    mentions: list[_Mention]


class _VisFrame(BaseModel):
    t: int
    visible: bool = False
    seen: str = ""


class _Visibility(BaseModel):
    frames: list[_VisFrame]


def _ask(
    http: Any, settings: Any, messages: list[dict[str, Any]], schema: type[BaseModel], **extra: Any
) -> Any:
    """One vision or text call, tried twice. A missing field on one frame is not a dead video."""
    last: ProviderError | None = None
    for _ in range(2):
        try:
            return chat(
                http,
                base_url=settings.openai_base_url,
                model=settings.openai_chat_model,
                messages=messages,
                schema=schema,
                **extra,
            )
        except ProviderError as exc:
            last = exc
    assert last is not None
    raise last


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def _name(video: Path) -> str:
    return video.parent.name if video.stem == "out" else video.stem


def _sentences(video: Path, cache: Path) -> list[Sentence]:
    """Whisper segments (punctuated text) with the word times inside each one."""
    path = cache / "transcript.json"
    if not path.exists():
        settings = get_settings()
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "audio.mp3"
            _ffmpeg("-i", str(video), "-vn", "-ac", "1", "-ar", "16000", str(audio))
            response = open_client(settings.openai_api_key, None).post(
                f"{settings.openai_base_url.rstrip('/')}/audio/transcriptions",
                data={
                    "model": "whisper-1",
                    "response_format": "verbose_json",
                    "timestamp_granularities[]": ["word", "segment"],
                },
                files={"file": (audio.name, audio.read_bytes(), "audio/mpeg")},
                timeout=300.0,
            )
            response.raise_for_status()
        payload = response.json()
        path.write_text(json.dumps({"words": payload["words"], "segments": payload["segments"]}, indent=1))
    data = json.loads(path.read_text())
    words = [Word(w=w["word"], start=w["start"], end=w["end"]) for w in data["words"]]
    out: list[Sentence] = []
    for seg in data["segments"]:
        inside = [w for w in words if seg["start"] - 0.05 <= w.start < seg["end"]]
        if inside:
            out.append(Sentence(seg["text"].strip(), inside))
    return out


def _frame_files(video: Path, cache: Path) -> list[Path]:
    """One JPEG per second, kept so a person can look at the same frames the metric used."""
    dest = cache / "frames"
    dest.mkdir(parents=True, exist_ok=True)
    files = sorted(dest.glob("*.jpg"))
    if not files:
        _ffmpeg("-i", str(video), "-vf", f"fps=1,scale={FRAME_W}:-2", "-q:v", "4", str(dest / "%05d.jpg"))
        files = sorted(dest.glob("*.jpg"))
    return files


def _vision_client() -> Any:
    """Image calls are larger than the shared 60s chat budget."""
    settings = get_settings()
    client = open_client(settings.openai_api_key, None)
    client.timeout = 180.0
    return client, settings


def _labels(files: list[Path], cache: Path) -> list[FrameLabel]:
    path = cache / "frames.v2.json"
    if not path.exists():
        http, settings = _vision_client()
        out: list[dict[str, Any]] = []
        for i in range(0, len(files), BATCH):
            batch = files[i : i + BATCH]
            known = sorted({frame["screen"] for frame in out})
            content: list[dict[str, Any]] = [
                {"type": "text", "text": f"KNOWN SCREENS: {known}\nFrames {i}..{i + len(batch) - 1} s:"}
            ]
            for frame in batch:
                data = base64.b64encode(frame.read_bytes()).decode()
                content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}})
            result = _ask(
                http,
                settings,
                [
                    {"role": "system", "content": LABEL_PROMPT},
                    {"role": "user", "content": content},
                ],
                _Frames,
            )
            labels = (result.frames + [_Frame(screen="unknown", visible=[])] * len(batch))[: len(batch)]
            out.extend({"t": i + k, **frame.model_dump()} for k, frame in enumerate(labels))
        path.write_text(json.dumps(out, indent=1))
    return [FrameLabel(**frame) for frame in json.loads(path.read_text())]


def _mentions(sents: list[Sentence], cache: Path) -> list[dict[str, Any]]:
    path = cache / "mentions.v2.json"
    if not path.exists():
        settings = get_settings()
        body = "SENTENCES:\n" + "\n".join(f"{i}. {sent.text}" for i, sent in enumerate(sents))
        result = _ask(
            open_client(settings.openai_api_key, None),
            settings,
            [{"role": "system", "content": MENTION_PROMPT}, {"role": "user", "content": body}],
            _Mentions,
        )
        path.write_text(json.dumps([item.model_dump() for item in result.mentions], indent=1))
    return list(json.loads(path.read_text()))


def _window(said: float, last: int) -> list[int]:
    lo = max(0, math.floor(said - WINDOW_S))
    hi = min(last, math.floor(said + WINDOW_S))
    return list(range(lo, hi + 1))


def _visibility(
    sents: list[Sentence], found: list[dict[str, Any]], files: list[Path], cache: Path
) -> dict[str, dict[str, str]]:
    """Per mention, the seconds judged visible and the evidence quoted for each (second -> seen)."""
    path = cache / "visibility.v2.json"
    cached: dict[str, dict[str, str]] = json.loads(path.read_text()) if path.exists() else {}
    last = len(files) - 1
    if last < 0:
        return cached
    http, settings = _vision_client()
    for item in found:
        phrase = str(item["phrase"])
        index = int(item["sentence"])
        key = f"{index}|{phrase}"
        if key in cached or not 0 <= index < len(sents):
            continue
        sentence = sents[index]
        seconds = _window(said_at(sentence, phrase), last)
        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": f'Is "{phrase}" (as meant in "{sentence.text}") visible in each frame?',
            }
        ]
        for second in seconds:
            data = base64.b64encode(files[second].read_bytes()).decode()
            content.append({"type": "text", "text": f"Frame at {second} s"})
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}})
        result = _ask(
            http,
            settings,
            [{"role": "system", "content": VIS_PROMPT}, {"role": "user", "content": content}],
            _Visibility,
        )
        wanted = set(seconds)
        # A yes with nothing to point at is a guess, and guesses were the false positives.
        cached[key] = {
            str(row.t): row.seen.strip()
            for row in sorted(result.frames, key=lambda row: row.t)
            if row.visible and row.seen.strip() and row.t in wanted
        }
        path.write_text(json.dumps(cached, indent=1))
    if not path.exists():
        path.write_text(json.dumps(cached, indent=1))
    return cached


def _mentions_with_visibility(
    sents: list[Sentence], found: list[dict[str, Any]], visible: dict[str, dict[str, str]]
) -> list[Mention]:
    out: list[Mention] = []
    for item in found:
        index = int(item["sentence"])
        phrase = str(item["phrase"])
        if not 0 <= index < len(sents):
            continue
        seen = visible.get(f"{index}|{phrase}", {})
        out.append(Mention(index, phrase, sorted(int(second) for second in seen)))
    return out


def _frame_path(second: int) -> str:
    return f"frames/{second + 1:05d}.jpg"


def _nearest(said: float, seconds: list[int]) -> int | None:
    if not seconds:
        return None
    return min(seconds, key=lambda second: (abs(second - said), second))


def _sheet(
    cache: Path, sents: list[Sentence], placed: list[Placed], visible: dict[str, dict[str, str]]
) -> None:
    ordered = sorted(placed, key=lambda item: (item.said_at, item.mention.sentence, item.mention.phrase))
    if len(ordered) > _SHEET:
        pick = {round(i * (len(ordered) - 1) / (_SHEET - 1)) for i in range(_SHEET)}
        ordered = [ordered[i] for i in sorted(pick)]
    lines = ["# Sync check", ""]
    for item in ordered:
        sentence = sents[item.mention.sentence].text
        nearest = _nearest(item.said_at, item.mention.visible_s)
        seen = visible.get(f"{item.mention.sentence}|{item.mention.phrase}", {})
        lines.extend(
            [
                f"## {item.mention.phrase}",
                "",
                f"- sentence: {sentence}",
                f"- said_at: {item.said_at:.2f}",
                f"- offset: {'none' if item.offset is None else f'{item.offset:.2f}'}",
                f"- visible_s: {item.mention.visible_s}",
                f"- frame at said_at: `{_frame_path(math.floor(item.said_at))}`",
                f"- nearest visible frame: `{_frame_path(nearest)}`, seen: {seen.get(str(nearest), '')}"
                if nearest is not None
                else "- nearest visible frame: none",
                "",
            ]
        )
    (cache / "check.md").write_text("\n".join(lines))


def run(video: Path, out: Path, name: str) -> dict[str, Any]:
    cache = out / name
    cache.mkdir(parents=True, exist_ok=True)
    files = _frame_files(video, cache)
    sents = _sentences(video, cache)
    frames = _labels(files, cache)
    found = _mentions(sents, cache)
    visible = _visibility(sents, found, files, cache)
    mentions = _mentions_with_visibility(sents, found, visible)
    result = score(sents, frames, mentions)
    _sheet(cache, sents, result.placed, visible)
    detail = [
        {
            "said_at": round(item.said_at, 2),
            "offset": None if item.offset is None else round(item.offset, 2),
            "phrase": item.mention.phrase,
            "sentence": sents[item.mention.sentence].text,
            "visible_s": item.mention.visible_s,
        }
        for item in sorted(result.placed, key=lambda item: item.said_at)
    ]
    summary = {key: value for key, value in asdict(result).items() if key != "placed"}
    data = {"name": name, **summary, "mentions_detail": detail}
    (cache / "score.json").write_text(json.dumps(data, indent=1))
    return data


def _fmt(value: float | None, pct: bool = False) -> str:
    if value is None:
        return "–"
    return f"{value:.0%}" if pct else f"{value:+.1f}s"


def _fmt_s(value: float | None) -> str:
    return "–" if value is None else f"{value:.1f}s"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("videos", nargs="*", type=Path)
    parser.add_argument("--renders", action="store_true", help="score every evals/renders/*/out.mp4")
    args = parser.parse_args()
    videos = [(_video, _name(_video)) for _video in args.videos]
    if args.renders:
        renders = Path(__file__).parent / "renders"
        videos += [(path, path.parent.name) for path in sorted(renders.glob("*/out.mp4"))]
    rows = []
    for video, name in videos:
        print(f"{name}: scoring", flush=True)
        try:
            data = run(video, args.out, name)
        except Exception as exc:  # one bad video must not lose the others
            print(f"{name}: failed: {exc}", file=sys.stderr)
            continue
        rows.append(data)
        print(
            f"{name}: precision {_fmt(data['precision'], True)} "
            f"strict {_fmt(data['strict_precision'], True)} recall {_fmt(data['recall'], True)} "
            f"mean miss {_fmt_s(data['mean_miss'])} ahead {data['ahead']} behind {data['behind']} "
            f"unseen {data['unseen']} / {data['mentions']}"
        )
    lines = [
        "| video | precision | strict precision | change recall | mean miss "
        "| ahead >1s | behind >1s | unseen | mentions |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for data in rows:
        lines.append(
            f"| {data['name']} | {_fmt(data['precision'], True)} | {_fmt(data['strict_precision'], True)} "
            f"| {_fmt(data['recall'], True)} ({data['changes_named']}/{data['changes']}) "
            f"| {_fmt_s(data['mean_miss'])} | {data['ahead']} | {data['behind']} "
            f"| {data['unseen']} | {data['mentions']} |"
        )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
