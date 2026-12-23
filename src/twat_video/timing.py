"""Frame rate, trimming and reversal."""
# this_file: src/twat_video/timing.py

import tempfile
from pathlib import Path

from twat_video.ffmpeg import (
    CommandResult,
    check_outputs,
    ffprobe_json,
    media_info,
    render,
    run_ffmpeg,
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
        args = ["-i", str(input_path), "-filter:v", f"fps={fps:g}"]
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


def reverse_args(input_path: str | Path, *, audio: bool) -> list[str]:
    """Arguments that reverse one (short) clip; ffmpeg buffers all of its frames."""
    graph = "[0:v]reverse[v];[0:a]areverse[a]" if audio else "[0:v]reverse[v]"
    args = ["-i", str(input_path), "-filter_complex", graph, "-map", "[v]"]
    return [*args, "-map", "[a]"] if audio else args


def reverse_video(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    no_audio: bool = False,
    chunk: float | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult | list[CommandResult]:
    """Play a video backwards.

    For long videos give `chunk` (seconds): the video is cut at keyframes, the
    pieces are reversed one by one and joined, which bounds memory use (no audio).
    """
    output = Path(output_path or default_output(input_path, "-rev"))
    exists = Path(input_path).is_file()
    audio = not no_audio and (not exists or media_info(input_path).has_audio)
    if chunk is None:
        return render(
            reverse_args(input_path, audio=audio), output,
            inputs=[input_path], overwrite=overwrite, dry_run=dry_run,
        )  # fmt: skip
    if chunk <= 0:
        msg = f"chunk must be positive, got {chunk}"
        raise ValueError(msg)
    check_outputs([output], [input_path], overwrite=overwrite)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        cut = run_ffmpeg(
            [
                "-i", str(input_path), "-map", "0:v:0", "-c", "copy", "-f", "segment",
                "-segment_time", f"{chunk:g}", "-reset_timestamps", "1",
                str(work / "part_%05d.mp4"),
            ],
            dry_run=dry_run,
        )  # fmt: skip
        if dry_run:
            return [cut]
        parts = []
        for index, segment in enumerate(sorted(work.glob("part_*.mp4"))):
            target = work / f"rev_{index:05d}.mp4"
            render(reverse_args(segment, audio=False), target)
            parts.append(target)
        listing = work / "list.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for p in reversed(parts)))
        return render(
            ["-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy"],
            output, inputs=[input_path], overwrite=overwrite,
        )  # fmt: skip


def count_frames(path: str | Path) -> int:
    """Number of video packets (one per frame) in the first video stream."""
    data = ffprobe_json(path)
    assert isinstance(data, dict)  # noqa: S101  # not a dry run
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    return int(video.get("nb_frames") or 0)


def shorten(
    input_path: str | Path,
    frames: int,
    output_path: str | Path | None = None,
    *,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Keep the first `frames` frames, without re-encoding."""
    if frames <= 0:
        msg = f"frames must be positive, got {frames}"
        raise ValueError(msg)
    output = output_path or default_output(input_path, f"-{frames}f")
    args = ["-i", str(input_path), "-frames:v", str(frames), "-c", "copy"]
    result = render(args, output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run)
    if not dry_run and (written := count_frames(output)) not in (frames, 0):
        msg = f"output has {written} frames, expected {frames}: {output}"
        raise RuntimeError(msg)
    return result
