"""Splitting, gluing and merging clips."""
# this_file: src/twat_video/editing.py

import math
import tempfile
import warnings
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

from twat.common.files import check_output

from twat_video.color import VideoColor, color_info
from twat_video.ffmpeg import EVEN_SIZE, CommandResult, MediaInfo, aac_bitrate, count_frames, media_info, render
from twat_video.folders import scan_folder
from twat_video.joints import seamless_trims
from twat_video.rates import (
    FINE_TICKS,
    NOTICEABLE,
    assumed_rate,
    count_shown,
    cut_times,
    keep_frames,
    lost_frames,
    real_rate,
    require_own_times,
)
from twat_video.titles import title_card
from twat_video.transform import color_hex

_MAX_PAD_RATE = 240  # frames a second in holds and gaps, however many a header claims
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
    timing = keep_frames(["-fps_mode", "passthrough"], source, source)
    times = cut_times(source, info.fps) if info.has_audio else []
    bitrate = aac_bitrate(source)
    results = []
    for (start, end), target in zip(bounds, targets, strict=True):
        video = f"trim=start_frame={start}:end_frame={end},{EVEN_SIZE}"
        args = ["-i", str(source), "-vf", video, "-crf", "18", *timing]
        if start or not times:  # sound can start before the first frame
            # Rebase packets after encoding. FFmpeg 7.0's setpts filter clears the last frame's duration.
            args += ["-bsf:v", "setts=pts=PTS-STARTPTS:dts=DTS-STARTPTS"]
        if info.has_audio:
            span = f"atrim={start / info.fps:.6f}:{end / info.fps:.6f},asetpts=PTS-STARTPTS"
            if times:  # and end after the last one
                begin = f"{times[start] if start else 0:.6f}"
                until = f":{times[end]:.6f}" if end < info.frames else ""
                span = f"atrim={begin}{until},asetpts=PTS-{begin}/TB"
            args += ["-af", span, "-b:a", bitrate]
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
    rate: float | None = None,
    times: Sequence[Sequence[float]] = (),
    clocks: Sequence[float] = (),
) -> tuple[str, bool]:
    """A filter graph joining clips at the first clip's size and frame rate, or at `rate`.

    `times` has the result of `cut_times` for each clip. With `clocks`, the rates FFmpeg assumes for the clips,
    every frame keeps its own time instead.

    `hold` freezes each clip's first and last frame; `gap` adds a solid `color`
    interval around it. `title` lengthens the leading interval and shows the image
    inputs that follow the clips there. Returns the graph and whether it has an `[a]` output.
    """
    first = infos[0]
    width, height, fps = first.width // 2 * 2, first.height // 2 * 2, rate or first.fps
    audio = any(info.has_audio for info in infos)
    chains, labels = [], ""
    for i, info in enumerate(infos):
        start, end = trims[i] if trims else (0, info.frames)
        # tpad adds frames at the assumed rate, of which every `step`th stays.
        step = math.ceil(clocks[i] / _MAX_PAD_RATE) if clocks else 1
        pace = clocks[i] / step if clocks else fps
        still, before, after = (
            max(1, round(length * pace)) / pace if clocks and length else length for length in (hold, gap + title, gap)
        )
        video = f"[{i}:v:0]"
        if trims:
            video += f"trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS,"
        video += (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
            f"{f'settb=1/{FINE_TICKS}' if clocks else f'fps={fps:.8g}'},format=yuv420p"
        )
        if clocks and still + before > 0:
            # Copies of a frame cost nothing, so colour them only after most are gone.
            early, count = round((still + before) * clocks[i]), end - start
            solid, shown = round(before * pace), early // step + count + round(still * pace)
            video += (
                f",tpad=start_mode=clone:start={early}:stop_mode=clone:stop={round((still + after) * clocks[i])}"
                f",select='between(n,{early},{early + count - 1})"
                f"+lt(n,{early})*not(mod(n,{step}))+gte(n,{early + count})*not(mod(n-{early + count - 1},{step}))'"
                f",drawbox=color=0x{color}:t=fill:enable='lt(n,{solid})+gte(n,{shown})'"
            )
        elif hold > 0:
            video += f",tpad=start_mode=clone:start_duration={still:g}:stop_mode=clone:stop_duration={still:g}"
        if gap + title > 0 and not clocks:
            video += (
                f",tpad=start_mode=add:start_duration={before:g}:stop_mode=add:stop_duration={after:g}:color=0x{color}"
            )
        if title > 0:
            span = f"between(n,{round(gap * pace)},{round(before * pace) - 1})"
            chains.append(f"{video}[c{i}]")
            video = f"[c{i}][{len(infos) + i}:v]overlay=enable='{span}'"
        chains.append(f"{video}{frame_filter}[v{i}]")
        labels += f"[v{i}]"
        if not audio:
            continue
        begin, until = start / info.fps, end / info.fps
        if times and times[i]:
            begin, until = (times[i][start], times[i][end]) if trims else (0.0, times[i][-1])
        lead = still + before
        whole = until - begin + lead + still + after
        if info.has_audio:
            sound = f"[{i}:a:0]"
            if trims:
                sound += f"atrim={begin:.6f}:{until:.6f},asetpts=PTS-STARTPTS,"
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


def _join(
    output: str | Path,
    inputs: Sequence[str | Path],
    trims: list[tuple[int, int]] | None,
    *,
    hold: float,
    gap: float,
    color: str | int,
    title: float = 0,
    font: str | None = None,
    overwrite: bool,
    dry_run: bool,
) -> CommandResult:
    check_output(output, inputs, overwrite=overwrite)
    first, signal = color_info(inputs[0]) if gap + title > 0 else (media_info(inputs[0]), VideoColor())
    infos = [first, *(media_info(path) for path in inputs[1:])]
    rates = [real_rate(path, info.fps) for path, info in zip(inputs, infos, strict=True)]
    clocks: list[float] = []
    if None in rates:  # no constant rate keeps every frame
        for path, info, rate in zip(inputs, infos, rates, strict=True):
            if rate is None:
                require_own_times(path, info.fps, output)
            clocks.append(assumed_rate(path) or info.fps)
    else:
        for path, info, rate in zip(inputs[1:], infos[1:], rates[1:], strict=True):
            lost = lost_frames(path, rates[0] or 0)
            # Nearly equal rates, such as 29.97 and 30, cost a steady clip a frame now and then.
            if lost and (rate != info.fps or lost >= count_shown(path) * NOTICEABLE):
                msg = f"{lost} frames of {path} are left out, because the first clip has only {rates[0]:.5g} a second"
                warnings.warn(msg, RuntimeWarning, stacklevel=3)
    if not trims and (clocks or any(info.has_audio for info in infos)):
        infos = [replace(info, frames=count_frames(path)) for path, info in zip(inputs, infos, strict=True)]
    exact = trims or clocks
    times = [cut_times(path, info.fps) for path, info in zip(inputs, infos, strict=True)] if exact else []
    graph, audio = concat_graph(
        infos, trims, hold=hold, gap=gap, title=title, color=color_hex(color), frame_filter=signal.frame_filter,
        rate=rates[0], times=times, clocks=clocks,
    )  # fmt: skip

    def accept(temp: Path) -> None:
        wanted = sum(end - start for start, end in trims) if trims else sum(map(count_shown, inputs))
        if (kept := count_shown(temp)) < wanted:
            msg = f"only {kept} of {wanted} frames would be left in {output}"
            raise RuntimeError(msg)

    args = [part for path in inputs for part in ("-i", str(path))]
    names = [f"title{i}.png" for i in range(len(inputs))] if title > 0 else []
    size = (first.width // 2 * 2, first.height // 2 * 2)
    with nullcontext(".") if dry_run or not names else tempfile.TemporaryDirectory() as tmp:
        for path, name in zip(inputs, names, strict=False):
            args += ["-i", str(Path(tmp) / name)]
            if not dry_run:
                title_card(Path(tmp) / name, Path(path).stem, size, color_hex(color), font)
        return _render_join(
            args, graph, signal, output, inputs, audio=audio, accept=accept if clocks else None,
            overwrite=overwrite, dry_run=dry_run,
        )  # fmt: skip


def _render_join(
    args: list[str],
    graph: str,
    signal: VideoColor,
    output: str | Path,
    inputs: Sequence[str | Path],
    *,
    audio: bool,
    accept: Callable[[Path], None] | None,
    overwrite: bool,
    dry_run: bool,
) -> CommandResult:
    """Encode the joined clips. `accept` is given only if they keep their own frame times."""
    args = [*signal.hdr, *args, "-filter_complex", graph, "-map", "[v]"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", *signal.tags, *signal.x264_args()]
    if accept:
        args += ["-fps_mode", "vfr", "-enc_time_base:v", f"1/{FINE_TICKS}"]
    if audio:
        args += ["-map", "[a]", "-c:a", "aac"]
    return render(args, output, inputs=inputs, accept=accept, overwrite=overwrite, dry_run=dry_run)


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
    font: str | None = None,
    color: str = "000000",
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Hold each clip's first and last frames and add a solid gap at both ends.

    The result starts and ends with one gap and has two gaps between clips.
    With `title` above 0, a card with the filename shows for that many seconds after
    the first gap of each clip (needs the `image` extra).
    `font` is a font file or the file name of an installed font.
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
        output_path, input_paths, None, hold=hold, gap=gap, title=title, font=font, color=color,
        overwrite=overwrite, dry_run=dry_run,
    )  # fmt: skip
