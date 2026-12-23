"""Find where one clip continues another most smoothly."""
# this_file: src/twat_video/joints.py

import subprocess
from collections.abc import Sequence
from pathlib import Path

from twat_video.ffmpeg import file_arg, media_info
from twat_video.rates import cut_times, lost_frames

_THUMB = 64  # side of the grey thumbnails used to match frames


def best_cut(tail: Sequence[bytes], head: Sequence[bytes]) -> tuple[int, int]:
    """Indices of the most alike pair: cut before `tail[i]`, resume at `head[j]`."""

    def distance(pair: tuple[int, int]) -> int:
        return sum((a - b) * (a - b) for a, b in zip(tail[pair[0]], head[pair[1]], strict=True))

    return min(((i, j) for i in range(len(tail)) for j in range(len(head))), key=distance)


def thumbnails(path: str | Path) -> list[bytes]:
    """Every frame of `path` as a small grey image."""
    command = [
        "ffmpeg", "-v", "error", "-nostdin", "-i", file_arg(path), "-map", "0:v:0",
        "-vf", f"scale={_THUMB}:{_THUMB},format=gray", "-f", "rawvideo", "-",
    ]  # fmt: skip
    fps = media_info(path).fps
    if lost_frames(path, fps) or cut_times(path, fps):  # number the frames as the trim filter does
        command[-1:-1] = ["-fps_mode", "passthrough"]
    done = subprocess.run(command, capture_output=True, check=False)  # noqa: S603
    if done.returncode:
        raise RuntimeError(done.stderr.decode(errors="replace").strip())
    size = _THUMB * _THUMB
    return [done.stdout[i : i + size] for i in range(0, len(done.stdout), size)]


def seamless_trims(inputs: Sequence[str | Path], window: int) -> list[tuple[int, int]]:
    """Frame ranges that join each clip to the next where they look most alike."""
    clips = [thumbnails(path) for path in inputs]
    trims = [(0, len(frames)) for frames in clips]
    for i in range(len(clips) - 1):
        start, end = trims[i]
        tail = clips[i][max(start, end - window) : end]
        cut, resume = best_cut(tail, clips[i + 1][:window])
        trims[i] = (start, end - len(tail) + cut)
        trims[i + 1] = (resume, trims[i + 1][1])
    return trims
