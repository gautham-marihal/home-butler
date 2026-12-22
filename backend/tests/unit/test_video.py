import shutil
import subprocess

import pytest

from home_butler.core.errors import NotReadyError
from home_butler.inputs import video

# Frames from kitchen videos. The real ffmpeg tests make their own test video (a moving
# test pattern) and skip when ffmpeg is not installed; the others stand in for ffmpeg.

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")

pytestmark = pytest.mark.anyio


class Finished:
    def __init__(self, returncode):
        self.returncode = returncode


async def test_no_ffmpeg_is_explained(monkeypatch):
    monkeypatch.setattr(video.shutil, "which", lambda name: None)
    with pytest.raises(NotReadyError, match="Install ffmpeg"):
        await video.extract_frames(b"test video", 10)


async def test_ffmpeg_failure_or_no_frames(monkeypatch):
    monkeypatch.setattr(video.shutil, "which", lambda name: "ffmpeg")
    sent = []

    async def failed(command, check):
        sent.append(command)
        return Finished(1)

    monkeypatch.setattr(video.anyio, "run_process", failed)
    with pytest.raises(ValueError, match="could not open that video"):
        await video.extract_frames(b"test video", 40)
    # 40 s spread over 8 frames: one every 5 s, at most 8, near-duplicates dropped
    command = sent[0]
    assert "fps=1/5.000,mpdecimate" in command[command.index("-vf") + 1]
    assert command[command.index("-frames:v") + 1] == "8"

    async def nothing(command, check):
        return Finished(0)

    monkeypatch.setattr(video.anyio, "run_process", nothing)
    with pytest.raises(ValueError, match="could not get any pictures"):
        await video.extract_frames(b"test video", None)


@needs_ffmpeg
async def test_real_video_gives_a_few_frames(tmp_path):
    clip = tmp_path / "test.mp4"
    subprocess.run(
        [
            FFMPEG,
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=12:size=640x360:rate=10",
            "-pix_fmt",
            "yuv420p",
            str(clip),
        ],
        check=True,
    )
    frames = await video.extract_frames(clip.read_bytes(), 12)
    assert 1 <= len(frames) <= video.MAX_FRAMES
    assert all(frame.startswith(b"\xff\xd8") for frame in frames)  # JPEG


@needs_ffmpeg
async def test_broken_video_is_refused():
    with pytest.raises(ValueError, match="could not open that video"):
        await video.extract_frames(b"not a video", 5)
