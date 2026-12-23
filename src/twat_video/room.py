"""Room reverb on a video's sound, using pedalboard (the `reverb` extra)."""
# this_file: src/twat_video/room.py

import tempfile
from pathlib import Path
from typing import Any

from twat.common.files import check_output

from twat_video.audio import mux_args
from twat_video.ffmpeg import CommandResult, media_info, render
from twat_video.transform import default_output

# room_size, damping, wet_level, dry_level, freeze_mode
PRESETS: dict[str, tuple[float, float, float, float, float]] = {
    "tiny": (0.08, 0.85, 0.03, 0.97, 0.0),
    "small": (0.10, 0.75, 0.05, 0.95, 0.0),
    "medium": (0.15, 0.65, 0.10, 0.90, 0.0),
    "large": (0.40, 0.50, 0.25, 0.80, 0.0),
    "church": (0.70, 0.40, 0.35, 0.75, 0.0),
    "extreme": (0.95, 0.10, 0.70, 0.50, 0.1),
}


def settings(
    preset: str | None = None,
    *,
    room_size: float | None = None,
    damping: float | None = None,
    wet_level: float | None = None,
    dry_level: float | None = None,
    delay_ms: int = 0,
) -> dict[str, float]:
    """pedalboard.Reverb arguments: a preset, overridden by explicit values.

    With only a delay and no reverb option, the result is dry (delay only).
    """
    if preset is not None and preset not in PRESETS:
        msg = f"unknown preset {preset!r}; choose from {', '.join(PRESETS)}"
        raise ValueError(msg)
    explicit = {
        "room_size": room_size, "damping": damping,
        "wet_level": wet_level, "dry_level": dry_level,
    }  # fmt: skip
    base: tuple[float, ...] = PRESETS[preset] if preset else (0.5, 0.5, 0.33, 0.7, 0.0)
    if preset is None and delay_ms and all(v is None for v in explicit.values()):
        base = (0.5, 0.5, 0.0, 1.0, 0.0)
    values = dict(zip([*explicit, "freeze_mode"], base, strict=True))
    values.update({k: v for k, v in explicit.items() if v is not None})
    for name, value in values.items():
        if not 0.0 <= value <= 1.0:
            msg = f"{name} must be between 0 and 1, got {value}"
            raise ValueError(msg)
    return values


def _pedalboard() -> Any:
    try:
        import pedalboard  # noqa: PLC0415
        import pedalboard.io  # noqa: PLC0415
    except ImportError as exc:
        msg = "reverb needs pedalboard: pip install 'twat-video[reverb]'"
        raise ImportError(msg) from exc
    return pedalboard


def shift_samples(audio: Any, shift: int) -> Any:
    """Delay (`shift` > 0) or advance a (channels, samples) array, keeping its length."""
    import numpy as np  # noqa: PLC0415  # installed with pedalboard

    length = audio.shape[1]
    shift = max(-length, min(shift, length))
    moved = np.zeros_like(audio)
    if shift >= 0:
        moved[:, shift:] = audio[:, : length - shift]
    else:
        moved[:, :shift] = audio[:, -shift:]
    return moved


def process_wav(source: Path, target: Path, values: dict[str, float], delay_ms: int) -> None:
    """Shift by `delay_ms` (negative = earlier), then apply the reverb, same length."""
    board_module = _pedalboard()
    with board_module.io.AudioFile(str(source)) as reader:
        rate = reader.samplerate
        audio = reader.read(reader.frames)
    audio = shift_samples(audio, round(delay_ms * rate / 1000))
    board = board_module.Pedalboard([board_module.Reverb(**values)])
    with board_module.io.AudioFile(str(target), "w", rate, audio.shape[0]) as writer:
        writer.write(board(audio, rate))


def reverb(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    preset: str | None = None,
    room_size: float | None = None,
    damping: float | None = None,
    wet_level: float | None = None,
    dry_level: float | None = None,
    delay_ms: int = 0,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Add room reverb to a video's sound and/or shift it; the picture is copied."""
    values = settings(
        preset, room_size=room_size, damping=damping,
        wet_level=wet_level, dry_level=dry_level, delay_ms=delay_ms,
    )  # fmt: skip
    output = Path(output_path or default_output(input_path, "_reverb"))
    check_output(output, [input_path], overwrite=overwrite)
    if dry_run:
        args = mux_args(input_path, "<processed.wav>", shortest=False)
        return render(args, output, overwrite=overwrite, dry_run=True)
    _pedalboard()
    if not media_info(input_path).has_audio:
        msg = f"no audio stream in {input_path}"
        raise ValueError(msg)
    with tempfile.TemporaryDirectory() as tmp:
        raw, wet = Path(tmp) / "raw.wav", Path(tmp) / "wet.wav"
        render(["-i", str(input_path), "-vn", "-c:a", "pcm_s16le"], raw)
        process_wav(raw, wet, values, delay_ms)
        return render(
            mux_args(input_path, wet, shortest=False), output,
            inputs=[input_path], overwrite=overwrite,
        )  # fmt: skip
