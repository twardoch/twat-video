# this_file: src/twat_video/__main__.py
"""Fire CLI entry point for twat-video."""

import functools
import inspect
import shlex
from collections.abc import Callable
from typing import Any

import fire

from twat_video import (
    apng_export,
    audio,
    editing,
    effects,
    encode,
    frames,
    ramp,
    room,
    sharpest,
    similarity,
    subtitles,
    timing,
    transform,
)
from twat_video.ffmpeg import CommandResult, ffprobe_json


def _show(result: object) -> object:
    """Dry runs print the command; real runs print the files written."""
    if isinstance(result, list) and result and isinstance(result[0], CommandResult):
        return "\n".join(str(_show(item)) for item in result)
    if isinstance(result, CommandResult):
        if result.dry_run:
            return shlex.join(result.command)
        return "\n".join(str(path) for path in result.outputs) or result.stdout
    return result


def _command(func: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a library function for Fire: format results, report errors plainly."""

    @functools.wraps(func)
    def run(*args: Any, **kwargs: Any) -> object:
        try:
            return _show(func(*args, **kwargs))
        except (OSError, ValueError, RuntimeError, ImportError) as exc:
            msg = f"error: {exc}"
            raise SystemExit(msg) from exc

    run.__signature__ = inspect.signature(func)  # type: ignore[attr-defined]
    return run


def version() -> str:
    """Print the installed twat-video version."""
    from twat_video.__version__ import __version__  # noqa: PLC0415

    return __version__


def genai(
    prompt: str,
    *,
    image: str | None = None,
    output_dir: str = "generated_videos",
) -> object:
    """Generate a video via a twat_genai backend (requires twat-genai)."""
    from twat_video.genai import generate_video  # noqa: PLC0415

    return generate_video(prompt, image=image, output_dir=output_dir)


def probe(path: str, *, dry_run: bool = False) -> object:
    """Return ffprobe metadata for a media file (JSON)."""
    return ffprobe_json(path, dry_run=dry_run)


# Verb -> library function. Entry points `twat-video-<verb>` follow this table.
_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "version": version,
    "crop-scale": transform.crop_scale,
    "half": transform.half,
    "mask-half": transform.mask_half,
    "negate": transform.negate,
    "fps": timing.change_fps,
    "split": timing.split_segment,
    "reverse": timing.reverse_video,
    "shorten": timing.shorten,
    "in-out": ramp.in_out,
    "framedrop": sharpest.framedrop,
    "split-parts": editing.split_parts,
    "concat": editing.concat,
    "merge-by-gap": editing.merge_by_gap,
    "dub": audio.dub,
    "dub-folder": audio.dub_folder,
    "predub": audio.predub,
    "reverb": room.reverb,
    "grain": effects.grain,
    "ken-burns": effects.ken_burns,
    "images-to-video": frames.images_to_video,
    "frame": frames.extract_frame,
    "first-last": frames.first_last_frames,
    "sample-frames": frames.sample_frames,
    "apng": apng_export.apng,
    "encode": encode.encode_video,
    "extract-subtitles": subtitles.extract_subtitles,
    "fix-srt": subtitles.fix_srt,
    "match": similarity.match,
    "probe": probe,
    "genai": genai,
}

COMMANDS: dict[str, Callable[..., Any]] = {verb: _command(func) for verb, func in _FUNCTIONS.items()}


def main() -> None:
    """Run the twat-video Fire CLI."""
    fire.Fire(COMMANDS, name="twat-video")


def _entry(verb: str) -> Callable[[], None]:
    def run() -> None:
        fire.Fire(COMMANDS[verb], name=f"twat-video-{verb}")

    run.__doc__ = f"Entry point: twat-video-{verb}."
    return run


# `cmd_crop_scale` and friends, referenced by [project.scripts].
globals().update({f"cmd_{verb.replace('-', '_')}": _entry(verb) for verb in COMMANDS})


if __name__ == "__main__":
    main()
