"""Encode each piece separately to bound FFmpeg's buffers for reordered source spans."""

from collections import defaultdict
from collections.abc import Awaitable, Callable
from pathlib import Path

from app.contracts.editdoc import EditDocView, PlaybackLine, PlaybackPlan, PlaybackTitleCard, PlaybackUnit
from app.renders.schemas import RenderPreset
from app.renders.subtitles import write_captions, write_clicks
from app.renders.video_filters import FPS, picture_filters
from app.shared.ffmpeg import MediaError, Probe, _exec, _ffmpeg, probe

_RATE = 48_000


def _size(info: Probe, plan: PlaybackPlan, preset: RenderPreset) -> tuple[int, int]:
    max_w, max_h = {"mp4_1080": (1920, 1080), "mp4_720": (1280, 720), "gif": (640, 480)}[preset]
    crop = plan.effects.crop
    width = info.width * (crop.w if crop else 1)
    height = info.height * (crop.h if crop else 1)
    scale = min(1, max_w / width, max_h / height)
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)


async def encode_video(
    source: Path,
    audio_paths: dict[str, Path],
    doc: EditDocView,
    plan: PlaybackPlan,
    preset: RenderPreset,
    output: Path,
    progress: Callable[[int], Awaitable[bool]],
) -> bool:
    info = await probe(source)
    width, height = _size(info, plan, preset)
    line_by_id = {line.id: line for line in doc.lines}
    narration: dict[str, list[PlaybackLine]] = defaultdict(list)
    for line in plan.lines:
        if line.audio_url:
            narration[line_by_id[line.line_id].clip_id].append(line)

    pieces = sorted([*plan.units, *plan.effects.title_cards], key=lambda piece: piece.out_start)
    playlist = []
    for i, piece in enumerate(pieces):
        frames = round(piece.out_end * FPS) - round(piece.out_start * FPS)
        if frames < 1:
            continue
        segment = f"segment-{i}.mkv"
        lines = narration[piece.clip_id] if isinstance(piece, PlaybackUnit) else []
        await _encode_piece(
            source, audio_paths, doc, plan, info, piece, lines, width, height, frames, output.parent / segment
        )
        playlist.append(f"file '{segment}'\nduration {frames / FPS:.9f}")
        if not await progress(20 + round(65 * (i + 1) / len(pieces))):
            return False
    if not playlist:
        raise MediaError("The edit has no frames to export.")

    work = output.parent
    (work / "playlist.ffconcat").write_text("ffconcat version 1.0\n" + "\n".join(playlist) + "\n")
    args = ["-f", "concat", "-safe", "1", "-i", "playlist.ffconcat"]
    if preset == "gif":
        await _ffmpeg(
            *args,
            "-filter_complex_threads",
            "2",
            "-filter_complex",
            "[0:v]fps=12,split[a][b];[a]palettegen[p];[b][p]paletteuse",
            "-an",
            "-loop",
            "0",
            output.name,
            cwd=work,
        )
    else:
        if doc.audio.normalize and doc.voice.mode == "ai" and audio_paths:
            target = plan.effects.model.loudness.target_lufs
            args.extend(["-af", f"loudnorm=I={target}:TP=-1.5:LRA=11,aresample={_RATE}"])
        await _ffmpeg(*args, "-c:v", "copy", "-c:a", "aac", "-movflags", "+faststart", output.name, cwd=work)
    return True


async def _encode_piece(
    source: Path,
    audio_paths: dict[str, Path],
    doc: EditDocView,
    plan: PlaybackPlan,
    info: Probe,
    piece: PlaybackUnit | PlaybackTitleCard,
    lines: list[PlaybackLine],
    width: int,
    height: int,
    frames: int,
    output: Path,
) -> None:
    start, end = piece.out_start, piece.out_end
    work = output.parent
    duration = frames / FPS
    args = []
    chains = []
    audio = f"anullsrc=r={_RATE}:cl=stereo"
    card = piece if isinstance(piece, PlaybackTitleCard) else None
    if isinstance(piece, PlaybackUnit):
        first, last = piece.src
        source_seconds = last - first
        # Bound the decoder input per piece, with enough lookahead for timestamps near a frame boundary.
        args.extend(
            [
                "-ss",
                f"{first:.9f}",
                "-t",
                f"{source_seconds + 2 / info.fps:.9f}",
                "-threads",
                "2",
                "-i",
                source.name,
            ]
        )
        chains.append(
            f"[0:v]trim=duration={max(source_seconds, 1 / info.fps):.9f},"
            f"setpts=(PTS-STARTPTS)/{piece.speed},fps={FPS},"
            f"tpad=stop_mode=clone:stop={frames},trim=end_frame={frames},format=yuv444p[picture]"
        )
        clicks = write_clicks(work / "click.ass", plan, info.width, info.height, start, end)
        picture_filters(chains, plan, start, end, width, height, info.width, info.height, clicks)
        if doc.voice.mode == "original" and info.has_audio:
            # Chaining atempo values at most 2 avoids sample skipping at higher speeds.
            atempo = f"atempo={piece.speed}" if piece.speed <= 2 else f"atempo=2,atempo={piece.speed / 2}"
            audio = (
                f"[0:a]atrim=duration={source_seconds:.9f},asetpts=PTS-STARTPTS,"
                f"{atempo},volume={plan.audio.source_gain:.9f}"
            )
        elif lines:
            audio = _narration(chains, args, lines, audio_paths, plan.audio.narration_gain, start)
    else:
        color = plan.effects.model.title_card.background
        chains.append(f"color=c={color}:s={width}x{height}:r={FPS},trim=end_frame={frames}[layout]")

    captions = write_captions(work / "captions.ass", plan, doc.captions, width, height, start, end, card)
    captions_filter = "ass=captions.ass," if captions else ""
    chains.append(f"[layout]{captions_filter}setsar=1,format=yuv420p[v]")
    chains.append(
        f"{audio},aformat=sample_rates={_RATE}:channel_layouts=stereo,apad,atrim=end={duration:.9f}[a]"
    )
    # One script argument can exceed the platform argv limit on dense effect graphs.
    graph = ";\n".join(chains)
    graph_args = ["-filter_complex", graph]
    if len(graph.encode()) >= 100_000:
        (work / "graph.ffmpeg").write_text(graph)
        help_output = await _exec("ffmpeg", "-hide_banner", "-h", "full")
        option = "-filter_complex_script" if b"-filter_complex_script" in help_output else "-/filter_complex"
        graph_args = [option, "graph.ffmpeg"]

    await _ffmpeg(
        *args,
        "-filter_complex_threads",
        "2",
        *graph_args,
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-threads:v",
        "2",
        "-crf",
        "20",
        "-c:a",
        "pcm_s16le",
        output.name,
        cwd=work,
    )


def _narration(
    chains: list[str],
    args: list[str],
    lines: list[PlaybackLine],
    audio_paths: dict[str, Path],
    gain: float,
    start: float,
) -> str:
    indexes: dict[str, int] = {}
    mix = []
    for i, line in enumerate(lines):
        uri = line.audio_url
        assert uri is not None
        if uri not in indexes:
            indexes[uri] = len(indexes) + 1
            args.extend(["-i", audio_paths[uri].name])
        delay = max(0, round((line.out_start - start) * _RATE))
        chains.append(
            f"[{indexes[uri]}:a]aresample={_RATE},asetpts=PTS-STARTPTS,adelay={delay}S:all=1[speech{i}]"
        )
        mix.append(f"[speech{i}]")
    return f"{''.join(mix)}amix=inputs={len(lines)}:normalize=0,volume={gain:.9f}"
