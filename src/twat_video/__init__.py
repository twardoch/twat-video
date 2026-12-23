"""twat-video: FFmpeg-based video tools and optional AI video adapters."""
# this_file: src/twat_video/__init__.py

from twat_video.__version__ import __version__
from twat_video.apng_export import apng
from twat_video.audio import dub, dub_folder, predub
from twat_video.editing import concat, merge_by_gap, split_parts
from twat_video.effects import grain, ken_burns
from twat_video.encode import encode_video
from twat_video.ffmpeg import CommandResult, ffprobe_json, run_command, run_ffmpeg
from twat_video.frames import extract_frame, first_last_frames, images_to_video, sample_frames
from twat_video.genai import animate_image, generate_video
from twat_video.noise import analyze_grain
from twat_video.ramp import in_out
from twat_video.room import reverb
from twat_video.sharpest import framedrop
from twat_video.similarity import match
from twat_video.subtitles import extract_subtitles, fix_srt, list_subtitles
from twat_video.timing import change_fps, reverse_video, shorten, split_segment
from twat_video.transform import crop_scale, half, mask_half, negate

__all__ = [
    "CommandResult",
    "__version__",
    "analyze_grain",
    "animate_image",
    "apng",
    "change_fps",
    "concat",
    "crop_scale",
    "dub",
    "dub_folder",
    "encode_video",
    "extract_frame",
    "extract_subtitles",
    "ffprobe_json",
    "first_last_frames",
    "fix_srt",
    "framedrop",
    "generate_video",
    "grain",
    "half",
    "images_to_video",
    "in_out",
    "ken_burns",
    "list_subtitles",
    "main",
    "mask_half",
    "match",
    "merge_by_gap",
    "negate",
    "predub",
    "reverb",
    "reverse_video",
    "run_command",
    "run_ffmpeg",
    "sample_frames",
    "shorten",
    "split_parts",
    "split_segment",
]


def main() -> None:
    """Run the plugin without preloading the Python module entry point."""
    from twat_video.__main__ import main as dispatch  # noqa: PLC0415

    dispatch()
