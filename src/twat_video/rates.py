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

# Formats that store each frame's own time, and how finely. Others need a time base that is a real frame rate:
# MPEG-2 refuses 1/1000 and AVI fills the gaps with empty frames. GIF counts in 1/100 s, but FFmpeg moves
# frames apart there. NUT holds the parts of a long reversal.
FINE_TICKS = 90_000  # a second, for times that a filter changes
_OWN_TIMES = {
    **dict.fromkeys((".mp4", ".mov", ".m4v", ".gif", ".nut"), FINE_TICKS),
    **dict.fromkeys((".mkv", ".webm", ".flv", ".wmv"), 1000),
}
# Formats that can hold gaps between frames. To fill a gap, others need the frame before it to be repeated: MXF
# stores no times, MPG only one for each block of data, and raw video none. OGV can put a gap at the wrong place.
_HOLDS_GAPS = {
    *_OWN_TIMES,
    ".avi", ".ts", ".m2ts", ".mts", ".f4v", ".3gp", ".3g2", ".asf", ".ivf", ".ismv", ".wtv",
}  # fmt: skip
_MPEG1 = (".mpg", ".mpeg", ".m1v")
_MPEG1_MAX_RATE = 60  # frames a second. FFmpeg silently drops the rest.
NOTICEABLE = 0.01  # share of the frames of a steady clip that can go without a warning
_ROUNDING = 0.002  # seconds between a gap and its value in a format that stores milliseconds
_COMMON_RATES = tuple(
    Fraction(rate)
    for rate in (
        "10", "12", "15", "24000/1001", "24", "25", "30000/1001", "30", "48", "50",
        "60000/1001", "60", "90", "100", "120000/1001", "120", "240",
    )
)  # fmt: skip


def _packets(path: str | Path) -> tuple[list[float], list[float | None]]:
    """The rates in the header and the time, if stored, of each frame shown, without decoding."""
    data = json.loads(run_command([
        "ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries",
        "stream=r_frame_rate,avg_frame_rate:packet=pts_time,flags", "-of", "json", file_arg(path),
    ]).stdout)  # fmt: skip
    stream: dict[str, str] = next(iter(data.get("streams", [])), {})
    rates = [parse_rate(stream.get(key, "0/1")) for key in ("r_frame_rate", "avg_frame_rate")]
    shown = [packet for packet in data.get("packets", []) if "D" not in packet.get("flags", "")]
    return rates, [float(packet["pts_time"]) if "pts_time" in packet else None for packet in shown]


def _frame_times(path: str | Path) -> tuple[list[float], set[float]]:
    """The rates in the header and the times of the frames shown."""
    rates, times = _packets(path)
    return rates, {time for time in times if time is not None}


def count_shown(path: str | Path) -> int:
    """How many frames have a time of their own. Players skip the others."""
    times = _packets(path)[1]
    stored = [time for time in times if time is not None]
    return len(times) - len(stored) + len(set(stored))


def assumed_rate(path: str | Path) -> float:
    """The rate FFmpeg fits frames to, which it takes from the header, the average or the coded video."""
    log = run_ffmpeg(["-i", file_arg(path), "-map", "0:V:0", "-vf", "showinfo", "-frames:v", "1", "-f", "null", "-"])
    found = re.search(r"frame_rate: (\d+/\d+)", log.stderr)
    return parse_rate(found[1]) if found else 0.0


def _lost(times: Collection[float], rate: float) -> int:
    """How many frames share a tick of `rate` with another."""
    # Counting from the first frame keeps rounded times away from the middle between two ticks.
    first = min(times, default=0.0)
    return len(times) - len({round((time - first) * rate) for time in times}) if rate > 0 else 0


def _has_gap(times: Collection[float]) -> bool:
    """Whether a frame stays on screen for clearly longer than usual."""
    gaps = [b - a for a, b in pairwise(sorted(times))]
    return bool(gaps) and max(gaps) > 1.5 * median_low(gaps)


def _steady_rate(times: Collection[float]) -> Fraction | None:
    """The common rate nearest to the usual gap between frames, or a higher one, that keeps them all."""
    gaps = [b - a for a, b in pairwise(sorted(times))]
    usual = median_low(gaps)  # always a real gap, so the mean below has data
    estimate = 1 / mean(gap for gap in gaps if abs(gap - usual) <= usual / 4)
    nearest = min(_COMMON_RATES, key=lambda rate: abs(rate - estimate))
    return next((rate for rate in _COMMON_RATES if rate >= nearest and not _lost(times, float(rate))), None)


def lost_frames(path: str | Path, rate: float) -> int:
    """How many frames fitting the video to `rate` would lose."""
    return _lost(_frame_times(path)[1], rate)


def real_rate(path: str | Path, stated: float) -> float | None:
    """`stated`, or the rate that keeps every frame if `stated` would lose some, or None if no common rate does.

    For commands that give their output a constant rate.
    """
    times = _frame_times(path)[1]
    if not _lost(times, stated):
        return stated
    steady = _steady_rate(times)
    return float(steady) if steady else None


def _constant_rate(times: Collection[float], rate: float, source: str | Path, output: str | Path) -> Fraction | None:
    """The rate `output` needs, or None if it stores frame times. Fails if it cannot keep every frame at its time."""
    suffix = Path(output).suffix.lower()
    if suffix not in _HOLDS_GAPS:
        msg = (
            f"{suffix[1:].upper() or 'This format'} needs frames of equal length and a correct frame rate, which {source} does not have. "
            "Use MP4, MOV or MKV instead"
        )
        raise ValueError(msg)
    ticks = _OWN_TIMES.get(suffix)
    steady = None if ticks else _steady_rate(times)
    lost = _lost(times, ticks or rate)
    if lost and not steady:
        name = suffix[1:].upper() or "this format"
        msg = f"{name} would lose {lost} of {len(times)} frames of {source}, which are too unevenly spaced. Use MP4 or MOV instead"
        raise ValueError(msg)
    return steady


def require_own_times(source: str | Path, stated: float, output: str | Path) -> None:
    """Fail if `output` cannot give each frame of `source` its own time. No common rate fits the frames."""
    _constant_rate(_frame_times(source)[1], stated, source, output)


def cut_times(path: str | Path, fps: float) -> list[float]:
    """When each frame starts and the last one ends, as filters count the time.

    Empty if the frames follow each other at `fps`, so that a frame's number gives its time.
    """
    data = json.loads(run_command([
        "ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries",
        "format=start_time:frame=best_effort_timestamp_time,duration_time:frame_side_data=", "-of", "json", file_arg(path),
    ]).stdout)  # fmt: skip
    frames = data.get("frames", [])
    if fps <= 0 or not frames or any("best_effort_timestamp_time" not in frame for frame in frames):
        return []
    begin = float(data["format"].get("start_time", 0))  # FFmpeg moves this to zero
    times = [float(frame["best_effort_timestamp_time"]) - begin for frame in frames]
    # A rounded average rate, as in FLV, drifts away from evenly spaced frames.
    if all(abs(b - a - 1 / fps) <= _ROUNDING for a, b in pairwise(times)) and all(
        abs(time - times[0] - i / fps) <= 0.5 / fps for i, time in enumerate(times)
    ):
        return []
    return [*times, times[-1] + float(frames[-1].get("duration_time", 1 / fps))]


def _shown_from(path: str | Path) -> tuple[float, list[float]]:
    """When the file starts, and the time of each frame shown.

    MPG files leave out the times of many frames, which then need decoding.
    """
    times = _packets(path)[1]
    data = json.loads(run_command([
        "ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries",
        "format=start_time" + (":frame=best_effort_timestamp_time:frame_side_data=" if None in times else ""),
        "-of", "json", file_arg(path),
    ]).stdout)  # fmt: skip
    if None in times:
        times = [float(frame.get("best_effort_timestamp_time", "nan")) for frame in data.get("frames", [])]
        known = all(b > a for a, b in pairwise(times))  # false with a missing time too
    else:
        times, known = sorted(time for time in times if time is not None), True
    return float(data["format"].get("start_time", 0)), times if known else []


def _equal_frames(args: list[str], source: str | Path, output: str | Path) -> list[str]:
    """`args` with a filter that repeats held frames, if there are any. Fails if it cannot keep every frame.

    FFmpeg repeats them itself, but version 8.0 then drops about as many of the frames that follow.
    """
    begin, times = _shown_from(source)
    rate: Fraction | None = Fraction(assumed_rate(source)).limit_denominator(1001)
    lost = _lost(times, float(rate or 0))
    if lost:
        rate = _steady_rate(times)
    fits = not lost and not _has_gap(times)
    name = Path(output).suffix[1:].upper() or "This format"
    if not rate or (not fits and "passthrough" in args):
        msg = (
            f"{name} needs frames of equal length and a correct frame rate, which {source} does not have. "
            "Use MP4, MOV or MKV instead"
        )
        raise ValueError(msg)
    mpeg1 = Path(output).suffix.lower() in _MPEG1 and "libx264" not in args and "libx265" not in args
    if mpeg1 and rate > _MPEG1_MAX_RATE * (1 + NOTICEABLE):  # the average rate of a clip can be just above 60
        msg = f"{name} holds at most {_MPEG1_MAX_RATE} frames a second, and {source} has {float(rate):g}. Use MP4, MOV or MKV instead"
        raise ValueError(msg)
    if fits:
        return args
    chain = args.index("-vf") + 1
    # Counting from the first frame keeps rounded times away from the middle between two ticks.
    # Without eof_action, the filter can drop the last frame. With it, that frame can show once more.
    repeat = f"fps={rate}:start_time={times[0] - begin:.6f}:eof_action=pass"
    return [*args[:chain], f"{args[chain]},{repeat}", *args[chain + 1 :]]


def keep_frames(args: list[str], source: str | Path, output: str | Path, *, stretch: float = 1) -> list[str]:
    """The options of a re-encode, with exact frame times added only if `source` would lose frames without them.

    `stretch` is the factor by which a filter in `args` multiplies the times.
    """
    if not Path(source).is_file():
        return args
    try:
        if Path(output).suffix.lower() not in _HOLDS_GAPS:
            return _equal_frames(args, source, output)
        rates, times = _frame_times(source)
        # MPG files leave out times, which looks like gaps until the frames are decoded.
        if "-fps_mode" not in args and _has_gap(times) and _has_gap(_shown_from(source)[1]):
            args = [*args, "-fps_mode", "vfr"]  # FFmpeg repeats frames in some of these formats, and 8.0 drops others
        # Frames that fit the average are evenly spaced, so only others need a look at what FFmpeg assumes.
        if not any(_lost(times, rate) for rate in rates):
            return args
        assumed = assumed_rate(source)
        changed = {time * stretch for time in times}
        if not _lost(times, assumed) and not _lost(changed, assumed):
            return args
    except RuntimeError:
        return args  # unreadable, which the command itself will report
    steady = _constant_rate(changed, assumed, source, output)
    if steady:
        base = f"{steady.denominator}/{steady.numerator}"
    else:
        base = "demux" if stretch == 1 else f"1/{FINE_TICKS}"
    # FFmpeg before 7.1 writes MP4 at a constant rate unless told otherwise.
    mode = [] if "-fps_mode" in args else ["-fps_mode", "vfr"]
    return [*args, *mode, "-enc_time_base:v", base]
