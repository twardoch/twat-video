"""Keep every frame of a video that states too low a frame rate.

An MKV copied from another file can carry its average rate, which a held frame lowers. FFmpeg
fits frames to the stated rate, so those that share one of its ticks get lost or get equal times.
"""
# this_file: src/twat_video/rates.py

import json
from collections.abc import Collection
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from statistics import mean, median

from twat_video.ffmpeg import file_arg, run_command

# Formats that store each frame's own time. Others need a time base that is a real frame rate:
# MPEG-2 refuses 1/1000 and AVI fills the gaps with empty frames.
_OWN_TIMES = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".flv", ".wmv", ".gif"}
_COMMON_RATES = tuple(
    Fraction(rate)
    for rate in (
        "10", "12", "15", "24000/1001", "24", "25", "30000/1001", "30", "48", "50",
        "60000/1001", "60", "90", "100", "120000/1001", "120",
    )
)  # fmt: skip


def _frame_times(path: str | Path) -> tuple[Fraction, set[float]]:
    """The rate FFmpeg assumes for the video and the times of the frames shown, without decoding."""
    data = json.loads(run_command([
        "ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries",
        "stream=r_frame_rate:packet=pts_time,flags", "-of", "json", file_arg(path),
    ]).stdout)  # fmt: skip
    streams = data.get("streams", [])
    top, _, bottom = (streams[0].get("r_frame_rate", "0/1") if streams else "0/1").partition("/")
    rate = Fraction(int(top), int(bottom)) if int(bottom or 0) else Fraction(0)
    packets = data.get("packets", [])
    return rate, {float(p["pts_time"]) for p in packets if "pts_time" in p and "D" not in p.get("flags", "")}


def _collide(times: Collection[float], rate: float) -> bool:
    """Whether two frames share a tick of `rate`."""
    # Counting from the first frame keeps rounded times away from the middle between two ticks.
    first = min(times, default=0.0)
    return rate > 0 and len({round((time - first) * rate) for time in times}) < len(times)


def _steady_rate(times: Collection[float]) -> Fraction | None:
    """The common rate nearest to the usual gap between frames, or a higher one, that keeps them all."""
    gaps = [b - a for a, b in pairwise(sorted(times))]
    usual = median(gaps)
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
        rate, times = _frame_times(source)
    except RuntimeError:
        return args  # unreadable, which the command itself will report
    if not _collide(times, float(rate)):
        return args
    base = "demux"
    if Path(output).suffix.lower() not in _OWN_TIMES:
        steady = _steady_rate(times)
        if steady is None:
            return args
        base = f"{steady.denominator}/{steady.numerator}"
    # FFmpeg before 7.1 writes MP4 at a constant rate unless told otherwise.
    mode = [] if "-fps_mode" in args else ["-fps_mode", "vfr"]
    return [*args, *mode, "-enc_time_base:v", base]
