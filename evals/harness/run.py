"""Run one case through preprocess, the agent graph, and render. No Redis, pool, or worker."""

import asyncio
import hashlib
import json
import shutil
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import httpx
from pydantic import ValidationError

import app.agent.agent as agent
import app.pipeline.media as media
from app.agent.state import make_call
from app.contracts.enums import VoiceMode
from app.contracts.pipeline import AgentState, FixOptions, PreprocessResult, Proposal, Word
from app.providers.bundle import CallLog, Providers, build
from app.runs.lifecycle import RunRef
from app.runs.timeline import Unit, plan_render
from app.runs.voice_clips import clip_uri, read_clip
from app.shared.config import Settings, get_settings

from .store import LocalStore
from .usage import UsageTransport

_EVALS = Path(__file__).resolve().parents[1]
_DATA = _EVALS / "data"
_CACHE = _DATA / "cache"
_STORE = _DATA / "store"
_RENDERS = _EVALS / "renders"
_BACKEND_APP = _EVALS.parent / "backend" / "app"
# Preprocess output depends on this code, so it is part of the cache key: editing it invalidates.
_FINGERPRINT: tuple[Path, ...] = (
    _BACKEND_APP / "pipeline" / "media.py",
    _BACKEND_APP / "pipeline" / "segment.py",
    _BACKEND_APP / "agent" / "nodes" / "vlm_context.py",
)
_WORKSPACE_ID = UUID("00000000-0000-0000-0000-0000000000e1")


def _ref(case_id: str, intent: str) -> RunRef:
    return RunRef(
        id=uuid5(_WORKSPACE_ID, case_id),
        workspace_id=_WORKSPACE_ID,
        video_id=uuid5(_WORKSPACE_ID, f"{case_id}:video"),
        status="agent_running",
        stage=None,
        attempt=1,
        mode="review",
        duration_s=None,
        intent=intent or None,
    )


def _check_case_id(case_id: str) -> None:
    if case_id in {"", ".", ".."} or "/" in case_id or "\\" in case_id:
        raise ValueError(f"case id must be one path segment: {case_id}")


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _cache_key(clip_digest: str) -> str:
    """The clip's sha256 plus a sha256 of each fingerprinted source file."""
    hasher = hashlib.sha256(clip_digest.encode())
    for path in _FINGERPRINT:
        hasher.update(b"\0" + _sha256(path).encode())
    return hasher.hexdigest()


def _clear_cache(case_id: str) -> None:
    _check_case_id(case_id)
    shutil.rmtree(_CACHE / case_id, ignore_errors=True)


def _cache_root(case_id: str, digest: str) -> Path:
    """Cached objects carry this case's run and video ids, so the cache is per case, then per clip."""
    return _CACHE / case_id / digest


def _read_cache(case_id: str, digest: str) -> tuple[str, Path] | None:
    root = _cache_root(case_id, digest)
    result = root / "result.json"
    if not result.is_file():
        return None
    return result.read_text(encoding="utf-8"), root / "objects"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    _write_text(path, json.dumps(payload, indent=2) + "\n")


def _mkdir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _clear_outputs(case_dir: Path) -> None:
    for name in ("out.mp4", "result.json"):
        (case_dir / name).unlink(missing_ok=True)


def _clear_run_objects(store: LocalStore, run_id: UUID) -> None:
    """Drop a previous version's run objects (voice clips, renders) so TTS is re-spoken and costed.

    ``pre/`` stays: it is the restored preprocess cache, not per-version output.
    """
    folder = store.root / "runs" / str(run_id)
    if not folder.is_dir():
        return
    for child in folder.iterdir():
        if child.name == "pre":
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def _object_files(objects: Path) -> list[Path]:
    if not objects.is_dir():
        return []
    return [path for path in objects.rglob("*") if path.is_file()]


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _state_json(raw: dict[str, Any]) -> Any:
    try:
        return AgentState.model_validate(raw).model_dump(mode="json")
    except ValidationError:
        return _jsonable(raw)


def _artifact_uris(store: LocalStore, pre: PreprocessResult, video_id: UUID) -> list[str]:
    uris = [pre.mezz_uri, pre.audio_uri, store.poster_uri(video_id)]
    if pre.peaks_uri:
        uris.append(pre.peaks_uri)
    uris.extend(frame.uri for frame in pre.keyframes)
    return uris


def _key(store: LocalStore, uri: str) -> str:
    prefix = f"gs://{store.bucket_name}/"
    if not uri.startswith(prefix):
        raise ValueError(uri)
    return uri.removeprefix(prefix)


async def _restore(store: LocalStore, objects: Path) -> None:
    for path in await asyncio.to_thread(_object_files, objects):
        key = path.relative_to(objects).as_posix()
        await store.upload_file(f"gs://{store.bucket_name}/{key}", path, "application/octet-stream")


async def _snapshot(store: LocalStore, pre: PreprocessResult, video_id: UUID, objects: Path) -> None:
    for uri in _artifact_uris(store, pre, video_id):
        target = objects / _key(store, uri)
        await asyncio.to_thread(_mkdir, target.parent)
        await store.download_to(uri, target)


def _providers(
    settings: Settings,
    store: LocalStore,
    logs: list[CallLog],
    usage: list[dict[str, Any]],
) -> tuple[Providers, Providers, list[UsageTransport]]:
    """Agent and reviewer bundles, plus the transports this harness owns and must close."""

    def record(row: CallLog) -> None:
        logs.append(row)

    transports: list[UsageTransport] = []

    def transport() -> UsageTransport:
        made = UsageTransport(httpx.HTTPTransport(trust_env=False), usage)
        transports.append(made)
        return made

    try:
        bundle = build(
            settings,
            frame_reader=store.download_bytes,
            recorder=record,
            transport=transport(),
        )
        reviewer_settings = settings.model_copy(update={"openai_chat_model": settings.reviewer_model})
        reviewer = build(
            reviewer_settings,
            frame_reader=store.download_bytes,
            recorder=record,
            transport=transport(),
        )
    except BaseException:
        _close(transports)
        raise
    return bundle, reviewer, transports


def _close(transports: list[UsageTransport]) -> None:
    """Close the transports the bundles' clients share. ``Providers`` has no public close."""
    for made in transports:
        made.close()


def _synthesizer(bundle: Providers, run: RunRef, voice_name: str) -> Callable[[str], tuple[bytes, float]]:
    def speak_line(text: str) -> tuple[bytes, float]:
        clip = bundle.synthesize(
            make_call(str(run.workspace_id), str(run.id), "voice"),
            text,
            voice_name,
        )
        return clip.audio, clip.duration_s

    return speak_line


def _block_seconds(
    store: LocalStore,
    run: RunRef,
    voice_name: str,
    speaker: Callable[[str], tuple[bytes, float]],
) -> Callable[[str], float]:
    def speak(text: str) -> float:
        return media.speak_block(store, run.id, voice_name, speaker, text)

    return speak


def _line_seconds(
    store: LocalStore,
    run: RunRef,
    voice_name: str,
    speaker: Callable[[str], tuple[bytes, float]],
) -> Callable[[str], float]:
    """Anchored narration: one tail-trimmed clip per line, as the product's line writer speaks them."""

    def speak(text: str) -> float:
        return media.speak_line(store, run.id, voice_name, speaker, text)

    return speak


def _proposal(run: RunRef, draft: agent.Draft) -> Proposal:
    issues = [issue for check in draft.checks if not check.passed for issue in check.issues]
    return Proposal(
        run_id=str(run.id),
        version=1,
        source="agent",
        script=draft.script,
        edit_plan=draft.edit_plan,
        seg_contexts=list(draft.seg_contexts),
        transcript_ctx=draft.transcript_ctx,
        checks=list(draft.checks),
        flags=list(draft.flags),
        spots=list(draft.spots),
        issues=issues,
    )


def _payload(
    state: dict[str, Any] | None,
    units: list[Unit] | None,
    logs: list[CallLog],
    usage: list[dict[str, Any]],
    nodes: list[str],
    error: str | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "state": None if state is None else _state_json(state),
        "units": None if units is None else [asdict(unit) for unit in units],
        "call_logs": [row.model_dump(mode="json") for row in logs],
        "usage": usage,
        "nodes": list(nodes),
    }
    if error is not None:
        body["error"] = error
    return body


async def _sidecar_seconds(
    store: LocalStore, run_id: UUID, voice_name: str, proposal: Proposal
) -> dict[str, float]:
    found: dict[str, float] = {}
    for block in proposal.script.blocks:
        ref = await read_clip(store, clip_uri(store, run_id, voice_name, block.text))
        if ref is not None:
            found[block.block_id] = ref.duration_s
    return found


async def _render_fps(store: LocalStore, run_id: UUID) -> float:
    """The fps ``media.render`` plans with: probed from the mezzanine, not the raw upload."""
    return (await media.probe(store.local_path(store.mezz_uri(run_id)))).fps


async def _preprocess(
    store: LocalStore, run: RunRef, case_id: str, clip: Path, bundle: Providers
) -> PreprocessResult:
    digest = await asyncio.to_thread(lambda: _cache_key(_sha256(clip)))
    cached = await asyncio.to_thread(_read_cache, case_id, digest)
    if cached is not None:
        text, objects = cached
        await _restore(store, objects)
        return PreprocessResult.model_validate_json(text)
    raw_uri = f"gs://{store.bucket_name}/videos/{run.video_id}/raw.mp4"
    await store.upload_file(raw_uri, clip, "video/mp4")

    def transcribe(path: Path) -> list[Word]:
        return bundle.transcribe(make_call(str(run.workspace_id), str(run.id), "transcribe"), str(path))

    pre = await media.preprocess(store, run, raw_uri, transcribe=transcribe)
    root = _cache_root(case_id, digest)
    await _snapshot(store, pre, run.video_id, root / "objects")
    await asyncio.to_thread(_write_text, root / "result.json", pre.model_dump_json())
    return pre


async def run_case(
    case_id: str,
    clip: Path,
    *,
    intent: str = "",
    voice: VoiceMode = "ai",
    fix_options: FixOptions | None = None,
    voice_id: str | None = None,
    fresh: bool = False,
) -> dict[str, Any]:
    """Preprocess, invoke the graph, render, and write ``evals/renders/<case_id>/``."""
    _check_case_id(case_id)
    settings = get_settings()
    run = _ref(case_id, intent)
    store = LocalStore(_STORE)
    usage: list[dict[str, Any]] = []
    logs: list[CallLog] = []
    nodes: list[str] = []
    resolved = voice_id or settings.openai_speech_voice
    case_dir = _RENDERS / case_id
    await asyncio.to_thread(_clear_outputs, case_dir)
    await asyncio.to_thread(_clear_run_objects, store, run.id)
    if fresh:
        await asyncio.to_thread(_clear_cache, case_id)
    transports: list[UsageTransport] = []
    raw_state: dict[str, Any] | None = None
    planned: list[Unit] | None = None
    try:
        bundle, reviewer, transports = _providers(settings, store, logs, usage)
        pre = await _preprocess(store, run, case_id, Path(clip), bundle)
        run = replace(run, duration_s=pre.duration)
        speaker = _synthesizer(bundle, run, resolved) if voice == "ai" else None
        speak = _block_seconds(store, run, resolved, speaker) if speaker is not None else None
        speak_line = _line_seconds(store, run, resolved, speaker) if speaker is not None else None

        def on_update(node: str, _update: dict[str, Any]) -> None:
            nodes.append(node)

        state = agent.initial_state(run, pre, voice=voice, fix_options=fix_options)
        graph = agent.build_graph(agent.checkpointer())
        raw_state = await asyncio.to_thread(
            agent.invoke,
            graph,
            state,
            bundle,
            thread_id=f"{run.id}:1",
            workspace_id=str(run.workspace_id),
            on_update=on_update,
            reviewer=reviewer,
            speak=speak,
            speak_line=speak_line,
        )
        draft = agent.to_output(raw_state)
        proposal = _proposal(run, draft)
        output_uri = f"gs://{store.bucket_name}/runs/{run.id}/post/v1/final.mp4"
        await media.render(
            store,
            run,
            proposal,
            output_uri,
            voice=voice,
            speaker=speaker,
            voice_id=resolved if voice == "ai" else "",
            segments=pre.segments,
        )
        out = case_dir / "out.mp4"
        await asyncio.to_thread(_mkdir, out.parent)
        await store.download_to(output_uri, out)
        clips = await _sidecar_seconds(store, run.id, resolved, proposal) if voice == "ai" else {}
        fps = await _render_fps(store, run.id)
        planned = plan_render(proposal, voice=voice, fps=fps, segments=pre.segments, clip_seconds=clips)
    except Exception as exc:
        payload = _payload(raw_state, planned, logs, usage, nodes, f"{type(exc).__name__}: {exc}")
        await asyncio.to_thread(_write_json, case_dir / "result.json", payload)
        raise
    else:
        payload = _payload(raw_state, planned, logs, usage, nodes, None)
        await asyncio.to_thread(_write_json, case_dir / "result.json", payload)
        return payload
    finally:
        _close(transports)
