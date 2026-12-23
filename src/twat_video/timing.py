"""Frame rate, trimming and reversal."""
# this_file: src/twat_video/timing.py

import tempfile
import warnings
from itertools import pairwise
from pathlib import Path

from twat.common.files import check_output

from twat_video import ffmpeg
from twat_video.color import VideoColor, color_info
from twat_video.ffmpeg import EVEN_SIZE, CommandResult, count_frames, media_info, render  # noqa: F401  # re-export count_frames
from twat_video.rates import keep_frames
from twat_video.transform import default_output


def change_fps(
    input_path: str | Path,
    output_path: str | Path | None = None,
    fps: float = 60,
    *,
    retime: bool = False,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Change the frame rate.

    By default frames are duplicated or dropped and the duration stays. With
    `retime` every frame is kept without re-encoding, so speed changes and audio
    is dropped.
    """
    if fps <= 0:
        msg = f"fps must be positive, got {fps}"
        raise ValueError(msg)
    output = output_path or default_output(input_path, f"-{fps:g}fps")
    if retime:
        source = media_info(input_path).fps
        args = [
            "-itsscale", f"{source / fps:.8g}", "-i", str(input_path),
            "-map", "0:v:0", "-c:v", "copy",
        ]  # fmt: skip
    else:
        args = ["-i", str(input_path), "-filter:v", f"fps={fps:g},{EVEN_SIZE}"]
    return render(args, output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run)


def split_segment(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    start: float,
    duration: float,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Extract one time segment without re-encoding."""
    output = output_path or default_output(input_path, f"_{start:g}s")
    args = [
        "-ss", f"{start:g}", "-i", str(input_path), "-t", f"{duration:g}", "-c", "copy",
    ]  # fmt: skip
    return render(args, output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run)


def _timeline(source: Path, fps: float) -> tuple[int, bool]:
    """Count decoded pictures and allow millisecond rounding in MKV and FLV."""
    data = ffmpeg.run_command([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "frame=pts_time:frame_side_data=", "-of", "default=nw=1:nk=1", ffmpeg.file_arg(source),
    ])  # fmt: skip
    pts = data.stdout.splitlines()
    if fps <= 0 or "N/A" in pts:
        return len(pts), False
    tolerance = 0.001001
    regular = all(b > a and abs(b - a - 1 / fps) <= tolerance for a, b in pairwise(map(float, pts)))
    return len(pts), regular


def _reverse_filter(ext: str, color: VideoColor) -> list[str]:
    signal = "" if ext == ".gif" else color.frame_filter
    args = ["-map", "0:v:0", "-vf", f"reverse,{EVEN_SIZE}{signal}", "-fps_mode", "passthrough"]
    if ext == ".gif":
        return args
    encoder = ["-c:v", "libvpx-vp9"] if ext == ".webm" else [
        "-c:v", "libx264", "-preset", "fast",
        "-tune", "film", *color.x264_args("aq-mode=3:aq-strength=0.8:deblock=-1,-1"),
        "-g", "24", "-keyint_min", "12", "-bf", "3", "-b_strategy", "2", "-refs", "4",
    ]  # fmt: skip
    return [*args, *encoder, "-crf", "8", "-pix_fmt", "yuv420p", *color.tags]


def reverse_video(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    no_audio: bool = False,
    chunk: float = 10,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult | list[CommandResult]:
    """Reverse picture in frame chunks and the complete audio track independently."""
    if chunk <= 0:
        msg = f"chunk must be positive, got {chunk}"
        raise ValueError(msg)
    output = Path(output_path or default_output(input_path, "-rev"))
    check_output(output, [input_path], overwrite=overwrite)
    source, ext = Path(input_path), output.suffix.lower()
    info, color = (None, VideoColor()) if dry_run and not source.is_file() else color_info(source)
    total, regular = _timeline(source, info.fps) if info else (0, True)
    step = max(1, int(chunk * info.fps)) if info else 1
    video = keep_frames(_reverse_filter(ext, color), source, output)
    audio = not no_audio and ext != ".gif" and (info is None or info.has_audio)
    if not regular or ".gif" in {source.suffix.lower(), ext}:
        warnings.warn("Reversing in one pass, the entire video must fit in memory", RuntimeWarning, stacklevel=2)
        step = total
    if total <= step:
        args = [*color.hdr, "-i", str(source), *video]
        if audio:
            args += ["-map", "0:a:0?", "-af", "areverse"]
        return render(args, output, inputs=[source], expected_frames=total, overwrite=overwrite, dry_run=dry_run)

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        # One decode, with a lossless keyframe at every possible segment boundary.
        cuts = range(step, total, step)
        pieces = work / "%d.nut"
        split = ffmpeg.run_ffmpeg([
            "-i", ffmpeg.file_arg(source), "-map", "0:v:0", *keep_frames(["-fps_mode", "passthrough"], source, pieces),
            "-c:v", "ffv1", "-g", "1", "-f", "segment", "-segment_frames", ",".join(map(str, cuts)),
            "-reset_timestamps", "1", str(pieces),
        ], dry_run=dry_run)  # fmt: skip
        listing = work / "list.txt"
        suffix = ".webm" if ext == ".webm" else ".mp4"
        parts = [work / f"{i}{suffix}" for i in range(len(cuts), -1, -1)]
        preview = [split]
        for part in parts:
            args = [*color.hdr, *color.tags, "-i", str(part.with_suffix(".nut")), *video]
            result = render(args, part, dry_run=dry_run)
            if dry_run:
                preview.append(result)
        if not dry_run:
            listing.write_text("".join(f"file '{part.name}'\n" for part in parts))
        args = ["-f", "concat", "-i", str(listing)]
        if audio:
            args += ["-i", str(source), "-map", "0:v:0", "-map", "1:a:0", "-af", "areverse"]
            args += ["-c:a", "libopus" if ext == ".webm" else "aac"]
        args += ["-c:v", "copy"]
        final = render(args, output, inputs=[source], overwrite=overwrite, expected_frames=total, dry_run=dry_run)
        return [*preview, final] if dry_run else final


def shorten(
    input_path: str | Path,
    frames: int,
    output_path: str | Path | None = None,
    *,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Re-encode the first `frames` displayed frames and verify the decoded count."""
    if frames <= 0:
        msg = f"frames must be positive, got {frames}"
        raise ValueError(msg)
    output = output_path or default_output(input_path, f"-{frames}f")
    args = [
        "-i", str(input_path), "-vf", EVEN_SIZE, "-frames:v", str(frames),
        "-fps_mode", "passthrough", "-crf", "18", "-c:a", "libopus" if Path(output).suffix.lower() == ".webm" else "copy",
    ]  # fmt: skip
    args = keep_frames(args, input_path, output)
    return render(args, output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run, expected_frames=frames)
