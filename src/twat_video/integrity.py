"""Measure what a media file really holds, whatever its header says."""
# this_file: src/twat_video/integrity.py

import math
import re
from dataclasses import dataclass
from pathlib import Path

from twat_video.ffmpeg import ffprobe_json, file_arg, run_command, run_ffmpeg

WINDOW = 0.25  # seconds of sound per level
_RATE = 48000
_SILENCE = -50.0  # dB; quieter sound counts as silence
_TOLERANCE = 0.5  # seconds, whatever the length of the video
_MISSING = 1.0  # seconds a file may fall short of its declared length

Span = tuple[float, float]


@dataclass(frozen=True)
class Spans:
    """Start and end of the packets in the first video track, the first audio track and the whole file."""

    video: Span | None
    audio: Span | None
    whole: Span | None
    declared: float | None  # the container's own length


def same_length(before: float | None, after: float | None) -> bool:
    """Whether both lengths are known and at most half a second apart."""
    return bool(before and after) and abs((before or 0) - (after or 0)) <= _TOLERANCE


def spans(path: str | Path) -> Spans:
    """Read every packet, without decoding, to time each track."""
    data = ffprobe_json(path)
    assert isinstance(data, dict)  # noqa: S101  # not a dry run
    listing = run_command([
        "ffprobe", "-v", "error", "-show_entries", "packet=stream_index,pts_time,duration_time",
        "-of", "compact=p=0", file_arg(path),
    ]).stdout  # fmt: skip
    found: dict[int, Span] = {}
    for line in listing.splitlines():
        fields = dict(part.split("=", 1) for part in line.split("|") if "=" in part)
        try:
            index, start = int(fields["stream_index"]), float(fields["pts_time"])
        except (KeyError, ValueError):
            continue  # a packet without a time
        length = fields.get("duration_time", "N/A")
        end = start + (float(length) if length != "N/A" else 0)
        first, last = found.get(index, (start, end))
        found[index] = min(first, start), max(last, end)

    def track(kind: str) -> Span | None:
        for stream in data.get("streams", []):
            if stream.get("codec_type") == kind and not stream.get("disposition", {}).get("attached_pic"):
                return found.get(stream["index"])
        return None

    declared = data.get("format", {}).get("duration")
    whole = (min(s for s, _ in found.values()), max(e for _, e in found.values())) if found else None
    return Spans(track("video"), track("audio"), whole, float(declared) if declared not in {None, "N/A"} else None)


def check_intact(path: str | Path) -> None:
    """Raise RuntimeError if decoding reports errors or the file ends well before its declared length."""
    result = run_ffmpeg([
        "-v", "error", "-i", file_arg(path), "-map", "0:V:0", "-map", "0:a:0?",
        "-fps_mode", "passthrough", "-f", "null", "-",
    ])  # fmt: skip
    if result.stderr.strip():
        msg = f"{path} is damaged: {result.stderr.strip().splitlines()[0]}"
        raise RuntimeError(msg)
    span = spans(path)
    length = span.whole[1] - span.whole[0] if span.whole else 0
    if span.declared and length < span.declared - _MISSING:
        msg = f"{path} holds {length:.1f}s but declares {span.declared:.1f}s"
        raise RuntimeError(msg)


def sound_levels(path: str | Path) -> list[float]:
    """The decoded level in dB of each quarter second of the first audio track."""
    size = int(_RATE * WINDOW)
    chain = (
        f"aresample={_RATE}:async=1,asetnsamples=n={size}:p=0,"
        "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
        "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-"
    )
    result = run_ffmpeg(["-v", "error", "-i", file_arg(path), "-map", "0:a:0", "-af", chain, "-f", "null", "-"])
    levels = [float(value) for value in re.findall(r"RMS_level=(\S+)", result.stdout)]
    return [max(_SILENCE, level) if math.isfinite(level) else _SILENCE for level in levels]


def unfinished_reason(source: Path, output: Path, codec: str, *, audio: bool = True) -> str:
    """Why `output` is not a finished encode of `source`, or an empty string.

    Checks the codec, the real length of picture and sound from every packet in both
    files, and that the last two seconds of `output` decode without errors.
    """
    data = ffprobe_json(output)
    assert isinstance(data, dict)  # noqa: S101  # not a dry run
    if not any(s.get("codec_name") == codec for s in data.get("streams", []) if s.get("codec_type") == "video"):
        return f"is not {codec}"
    before, after = spans(source), spans(output)
    pairs = {"picture": (before.video, after.video)}
    if audio and before.audio:
        pairs["sound"] = (before.audio, after.audio)
    for name, (old, new) in pairs.items():
        if not old or not new or not same_length(old[1] - old[0], new[1] - new[0]):
            return f"has a different length of {name}"
    tail = ["-sseof", "-2"] if after.whole and after.whole[1] - after.whole[0] > 2 else []  # noqa: PLR2004
    args = ["-v", "error", *tail, "-i", file_arg(output), "-map", "0:V:0", "-map", "0:a:0?", "-f", "null", "-"]
    return "ends in damaged data" if run_ffmpeg(args).stderr.strip() else ""
