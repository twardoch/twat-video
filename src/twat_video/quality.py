"""Pick a CRF by SSIM and compare videos with their originals."""
# this_file: src/twat_video/quality.py

import re
import tempfile
import warnings
from collections.abc import Callable, Sequence
from pathlib import Path

from twat_video.ffmpeg import EVEN_SIZE, count_frames, file_arg, media_info, run_ffmpeg
from twat_video.integrity import WINDOW, check_intact, picture_times, same_length, sound_levels

_SAMPLE_SECONDS = 8.0
MAX_MSE = 13.0  # mean squared error over the whole video, about 37 dB
_DAMAGED = 10  # one frame this many times over the limit is damaged, not merely compressed
_MAX_LEVEL = 3.0  # dB between the audio levels of the same moment
_MAX_LOSS = 20.0  # dB, counting the high frequencies that codecs drop
_MAX_DELAY = 0.1  # seconds between the start of picture and sound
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
            *(["-ss", f"{start:.3f}"] if start else []), "-i", file_arg(source), "-t", f"{_SAMPLE_SECONDS:g}", "-map", "0:V:0",
            "-vf", EVEN_SIZE, "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", "-pix_fmt", "yuv420p",
            str(reference),
        ])  # fmt: skip
        if not count_frames(reference):
            msg = f"cannot take a sample from {source}. Use --crf instead of --auto-crf"
            raise RuntimeError(msg)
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


def _level_change(before: list[float], after: list[float], limit: float) -> float | None:
    """The time in seconds where the levels are more than `limit` dB apart, or None."""
    for one, other in ((before, after), (after, before)):
        for i, level in enumerate(one[:-1]):  # the last piece can be a few samples long
            near = other[max(0, i - 1) : i + 2]  # codecs move sound by a few milliseconds
            if near and not min(near) - limit <= level <= max(near) + limit:
                return i * WINDOW
    return None


def _compare_sound(original: str | Path, encoded: str | Path, pictures: list[float | None]) -> str:
    """Why the first audio tracks differ in start, length or level, or an empty string.

    `pictures` holds the start of each picture.
    """
    sounds = [sound_levels(path) for path in (original, encoded)]
    delays = [
        sound - picture
        for (sound, _), picture in zip(sounds, pictures, strict=True)
        if sound is not None and picture is not None
    ]
    if len(delays) != len(sounds):
        return "the audio timing is unknown"
    if abs(delays[0] - delays[1]) > _MAX_DELAY:
        return f"audio starts {delays[1]:.2f}s after the picture, expected {delays[0]:.2f}s"
    levels = [level for _, level in sounds]
    lengths = [len(level) * WINDOW for level in levels]
    if not same_length(*lengths):
        return f"audio length {lengths[1]:.2f}s, expected {lengths[0]:.2f}s"
    if (at := _level_change(levels[0], levels[1], _MAX_LEVEL)) is None:
        # Sound above the low-pass can still vanish.
        full = [sound_levels(path, low_pass=False)[1] for path in (original, encoded)]
        at = _level_change(full[0], full[1], _MAX_LOSS)
    if at is not None:
        return f"audio level near {at:.1f}s"
    return ""


def compare_videos(original: str | Path, encoded: str | Path, *, audio: bool = True, max_mse: float = MAX_MSE) -> None:
    """Raise RuntimeError unless `encoded` matches the size, length, frames, picture and sound of `original`.

    An original that is damaged or shorter than it declares fails too, because a
    faithful copy of it would hide the loss.
    """
    check_intact(original)
    before, after = (media_info(path) for path in (original, encoded))
    (frames, shown), (encoded_frames, encoded_shown) = map(picture_times, (original, encoded))

    def fail(reason: str) -> None:
        msg = f"output does not match the original: {reason}"
        raise RuntimeError(msg)

    size = (before.width + before.width % 2, before.height + before.height % 2)
    if (after.width, after.height) != size:
        fail(f"size {after.width}x{after.height}, expected {size[0]}x{size[1]}")
    if encoded_frames != frames:
        fail(f"{encoded_frames} frames, expected {frames}")
    # Raw video has a frame rate but no times.
    length = shown[1] - shown[0] if shown else frames / before.fps if before.fps else None
    encoded_length = encoded_shown[1] - encoded_shown[0] if encoded_shown else None
    if not same_length(length, encoded_length):
        known = [f"{d:.2f}s" if d else "unknown" for d in (encoded_length, length)]
        fail(f"length {known[0]}, expected {known[1]}")
    if audio and before.has_audio:
        if not after.has_audio:
            fail("audio is missing")
        if reason := _compare_sound(original, encoded, [span[0] if span else None for span in (shown, encoded_shown)]):
            fail(reason)
    graph = f"[0:v:0]{_PAIR},format=yuv420p[a];[1:V:0]{_PAIR},{EVEN_SIZE},format=yuv420p[b];[a][b]psnr=stats_file=-"
    result = run_ffmpeg(
        ["-i", file_arg(encoded), "-i", file_arg(original), "-filter_complex", graph, "-f", "null", "-"]
    )
    errors = [float(value) for value in re.findall(r"mse_avg:([\d.]+)", result.stdout)]
    if len(errors) != frames:
        fail(f"picture compared in {len(errors)} of {frames} frames")
    if (mean := sum(errors) / len(errors)) > max_mse or max(errors) > _DAMAGED * max_mse:
        fail(f"picture error is {mean:.1f} on average (--max-mse {max_mse:g}) and {max(errors):.1f} at worst")
