"""Splitting, gluing and merging clips."""
# this_file: src/twat_video/editing.py

import subprocess
import tempfile
from collections.abc import Sequence
from contextlib import nullcontext
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

from twat.common.files import check_output

from twat_video.color import VideoColor, color_info
from twat_video.ffmpeg import EVEN_SIZE, CommandResult, MediaInfo, count_frames, file_arg, media_info, render
from twat_video.folders import scan_folder
from twat_video.transform import color_hex

_THUMB = 64  # side of the grey thumbnails used to match frames
_CLIP_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}


def split_bounds(
    total: int,
    fps: float,
    *,
    parts: int | None = None,
    seconds: float | None = None,
    frames: int | None = None,
) -> list[tuple[int, int]]:
    """Frame ranges `[start, end)` for exactly one of parts, seconds or frames."""
    given = [value for value in (parts, seconds, frames) if value is not None]
    if len(given) != 1 or given[0] <= 0:
        msg = "give exactly one positive value: --parts, --seconds or --frames"
        raise ValueError(msg)
    if parts is not None:
        if parts > total:
            msg = f"cannot split {total} frames into {parts} parts"
            raise ValueError(msg)
        edges = [round(i * total / parts) for i in range(parts + 1)]
    else:
        step = frames if frames is not None else max(1, round((seconds or 0) * fps))
        edges = [*range(0, total, step), total]
    return list(pairwise(edges))


def split_parts(
    input_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    parts: int | None = None,
    seconds: float | None = None,
    frames: int | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> list[CommandResult]:
    """Cut a video into frame-exact pieces (re-encoded), named `<stem>_01.ext`."""
    source = Path(input_path)
    info = media_info(source, exact=True)
    bounds = split_bounds(info.frames, info.fps, parts=parts, seconds=seconds, frames=frames)
    folder = Path(output_dir) if output_dir else source.parent
    width = max(2, len(str(len(bounds))))
    targets = [folder / f"{source.stem}_{i:0{width}d}{source.suffix}" for i in range(1, len(bounds) + 1)]
    for target in targets:
        check_output(target, [source], overwrite=overwrite)
    results = []
    for (start, end), target in zip(bounds, targets, strict=True):
        video = f"trim=start_frame={start}:end_frame={end},{EVEN_SIZE}"
        args = ["-i", str(source), "-vf", video, "-crf", "18", "-fps_mode", "passthrough"]
        # Rebase packets after encoding. FFmpeg 7.0's setpts filter clears the last frame's duration.
        args += ["-bsf:v", "setts=pts=PTS-STARTPTS:dts=DTS-STARTPTS"]
        if info.has_audio:
            span = f"atrim={start / info.fps:.6f}:{end / info.fps:.6f},asetpts=PTS-STARTPTS"
            args += ["-af", span, "-b:a", "192k"]
        results.append(render(args, target, inputs=[source], overwrite=overwrite, dry_run=dry_run))
    return results


def concat_graph(
    infos: Sequence[MediaInfo],
    trims: Sequence[tuple[int, int]] | None = None,
    *,
    hold: float = 0.0,
    gap: float = 0.0,
    title: float = 0.0,
    color: str = "000000",
    frame_filter: str = "",
) -> tuple[str, bool]:
    """A filter graph joining clips at the first clip's size and frame rate.

    `hold` freezes each clip's first and last frame; `gap` adds a solid `color`
    interval around it. `title` lengthens the leading interval and shows the image
    inputs that follow the clips there. Returns the graph and whether it has an `[a]` output.
    """
    first = infos[0]
    width, height, fps = first.width // 2 * 2, first.height // 2 * 2, first.fps
    audio = any(info.has_audio for info in infos)
    chains, labels = [], ""
    for i, info in enumerate(infos):
        start, end = trims[i] if trims else (0, info.frames)
        video = f"[{i}:v:0]"
        if trims:
            video += f"trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS,"
        video += (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:.8g},format=yuv420p"
        )
        if hold > 0:
            video += f",tpad=start_mode=clone:start_duration={hold:g}:stop_mode=clone:stop_duration={hold:g}"
        if gap + title > 0:
            video += f",tpad=start_mode=add:start_duration={gap + title:g}:stop_mode=add:stop_duration={gap:g}:color=0x{color}"
        if title > 0:
            span = f"between(n,{round(gap * fps)},{round((gap + title) * fps) - 1})"
            chains.append(f"{video}[c{i}]")
            video = f"[c{i}][{len(infos) + i}:v]overlay=enable='{span}'"
        chains.append(f"{video}{frame_filter}[v{i}]")
        labels += f"[v{i}]"
        if not audio:
            continue
        lead = hold + gap + title
        whole = (end - start) / info.fps + lead + hold + gap
        if info.has_audio:
            sound = f"[{i}:a:0]"
            if trims:
                sound += f"atrim={start / info.fps:.6f}:{end / info.fps:.6f},asetpts=PTS-STARTPTS,"
            sound += "aresample=48000,aformat=channel_layouts=stereo"
            if lead > 0:
                sound += f",adelay={round(lead * 1000)}:all=1"
            sound += f",apad,atrim=duration={whole:.6f}"
        else:
            sound = f"anullsrc=r=48000:cl=stereo,atrim=duration={whole:.6f}"
        chains.append(f"{sound}[a{i}]")
        labels += f"[a{i}]"
    out = "[v][a]" if audio else "[v]"
    chains.append(f"{labels}concat=n={len(infos)}:v=1:a={int(audio)}{out}")
    return ";".join(chains), audio


def best_cut(tail: Sequence[bytes], head: Sequence[bytes]) -> tuple[int, int]:
    """Indices of the most alike pair: cut before `tail[i]`, resume at `head[j]`."""

    def distance(pair: tuple[int, int]) -> int:
        return sum((a - b) * (a - b) for a, b in zip(tail[pair[0]], head[pair[1]], strict=True))

    return min(((i, j) for i in range(len(tail)) for j in range(len(head))), key=distance)


def thumbnails(path: str | Path) -> list[bytes]:
    """Every frame of `path` as a small grey image."""
    command = [
        "ffmpeg", "-v", "error", "-nostdin", "-i", file_arg(path), "-map", "0:v:0",
        "-vf", f"scale={_THUMB}:{_THUMB},format=gray", "-f", "rawvideo", "-",
    ]  # fmt: skip
    done = subprocess.run(command, capture_output=True, check=False)  # noqa: S603
    if done.returncode:
        raise RuntimeError(done.stderr.decode(errors="replace").strip())
    size = _THUMB * _THUMB
    return [done.stdout[i : i + size] for i in range(0, len(done.stdout), size)]


def seamless_trims(inputs: Sequence[str | Path], window: int) -> list[tuple[int, int]]:
    """Frame ranges that join each clip to the next where they look most alike."""
    clips = [thumbnails(path) for path in inputs]
    trims = [(0, len(frames)) for frames in clips]
    for i in range(len(clips) - 1):
        start, end = trims[i]
        tail = clips[i][max(start, end - window) : end]
        cut, resume = best_cut(tail, clips[i + 1][:window])
        trims[i] = (start, end - len(tail) + cut)
        trims[i + 1] = (resume, trims[i + 1][1])
    return trims


def title_card(path: Path, text: str, size: tuple[int, int], color: str) -> None:
    """Write centred text on a transparent image, black or white to suit the background."""
    try:
        from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415
    except ImportError as exc:
        msg = "title cards need Pillow: pip install 'twat-video[image]'"
        raise ImportError(msg) from exc
    red, green, blue = bytes.fromhex(color)
    fill = "black" if 0.299 * red + 0.587 * green + 0.114 * blue > 127.5 else "white"  # noqa: PLR2004
    image = Image.new("RGBA", size)
    draw = ImageDraw.Draw(image)
    points = max(1, size[1] // 15)
    width = draw.textlength(text, ImageFont.load_default(size=points))
    points = max(1, int(points * min(1, 0.9 * size[0] / max(1, width))))
    draw.text((size[0] / 2, size[1] / 2), text, fill, ImageFont.load_default(size=points), anchor="mm")
    image.save(path)


def _join(
    output: str | Path,
    inputs: Sequence[str | Path],
    trims: list[tuple[int, int]] | None,
    *,
    hold: float,
    gap: float,
    color: str | int,
    title: float = 0,
    overwrite: bool,
    dry_run: bool,
) -> CommandResult:
    check_output(output, inputs, overwrite=overwrite)
    first, signal = color_info(inputs[0]) if gap + title > 0 else (media_info(inputs[0]), VideoColor())
    infos = [first, *(media_info(path) for path in inputs[1:])]
    if not trims and any(info.has_audio for info in infos):
        infos = [replace(info, frames=count_frames(path)) for path, info in zip(inputs, infos, strict=True)]
    graph, audio = concat_graph(
        infos, trims, hold=hold, gap=gap, title=title, color=color_hex(color), frame_filter=signal.frame_filter
    )
    args = [part for path in inputs for part in ("-i", str(path))]
    names = [f"title{i}.png" for i in range(len(inputs))] if title > 0 else []
    size = (first.width // 2 * 2, first.height // 2 * 2)
    with nullcontext(".") if dry_run or not names else tempfile.TemporaryDirectory() as tmp:
        for path, name in zip(inputs, names, strict=False):
            args += ["-i", str(Path(tmp) / name)]
            if not dry_run:
                title_card(Path(tmp) / name, Path(path).stem, size, color_hex(color))
        return _render_join(args, graph, signal, output, inputs, audio=audio, overwrite=overwrite, dry_run=dry_run)


def _render_join(
    args: list[str],
    graph: str,
    signal: VideoColor,
    output: str | Path,
    inputs: Sequence[str | Path],
    *,
    audio: bool,
    overwrite: bool,
    dry_run: bool,
) -> CommandResult:
    args = [*signal.hdr, *args, "-filter_complex", graph, "-map", "[v]"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", *signal.tags, *signal.x264_args()]
    if audio:
        args += ["-map", "[a]", "-c:a", "aac"]
    return render(args, output, inputs=inputs, overwrite=overwrite, dry_run=dry_run)


def concat(
    output_path: str | Path,
    *input_paths: str | Path,
    window: int = 0,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Glue clips in the given order.

    With `window` > 0, search that many frames on each side of every joint for the
    most alike pair and cut there, for a seamless transition.
    """
    if not input_paths:
        msg = "at least one input clip is required"
        raise ValueError(msg)
    trims = seamless_trims(input_paths, window) if window > 0 else None
    return _join(
        output_path, input_paths, trims, hold=0, gap=0, color="000000",
        overwrite=overwrite, dry_run=dry_run,
    )  # fmt: skip


def merge_by_gap(
    output_path: str | Path,
    *input_paths: str | Path,
    hold: float = 2.0,
    gap: float = 2.0,
    title: float = 0.0,
    color: str = "000000",
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Hold each clip's first and last frames and add a solid gap at both ends.

    The result starts and ends with one gap and has two gaps between clips.
    With `title` above 0, a card with the filename shows for that many seconds after
    the first gap of each clip (needs the `image` extra).
    A single directory argument stands for its video files in name order.
    """
    if len(input_paths) == 1 and Path(input_paths[0]).is_dir():
        input_paths = tuple(
            path
            for path in scan_folder(input_paths[0], _CLIP_SUFFIXES)
            if path.resolve() != Path(output_path).resolve()
        )
    if title < 0:
        msg = f"title must not be negative, got {title}"
        raise ValueError(msg)
    if not input_paths:
        msg = "no input clips found"
        raise ValueError(msg)
    return _join(
        output_path, input_paths, None, hold=hold, gap=gap, title=title, color=color,
        overwrite=overwrite, dry_run=dry_run,
    )  # fmt: skip
