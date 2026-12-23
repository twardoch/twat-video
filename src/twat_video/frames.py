"""Video to stills and stills to video."""
# this_file: src/twat_video/frames.py

import shutil
import tempfile
from pathlib import Path

from twat.common.files import check_output

from twat_video.ffmpeg import EVEN_SIZE, CommandResult, count_frames, media_info, render, run_ffmpeg

_STILL = ["-fps_mode", "passthrough", "-frames:v", "1", "-update", "1", "-q:v", "2"]
DURATION_SLACK = 0.5  # seconds


def _is_animated_png(path: Path) -> bool:
    with path.open("rb") as file:
        # The mark of an animation comes before the pixels.
        return file.read(4) == b"\x89PNG" and b"acTL" in file.read(1 << 20).partition(b"IDAT")[0]


def _check_formats(images: list[Path]) -> None:
    """Raise ValueError if the images differ in format, as FFmpeg reads them all with the decoder of the first."""

    def kind(path: Path) -> str:
        with path.open("rb") as file:
            start = file.read(4)
        known = {b"\x89PNG": "PNG", b"\xff\xd8": "JPEG"}
        suffix = path.suffix.lstrip(".").upper()
        named = {"JPG": "JPEG", "TIF": "TIFF"}.get(suffix, suffix)
        return next((name for magic, name in known.items() if start.startswith(magic)), named)

    kinds = {kind(path): path.name for path in reversed(images)}
    if len(kinds) > 1:
        examples = " and ".join(f"{name} is {kind}" for kind, name in reversed(kinds.items()))
        msg = f"the images must have one format, but {examples}. Convert them or choose some with --pattern"
        raise ValueError(msg)


def _image_list(images: list[Path], work: Path) -> str:
    """A concat list, which works in FFmpeg for Windows too, unlike `-pattern_type glob`."""
    lines = []
    for i, image in enumerate(images):
        path = image.absolute()
        if _is_animated_png(path):  # the list would show all its frames
            still = work / f"{i}.png"
            run_ffmpeg(["-f", "png_pipe", "-i", str(path), "-frames:v", "1", "-update", "1", str(still)])
            path = still
        if {"\n", "\r"} & set(str(path)):  # the list has one path per line
            path = Path(shutil.copy(path, work / f"{i}{image.suffix}"))
        quoted = str(path).replace("'", r"'\''")
        # Without this option, FFmpeg expands %d and * in the name.
        lines.append(f"file '{quoted}'\noption pattern_type none\n")
    return "".join(lines)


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
    images = sorted(
        (path for path in folder.glob(pattern) if pattern.startswith(".") or not path.name.startswith(".")),
        key=lambda path: path.as_posix(),
    )
    if not images and not dry_run:
        msg = f"no {pattern} images in {folder}"
        raise FileNotFoundError(msg)
    _check_formats(images)
    base = folder.resolve() if folder.name == ".." else folder.absolute()
    output = output_path or Path(f"{base}.mp4")
    with tempfile.TemporaryDirectory() as tmp:
        listing = Path("<list of images>" if dry_run else f"{tmp}/list.txt")
        if not dry_run:
            listing.write_text(_image_list(images, Path(tmp)), encoding="utf-8", newline="\n")
        # The input rate replaces the times of the list, so each image lasts exactly one frame.
        args = [
            "-r", f"{fps:g}", "-f", "concat", "-safe", "0", "-i", str(listing),
            "-vf", EVEN_SIZE, "-c:v", "libx264", "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        ]  # fmt: skip
        return render(args, output, inputs=images, expected_frames=len(images), overwrite=overwrite, dry_run=dry_run)


def _still(source: Path, output: Path, frame: int | str, *, overwrite: bool, dry_run: bool) -> CommandResult:
    args = ["-i", str(source), "-map", "0:v:0", "-vf", f"select=eq(n\\,{frame})", *_STILL]
    return render(args, output, inputs=[source], overwrite=overwrite, dry_run=dry_run)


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
    return _still(source, output, frame, overwrite=overwrite, dry_run=dry_run)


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
    for target in (first, last):
        check_output(target, [source], overwrite=overwrite)
    last_index = "<unknown last frame>" if dry_run and not source.is_file() else count_frames(source) - 1
    return [
        extract_frame(source, first, overwrite=overwrite, dry_run=dry_run),
        _still(source, last, last_index, overwrite=overwrite, dry_run=dry_run),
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
    info = media_info(source)
    if info.duration is None or 0.5 * info.duration / count < DURATION_SLACK:
        # The header can claim more than is displayed, which would put the last sample past the end.
        info = media_info(source, exact=True)
    duration = info.require_duration()
    # Seeking picks the next frame, so stop between the last two.
    latest = max(0.0, duration - 1.5 / info.fps) if info.fps else duration
    targets = [folder / f"{source.stem}-{i:02d}.{ext}" for i in range(1, count + 1)]
    for target in targets:
        check_output(target, [source], overwrite=overwrite)
    return [
        render(
            ["-ss", f"{min((i + 0.5) * duration / count, latest):.3f}", "-i", str(source), "-map", "0:v:0", *_STILL],
            target, inputs=[source], overwrite=overwrite, dry_run=dry_run,
        )
        for i, target in enumerate(targets)
    ]  # fmt: skip
