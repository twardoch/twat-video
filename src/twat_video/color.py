"""Preserve video signalling across intermediates that discard frame metadata."""
# this_file: src/twat_video/color.py

import json
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from twat_video.ffmpeg import MediaInfo, ffprobe_json, file_arg, parse_media_info, run_command

_OPTIONS = {
    "color_range": "-color_range",
    "color_primaries": "-color_primaries",
    "color_transfer": "-color_trc",
    "color_space": "-colorspace",
    "chroma_location": "-chroma_sample_location",
}


@dataclass(frozen=True)
class VideoColor:
    """Colour signalling for the input, filter graph and final encoder."""

    tags: tuple[str, ...] = ()
    hdr: tuple[str, ...] = ()
    frame_filter: str = ""
    x264_hdr: tuple[str, ...] = ()

    def x264_args(self, tuning: str = "") -> list[str]:
        """Keep encoder tuning alongside static HDR on older FFmpeg builds."""
        params = ":".join(filter(None, (tuning, *self.x264_hdr)))
        return ["-x264-params", params] if params else []


def _hdr_args(side: dict[str, Any]) -> list[str]:
    if side.get("side_data_type") == "Content light level metadata":
        return ["-content_light", f"{side['max_content']},{side['max_average']}"]
    if side.get("side_data_type") != "Mastering display metadata":
        return []

    def pair(keys: tuple[str, str], scale: int) -> str:
        return ",".join(str(round(Fraction(side[key]) * scale)) for key in keys)

    # FFmpeg uses 1/50000 for chromaticity and 1/10000 cd/m² for luminance.
    try:
        display = "".join(
            f"{label}({pair((name + '_x', name + '_y'), 50000)})"
            for label, name in (("G", "green"), ("B", "blue"), ("R", "red"), ("WP", "white_point"))
        )
        light = pair(("max_luminance", "min_luminance"), 10000)
    except KeyError:
        return []  # FFmpeg needs both primaries and luminance.
    return ["-mastering_display", f"{display}L({light})"]


def color_info(source: str | Path) -> tuple[MediaInfo, VideoColor]:
    """Read stream metadata and static HDR from the first video frame together."""
    if not Path(source).is_file():
        msg = f"input file not found: {source}"
        raise FileNotFoundError(msg)
    data = ffprobe_json(source, first_frame=True)
    assert isinstance(data, dict)  # noqa: S101  # not a dry run
    info = parse_media_info(data)
    if not info.has_video:
        return info, VideoColor()
    stream = next(s for s in data["streams"] if s["codec_type"] == "video")
    frame = next((f for f in data.get("frames", []) if f["stream_index"] == stream["index"]), None)
    if frame is None:  # Audio or subtitles can precede the first video packet.
        result = run_command([
            "ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
            "-show_entries", "frame_side_data", "-of", "json", file_arg(source),
        ])  # fmt: skip
        frame = next(iter(json.loads(result.stdout).get("frames", [])), {})
    return info, _color_options(stream, frame)


def _color_options(stream: dict[str, Any], frame: dict[str, Any]) -> VideoColor:
    sides = {s["side_data_type"]: s for item in (frame, stream) for s in item.get("side_data_list", [])}
    hdr = tuple(arg for side in sides.values() for arg in _hdr_args(side))
    x264_hdr: tuple[str, ...] = ()
    if hdr and "-mastering_display" not in run_command(["ffmpeg", "-hide_banner", "-h", "long"]).stdout:
        names = {"-mastering_display": "mastering-display", "-content_light": "cll"}
        x264_hdr = tuple(f"{names[flag]}={value}" for flag, value in zip(hdr[::2], hdr[1::2], strict=True))
        hdr = ()
    options = {
        flag: stream[key]
        for key, flag in _OPTIONS.items()
        if stream.get(key) not in {None, "unknown", "unspecified", "reserved", "gbr"}
    }
    # Encoders can take transfer and primaries from the first filtered frame even with explicit output flags.
    params = [f"{flag[1:]}={options[flag]}" for flag in ("-color_primaries", "-color_trc") if flag in options]
    # FFmpeg 8.0 resets any other location to "left" when it converts to the encoder's format after the filters.
    location, convert = options.get("-chroma_sample_location", "left"), ""
    if location != "left":
        described = run_command(["ffmpeg", "-hide_banner", "-h", "filter=setparams"]).stdout
        if "chroma_location" in described:
            params.append(f"chroma_location={location}")
            convert = "format=yuv420p,"
    tags = tuple(arg for pair in options.items() for arg in pair)
    return VideoColor(tags, hdr, f",{convert}setparams={':'.join(params)}" if params else "", x264_hdr)
