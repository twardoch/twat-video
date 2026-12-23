"""Pick a CRF by SSIM and compare an encoded video with its original."""
# this_file: src/twat_video/quality.py

import re
import tempfile
import warnings
from collections.abc import Callable, Sequence
from pathlib import Path

from twat_video.ffmpeg import EVEN_SIZE, file_arg, media_info, run_ffmpeg

_SAMPLE_SECONDS = 8.0
MAX_MSE = 13.0  # mean squared error over the whole video, about 37 dB
_DAMAGED = 10  # one frame this many times over the limit is damaged, not merely compressed
# Pair frames by number. Containers round timestamps differently.
_PAIR = "settb=1/1000,setpts=N*40"


def measure_ssim(reference: str | Path, candidate: str | Path) -> float:
    """Mean SSIM of two videos with the same size and frames."""
    graph = f"[0:v:0]{_PAIR}[a];[1:v:0]{_PAIR}[b];[a][b]ssim"
    result = run_ffmpeg(
        ["-i", file_arg(candidate), "-i", file_arg(reference), "-filter_complex", graph, "-f", "null", "-"]
    )
    score = re.search(r"SSIM .*All:([\d.]+)", result.stderr)
    if score is None:
        msg = "cannot read the SSIM score from ffmpeg"
        raise RuntimeError(msg)
    return float(score[1])


def choose_crf(
    source: Path, build: Callable[[int], list[str]], candidates: Sequence[int], *, min_ssim: float = 0.97
) -> int:
    """Highest candidate CRF that keeps `min_ssim` on a sample from the middle.

    `build` returns the video options for one CRF, so the sample is encoded like the output.
    """
    duration = media_info(source, need_duration=True).require_duration()
    start = max(0.0, (duration - _SAMPLE_SECONDS) / 2)
    with tempfile.TemporaryDirectory() as tmp:
        reference = Path(tmp) / "reference.mp4"
        run_ffmpeg([
            "-ss", f"{start:.3f}", "-i", file_arg(source), "-t", f"{_SAMPLE_SECONDS:g}", "-map", "0:v:0",
            "-vf", EVEN_SIZE, "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", "-pix_fmt", "yuv420p",
            str(reference),
        ])  # fmt: skip
        chosen = None
        for crf in candidates:
            candidate = Path(tmp) / f"{crf}.mp4"
            run_ffmpeg(["-i", str(reference), *build(crf), "-an", str(candidate)])
            if measure_ssim(reference, candidate) < min_ssim:
                break
            chosen = crf
    if chosen is None:
        chosen = candidates[0]
        warnings.warn(f"No CRF keeps SSIM {min_ssim:g}. Using {chosen}.", RuntimeWarning, stacklevel=2)
    return chosen


def same_length(before: float | None, after: float | None) -> bool:
    """Unknown lengths pass; otherwise allow half a second or 1%."""
    return not before or not after or abs(before - after) <= max(0.5, before * 0.01)


def compare_videos(original: str | Path, encoded: str | Path, *, audio: bool = True, max_mse: float = MAX_MSE) -> None:
    """Raise RuntimeError unless `encoded` matches the size, length, frames, picture and sound of `original`."""
    before, after = (media_info(path, exact=True, need_audio_duration=audio) for path in (original, encoded))

    def fail(reason: str) -> None:
        msg = f"output does not match the original: {reason}"
        raise RuntimeError(msg)

    size = (before.width + before.width % 2, before.height + before.height % 2)
    if (after.width, after.height) != size:
        fail(f"size {after.width}x{after.height}, expected {size[0]}x{size[1]}")
    if after.frames != before.frames:
        fail(f"{after.frames} frames, expected {before.frames}")
    if not same_length(before.duration, after.duration):
        fail(f"length {after.duration:.2f}s, expected {before.duration:.2f}s")
    if audio and before.has_audio:
        if not after.has_audio:
            fail("audio is missing")
        if not same_length(before.audio_duration, after.audio_duration):
            fail(f"audio length {after.audio_duration:.2f}s, expected {before.audio_duration:.2f}s")
    graph = f"[0:v:0]{_PAIR},format=yuv420p[a];[1:v:0]{_PAIR},{EVEN_SIZE},format=yuv420p[b];[a][b]psnr=stats_file=-"
    result = run_ffmpeg(
        ["-i", file_arg(encoded), "-i", file_arg(original), "-filter_complex", graph, "-f", "null", "-"]
    )
    errors = [float(value) for value in re.findall(r"mse_avg:([\d.]+)", result.stdout)]
    if len(errors) != before.frames:
        fail(f"picture compared in {len(errors)} of {before.frames} frames")
    if (mean := sum(errors) / len(errors)) > max_mse or max(errors) > _DAMAGED * max_mse:
        fail(f"picture error is {mean:.1f} on average (--max-mse {max_mse:g}) and {max(errors):.1f} at worst")
