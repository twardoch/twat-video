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
        "sound": make_clip(folder / "sound.mp4"),
        "silent": make_clip(folder / "silent.mp4", audio=False),
        "tone": tone,
    }
