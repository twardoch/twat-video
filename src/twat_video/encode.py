"""One re-encoder with codec presets, CRF or a target file size."""
# this_file: src/twat_video/encode.py

import os
import tempfile
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from dataclasses import replace as with_options
from pathlib import Path

from twat.common.files import check_output

from twat_video.ffmpeg import (
    EVEN_SIZE,
    CommandResult,
    file_arg,
    has_one_frame,
    media_info,
    render,
    run_ffmpeg,
    skipped,
)
from twat_video.quality import MAX_MSE, choose_crf, compare_videos
from twat_video.rates import keep_frames

AUDIO_MODES = ("auto", "copy", "aac", "none")


@dataclass(frozen=True)
class Preset:
    """Encoder settings for one codec."""

    library: str
    crf: int | str  # a dry run shows "<auto>"
    speed: str
    candidates: tuple[int, ...]  # for the SSIM search, best quality first
    extra: tuple[str, ...] = ()
    speed_option: str = "-preset"


PRESETS: dict[str, Preset] = {
    "h265": Preset("libx265", 22, "slow", (23, 26, 28, 30), ("-tag:v", "hvc1")),
    "h264": Preset("libx264", 22, "slow", (18, 20, 23, 26)),
    "av1": Preset("libsvtav1", 30, "8", (28, 32, 36, 40)),
}
# Some FFmpeg builds, such as the Chocolatey one for Windows, come without SVT-AV1.
_LIBAOM = Preset("libaom-av1", 30, "8", (28, 32, 36, 40), speed_option="-cpu-used")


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
        preset.speed_option,
        preset.speed,
        *quality,
        *preset.extra,
        "-pix_fmt",
        "yuv420p",
        # FFmpeg before 7.1 repeats frames in MP4 to fill gaps.
        "-fps_mode",
        "vfr",
    ]


def get_preset(codec: str) -> Preset:
    """The preset for a codec name, or ValueError."""
    if codec not in PRESETS:
        msg = f"codec must be one of {', '.join(PRESETS)}, got {codec}"
        raise ValueError(msg)
    return PRESETS[codec]


def _encoders() -> set[str]:
    """Names of the encoders in the installed FFmpeg."""
    lines = run_ffmpeg(["-v", "error", "-encoders"]).stdout.splitlines()
    return {fields[1] for line in lines if len(fields := line.split()) > 1}


def _available_av1(preset: Preset) -> Preset:
    """`preset`, or the same settings for libaom if FFmpeg has no SVT-AV1."""
    encoders = _encoders()
    if preset.library in encoders:
        return preset
    if _LIBAOM.library not in encoders:
        msg = f"this FFmpeg has no AV1 encoder ({preset.library} or {_LIBAOM.library}). Use h265 or another build"
        raise RuntimeError(msg)
    # SVT-AV1 speeds go up to 13, libaom's to 8.
    speed = str(min(int(preset.speed), int(_LIBAOM.speed))) if preset.speed.isdigit() else preset.speed
    return with_options(_LIBAOM, crf=preset.crf, speed=speed)


def _audio_kbps(bitrate: str) -> float:
    rate = str(bitrate)
    kbps = int(rate[:-1]) if rate.endswith(("k", "K")) else int(rate) / 1000
    if kbps <= 0:
        msg = "target size requires a positive audio bitrate"
        raise ValueError(msg)
    return kbps


def _with_auto_crf(preset: Preset, source: Path, *, min_ssim: float, dry_run: bool) -> Preset:
    if dry_run:
        return with_options(preset, crf="<auto>")
    choice = choose_crf(
        source, lambda crf: video_args(with_options(preset, crf=crf)), preset.candidates, min_ssim=min_ssim
    )
    return with_options(preset, crf=choice)


class NotWorthKeepingError(Exception):
    """The encode saves too little."""


def encode_target(source: Path, codec: str) -> Path:
    """The default output, `<stem>_<codec>.mp4`."""
    return source.with_name(f"{source.stem}_{codec}.mp4")


def _acceptance(
    source: Path, *, min_saving: float | None, compare: bool, audio: bool, max_mse: float
) -> Callable[[Path], None] | None:
    """The check that decides whether an encode may be published."""
    if (min_saving is None and not compare) or not source.is_file():
        return None
    size = max(1, source.stat().st_size)

    def accept(encoded: Path) -> None:
        saving = 100 * (1 - encoded.stat().st_size / size)
        if min_saving is not None and saving < min_saving:
            msg = f"Kept {source}: the encode saves {saving:.1f}%, less than {min_saving:g}%"
            raise NotWorthKeepingError(msg)
        if compare:
            compare_videos(source, encoded, audio=audio, max_mse=max_mse)

    return accept


def _check_options(
    *,
    crf: int | None,
    target_size: float | None,
    audio: str,
    auto_crf: bool,
    min_ssim: float,
    min_saving: float | None,
) -> None:
    msg = ""
    if crf is not None and target_size is not None:
        msg = "give either --crf or --target-size, not both"
    elif target_size is not None and audio == "copy":
        msg = "--target-size cannot be used with --audio copy"
    elif auto_crf and (crf is not None or target_size is not None):
        msg = "--auto-crf cannot be used with --crf or --target-size"
    elif not 0 < min_ssim <= 1:
        msg = f"min-ssim must be between 0 and 1, got {min_ssim}"
    elif min_saving is not None and not 0 <= min_saving < 100:  # noqa: PLR2004
        msg = f"min-saving is a percentage from 0 to below 100, got {min_saving}"
    if msg:
        raise ValueError(msg)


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
    auto_crf: bool = False,
    min_ssim: float = 0.97,
    min_saving: float | None = None,
    compare: bool = False,
    max_mse: float = MAX_MSE,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult | list[CommandResult]:
    """Re-encode a video as h265, h264 or av1 (MP4).

    Quality comes from `crf`, or `target_size` in MiB (two passes for x264/x265).
    Target size requires a known audio budget, so it cannot use `audio=copy`.
    `auto_crf` encodes a sample and picks the highest CRF that keeps `min_ssim`.
    `compare` checks the size, length, frames, picture and sound level against the
    original, allowing a mean squared error of `max_mse` in the picture. It also
    rejects a damaged or truncated original.
    `min_saving` discards an output that is not at least that many percent smaller.
    The original is never changed or deleted.
    Even a dry run reads the times of all frames, without decoding, because they decide the options it prints.
    On the command line the input can be a folder. Run it again to continue.
    There, use `--output` with `--overwrite` to write over an existing video.
    """
    preset = get_preset(codec)
    _check_options(
        crf=crf, target_size=target_size, audio=audio, auto_crf=auto_crf, min_ssim=min_ssim, min_saving=min_saving,
    )  # fmt: skip
    preset = with_options(preset, crf=preset.crf if crf is None else crf, speed=str(speed or preset.speed))
    source = Path(input_path)
    if source.is_dir():
        msg = f"encode one file at a time, got the folder {source}"
        raise IsADirectoryError(msg)
    output = Path(output_path) if output_path else encode_target(source, codec)
    check_output(output, [source], overwrite=overwrite)
    if codec == "av1" and (source.is_file() or not dry_run):
        preset = _available_av1(preset)
    if codec == "h265" and source.is_file() and has_one_frame(source):
        # x265 can give a lone frame no valid time, unless B-frames are off.
        preset = with_options(preset, extra=(*preset.extra, "-bf", "0"))
    sizing = target_size is not None
    info = None
    if sizing or source.is_file():
        info = media_info(source, need_duration=sizing, need_audio_duration=sizing and audio != "none")
    sound = audio_args(audio, info.audio_codec if info else "", audio_bitrate)
    head = ["-i", str(source), "-map", "0:V:0", "-map", "0:a:0?"]
    tail = [*sound, "-movflags", "+faststart"]
    bitrate = None
    if target_size is not None:
        assert info is not None  # noqa: S101
        kbps = _audio_kbps(audio_bitrate) if info.has_audio and audio != "none" else 0.0
        if kbps:
            tail = ["-c:a", "aac", "-b:a", audio_bitrate, "-movflags", "+faststart"]
        bitrate = video_bitrate(target_size, info.require_duration(), kbps, info.audio_duration)
    if auto_crf:
        preset = _with_auto_crf(preset, source, min_ssim=min_ssim, dry_run=dry_run)
    video = keep_frames(video_args(preset, bitrate=bitrate), source, output)
    if compare and any(":start_time=" in arg for arg in video):
        msg = f"cannot compare: {output.suffix[1:].upper()} needs the held frames of {source} repeated. Use MP4, MOV or MKV instead"
        raise ValueError(msg)
    args = [*head, *video, *tail]

    accept = _acceptance(source, min_saving=min_saving, compare=compare, audio=audio != "none", max_mse=max_mse)

    def publish(args: list[str]) -> CommandResult:
        try:
            return render(args, output, inputs=[source], accept=accept, overwrite=overwrite, dry_run=dry_run)
        except NotWorthKeepingError as exc:
            return skipped(str(exc))

    if bitrate and codec != "av1":
        with nullcontext(".") if dry_run else tempfile.TemporaryDirectory() as tmp:
            log = str(Path(tmp) / "pass")
            first = ["-i", file_arg(source), "-map", "0:V:0", *video, "-an"]
            analysis = run_ffmpeg(
                [*first, "-pass", "1", "-passlogfile", log, "-f", "null", os.devnull], dry_run=dry_run
            )
            result = publish([*args, "-pass", "2", "-passlogfile", log])
            return [analysis, result] if dry_run else result
    return publish(args)
