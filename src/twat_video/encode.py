"""One re-encoder with codec presets, CRF or a target file size."""
# this_file: src/twat_video/encode.py

import os
import tempfile
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path

from twat.common.files import check_output

from twat_video.ffmpeg import EVEN_SIZE, CommandResult, file_arg, media_info, render, run_ffmpeg

AUDIO_MODES = ("auto", "copy", "aac", "none")


@dataclass(frozen=True)
class Preset:
    """Encoder settings for one codec."""

    library: str
    crf: int
    speed: str
    extra: tuple[str, ...] = ()


PRESETS: dict[str, Preset] = {
    "h265": Preset("libx265", 22, "slow", ("-tag:v", "hvc1")),
    "h264": Preset("libx264", 22, "slow"),
    "av1": Preset("libsvtav1", 30, "8"),
}


def video_bitrate(size_mb: float, duration: float, audio_kbps: float, audio_duration: float | None = None) -> int:
    """Video kbit/s that fits `size_mb` (MiB) after audio and ~2% container overhead."""
    if size_mb <= 0 or duration <= 0:
        msg = "target size and duration must be positive"
        raise ValueError(msg)
    if audio_duration is None:
        audio_duration = duration
    if audio_kbps and audio_duration <= 0:
        msg = "target size requires a known audio duration"
        raise ValueError(msg)
    available_kbits = size_mb * 1024**2 * 8 * 0.98 / 1000 - audio_kbps * audio_duration
    rate = int(available_kbits / duration)
    if rate < 10:  # noqa: PLR2004
        msg = f"{size_mb:g} MiB is too small for {duration:.1f}s of video"
        raise ValueError(msg)
    return rate


def audio_args(mode: str, source_codec: str, bitrate: str) -> list[str]:
    """`auto` copies AAC and re-encodes anything else."""
    if mode not in AUDIO_MODES:
        msg = f"audio must be one of {', '.join(AUDIO_MODES)}, got {mode}"
        raise ValueError(msg)
    if mode == "none":
        return ["-an"]
    if mode == "copy" or (mode == "auto" and source_codec == "aac"):
        return ["-c:a", "copy"]
    return ["-c:a", "aac", "-b:a", bitrate]


def video_args(preset: Preset, *, bitrate: int | None = None) -> list[str]:
    """Video options: constant quality, or `bitrate` kbit/s."""
    quality = ["-b:v", f"{bitrate}k"] if bitrate else ["-crf", str(preset.crf)]
    return [
        "-vf",
        EVEN_SIZE,
        "-c:v",
        preset.library,
        "-preset",
        preset.speed,
        *quality,
        *preset.extra,
        "-pix_fmt",
        "yuv420p",
    ]


def encode_video(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    codec: str = "h265",
    crf: int | None = None,
    speed: str | int | None = None,
    target_size: float | None = None,
    audio: str = "auto",
    audio_bitrate: str = "128k",
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult | list[CommandResult]:
    """Re-encode a video as h265, h264 or av1 (MP4).

    Quality comes from `crf`, or `target_size` in MiB (two passes for x264/x265).
    Target size requires a known audio budget, so it cannot use `audio=copy`.
    """
    if codec not in PRESETS:
        msg = f"codec must be one of {', '.join(PRESETS)}, got {codec}"
        raise ValueError(msg)
    preset = PRESETS[codec]
    if crf is not None and target_size is not None:
        msg = "give either --crf or --target-size, not both"
        raise ValueError(msg)
    if target_size is not None and audio == "copy":
        msg = "--target-size cannot be used with --audio copy"
        raise ValueError(msg)
    preset = replace(preset, crf=preset.crf if crf is None else crf, speed=str(speed or preset.speed))
    source = Path(input_path)
    output = Path(output_path or source.with_name(f"{source.stem}_{codec}.mp4"))
    check_output(output, [source], overwrite=overwrite)
    sizing = target_size is not None
    info = None
    if sizing or source.is_file():
        info = media_info(source, need_duration=sizing, need_audio_duration=sizing and audio != "none")
    sound = audio_args(audio, info.audio_codec if info else "", audio_bitrate)
    head = ["-i", str(source), "-map", "0:v:0", "-map", "0:a:0?"]
    tail = [*sound, "-movflags", "+faststart"]
    bitrate = None
    if target_size is not None:
        assert info is not None  # noqa: S101
        kbps = 0.0
        if info.has_audio and audio != "none":
            rate = str(audio_bitrate)
            kbps = int(rate[:-1]) if rate.endswith(("k", "K")) else int(rate) / 1000
            if kbps <= 0:
                msg = "target size requires a positive audio bitrate"
                raise ValueError(msg)
            tail = ["-c:a", "aac", "-b:a", audio_bitrate, "-movflags", "+faststart"]
        bitrate = video_bitrate(target_size, info.require_duration(), kbps, info.audio_duration)
    args = [*head, *video_args(preset, bitrate=bitrate), *tail]
    if bitrate and codec != "av1":
        with nullcontext(".") if dry_run else tempfile.TemporaryDirectory() as tmp:
            log = str(Path(tmp) / "pass")
            first = ["-i", file_arg(source), "-map", "0:v:0", *video_args(preset, bitrate=bitrate), "-an"]
            analysis = run_ffmpeg(
                [*first, "-pass", "1", "-passlogfile", log, "-f", "null", os.devnull], dry_run=dry_run
            )
            args = [*args, "-pass", "2", "-passlogfile", log]
            result = render(args, output, inputs=[source], overwrite=overwrite, dry_run=dry_run)
            return [analysis, result] if dry_run else result
    return render(args, output, inputs=[source], overwrite=overwrite, dry_run=dry_run)
