"""Keep every frame of a video that states too low a frame rate.

An MKV copied from another file can carry its average rate, which a held frame lowers. For a clip with a
burst of fast frames, FFmpeg can assume its average or its nominal rate. It fits frames to the assumed
rate, so those that share one of its ticks get lost or get equal times.
"""
# this_file: src/twat_video/rates.py

import json
import re
from collections.abc import Collection
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from statistics import mean, median_low

from twat_video.ffmpeg import file_arg, parse_rate, run_command, run_ffmpeg

# Formats that store each frame's own time. Others need a time base that is a real frame rate:
# MPEG-2 refuses 1/1000 and AVI fills the gaps with empty frames.
_OWN_TIMES = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".flv", ".wmv", ".gif"}
_COMMON_RATES = tuple(
    Fraction(rate)
    for rate in (
        "10", "12", "15", "24000/1001", "24", "25", "30000/1001", "30", "48", "50",
        "60000/1001", "60", "90", "100", "120000/1001", "120", "240",
    )
)  # fmt: skip


def _frame_times(path: str | Path) -> tuple[list[float], set[float]]:
    """The rates in the header and the times of the frames shown, without decoding."""
    data = json.loads(run_command([
        "ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries",
        "stream=r_frame_rate,avg_frame_rate:packet=pts_time,flags", "-of", "json", file_arg(path),
    ]).stdout)  # fmt: skip
    stream: dict[str, str] = next(iter(data.get("streams", [])), {})
    rates = [parse_rate(stream.get(key, "0/1")) for key in ("r_frame_rate", "avg_frame_rate")]
    packets = data.get("packets", [])
    return rates, {float(p["pts_time"]) for p in packets if "pts_time" in p and "D" not in p.get("flags", "")}


def _assumed_rate(path: str | Path) -> float:
    """The rate FFmpeg fits frames to, which it takes from the header, the average or the coded video."""
    log = run_ffmpeg(["-i", file_arg(path), "-map", "0:V:0", "-vf", "showinfo", "-frames:v", "1", "-f", "null", "-"])
    found = re.search(r"frame_rate: (\d+/\d+)", log.stderr)
    return parse_rate(found[1]) if found else 0.0


def _collide(times: Collection[float], rate: float) -> bool:
    """Whether two frames share a tick of `rate`."""
    # Counting from the first frame keeps rounded times away from the middle between two ticks.
    first = min(times, default=0.0)
    return rate > 0 and len({round((time - first) * rate) for time in times}) < len(times)


def _steady_rate(times: Collection[float]) -> Fraction | None:
    """The common rate nearest to the usual gap between frames, or a higher one, that keeps them all."""
    gaps = [b - a for a, b in pairwise(sorted(times))]
    usual = median_low(gaps)  # always a real gap, so the mean below has data
    estimate = 1 / mean(gap for gap in gaps if abs(gap - usual) <= usual / 4)
    nearest = min(_COMMON_RATES, key=lambda rate: abs(rate - estimate))
    return next((rate for rate in _COMMON_RATES if rate >= nearest and not _collide(times, float(rate))), None)


def drops_frames(path: str | Path, rate: float) -> bool:
    """Whether fitting the video to `rate` would lose frames."""
    return _collide(_frame_times(path)[1], rate)


def real_rate(path: str | Path, stated: float) -> float:
    """`stated`, or the rate that keeps every frame if `stated` would lose some.

    For commands that give their output a constant rate. Frames too irregular for any common rate keep `stated`.
    """
    times = _frame_times(path)[1]
    return float(_steady_rate(times) or stated) if _collide(times, stated) else stated


def keep_frames(args: list[str], source: str | Path, output: str | Path) -> list[str]:
    """The options of a re-encode, with exact frame times added only if `source` would lose frames without them."""
    if not Path(source).is_file():
        return args
    try:
        rates, times = _frame_times(source)
        # Frames that fit the average are evenly spaced, so only others need a look at what FFmpeg assumes.
        if not any(_collide(times, rate) for rate in rates) or not _collide(times, _assumed_rate(source)):
            return args
    except RuntimeError:
        return args  # unreadable, which the command itself will report
    base = "demux"
    if Path(output).suffix.lower() not in _OWN_TIMES:
        steady = _steady_rate(times)
        if steady is None:
            return args
        base = f"{steady.denominator}/{steady.numerator}"
    # FFmpeg before 7.1 writes MP4 at a constant rate unless told otherwise.
    mode = [] if "-fps_mode" in args else ["-fps_mode", "vfr"]
    return [*args, *mode, "-enc_time_base:v", base]
