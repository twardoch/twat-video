# this_file: src/twat_video/__main__.py
"""CLI entry points for twat-video."""

import functools
import json
import re
import shlex
import signal
import sys
import warnings
from collections.abc import Callable
from inspect import Parameter, signature
from pathlib import Path
from typing import Any

from twat.common.cli import error, run_cli

import twat_video as video
from twat_video import batch, genai
from twat_video.ffmpeg import stream_duration
from twat_video.folders import run_batch, scan_folder
from twat_video.similarity import VIDEO_SUFFIXES


def _show(result: object) -> object:
    """Dry runs print the command; real runs print the files written."""
    if isinstance(result, list) and result and isinstance(result[0], video.CommandResult):
        lines = [_show(item) for item in result]
        return "\n".join(str(line) for line in lines if line is not None) or None
    if isinstance(result, video.CommandResult):
        if result.dry_run:
            return shlex.join(result.command)
        if not result.outputs and not result.command:
            sys.stderr.write(f"{result.stderr}\n")
            return None
        return "\n".join(str(path) for path in result.outputs) or result.stdout
    return result


def _own_output(func: Callable[..., Any], path: Path) -> bool:
    """Whether a folder run of `func` wrote this file earlier."""
    if func is video.half:
        return path.stem.endswith("-50")
    return func is video.change_fps and bool(re.search(r"-\d+(?:\.\d+)?(?:e[+-]\d+)?fps$", path.stem))


def _encode_output(options: dict[str, Any], output: str | None) -> None:
    """Take the output from `--output`, and refuse a second positional video that is probably an input."""
    second = options.get("output_path")
    if output is not None:
        if second is not None:
            msg = "give either an output path or --output, not both"
            raise ValueError(msg)
        options["output_path"] = output
    elif second and Path(second).suffix.lower() in VIDEO_SUFFIXES and Path(second).is_file():
        msg = f"encode takes one input and {second} exists. To write over it, use --output {second} --overwrite"
        raise ValueError(msg)


def _folder(
    func: Callable[..., Any],
    *args: Any,
    recursive: bool | None = None,
    output: str | None = None,
    **kwargs: Any,
) -> object:
    """Run a single-file command for each file in a folder, reporting all failures."""
    options = signature(func).bind(*args, **kwargs).arguments
    if func is video.encode_video:
        _encode_output(options, output)
    raw_input = options.pop("input_path")
    if not raw_input or not (folder := Path(raw_input)).is_dir():
        if recursive:
            msg = f"--recursive needs a folder, got {raw_input}"
            raise ValueError(msg)
        return _show(func(raw_input, **options))
    if func is video.fix_srt:
        batch.fix_srt_folder(folder, recursive=recursive is not False, **options)
        return None
    if options.pop("output_path", None) is not None:
        msg = "an output path cannot be used with a folder"
        raise ValueError(msg)
    if func is video.encode_video:
        batch.encode_folder(folder, _show, recursive=bool(recursive), **options)
        return None
    inputs = [path for path in scan_folder(folder) if not _own_output(func, path)]
    dry_run = options.pop("dry_run", False)
    run_batch(
        inputs,
        lambda source: batch.planned(func(source, dry_run=True, **options)),
        lambda source: _show(func(source, dry_run=dry_run, **options)),
        overwrite=options.get("overwrite", False),
    )
    return None


def _preview(func: Callable[..., Any], result: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
    """Show the planned request without provider payloads, extra values or signed URLs."""
    request = signature(func).bind(*args, **kwargs).arguments
    request.update(backend=result.backend, operation=result.operation)
    if "params" in request:
        request["params"] = sorted(request["params"])
    for key in ("image", "last_frame"):
        if "://" in str(request.get(key, "")):
            request[key] = "<URL>"
    sys.stderr.write(json.dumps(request, ensure_ascii=False, default=str) + "\n")


def _report(result: Any) -> None:
    """Print saved paths on stdout and everything unfinished on stderr."""
    for path in result.files:
        sys.stdout.write(f"{path}\n")
    failures = result.raw.get("failures", ())
    for failure in failures:
        sys.stderr.write(f"{failure}\n")
    if result.job_id:
        command = shlex.join(["twat-video", "query", result.backend, result.job_id])
        sys.stderr.write(f"Job pending. Collect with {command}\n")
    elif not result.files:
        # Pika answers with a quote that needs approval. Other raw fields can hold credentials.
        reply = {key: result.raw[key] for key in ("quote", "request_id") if key in result.raw}
        sys.stderr.write(f"{result.backend} returned no video. {json.dumps(reply) if reply else ''}".rstrip() + "\n")
    if failures or not result.files:
        sys.exit(1)


_RECURSIVE = {video.encode_video: False, video.fix_srt: True}
_FOLDER_VERBS = (video.half, video.change_fps, video.first_last_frames, video.sample_frames, *_RECURSIVE)


def _command(func: Callable[..., Any]) -> Callable[..., Any]:
    """Keep the library signature while formatting results for the CLI."""

    @functools.wraps(func)
    def run(*args: Any, **kwargs: Any) -> object:
        if func in (video.generate_video, video.animate_image) and "operation" in kwargs:
            error("The command determines the operation. Omit --operation.", code=2)
        if func is video.animate_image and "images" in kwargs:
            error("Use animate IMAGE without --images.", code=2)
        if func in _FOLDER_VERBS:
            return _folder(func, *args, **kwargs)
        try:
            result = func(*args, **kwargs)
        except genai.MissingBackendError as exc:
            error(str(exc), code=2)
        if func in (video.generate_video, video.animate_image, genai.query):
            if kwargs.get("dry_run"):
                _preview(func, result, args, kwargs)
                return None
            return _report(result)
        return _show(result)

    if func in _RECURSIVE:
        # These options only make sense on the command line, so the library functions do not take them.
        spec = signature(func)
        options = [Parameter("recursive", Parameter.KEYWORD_ONLY, default=_RECURSIVE[func], annotation=bool)]
        if func is video.encode_video:
            options.append(Parameter("output", Parameter.KEYWORD_ONLY, default=None, annotation=str | None))
        run.__dict__["__signature__"] = spec.replace(parameters=[*spec.parameters.values(), *options])
    return run


def version() -> str:
    """Print the installed twat-video version."""
    return video.__version__


def backends() -> None:
    """List video backends and their supported operations."""
    for name, operations in genai.video_backends().items():
        sys.stdout.write(" ".join([name, *operations]) + "\n")


def models(backend: str | None = None) -> None:
    """List video models for a backend or TWAT_VIDEO_BACKEND."""
    for model in genai.video_models(backend):
        sys.stdout.write(f"{model}\n")


def probe(path: str, *, dry_run: bool = False) -> str | video.CommandResult:
    """Print ffprobe metadata as JSON."""
    result = video.ffprobe_json(path, dry_run=dry_run)
    if isinstance(result, video.CommandResult):
        return result
    for stream in result.get("streams", []):
        if stream.get("codec_type") == "video" and stream_duration(stream, result) is None:
            stream["duration"] = None
            stream.pop("duration_ts", None)
    return json.dumps(result)


def grain_info(input_path: str) -> str:
    """Print the measured grain and colour with the recommended grain preset as JSON."""
    return json.dumps(video.analyze_grain(input_path))


def extract_subtitles(
    *input_paths: str,
    output_dir: str | None = None,
    lang: str | tuple[str, ...] | None = None,
    recursive: bool = False,
    list_tracks: bool = False,
    overwrite: bool = False,
    dry_run: bool = False,
) -> None:
    """Write the text tracks of videos and folders of videos to SRT, or list all tracks.

    Filter with `--lang en,fr` or names like `--lang english`. With one file and
    one folder, the folder receives the output. Otherwise use `--output-dir`.
    """
    batch.extract_subtitles(
        input_paths, _show, output_dir=output_dir, lang=lang, recursive=recursive,
        list_tracks=list_tracks, overwrite=overwrite, dry_run=dry_run,
    )  # fmt: skip


# Verb -> library function. Entry points `twat-video-<verb>` follow this table.
_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "version": version,
    "crop-scale": video.crop_scale,
    "half": video.half,
    "mask-half": video.mask_half,
    "negate": video.negate,
    "fps": video.change_fps,
    "split": video.split_segment,
    "reverse": video.reverse_video,
    "shorten": video.shorten,
    "in-out": video.in_out,
    "framedrop": video.framedrop,
    "split-parts": video.split_parts,
    "concat": video.concat,
    "merge-by-gap": video.merge_by_gap,
    "dub": video.dub,
    "dub-folder": video.dub_folder,
    "predub": video.predub,
    "reverb": video.reverb,
    "grain": video.grain,
    "grain-info": grain_info,
    "ken-burns": video.ken_burns,
    "images-to-video": video.images_to_video,
    "frame": video.extract_frame,
    "first-last": video.first_last_frames,
    "sample-frames": video.sample_frames,
    "apng": video.apng,
    "encode": video.encode_video,
    "extract-subtitles": extract_subtitles,
    "fix-srt": video.fix_srt,
    "match": video.match,
    "probe": probe,
    "generate": video.generate_video,
    "animate": video.animate_image,
    "backends": backends,
    "models": models,
    "query": genai.query,
}

COMMANDS: dict[str, Callable[..., Any]] = {verb: _command(func) for verb, func in _FUNCTIONS.items()}


def _stop(number: int, _frame: object) -> None:
    raise SystemExit(128 + number)


def _plain_warning(message: Warning | str, *_: Any) -> str:
    """A warning without the place in the source that Python adds."""
    return f"Warning: {' '.join(str(message).split())}\n"


def _run(commands: Any, *, name: str) -> None:
    """Run the CLI so that SIGTERM ends FFmpeg and removes temporary files, as Ctrl-C does."""
    previous = signal.signal(signal.SIGTERM, _stop)
    layout, warnings.formatwarning = warnings.formatwarning, _plain_warning  # type: ignore[assignment]
    try:
        run_cli(commands, name=name)
    finally:
        warnings.formatwarning = layout
        signal.signal(signal.SIGTERM, previous)


def main() -> None:
    """Run the twat-video CLI."""
    _run(COMMANDS, name="twat-video")


# `cmd_crop_scale` and friends, referenced by [project.scripts].
for verb, command in COMMANDS.items():
    globals()[f"cmd_{verb.replace('-', '_')}"] = functools.partial(_run, command, name=f"twat-video-{verb}")


if __name__ == "__main__":
    main()
