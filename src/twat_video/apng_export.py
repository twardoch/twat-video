"""Low-bit-depth looping APNG from a video (needs the `image` extra)."""
# this_file: src/twat_video/apng_export.py

import subprocess
from pathlib import Path
from typing import Any

from twat.common.files import atomic_output, check_output

from twat_video.ffmpeg import CommandResult, file_arg

METHODS = ("otsu", "mean", "fixed", "dither")


def _libs() -> tuple[Any, Any]:
    try:
        import numpy as np  # noqa: PLC0415
        from PIL import Image  # noqa: PLC0415
    except ImportError as exc:
        msg = "apng needs numpy and Pillow: pip install 'twat-video[image]'"
        raise ImportError(msg) from exc
    return np, Image


def otsu_threshold(gray: Any) -> int:
    """The global threshold (0..255) that best separates two grey classes."""
    np, _ = _libs()
    hist = np.bincount(gray.ravel(), minlength=256).astype(np.float64)
    below = np.cumsum(hist)
    above = gray.size - below
    sums = np.cumsum(np.arange(256) * hist)
    with np.errstate(divide="ignore", invalid="ignore"):
        between = below * above * (sums / below - (sums[-1] - sums) / above) ** 2
    return int(np.argmax(np.nan_to_num(between, nan=-1.0)))


def quantize(gray: Any, bits: int, method: str, threshold: float, *, invert: bool) -> Any:
    """One grey frame as a palette image with `2**bits` grey levels.

    At 1 bit the method picks the black/white split; `dither` works at any depth.
    """
    np, image = _libs()
    levels = 2**bits
    values = [round(i * 255 / (levels - 1)) for i in range(levels)]
    palette = [v for value in values for v in (value,) * 3]
    if invert:
        gray = 255 - gray
    if method == "dither":
        template = image.new("P", (1, 1))
        template.putpalette(palette + [0] * (768 - len(palette)))
        return image.fromarray(gray).convert("RGB").quantize(palette=template, dither=image.Dither.FLOYDSTEINBERG)
    if bits == 1:
        cut = {"otsu": otsu_threshold, "mean": lambda g: g.mean()}.get(method, lambda _: round(threshold * 255))(gray)
        indices = (gray > cut).astype(np.uint8)
    else:
        indices = np.round(gray * (levels - 1) / 255).astype(np.uint8)
    frame = image.fromarray(indices)
    frame.putpalette(palette)
    return frame


def apng(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    width: int = 640,
    height: int = 360,
    fps: float = 2,
    speed: float = 1.0,
    bits: int = 1,
    method: str = "otsu",
    threshold: float = 0.5,
    invert: bool = False,
    loops: int = 0,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Write a looping greyscale APNG (1, 2 or 4 bits), good for text on white."""
    if bits not in {1, 2, 4} or method not in METHODS:
        msg = f"bits must be 1, 2 or 4 and method one of {', '.join(METHODS)}"
        raise ValueError(msg)
    output = Path(output_path or Path(input_path).with_suffix(".png"))
    check_output(output, [input_path], overwrite=overwrite)
    command = [
        "ffmpeg", "-v", "error", "-nostdin", "-i", file_arg(input_path), "-map", "0:v:0",
        "-vf", f"setpts=PTS/{speed:g},fps={fps:g},scale={width}:{height}:flags=lanczos,format=gray",
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]  # fmt: skip
    if dry_run:
        return CommandResult(command, 0, "", "", (output,), dry_run=True)
    np, _ = _libs()
    done = subprocess.run(command, capture_output=True, check=False)  # noqa: S603
    if done.returncode or not done.stdout:
        msg = done.stderr.decode(errors="replace").strip() or "no frames decoded"
        raise RuntimeError(msg)
    frames = np.frombuffer(done.stdout, np.uint8).reshape(-1, height, width)
    images = [quantize(f, bits, method, threshold, invert=invert) for f in frames]
    with atomic_output(output, inputs=[input_path], overwrite=overwrite) as temp:
        images[0].save(
            temp, format="PNG", save_all=True, append_images=images[1:],
            duration=1000 / fps, loop=loops, disposal=0, blend=0, bits=bits,
        )  # fmt: skip
    return CommandResult(command, 0, "", "", (output,))
