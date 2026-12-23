"""Frame rate, trimming and reversal."""
# this_file: src/twat_video/timing.py

import tempfile
from pathlib import Path

from twat_video.ffmpeg import (
    EVEN_SIZE,
    CommandResult,
    check_outputs,
    count_frames,  # noqa: F401  # re-export for existing callers
    media_info,
    render,
)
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


def reverse_args(input_path: str | Path, *, audio: bool, webm: bool = False) -> list[str]:
    """Arguments that reverse one (short) clip; ffmpeg buffers all of its frames."""
    encoder = ["-c:v", "libvpx-vp9"] if webm else [
        "-c:v", "libx264", "-preset", "fast",
        "-tune", "film", "-x264-params", "aq-mode=3:aq-strength=0.8:deblock=-1,-1",
        "-g", "24", "-keyint_min", "12", "-bf", "3", "-b_strategy", "2", "-refs", "4",
    ]  # fmt: skip
    args = [
        "-i", str(input_path), "-map", "0:v:0", "-vf", f"reverse,{EVEN_SIZE}",
        "-fps_mode", "passthrough", *encoder, "-crf", "8", "-pix_fmt", "yuv420p",
    ]  # fmt: skip
    return [*args, "-map", "0:a:0?", "-af", "areverse"] if audio else args


def reverse_video(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    no_audio: bool = False,
    chunk: float = 10,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult | list[CommandResult]:
    """Reverse video and audio in chunks of up to `chunk` seconds to limit memory."""
    if chunk <= 0:
        msg = f"chunk must be positive, got {chunk}"
        raise ValueError(msg)
    output = Path(output_path or default_output(input_path, "-rev"))
    check_outputs([output], [input_path], overwrite=overwrite)
    info = media_info(input_path) if Path(input_path).is_file() else None
    audio = not no_audio and (info is None or info.has_audio)
    webm = output.suffix.lower() == ".webm"
    args = reverse_args(input_path, audio=audio, webm=webm)
    if info is None or info.duration <= chunk:
        return render(args, output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run)
    if info.fps <= 0 or info.frames <= 0:
        msg = f"cannot determine frame rate or count for {input_path}"
        raise ValueError(msg)
    # Fractional-frame seeks can decode the boundary frame twice.
    step = max(1, int(chunk * info.fps))
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        parts = []
        # PCM avoids introducing AAC encoder delay at each join.
        if audio:
            args += ["-c:a", "pcm_s16le"]
        for index in reversed(range(0, info.frames, step)):
            target = work / f"rev_{index:05d}.mkv"
            cut = ["-ss", f"{index / info.fps:.9f}", "-t", f"{step / info.fps:.9f}", *args]
            result = render(cut, target, dry_run=dry_run)
            if dry_run:
                return [result]
            parts.append(target)
        listing = work / "list.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for p in parts))
        return render(
            ["-f", "concat", "-safe", "0", "-i", str(listing), "-c:v", "copy", "-c:a", "libopus" if webm else "aac"],
            output, inputs=[input_path], overwrite=overwrite,
        )  # fmt: skip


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
    return render(args, output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run, expected_frames=frames)
