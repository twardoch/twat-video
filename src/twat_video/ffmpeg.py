"""Small ffmpeg command boundary for twat-video.

Builders elsewhere turn values into argument lists; this module is the only place
that runs processes and guards output files.
"""
# this_file: src/twat_video/ffmpeg.py

import json
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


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
    duration: float
    fps: float
    has_video: bool
    has_audio: bool
    audio_codec: str = ""
    frames: int = 0
    audio_duration: float = 0.0  # the sound's own length, for audio sources


def run_command(command: Sequence[str], *, dry_run: bool = False) -> CommandResult:
    """Run a command, or return a dry-run result with the constructed command."""
    cmd = [str(part) for part in command]
    if dry_run:
        return CommandResult(cmd, 0, "", "", dry_run=True)
    completed = subprocess.run(  # noqa: S603
        cmd, check=False, capture_output=True, text=True, stdin=subprocess.DEVNULL
    )
    if completed.returncode != 0:
        msg = completed.stderr.strip() or f"command failed with exit code {completed.returncode}"
        raise RuntimeError(msg)
    return CommandResult(cmd, completed.returncode, completed.stdout, completed.stderr)


def check_outputs(
    outputs: Sequence[str | Path],
    inputs: Sequence[str | Path] = (),
    *,
    overwrite: bool = False,
) -> None:
    """Refuse outputs that exist (unless `overwrite`) or that would clobber an input."""
    sources = {Path(item).resolve() for item in inputs}
    for output in map(Path, outputs):
        if output.resolve() in sources:
            msg = f"output is also an input: {output}"
            raise ValueError(msg)
        if not overwrite and (output.exists() or output.is_symlink()):
            msg = f"output already exists (use --overwrite): {output}"
            raise FileExistsError(msg)


def run_ffmpeg(args: Sequence[str], *, overwrite: bool = False, dry_run: bool = False) -> CommandResult:
    """Run ffmpeg without ever prompting; `-n` unless `overwrite`."""
    head = ["ffmpeg", "-hide_banner", "-nostdin", "-y" if overwrite else "-n"]
    return run_command([*head, *args], dry_run=dry_run)


def render(
    args: Sequence[str],
    output: str | Path,
    *,
    inputs: Sequence[str | Path] = (),
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Run ffmpeg `args` writing one output file, guarding existing files."""
    target = Path(output)
    check_outputs([target], inputs, overwrite=overwrite)
    existed = target.exists()
    try:
        result = run_ffmpeg([*args, str(target)], overwrite=overwrite, dry_run=dry_run)
    except RuntimeError:
        if not existed:
            target.unlink(missing_ok=True)  # a partial file would block the rerun
        raise
    return CommandResult(result.command, result.returncode, result.stdout, result.stderr, (target,), dry_run)


def ffprobe_json(path: str | Path, *, dry_run: bool = False) -> dict[str, Any] | CommandResult:
    """Probe a media file with ffprobe and return parsed JSON metadata."""
    command = [
        "ffprobe",
        "-hide_banner",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(path),
    ]
    result = run_command(command, dry_run=dry_run)
    if dry_run:
        return result
    data = json.loads(result.stdout)
    if not isinstance(data, dict):
        msg = "ffprobe did not return a JSON object"
        raise RuntimeError(msg)  # noqa: TRY004  # a command failure, not a caller type error
    return data


def _rate(value: str) -> float:
    top, _, bottom = value.partition("/")
    return float(top) / float(bottom or 1) if float(bottom or 1) else 0.0


def parse_media_info(data: dict[str, Any]) -> MediaInfo:
    """Turn `ffprobe -show_format -show_streams` JSON into a MediaInfo."""
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    # The video stream's own length: audio often runs a little past the last frame.
    duration = float((video or {}).get("duration") or data.get("format", {}).get("duration") or 0)
    rate = _rate(video.get("avg_frame_rate", "0/1")) if video else 0.0
    width = int(video["width"]) if video else 0
    height = int(video["height"]) if video else 0
    rotation = sum(int(side.get("rotation", 0)) for side in (video or {}).get("side_data_list", []))
    if rotation % 180:  # ffmpeg autorotates on decode, so report the displayed size
        width, height = height, width
    return MediaInfo(
        width=width,
        height=height,
        duration=duration,
        fps=rate,
        frames=int((video or {}).get("nb_frames") or round(duration * rate)),
        has_video=video is not None,
        has_audio=audio is not None,
        audio_duration=float((audio or {}).get("duration") or data.get("format", {}).get("duration") or 0),
        audio_codec=(audio or {}).get("codec_name", ""),
    )


def media_info(path: str | Path) -> MediaInfo:
    """Probe `path`; needed only where geometry or timing depends on the source."""
    if not Path(path).is_file():
        msg = f"input file not found: {path}"
        raise FileNotFoundError(msg)
    data = ffprobe_json(path)
    assert isinstance(data, dict)  # noqa: S101  # not a dry run
    return parse_media_info(data)
