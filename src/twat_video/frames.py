"""Video to stills and stills to video."""
# this_file: src/twat_video/frames.py

import glob
from pathlib import Path

from twat_video.ffmpeg import EVEN_SIZE, CommandResult, check_outputs, media_info, render


def images_to_video(
    input_dir: str | Path,
    output_path: str | Path | None = None,
    *,
    fps: float = 30,
    crf: int = 23,
    pattern: str = "*.png",
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Turn the images of a folder, in name order, into an H.264 video."""
    folder = Path(input_dir)
    images = list(folder.glob(pattern))
    if not images:
        msg = f"no {pattern} images in {folder}"
        raise FileNotFoundError(msg)
    output = output_path or Path(f"{folder}.mp4")
    image_glob = Path(glob.escape(str(folder.absolute()))) / pattern
    args = [
        "-framerate", f"{fps:g}", "-pattern_type", "glob", "-i", str(image_glob),
        "-vf", EVEN_SIZE, "-c:v", "libx264", "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
    ]  # fmt: skip
    return render(args, output, inputs=images, overwrite=overwrite, dry_run=dry_run)


def _still(
    input_path: str | Path,
    output: Path,
    seek: list[str],
    select: str | None,
    *,
    overwrite: bool,
    dry_run: bool,
) -> CommandResult:
    args = [*seek, "-i", str(input_path), "-map", "0:v:0"]
    if select:
        args += ["-vf", select]
    args += ["-fps_mode", "passthrough", "-frames:v", "1", "-update", "1", "-q:v", "2"]
    return render(args, output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run)


def extract_frame(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    frame: int = 0,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Save frame number `frame` (from 0) as an image, JPEG by default."""
    if frame < 0:
        msg = f"frame must not be negative, got {frame}"
        raise ValueError(msg)
    source = Path(input_path)
    output = Path(output_path or source.with_name(f"{source.stem}-{frame}.jpg"))
    return _still(
        source, output, [], f"select=eq(n\\,{frame})",
        overwrite=overwrite, dry_run=dry_run,
    )  # fmt: skip


def first_last_frames(
    input_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    ext: str = "png",
    overwrite: bool = False,
    dry_run: bool = False,
) -> list[CommandResult]:
    """Save `<stem>-0.<ext>` and `<stem>-n.<ext>`: the first and last frames."""
    source = Path(input_path)
    folder = Path(output_dir) if output_dir else source.parent
    first, last = (folder / f"{source.stem}-{tag}.{ext}" for tag in ("0", "n"))
    check_outputs([first, last], [source], overwrite=overwrite)
    last_index = media_info(source).frames - 1
    return [
        extract_frame(source, first, overwrite=overwrite, dry_run=dry_run),
        extract_frame(source, last, frame=last_index, overwrite=overwrite, dry_run=dry_run),
    ]


def sample_frames(
    input_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    count: int = 5,
    ext: str = "jpg",
    overwrite: bool = False,
    dry_run: bool = False,
) -> list[CommandResult]:
    """Save `count` frames spread evenly over the video."""
    if count <= 0:
        msg = f"count must be positive, got {count}"
        raise ValueError(msg)
    source = Path(input_path)
    folder = Path(output_dir) if output_dir else source.parent
    duration = media_info(source).duration
    targets = [folder / f"{source.stem}-{i:02d}.{ext}" for i in range(1, count + 1)]
    check_outputs(targets, [source], overwrite=overwrite)
    return [
        _still(
            source, target, ["-ss", f"{(i + 0.5) * duration / count:.3f}"], None,
            overwrite=overwrite, dry_run=dry_run,
        )
        for i, target in enumerate(targets)
    ]  # fmt: skip
