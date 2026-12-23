"""Rename videos after the reference video they look most like (`similarity` extra)."""
# this_file: src/twat_video/similarity.py

import subprocess
import warnings
from collections import Counter
from pathlib import Path
from typing import Any

from twat_video.ffmpeg import file_arg, media_info

VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv", ".wmv"}
_SIZE = (128, 128)


def _numpy() -> Any:
    try:
        import numpy as np  # noqa: PLC0415
    except ImportError as exc:
        msg = "match needs numpy: pip install 'twat-video[similarity]'"
        raise ImportError(msg) from exc
    return np


def middle_frame(path: Path) -> Any:
    """The middle frame as small RGB floats; steadier than titles or credits."""
    np = _numpy()
    duration = media_info(path, need_duration=True).require_duration()
    command = [
        "ffmpeg", "-v", "error", "-nostdin", "-ss", f"{duration / 2:.3f}",
        "-i", file_arg(path), "-map", "0:v:0", "-frames:v", "1",
        "-vf", f"scale={_SIZE[0]}:{_SIZE[1]}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]  # fmt: skip
    done = subprocess.run(command, capture_output=True, check=False)  # noqa: S603
    if done.returncode or len(done.stdout) != _SIZE[0] * _SIZE[1] * 3:
        msg = f"cannot read a frame from {path}"
        raise RuntimeError(msg)
    return np.frombuffer(done.stdout, np.uint8).astype(np.float32) / 255


def closest(sources: list[Any], references: list[Any]) -> list[int]:
    """For each source frame, the index of the reference with the lowest MSE."""
    np = _numpy()
    stack = np.stack(references)
    return [int(np.argmin(((stack - frame) ** 2).mean(axis=1))) for frame in sources]


def rename_plan(sources: list[Path], references: list[Path], matches: list[int]) -> list[tuple[Path, Path]]:
    """New paths: the reference stem (numbered when reused), the source suffix."""
    used: Counter[str] = Counter()
    plan = []
    for source, index in zip(sources, matches, strict=True):
        name = f"{references[index].stem}{source.suffix}"
        if used[name]:
            plan.append((source, source.with_name(f"{references[index].stem}_{used[name]}{source.suffix}")))
        else:
            plan.append((source, source.with_name(name)))
        used[name] += 1
    return plan


def _videos(folder: str | Path) -> tuple[list[Path], list[Any]]:
    paths, frames = [], []
    for path in sorted(Path(folder).iterdir()):
        if path.suffix.lower() not in VIDEO_SUFFIXES or not path.is_file():
            continue
        try:
            frames.append(middle_frame(path))
        except RuntimeError as exc:
            warnings.warn(f"Skipping unreadable video {path}: {exc}", RuntimeWarning, stacklevel=2)
            continue
        paths.append(path)
    if not paths:
        msg = f"no readable video files in {folder}"
        raise ValueError(msg)
    return paths, frames


def match(input_dir: str | Path, reference_dir: str | Path, *, dry_run: bool = False) -> str:
    """Rename videos in `input_dir` to the names of the closest in `reference_dir`.

    Existing files are never replaced.
    """
    sources, frames = _videos(input_dir)
    references, reference_frames = _videos(reference_dir)
    matches = closest(frames, reference_frames)
    lines = []
    for old, new in rename_plan(sources, references, matches):
        if old == new:
            lines.append(f"keep {old.name}")
        elif new.exists() or new.is_symlink():
            lines.append(f"skip {old.name} -> {new.name} (target exists)")
        else:
            if not dry_run:
                old.rename(new)
            lines.append(f"{'would rename' if dry_run else 'renamed'} {old.name} -> {new.name}")
    return "\n".join(lines)
