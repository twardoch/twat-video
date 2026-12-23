"""Measure what a media file really holds, whatever its header says."""
# this_file: src/twat_video/integrity.py

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from twat_video.ffmpeg import ffprobe_json, file_arg, run_command, run_ffmpeg, stream_duration

WINDOW = 0.25  # seconds of sound per level
_RATE = 48000
_SILENCE = -50.0  # dB; quieter sound counts as silence
_TOLERANCE = 0.5  # seconds, whatever the length of the video
_LOW_PASS = ",".join(["lowpass=f=10000"] * 3)  # Hz; codecs drop the highest frequencies
_MISSING = 1.0  # seconds a file may fall short of its declared length

Span = tuple[float, float]


@dataclass(frozen=True)
class Track:
    """What the header declares about one track, to compare with its packets."""

    declared: float | None = None  # seconds
    expected: int | None = None  # packets
    packets: int = 0
    held: float = 0.0  # seconds from the last hidden packet before the cut to the first one shown


@dataclass(frozen=True)
class Spans:
    """Start and end of the packets in the first video track, the first audio track and the whole file."""

    video: Span | None
    audio: Span | None
    whole: Span | None
    declared: float | None  # the container's own length
    picture: Track | None = None  # only for formats with an index of packets, which is what a cut file can keep
    sound: Track | None = None


def same_length(before: float | None, after: float | None) -> bool:
    """Whether both lengths are known and at most half a second apart."""
    return bool(before and after) and abs((before or 0) - (after or 0)) <= _TOLERANCE


def spans(path: str | Path) -> Spans:
    """Read every packet, without decoding, to time each track.

    Cut clips and AAC keep packets before time 0 that players decode but never show. They do not count.
    """
    data = ffprobe_json(path)
    assert isinstance(data, dict)  # noqa: S101  # not a dry run
    listing = run_command([
        "ffprobe", "-v", "error", "-show_entries", "packet=stream_index,pts_time,dts_time,duration_time,flags",
        "-of", "compact=p=0", file_arg(path),
    ]).stdout  # fmt: skip
    found: dict[int, Span] = {}
    hidden: list[tuple[int, float]] = []
    counts: Counter[int] = Counter()
    for line in listing.splitlines():
        fields = dict(part.split("=", 1) for part in line.split("|") if "=" in part)
        try:
            index = int(fields["stream_index"])
            counts[index] += 1
            # AVI has no presentation times.
            start = float(fields["dts_time"] if fields["pts_time"] == "N/A" else fields["pts_time"])
        except (KeyError, ValueError):
            continue  # a packet without a time
        if start < 0 or "D" in fields.get("flags", ""):
            hidden.append((index, start))
            continue
        length = fields.get("duration_time", "N/A")
        end = start + (float(length) if length != "N/A" else 0)
        first, last = found.get(index, (start, end))
        found[index] = min(first, start), max(last, end)

    def main_stream(kind: str) -> dict[str, Any] | None:
        streams: list[dict[str, Any]] = data.get("streams", [])
        for stream in streams:
            if stream.get("codec_type") == kind and not stream.get("disposition", {}).get("attached_pic"):
                return stream
        return None

    def track(stream: dict[str, Any] | None) -> Track | None:
        if stream is None or "mp4" not in data["format"].get("format_name", ""):
            return None
        index, expected = stream["index"], stream.get("nb_frames")
        shown = found.get(index, (0.0, 0.0))[0]
        # FFmpeg 6.1 and 7.0 give a held packet the length of an ordinary one, so measure the gap after it.
        before = max((start for i, start in hidden if i == index and start < shown), default=shown)
        return Track(stream_duration(stream, data), int(expected) if expected else None, counts[index], shown - before)

    video, audio = main_stream("video"), main_stream("audio")
    declared = data.get("format", {}).get("duration")
    whole = (min(s for s, _ in found.values()), max(e for _, e in found.values())) if found else None
    total = float(declared) if declared not in {None, "N/A"} else None
    shown = [found.get(stream["index"]) if stream else None for stream in (video, audio)]
    return Spans(shown[0], shown[1], whole, total, track(video), track(audio))


def _missing_part(span: Span | None, declared: float | None, held: float = 0.0) -> str:
    """How much shorter the packets are than declared, or an empty string."""
    length = span[1] - span[0] if span else 0.0
    if not declared or length + held >= declared - _MISSING:
        return ""
    return f"holds {length:.1f}s{{}} but declares {declared:.1f}s"


def _loss(found: Spans) -> str:
    """What the end of the file lacks, or an empty string.

    A clip cut inside a held frame declares the rest of that frame, which starts in a hidden packet, so its
    picture seems too short. Only a complete index of packets tells that from a missing end.
    """
    picture, sound = found.picture or Track(), found.sound or Track()
    if loss := _missing_part(found.audio, sound.declared):
        return loss.format(" of sound")
    held = 0.0
    if loss := _missing_part(found.video, picture.declared):
        if _missing_part(found.video, picture.declared, picture.held):
            return loss.format(" of picture")
        if picture.expected is None:
            return f"starts inside a held frame, so FFmpeg cannot tell if its end is missing. It {loss.format('')}"
        if picture.packets < picture.expected:
            return f"holds {picture.packets} of {picture.expected} declared frames"
        held = picture.held
    return _missing_part(found.whole, found.declared, held).format("")


def check_intact(path: str | Path) -> None:
    """Raise RuntimeError if decoding reports errors or the file ends well before its declared length."""
    result = run_ffmpeg([
        "-v", "repeat+error", "-i", file_arg(path), "-map", "0:V:0", "-map", "0:a:0?",
        "-fps_mode", "passthrough", "-f", "null", "-",
    ])  # fmt: skip
    # AVI timestamps can repeat, which only the discarded output minds.
    problems = [line for line in result.stderr.splitlines() if line.strip() and "monotonically" not in line]
    if problems:
        msg = f"{path} is damaged: {problems[0]}"
        raise RuntimeError(msg)
    if loss := _loss(spans(path)):
        msg = f"{path} {loss}"
        raise RuntimeError(msg)


def picture_times(path: str | Path) -> tuple[int, Span | None]:
    """Count and time the frames that FFmpeg decodes, which leaves out hidden ones."""
    result = run_ffmpeg([
        "-nostats", "-i", file_arg(path), "-map", "0:V:0", "-vf", "showinfo=checksum=0",
        "-fps_mode", "passthrough", "-f", "null", "-",
    ])  # fmt: skip
    frames = re.findall(r" n: *\d+ pts: *\S+ pts_time:(\S+) +duration: *\S+ duration_time:(\S+)", result.stderr)
    try:
        return len(frames), (float(frames[0][0]), float(frames[-1][0]) + float(frames[-1][1]))
    except (IndexError, ValueError):
        return len(frames), None  # raw video has no times


def sound_levels(path: str | Path, *, low_pass: bool = True) -> tuple[float | None, list[float]]:
    """Start of the first audio track, and its decoded level in dB for each quarter second."""
    size = int(_RATE * WINDOW)
    chain = (
        f"aresample={_RATE}:async=1,{_LOW_PASS + ',' if low_pass else ''}asetnsamples=n={size}:p=0,"
        "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
        "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-"
    )
    result = run_ffmpeg(["-v", "error", "-i", file_arg(path), "-map", "0:a:0", "-af", chain, "-f", "null", "-"])
    levels = [float(value) for value in re.findall(r"RMS_level=(\S+)", result.stdout)]
    start = re.search(r"pts_time:([-\d.]+)", result.stdout)
    return (
        float(start[1]) if start else None,
        [max(_SILENCE, level) if math.isfinite(level) else _SILENCE for level in levels],
    )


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
