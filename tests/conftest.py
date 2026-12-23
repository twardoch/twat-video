"""Shared fixtures: one-second synthetic clips (skipped without FFmpeg)."""
# this_file: tests/conftest.py

import shutil
import subprocess
from pathlib import Path

import pytest

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def make_clip(path: Path, *, audio: bool = True, seconds: float = 1, size: str = "160x120") -> Path:
    """A moving test pattern at 25 fps, with a tone unless `audio` is False."""
    command = [
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=25:duration={seconds}",
    ]  # fmt: skip
    if audio:
        command += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-c:a", "aac"]
    command += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "5", str(path)]
    subprocess.run(command, check=True)
    return path


@pytest.fixture(scope="session")
def clips(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """`sound`, `silent` clips and a `tone` audio file; read-only."""
    if not HAS_FFMPEG:
        pytest.skip("FFmpeg not installed")
    folder = tmp_path_factory.mktemp("clips")
    tone = folder / "tone.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", str(tone)],
        check=True,
    )
    return {
        "ramp": make_ramp(folder / "ramp.mp4"),
        "sound": make_clip(folder / "sound.mp4"),
        "silent": make_clip(folder / "silent.mp4", audio=False),
        "tone": tone,
    }


def make_ramp(path: Path, *, seconds: float = 2.4, audio_seconds: float = 2.4, rate: str = "25") -> Path:
    """B-frames whose display order can be checked by brightness."""
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
            f"color=black:size=64x64:rate={rate}:duration={seconds},geq=lum='20+3*N':cb=128:cr=128",
            "-f", "lavfi", "-i", f"sine=duration={audio_seconds}", "-c:v", "libx264",
            "-g", "20", "-bf", "3", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
        ],
        check=True,
    )  # fmt: skip
    return path


def gray_values(path: Path) -> list[int]:
    """One brightness value per displayed frame without gap filling."""
    return list(subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=1:1,format=gray",
        "-fps_mode", "passthrough", "-f", "rawvideo", "-",
    ]))  # fmt: skip
