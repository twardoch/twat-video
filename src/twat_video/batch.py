"""Folder and multi-file runs of `encode`, `fix-srt` and `extract-subtitles`."""
# this_file: src/twat_video/batch.py

import functools
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

from twat_video.encode import PRESETS, encode_target, encode_video, get_preset
from twat_video.ffmpeg import CommandResult, media_info, skipped
from twat_video.folders import run_batch, scan_folder
from twat_video.integrity import unfinished_reason
from twat_video.subtitles import SUBTITLE_SOURCES, NoSubtitlesError, fix_srt, list_subtitles
from twat_video.subtitles import extract_subtitles as extract_from

Show = Callable[[object], object]


def planned(result: CommandResult | list[CommandResult]) -> list[Path]:
    """The files a dry run would write."""
    return [path for step in (result if isinstance(result, list) else [result]) for path in step.outputs]


def _require(files: list[Path], kind: str, folder: object) -> list[Path]:
    if not files:
        msg = f"no {kind} in {folder}"
        raise ValueError(msg)
    return files


def encode_folder(folder: Path, show: Show, *, recursive: bool = False, codec: str = "h265", **options: Any) -> None:
    """Encode each video beside itself, skipping finished outputs and videos already in `codec`."""
    get_preset(codec)
    overwrite = options.get("overwrite", False)
    errors: list[str] = []
    found = _require(scan_folder(folder, recursive=recursive, errors=errors), "videos", folder)
    originals = {(path.parent, path.stem) for path in found}
    own = {
        (parent, f"{stem}_{name}")
        for parent, stem in originals
        for name in PRESETS
    }  # fmt: skip
    # clip_h265.mp4 is an output only beside clip.*. Alone, it is a video like any other.
    sources, earlier = [], []
    for path in found:
        if path.suffix == ".mp4" and (path.parent, path.stem) in own:
            earlier.append(path)
        else:
            sources.append(path)
    if earlier:
        # Outputs of this codec are noted with their originals below. Others get no second mention.
        others = [str(path) for path in earlier if not path.stem.endswith(f"_{codec}")]
        names = f": {', '.join(others)}" if others else ""
        show(skipped(f"Skipped {len(earlier)} that look like encodes of the video beside them{names}"))
    name = "hevc" if codec == "h265" else codec

    probe = functools.cache(media_info)

    def targets(source: Path) -> list[Path]:
        # A video that stays as it is must not claim a name that another one needs.
        done = probe(source).video_codec == name
        return [] if done else [encode_target(source, codec)]

    def run(source: Path) -> object:
        if probe(source).video_codec == name:
            return show(skipped(f"Skipped {source}: already {codec}"))
        target = encode_target(source, codec)
        if target.exists() and not overwrite:
            try:
                reason = unfinished_reason(source, target, name, audio=options.get("audio") != "none")
            except RuntimeError:
                reason = "is unreadable"
            if reason:
                msg = f"{target} exists but {reason} (use --overwrite)"
                raise RuntimeError(msg)
            return show(skipped(f"Skipped {source}: {target} is already finished"))
        return show(encode_video(source, codec=codec, **options))

    run_batch(sources, targets, run, overwrite=overwrite, errors=errors)


def fix_srt_folder(
    folder: Path,
    *,
    output_path: str | Path | None = None,
    recursive: bool = True,
    overwrite: bool = False,
    **options: Any,
) -> None:
    """Repair every SRT file, beside itself, in place or into the same tree under another folder."""
    output = Path(output_path) if output_path else None
    in_place = output is not None and output.is_dir() and output.samefile(folder)
    errors: list[str] = []
    found = scan_folder(folder, {".srt"}, recursive=recursive, exclude=None if in_place else output, errors=errors)
    names = {(path.parent, path.stem) for path in found}
    sources = [p for p in found if not (p.stem.endswith(".fixed") and (p.parent, p.stem[:-6]) in names)]
    _require(sources, "SRT files", folder)

    def target(source: Path) -> Path:
        if in_place:
            return source
        return output / source.relative_to(folder) if output else source.with_suffix(".fixed.srt")

    run_batch(
        sources,
        lambda source: [target(source)],
        lambda source: fix_srt(source, target(source), overwrite=overwrite, **options),
        overwrite=overwrite,
        in_place=in_place,
        errors=errors,
    )


def _inputs(paths: Sequence[str], errors: list[str], *, recursive: bool) -> Iterator[Path]:
    """Files and the videos in folders, each real file once."""
    seen = set()
    for item in paths:
        path = Path(item)
        for file in (
            scan_folder(path, SUBTITLE_SOURCES, recursive=recursive, errors=errors) if path.is_dir() else [path]
        ):
            if (real := file.resolve()) not in seen:
                seen.add(real)
                yield file


def extract_subtitles(
    paths: Sequence[str],
    show: Show,
    *,
    output_dir: str | None = None,
    recursive: bool = False,
    list_tracks: bool = False,
    **options: Any,
) -> None:
    """Extract or list the subtitle tracks of every input."""
    if len(paths) == 2 and output_dir is None and not list_tracks:  # noqa: PLR2004
        first, second = map(Path, paths)
        # `extract-subtitles film.mkv subs` predates several inputs.
        if not first.is_dir() and not second.is_file() and second.suffix.lower() not in SUBTITLE_SOURCES:
            paths, output_dir = paths[:1], paths[1]
    errors: list[str] = []
    sources = _require(list(_inputs(paths, errors, recursive=recursive)), "videos", ", ".join(paths) or "the arguments")
    if list_tracks:
        run_batch(
            sources,
            lambda _: [],
            lambda source: "\n  ".join([str(source), *(list_subtitles(source) or ["no subtitle tracks"])]),
            errors=errors,
        )
        return
    if len(sources) == 1 and not Path(paths[0]).is_dir():
        if (text := show(extract_from(sources[0], output_dir, **options))) is not None:
            print(text)  # noqa: T201
        return
    written = 0

    def plan(source: Path) -> list[Path]:
        try:
            return planned(extract_from(source, output_dir, **{**options, "dry_run": True}))
        except NoSubtitlesError:
            return []

    def run(source: Path) -> object:
        nonlocal written
        try:
            result = extract_from(source, output_dir, **options)
        except NoSubtitlesError as exc:
            return show(skipped(f"Skipped {source}: {exc}"))
        written += 1
        return show(result)

    run_batch(sources, plan, run, overwrite=options.get("overwrite", False), errors=errors)
    if not written:
        msg = "no matching text subtitle track in any input"
        raise NoSubtitlesError(msg)
