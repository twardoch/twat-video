"""Audio replacement and retiming; every verb muxes through `mux_args`."""
# this_file: src/twat_video/audio.py

import warnings
from collections.abc import Sequence
from pathlib import Path

from twat.common.files import check_output

from twat_video.ffmpeg import EVEN_SIZE, CommandResult, aac_bitrate, media_info, render
from twat_video.rates import FINE_TICKS, NOTICEABLE, count_shown, keep_frames, lost_frames
from twat_video.transform import default_output


def mux_args(
    video_path: str | Path,
    audio_path: str | Path,
    *,
    video_filter: str | None = None,
    shortest: bool = True,
) -> list[str]:
    """Picture from the first file, sound from the second."""
    args = ["-i", str(video_path), "-i", str(audio_path), "-map", "0:v:0", "-map", "1:a:0"]
    if video_filter:
        args += ["-vf", f"{video_filter},{EVEN_SIZE}", "-fps_mode", "passthrough", "-crf", "18"]
    else:
        args += ["-c:v", "copy"]
    args += ["-c:a", "aac", "-b:a", aac_bitrate(audio_path, "a:0")]
    return [*args, "-shortest"] if shortest else args


def dub(
    video_path: str | Path,
    audio_path: str | Path,
    output_path: str | Path | None = None,
    *,
    shortest: bool = True,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Replace a video's sound with the audio of another audio or video file.

    The picture is copied. The default output is `<audio stem>.<video ext>` beside
    the audio file.
    """
    output = output_path or Path(audio_path).with_suffix(Path(video_path).suffix)
    return render(
        mux_args(video_path, audio_path, shortest=shortest), output,
        inputs=[video_path, audio_path], overwrite=overwrite, dry_run=dry_run,
    )  # fmt: skip


def match_targets(sources: Sequence[Path], targets: Sequence[Path]) -> list[tuple[Path, Path]]:
    """(source, target) pairs where the target name starts with the source stem."""
    return [(s, t) for s in sources for t in targets if t.name.startswith(s.stem)]


def dub_folder(
    source_dir: str | Path,
    target_dir: str | Path,
    output_dir: str | Path,
    *,
    overwrite: bool = False,
    dry_run: bool = False,
) -> list[CommandResult]:
    """Give each `target_dir/<stem>*.mp4` the sound of `source_dir/<stem>.mp4`."""
    pairs = match_targets(sorted(Path(source_dir).glob("*.mp4")), sorted(Path(target_dir).glob("*.mp4")))
    if not pairs:
        msg = f"no file in {target_dir} is named after a file in {source_dir}"
        raise ValueError(msg)
    outputs = [Path(output_dir) / target.name for _, target in pairs]
    if len(set(outputs)) != len(outputs):
        msg = "several sources match the same target; rename them"
        raise ValueError(msg)
    inputs = [p for pair in pairs for p in pair]
    for output in outputs:
        check_output(output, inputs, overwrite=overwrite)
    return [
        dub(target, source, output, overwrite=overwrite, dry_run=dry_run)
        for (source, target), output in zip(pairs, outputs, strict=True)
    ]


def predub(
    video_path: str | Path,
    audio_path: str | Path,
    output_path: str | Path | None = None,
    *,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Retime the video to the length of the new audio, then use that audio."""
    info = media_info(video_path, need_duration=True)
    video = info.require_duration()
    audio = media_info(audio_path, need_audio_duration=True).audio_duration
    if audio <= 0:
        msg = "audio needs a known duration"
        raise ValueError(msg)
    uneven = bool(lost_frames(video_path, info.fps))
    stretch = audio / video
    retime = f"setpts={stretch:.8g}*PTS"
    # The time base of the file can be too coarse for frames that move closer together.
    # FFmpeg 9.1 can end the output at a held frame with -shortest. Both tracks have the same length anyway.
    args = mux_args(
        video_path, audio_path, video_filter=f"settb=1/{FINE_TICKS},{retime}" if uneven else retime, shortest=not uneven
    )
    output = output_path or default_output(video_path, "_predub")
    args = keep_frames(args, video_path, output, stretch=stretch if uneven else 1)

    def accept(temp: Path) -> None:
        total = count_shown(video_path)
        lost = total - count_shown(temp)
        if lost <= 0:
            return
        msg = f"{lost} of {total} frames of {video_path} were lost or have the same time as another"
        if uneven:
            raise RuntimeError(msg)
        if lost >= total * NOTICEABLE:
            warnings.warn(msg, RuntimeWarning, stacklevel=2)

    return render(
        args, output, inputs=[video_path, audio_path], accept=accept, overwrite=overwrite, dry_run=dry_run
    )  # fmt: skip
