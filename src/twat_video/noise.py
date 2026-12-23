"""Measure existing grain and colour to recommend a grain preset."""
# this_file: src/twat_video/noise.py

import re
import subprocess
from pathlib import Path
from typing import Any

from twat_video.ffmpeg import ffprobe_json, file_arg, parse_media_info, run_command

_CROP = (320, 240)  # large enough to judge, small enough for plain Python
_BLOCK = 8
_HEAVY_NOISE = 4.0  # grey levels of noise that count as fully grainy
_GRAINY, _COLORFUL = 0.5, 0.6


def noise_level(pixels: bytes, width: int) -> float:
    """Noise (grey levels) in the flattest fifth of the blocks of a grey image.

    Mixed second differences cancel gradients, and flat blocks have no texture,
    so what remains is grain.
    """
    height = len(pixels) // width
    levels = []
    for top in range(0, height - _BLOCK, _BLOCK):
        for left in range(0, width - _BLOCK, _BLOCK):
            total = 0
            for start in range(top * width + left, (top + _BLOCK) * width + left, width):
                above, below = (pixels[at : at + _BLOCK + 1] for at in (start, start + width))
                total += sum((above[i] - above[i + 1] - below[i] + below[i + 1]) ** 2 for i in range(_BLOCK))
            levels.append(float((total / _BLOCK**2) ** 0.5 / 2))
    return sorted(levels)[len(levels) // 5] if levels else 0.0


def _measure(source: Path, at: float) -> tuple[float, float] | None:
    """Noise and mean saturation (0..181) of the frame at `at` seconds, or None without one."""
    crop = f"crop=min(iw\\,{_CROP[0]}):min(ih\\,{_CROP[1]}),format=gray"
    head = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{at:.3f}", "-i", file_arg(source), "-map", "0:v:0"]
    done = subprocess.run(  # noqa: S603
        [*head, "-frames:v", "1", "-vf", crop, "-c:v", "pgm", "-f", "image2pipe", "-"], check=False, capture_output=True
    )
    if done.returncode:
        raise RuntimeError(done.stderr.decode(errors="replace").strip())
    if not done.stdout:
        return None
    _, size, _, pixels = done.stdout.split(b"\n", 3)
    stats = run_command([
        *head, "-frames:v", "1", "-vf", "format=yuv420p,signalstats,metadata=print:file=-", "-f", "null", "-",
    ]).stdout  # fmt: skip
    saturation = re.search(r"SATAVG=([\d.]+)", stats)
    return noise_level(pixels, int(size.split()[0])), float(saturation[1]) if saturation else 0.0


def analyze_grain(input_path: str | Path) -> dict[str, Any]:
    """Describe a video and recommend a grain preset.

    `grain` and `color` run from 0 to 1. Grainy videos (over 0.5) get light grain,
    and colourful ones (over 0.6) get muted colour.
    """
    source = Path(input_path)
    if not source.is_file():
        msg = f"input file not found: {source}"
        raise FileNotFoundError(msg)
    data = ffprobe_json(source)
    assert isinstance(data, dict)  # noqa: S101  # not a dry run
    info = parse_media_info(data)
    if not info.has_video:
        msg = f"no video stream in {source}"
        raise ValueError(msg)
    container = data.get("format", {})
    duration = float(container.get("duration") or 0)
    # Sound can outlast the picture, so fall back to the first frame.
    measured = _measure(source, duration * 0.2) or _measure(source, 0)
    if measured is None:
        msg = f"cannot read a frame from {source}"
        raise RuntimeError(msg)
    grain, color = min(1.0, measured[0] / _HEAVY_NOISE), min(1.0, measured[1] / 128)
    return {
        "width": info.width,
        "height": info.height,
        "codec": info.video_codec,
        "duration": duration,
        "bitrate": int(container.get("bit_rate") or 0),
        "format": container.get("format_name", ""),
        "grain": round(grain, 2),
        "color": round(color, 2),
        "preset": (1 if color > _COLORFUL else 3) + (grain <= _GRAINY),
    }
