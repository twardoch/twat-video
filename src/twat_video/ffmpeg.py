"""FFmpeg commands, media metadata and verified file output."""
# this_file: src/twat_video/ffmpeg.py

import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from twat.common.files import atomic_output, check_output

EVEN_SIZE = "pad=ceil(iw/2)*2:ceil(ih/2)*2"


def file_arg(path: str | Path) -> str:
    """Keep local paths such as -clip.mp4 and 12:30.mp4 literal."""
    return str(path) if Path(path).is_absolute() else f"file:{path}"


@dataclass(frozen=True)
class CommandResult:
    """Result from a completed (or dry-run) subprocess command."""

    command: list[str]
    returncode: int
    stdout: str
    stderr: str
    outputs: tuple[Path, ...] = ()
    dry_run: bool = False


@dataclass(frozen=True)
class MediaInfo:
    """The stream facts the command builders need."""

    width: int
    height: int
    duration: float | None  # video stream only, never the container
    fps: float
    has_video: bool
    has_audio: bool
    audio_codec: str = ""
    video_codec: str = ""
    frames: int = 0
    audio_duration: float = 0.0  # the sound's own length, for audio sources

    def require_duration(self) -> float:
        """Return a usable picture duration or fail before computing with it."""
        if self.duration is None or self.duration <= 0:
            msg = "cannot determine video stream duration"
            raise RuntimeError(msg)
        return self.duration


def skipped(note: str) -> CommandResult:
    """A result without outputs that says why nothing was written."""
    return CommandResult([], 0, "", note)


def run_command(command: Sequence[str], *, dry_run: bool = False) -> CommandResult:
    """Run a command, or return a dry-run result with the constructed command."""
    cmd = [str(part) for part in command]
    if dry_run:
        return CommandResult(cmd, 0, "", "", dry_run=True)
    completed = subprocess.run(  # noqa: S603
        # FFmpeg writes UTF-8 everywhere, while Python expects the system encoding on Windows.
        cmd,
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
    )
    if completed.returncode != 0:
        msg = completed.stderr.strip() or f"command failed with exit code {completed.returncode}"
        if "No match for section 'frame_side_data'" in msg or "Unrecognized option 'fps_mode'" in msg:
            msg = f"FFmpeg and ffprobe 6.1 or newer are required. {msg}"
        raise RuntimeError(msg)
    return CommandResult(cmd, completed.returncode, completed.stdout, completed.stderr)


def run_ffmpeg(args: Sequence[str], *, overwrite: bool = False, dry_run: bool = False) -> CommandResult:
    """Run ffmpeg without ever prompting; `-n` unless `overwrite`."""
    head = ["ffmpeg", "-hide_banner", "-nostdin", "-y" if overwrite else "-n"]
    return run_command([*head, *args], dry_run=dry_run)


def render(
    args: Sequence[str],
    output: str | Path,
    *,
    inputs: Sequence[str | Path] = (),
    expected_frames: int | None = None,
    accept: Callable[[Path], None] | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Run ffmpeg `args` writing one output file, guarding existing files.

    `accept` sees the finished file before it is published and raises to discard it.
    """
    target = Path(output)
    args = [file_arg(arg) if i and args[i - 1] == "-i" else arg for i, arg in enumerate(args)]
    if dry_run:
        check_output(target, inputs, overwrite=overwrite)
        result = run_ffmpeg([*args, file_arg(target)], overwrite=overwrite, dry_run=True)
    else:
        with atomic_output(target, inputs=inputs, overwrite=overwrite) as temp:
            result = run_ffmpeg([*args, file_arg(temp)], overwrite=True)
            if not temp.stat().st_size:
                msg = f"no output written to {target}"
                raise RuntimeError(msg)
            if expected_frames is not None and (written := count_frames(temp)) != expected_frames:
                msg = f"output has {written} frames, expected {expected_frames}: {target}"
                raise RuntimeError(msg)
            if accept is not None:
                accept(temp)
    return replace(result, command=[*result.command[:-1], file_arg(target)], outputs=(target,))


def ffprobe_json(
    path: str | Path, *, dry_run: bool = False, first_frame: bool = False
) -> dict[str, Any] | CommandResult:
    """Probe a media file with ffprobe and return parsed JSON metadata."""
    command = ["ffprobe", "-hide_banner", "-v", "error", "-show_format", "-show_streams", "-of", "json", file_arg(path)]
    if first_frame:
        command[-1:-1] = ["-read_intervals", "%+#1", "-show_entries", "frame=stream_index:frame_side_data"]
    result = run_command(command, dry_run=dry_run)
    if dry_run:
        return result
    data = json.loads(result.stdout)
    if not isinstance(data, dict):
        msg = "ffprobe did not return a JSON object"
        raise RuntimeError(msg)  # noqa: TRY004  # a command failure, not a caller type error
    return data


def count_frames(path: str | Path) -> int:
    """Count decoded video frames, independent of audio and container metadata."""
    result = run_command([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
        "-show_entries", "stream=nb_read_frames", "-of", "default=nw=1:nk=1", file_arg(path),
    ])  # fmt: skip
    count = result.stdout.partition("\n")[0].strip()  # TS can repeat the stream under its program
    return 0 if count in {"", "N/A"} else int(count)


def has_one_frame(path: str | Path) -> bool:
    """Whether the video holds a single frame, without reading the rest of a longer one."""
    listing = run_command([
        "ffprobe", "-v", "error", "-select_streams", "V:0", "-read_intervals", "%+#2",
        "-show_entries", "packet=size", "-of", "compact=p=0", file_arg(path),
    ]).stdout  # fmt: skip
    return listing.count("size=") == 1


def rate_drops_frames(path: str | Path) -> bool:
    """Whether FFmpeg would drop frames that share a tick of the frame rate it assumes.

    An MKV copied from another file can carry its average rate, which a held frame lowers.
    """
    data = json.loads(run_command([
        "ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries",
        "stream=r_frame_rate:packet=pts_time,flags", "-of", "json", file_arg(path),
    ]).stdout)  # fmt: skip
    streams, packets = data.get("streams", []), data.get("packets", [])
    rate = _rate(streams[0].get("r_frame_rate", "0/1")) if streams else 0.0
    times = {float(p["pts_time"]) for p in packets if "pts_time" in p and "D" not in p.get("flags", "")}
    # Counting from the first frame keeps rounded times away from the middle between two ticks.
    first = min(times, default=0.0)
    return bool(rate) and len({round((time - first) * rate) for time in times}) < len(times)


def _rate(value: str) -> float:
    top, _, bottom = value.partition("/")
    return float(top) / float(bottom or 1) if float(bottom or 1) else 0.0


def stream_duration(stream: dict[str, Any] | None, data: dict[str, Any]) -> float | None:
    """Reject the container duration ffprobe can infer for short Matroska tracks."""
    duration = (stream or {}).get("duration")
    if duration is None or duration in {"N/A", ""}:
        return None
    container = data.get("format", {})
    if (
        "matroska" in container.get("format_name", "")
        and duration == container.get("duration")
        and len(data["streams"]) > 1
    ):
        return None
    seconds = float(duration)
    return seconds if seconds > 0 else None


def parse_media_info(data: dict[str, Any]) -> MediaInfo:
    """Turn `ffprobe -show_format -show_streams` JSON into a MediaInfo."""
    streams = data.get("streams", [])
    pictures = [s for s in streams if s.get("codec_type") == "video"]
    # Cover art is a video stream too. FFmpeg calls the others `V`.
    video = next((s for s in pictures if not s.get("disposition", {}).get("attached_pic")), next(iter(pictures), None))
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    rate = _rate(video.get("avg_frame_rate", "0/1")) if video else 0.0
    declared = (video or {}).get("nb_frames")
    frames = int(declared) if declared and declared != "N/A" else 0
    width = int(video["width"]) if video else 0
    height = int(video["height"]) if video else 0
    rotation = sum(int(side.get("rotation", 0)) for side in (video or {}).get("side_data_list", []))
    if rotation % 180:  # ffmpeg autorotates on decode, so report the displayed size
        width, height = height, width
    return MediaInfo(
        width=width,
        height=height,
        duration=stream_duration(video, data),
        fps=rate,
        frames=frames,
        has_video=video is not None,
        has_audio=audio is not None,
        audio_duration=stream_duration(audio, data) or 0.0,
        audio_codec=(audio or {}).get("codec_name", ""),
        video_codec=(video or {}).get("codec_name", ""),
    )


def _display_span(path: str | Path, fps: float, stream: str = "V:0") -> tuple[int, float | None]:
    """Count displayed frames and time their span, including variable-rate gaps."""
    result = run_command([
        "ffprobe", "-v", "error", "-select_streams", stream, "-show_entries",
        "frame=best_effort_timestamp_time,duration_time,pkt_duration_time:frame_side_data=",
        "-of", "json", file_arg(path),
    ])  # fmt: skip
    frames = json.loads(result.stdout).get("frames", [])
    if not frames:
        return 0, None
    first = frames[0].get("best_effort_timestamp_time")
    last = frames[-1].get("best_effort_timestamp_time")
    if not first or not last or "N/A" in (first, last):
        return len(frames), len(frames) / fps if fps else None
    length = frames[-1].get("duration_time")
    if not length or length == "N/A":
        length = frames[-1].get("pkt_duration_time")
    tail = float(length) if length and length != "N/A" else 0
    if not tail and fps:
        tail = 1 / fps
    return len(frames), float(last) - float(first) + tail if tail else None


def media_info(
    path: str | Path, *, exact: bool = False, need_duration: bool = False, need_audio_duration: bool = False
) -> MediaInfo:
    """Decode only for exact frame counts or missing requested stream durations."""
    if not Path(path).is_file():
        msg = f"input file not found: {path}"
        raise FileNotFoundError(msg)
    data = ffprobe_json(path)
    assert isinstance(data, dict)  # noqa: S101  # not a dry run
    info = parse_media_info(data)
    if info.has_video and (exact or (need_duration and info.duration is None)):
        frames, duration = _display_span(path, info.fps)
        info = replace(info, frames=frames, duration=duration)
    if need_audio_duration and info.has_audio and not info.audio_duration:
        _, duration = _display_span(path, 0, "a:0")
        info = replace(info, audio_duration=duration or 0.0)
    return info
