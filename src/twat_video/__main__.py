# this_file: src/twat_video/__main__.py
"""CLI entry points for twat-video."""

import functools
import json
import shlex
from collections.abc import Callable
from typing import Any

from twat.common.cli import run_cli

import twat_video as video
from twat_video.ffmpeg import video_duration


def _show(result: object) -> object:
    """Dry runs print the command; real runs print the files written."""
    if isinstance(result, list) and result and isinstance(result[0], video.CommandResult):
        return "\n".join(str(_show(item)) for item in result)
    if isinstance(result, video.CommandResult):
        if result.dry_run:
            return shlex.join(result.command)
        return "\n".join(str(path) for path in result.outputs) or result.stdout
    return result


def _command(func: Callable[..., Any]) -> Callable[..., Any]:
    """Keep the library signature while formatting results for the CLI."""

    @functools.wraps(func)
    def run(*args: Any, **kwargs: Any) -> object:
        return _show(func(*args, **kwargs))

    return run


def version() -> str:
    """Print the installed twat-video version."""
    return video.__version__


def genai(prompt: str, *, image: str | None = None, output_dir: str = "generated_videos") -> object:
    """Generate a video via a twat_genai backend (requires twat-genai)."""
    return video.generate_video(prompt, image=image, output_dir=output_dir)


def probe(path: str, *, dry_run: bool = False) -> str | video.CommandResult:
    """Print ffprobe metadata as JSON."""
    result = video.ffprobe_json(path, dry_run=dry_run)
    if isinstance(result, video.CommandResult):
        return result
    for stream in result.get("streams", []):
        if stream.get("codec_type") == "video" and video_duration(stream, result) is None:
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
    "genai": genai,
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
