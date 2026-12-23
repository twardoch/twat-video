# this_file: src/twat_video/__main__.py
"""CLI entry points for twat-video."""

import functools
import json
import re
import shlex
import sys
from collections.abc import Callable
from inspect import signature
from pathlib import Path
from typing import Any

from twat.common.cli import error, run_cli
from twat.common.files import check_output

import twat_video as video
from twat_video import genai
from twat_video.ffmpeg import stream_duration
from twat_video.similarity import VIDEO_SUFFIXES


def _show(result: object) -> object:
    """Dry runs print the command; real runs print the files written."""
    if isinstance(result, list) and result and isinstance(result[0], video.CommandResult):
        return "\n".join(str(_show(item)) for item in result)
    if isinstance(result, video.CommandResult):
        if result.dry_run:
            return shlex.join(result.command)
        return "\n".join(str(path) for path in result.outputs) or result.stdout
    return result


def _folder(func: Callable[..., Any], *args: Any, **kwargs: Any) -> object:
    """Run a single-file command for each video in a folder, reporting all failures."""
    options = signature(func).bind(*args, **kwargs).arguments
    raw_input = options.pop("input_path")
    if not raw_input or not (folder := Path(raw_input)).is_dir():
        return func(*args, **kwargs)
    if options.get("output_path") is not None:
        msg = "an output path cannot be used with a folder"
        raise ValueError(msg)
    inputs = sorted(
        path
        for path in folder.iterdir()
        if path.suffix.lower() in VIDEO_SUFFIXES
        and path.is_file()
        and not (func is video.half and path.stem.endswith("-50"))
        and not (func is video.change_fps and re.search(r"-\d+(?:\.\d+)?(?:e[+-]\d+)?fps$", path.stem))
    )
    dry_run = options.pop("dry_run", False)
    overwrite = options.get("overwrite", False)
    failures = 0
    claimed: dict[str, Path] = {}
    for source in inputs:
        try:
            # Preview first: an output may alias another input or belong to an earlier one.
            result = func(source, dry_run=True, **options)
            for step in result if isinstance(result, list) else [result]:
                for target in step.outputs:
                    if (owner := claimed.setdefault(str(target).casefold(), source)) != source:
                        msg = f"{target} already belongs to {owner}"
                        raise ValueError(msg)
                    if overwrite and target.exists():
                        check_output(target, inputs, overwrite=True)
            if not dry_run:
                result = func(source, **options)
        except (OSError, ValueError, RuntimeError) as exc:
            failures += 1
            sys.stderr.write(f"Error: {source}: {exc}\n")
        else:
            sys.stdout.write(f"{_show(result)}\n")
    if failures:
        msg = f"{failures} inputs failed"
        raise RuntimeError(msg)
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


def _command(func: Callable[..., Any]) -> Callable[..., Any]:
    """Keep the library signature while formatting results for the CLI."""

    @functools.wraps(func)
    def run(*args: Any, **kwargs: Any) -> object:
        if func in (video.generate_video, video.animate_image) and "operation" in kwargs:
            error("The command determines the operation. Omit --operation.", code=2)
        if func is video.animate_image and "images" in kwargs:
            error("Use animate IMAGE without --images.", code=2)
        if func in (video.half, video.change_fps, video.first_last_frames, video.sample_frames):
            return _show(_folder(func, *args, **kwargs))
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
    "ken-burns": video.ken_burns,
    "images-to-video": video.images_to_video,
    "frame": video.extract_frame,
    "first-last": video.first_last_frames,
    "sample-frames": video.sample_frames,
    "apng": video.apng,
    "encode": video.encode_video,
    "extract-subtitles": video.extract_subtitles,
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


def main() -> None:
    """Run the twat-video CLI."""
    run_cli(COMMANDS, name="twat-video")


# `cmd_crop_scale` and friends, referenced by [project.scripts].
for verb, command in COMMANDS.items():
    globals()[f"cmd_{verb.replace('-', '_')}"] = functools.partial(run_cli, command, name=f"twat-video-{verb}")


if __name__ == "__main__":
    main()
