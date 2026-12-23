"""Keep the sharpest frames of each window (needs the `image` extra)."""
# this_file: src/twat_video/sharpest.py

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from twat.common.files import atomic_output, check_output

from twat_video.color import color_info
from twat_video.ffmpeg import EVEN_SIZE, CommandResult, file_arg
from twat_video.rates import drops_frames
from twat_video.transform import default_output


def _numpy() -> Any:
    try:
        import numpy as np  # noqa: PLC0415
    except ImportError as exc:
        msg = "framedrop needs numpy: pip install 'twat-video[image]'"
        raise ImportError(msg) from exc
    return np


def sharpness(frame: Any) -> float:
    """Tenengrad score (mean Sobel gradient magnitude) of an RGB frame."""
    np = _numpy()
    g = frame.mean(axis=2, dtype=np.float32)
    gx = g[:-2, 2:] + 2 * g[1:-1, 2:] + g[2:, 2:] - g[:-2, :-2] - 2 * g[1:-1, :-2] - g[2:, :-2]
    gy = g[2:, :-2] + 2 * g[2:, 1:-1] + g[2:, 2:] - g[:-2, :-2] - 2 * g[:-2, 1:-1] - g[:-2, 2:]
    return float(np.hypot(gx, gy).mean())


def pick(scores: list[float], keep: int, window: int) -> list[int]:
    """Indices, in playback order, of the sharpest frames of one window.

    A short final window keeps proportionally fewer (at least one).
    """
    count = keep if len(scores) == window else max(1, keep * len(scores) // window)
    best = sorted(range(len(scores)), key=lambda i: -scores[i])[:count]
    return sorted(best)


def _windows(stream: Any, size: int, shape: tuple[int, int, int], window: int) -> Iterator[list[Any]]:
    np = _numpy()
    batch: list[Any] = []
    while len(raw := stream.read(size)) == size:
        batch.append(np.frombuffer(raw, np.uint8).reshape(shape))
        if len(batch) == window:
            yield batch
            batch = []
    if batch:
        yield batch


def framedrop(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    window: int = 6,
    keep: int = 3,
    keep_duration: bool = False,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Keep the `keep` sharpest of every `window` frames. Audio is dropped.

    The frame rate stays, so the video speeds up, unless `keep_duration` lowers it.
    """
    if not 0 < keep <= window:
        msg = f"need 0 < keep <= window, got keep={keep} window={window}"
        raise ValueError(msg)
    output = Path(output_path or default_output(input_path, f"_window{window}_keep{keep}"))
    check_output(output, [input_path], overwrite=overwrite)
    if not dry_run:
        _numpy()  # fail before the encoder creates an output file
    info, color = color_info(input_path)
    rate = info.fps * keep / window if keep_duration else info.fps
    # Repeating or dropping frames to fit the rate would fill the windows with copies or hide frames from them.
    timing = ["-fps_mode", "passthrough"] if drops_frames(input_path, info.fps) else []
    size = f"{info.width}x{info.height}"
    decode = [
        "ffmpeg", "-hide_banner", "-v", "error", "-nostdin", "-i", file_arg(input_path),
        "-map", "0:v:0", *timing, "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]  # fmt: skip
    encode = [
        "ffmpeg", "-hide_banner", "-v", "error", "-y" if overwrite or not dry_run else "-n",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", size, "-r", f"{rate:.8g}", *color.hdr, "-i", "-",
        "-vf", EVEN_SIZE + color.frame_filter, "-c:v", "libx264", "-crf", "18",
        "-pix_fmt", "yuv420p", *color.tags, *color.x264_args(), file_arg(output),
    ]  # fmt: skip
    if dry_run:
        return CommandResult(encode, 0, "", "", (output,), dry_run=True)
    shape = (info.height, info.width, 3)
    with atomic_output(output, inputs=[input_path], overwrite=overwrite) as temp:
        with (
            subprocess.Popen(decode, stdout=subprocess.PIPE) as source,  # noqa: S603
            subprocess.Popen([*encode[:-1], file_arg(temp)], stdin=subprocess.PIPE) as sink,  # noqa: S603
        ):
            assert source.stdout is not None and sink.stdin is not None  # noqa: S101
            for batch in _windows(source.stdout, info.width * info.height * 3, shape, window):
                for index in pick([sharpness(f) for f in batch], keep, window):
                    sink.stdin.write(batch[index].tobytes())
            sink.stdin.close()
        if source.returncode or sink.returncode:
            msg = f"ffmpeg failed while dropping frames of {input_path}"
            raise RuntimeError(msg)
    return CommandResult(encode, 0, "", "", (output,))
