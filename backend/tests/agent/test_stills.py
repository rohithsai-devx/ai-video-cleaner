"""Contact sheets are real JPEGs with one tile per frame."""

import shutil

import pytest

from app.agent.stills import contact_sheet, frame_window, grab
from app.contracts.editdoc import Clip, EditDocView, Effects, Zoom
from app.edits.playback import build_playback
from app.shared.ffmpeg import _ffmpeg

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


async def _color(work, name: str, color: str) -> bytes:
    path = work / name
    await _ffmpeg("-f", "lavfi", "-i", f"color=c={color}:s=64x48", "-frames:v", "1", str(path))
    return path.read_bytes()


async def test_contact_sheet_joins_tiles(tmp_path) -> None:
    red = await _color(tmp_path, "red.jpg", "red")
    blue = await _color(tmp_path, "blue.jpg", "blue")
    sheet = await contact_sheet([(red, "0.0s"), (blue, "1.5s")])
    assert sheet[:2] == b"\xff\xd8"
    assert len(sheet) > len(red)


async def test_grab_reads_one_frame_from_a_clip(tmp_path) -> None:
    clip = tmp_path / "clip.mp4"
    await _ffmpeg("-f", "lavfi", "-i", "color=c=green:s=64x48:d=1", "-pix_fmt", "yuv420p", str(clip))
    frame = await grab(clip, 0.2)
    assert frame[:2] == b"\xff\xd8"


def test_frame_window_zooms_into_the_click() -> None:
    doc = EditDocView(
        clips=[Clip(id="c1", src=(0, 2))],
        effects=Effects(zooms=[Zoom(id="z1", src=(0, 2), x=0.8, y=0.2, scale=2)]),
    )
    plan = build_playback(doc, mezz_url="")
    window = frame_window(plan, 1)
    assert isinstance(window, tuple)
    assert window[2] < 1 and window[3] < 1
