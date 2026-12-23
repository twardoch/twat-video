"""Film grain and Ken Burns pan/zoom."""
# this_file: src/twat_video/effects.py

import random
from dataclasses import dataclass
from pathlib import Path

from twat_video.ffmpeg import EVEN_SIZE, CommandResult, aac_bitrate, media_info, render
from twat_video.noise import analyze_grain
from twat_video.rates import keep_frames

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"}
# preset -> (noise strength, saturation)
GRAIN_PRESETS = {1: (6, 0.85), 2: (10, 0.85), 3: (6, 1.0), 4: (10, 1.0)}


def grain(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    preset: int | None = None,
    strength: int | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Film grain: preset 1-4 (light/strong grain, muted/normal colour).

    1 is light and muted, 2 strong and muted, 3 light, 4 strong. Without a preset the
    picture decides, as `grain-info` shows. A preview of a missing file assumes 3.
    """
    source = Path(input_path)
    if preset is None:
        preset = 3 if dry_run and not source.exists() else analyze_grain(source)["preset"]
    if preset not in GRAIN_PRESETS:
        msg = f"preset must be one of {sorted(GRAIN_PRESETS)}, got {preset}"
        raise ValueError(msg)
    noise, saturation = GRAIN_PRESETS[preset]
    chain = (
        f"eq=contrast=1.1:saturation={saturation},unsharp=5:5:1:5:5:0,"
        f"noise=alls={strength if strength is not None else noise}:allf=t"
    )
    output = output_path or source.with_name(f"{source.stem}_grain{preset}{source.suffix}")
    args = [
        "-i", str(source), "-vf", f"{chain},{EVEN_SIZE}", "-c:v", "libx264", "-crf", "18",
        "-tune", "film", "-x264opts", "no-dct-decimate=1:no-fast-pskip=1", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", aac_bitrate(source),
    ]  # fmt: skip
    return render(keep_frames(args, source, output), output, inputs=[source], overwrite=overwrite, dry_run=dry_run)


@dataclass(frozen=True)
class Shot:
    """One still with its duration and start/end zoom and pan (pan 0..1)."""

    image: Path
    seconds: float
    zoom: tuple[float, float]
    pan_x: tuple[float, float] = (0.5, 0.5)
    pan_y: tuple[float, float] = (0.5, 0.5)


def plan_shots(images: list[Path], total: float, *, zoom: float = 1.5, seed: int | None = None) -> list[Shot]:
    """Shuffled shots of 3-7 s each, cycling the images until `total` is filled."""
    rng = random.Random(seed)  # noqa: S311
    order = rng.sample(images, len(images))
    shots: list[Shot] = []
    left = total
    while left > 1e-3:  # noqa: PLR2004
        if not order:
            order = rng.sample(images, len(images))
        seconds = min(rng.uniform(3, 7), left)
        shots.append(
            Shot(
                order.pop(), seconds,
                (rng.uniform(1, zoom), rng.uniform(1, zoom)),
                (rng.random(), rng.random()),
                (rng.random(), rng.random()),
            )
        )  # fmt: skip
        left -= seconds
    return shots


def shot_filter(shot: Shot, fps: int, width: int, height: int) -> str:
    """`zoompan` for one shot; the still is first enlarged to reduce jitter."""
    frames = max(1, round(shot.seconds * fps))
    step = f"on/{max(1, frames - 1)}"

    def between(pair: tuple[float, float]) -> str:
        return f"({pair[0]:.4f}+({pair[1] - pair[0]:.4f})*{step})"

    return (
        f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
        f"crop={width * 2}:{height * 2},"
        f"zoompan=z='{between(shot.zoom)}':x='(iw-iw/zoom)*{between(shot.pan_x)}'"
        f":y='(ih-ih/zoom)*{between(shot.pan_y)}':d={frames}:s={width}x{height}:fps={fps},"
        f"setsar=1,{EVEN_SIZE},format=yuv420p"
    )


def ken_burns_args(
    shots: list[Shot], *, fps: int, width: int, height: int, audio: str | Path | None = None, audio_duration: float = 0
) -> list[str]:
    """Arguments rendering the shots back to back, with an optional soundtrack."""
    args = [part for shot in shots for part in ("-i", str(shot.image))]
    if audio:
        args += ["-i", str(audio)]
    chains = [f"[{i}:v]{shot_filter(s, fps, width, height)}[v{i}]" for i, s in enumerate(shots)]
    labels = "".join(f"[v{i}]" for i in range(len(shots)))
    chains.append(f"{labels}concat=n={len(shots)}:v=1:a=0[v]")
    args += ["-filter_complex", ";".join(chains), "-map", "[v]", "-c:v", "libx264"]
    args += ["-pix_fmt", "yuv420p"]
    duration = sum(s.seconds for s in shots)
    if audio:
        args += ["-map", f"{len(shots)}:a:0", "-c:a", "aac"]
        if 0 < audio_duration < duration:
            delay_ms = round((duration - audio_duration) * 500)
            args += ["-af", f"adelay={delay_ms}:all=1,apad"]
    return [*args, "-t", f"{duration:g}"]


def ken_burns(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    duration: float | None = None,
    fps: int = 30,
    zoom: float = 1.5,
    size: str = "1920x1080",
    audio: str | Path | None = None,
    seed: int | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Pan/zoom video from one image, or a shuffled slideshow from a folder.

    A folder needs `duration` or `audio` (whose length is then used).
    """
    source = Path(input_path)
    width, height = (int(part) for part in str(size).split("x"))
    audio_duration = media_info(audio, need_audio_duration=True).audio_duration if audio else 0
    if duration is None and audio:
        duration = audio_duration
    if source.is_dir():
        images = sorted(p for p in source.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
        if not images or not duration:
            msg = "a folder needs images and --duration or --audio"
            raise ValueError(msg)
        shots = plan_shots(images, duration, zoom=max(zoom, 1.0), seed=seed)
    else:
        images = [source]
        shots = [Shot(source, duration or 5.0, (1.0, zoom))]
    base = source.resolve() if source.name in {"", ".."} else source
    output = output_path or base.with_name(f"{base.stem}_kenburns.mp4")
    args = ken_burns_args(shots, fps=fps, width=width, height=height, audio=audio, audio_duration=audio_duration)
    inputs = [*images, audio] if audio else images
    return render(args, output, inputs=inputs, overwrite=overwrite, dry_run=dry_run)
