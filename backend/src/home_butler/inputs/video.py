import shutil
import tempfile
from pathlib import Path

import anyio

from home_butler.core.errors import NotReadyError

# Short kitchen videos become a few still frames (with ffmpeg), which are then read like
# photos. Frames are spread over the whole video and near-duplicates are dropped, so a slow
# pan of the shelves costs a handful of pictures, not one per second.

MAX_FRAMES = 8  # pictures sent to the model for one video
FRAME_WIDTH = 1024  # wide enough to read labels, small enough to send
FFMPEG_TIMEOUT_S = 60


def ffmpeg_path():
    path = shutil.which("ffmpeg")
    if path is None:
        raise NotReadyError("Install ffmpeg on the server to read kitchen videos")
    return path


async def extract_frames(video, duration_s):
    # Returns a list of JPEG frames (bytes). duration_s is the length Telegram reports.
    ffmpeg = ffmpeg_path()
    every = max(1.0, (duration_s or MAX_FRAMES) / MAX_FRAMES)  # seconds between frames

    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "video"
        source.write_bytes(video)
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-vf",
            f"fps=1/{every:.3f},mpdecimate,scale='min({FRAME_WIDTH},iw)':-2",
            "-fps_mode",
            "vfr",
            "-frames:v",
            str(MAX_FRAMES),
            "-q:v",
            "4",
            str(Path(folder) / "frame_%02d.jpg"),
        ]
        try:
            with anyio.fail_after(FFMPEG_TIMEOUT_S):
                result = await anyio.run_process(command, check=False)
        except TimeoutError as exc:
            raise ValueError("That video took too long to open; send a shorter one") from exc
        if result.returncode != 0:
            raise ValueError("I could not open that video; try recording it again")

        frames = []
        for frame in sorted(Path(folder).glob("frame_*.jpg")):
            frames.append(frame.read_bytes())

    if not frames:
        raise ValueError("I could not get any pictures out of that video")
    return frames
