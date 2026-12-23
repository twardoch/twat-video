"""Thin optional video adapters to twat_genai."""
# this_file: src/twat_video/genai.py

from __future__ import annotations

import os
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from twat_genai import MediaResult

_VIDEO = {"t2v", "i2v"}


class MissingBackendError(ValueError):
    """No video backend was selected."""


def _api() -> ModuleType:
    try:
        return import_module("twat_genai")
    except ImportError as exc:
        msg = "Video generation requires the genai extra. Install 'twat-video[genai]' and configure a video provider."
        raise RuntimeError(msg) from exc


def video_backends() -> dict[str, list[str]]:
    """List video operations by backend without loading any providers."""
    return {
        entry["name"]: sorted(ops)
        for entry in _api().list_backends()
        if (ops := _VIDEO.intersection(entry["operations"]))
    }


def _backend(backend: str | None) -> str:
    if name := os.getenv("TWAT_VIDEO_BACKEND") if backend is None else backend:
        return name
    msg = f"Choose --backend or set TWAT_VIDEO_BACKEND. Video backends: {', '.join(video_backends())}"
    raise MissingBackendError(msg)


def _makes_video(model: dict[str, Any]) -> bool:
    """Use whichever label the backend supplies. Unlabelled models are kept."""
    operations = model.get("operations", model.get("operation"))
    if operations is not None:
        return not _VIDEO.isdisjoint([operations] if isinstance(operations, str) else operations)
    if kind := model.get("kind"):
        return "video" in kind.lower()
    tool = str(model.get("tool") or model.get("command") or "").lower()
    return "video" in tool or not ("image" in tool or "audio" in tool)


def video_models(backend: str | None = None) -> list[str]:
    """List model IDs, retaining unlabelled models on video-capable backends."""
    name = _backend(backend)
    if name not in video_backends():
        msg = f"Not a video backend: {name}"
        raise ValueError(msg)
    return [model["id"] for model in _api().list_models(name) if _makes_video(model)]


def _options(**options: Any) -> dict[str, Any]:
    """Leave unspecified video settings to the backend."""
    return {key: value for key, value in options.items() if value is not None}


def generate_video(
    prompt: str,
    *,
    backend: str | None = None,
    model: str | None = None,
    output: str | Path | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
    negative_prompt: str | None = None,
    size: str | None = None,
    ratio: str | None = None,
    duration: float | None = None,
    seed: int | None = None,
    **params: Any,
) -> MediaResult:
    """Generate a video from text. Extra options go to the selected backend."""
    result: MediaResult = _api().generate(
        "t2v",
        prompt,
        backend=_backend(backend),
        model=model,
        output=output,
        overwrite=overwrite,
        dry_run=dry_run,
        **_options(negative_prompt=negative_prompt, size=size, ratio=ratio, duration=duration, seed=seed),
        **params,
    )
    return result


def animate_image(
    image: str | Path,
    prompt: str,
    *,
    last_frame: str | Path | None = None,
    backend: str | None = None,
    model: str | None = None,
    output: str | Path | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
    negative_prompt: str | None = None,
    size: str | None = None,
    ratio: str | None = None,
    duration: float | None = None,
    seed: int | None = None,
    **params: Any,
) -> MediaResult:
    """Animate one image path or URL, optionally ending on a second image."""
    result: MediaResult = _api().generate(
        "i2v",
        prompt,
        images=(image,) if last_frame is None else (image, last_frame),
        backend=_backend(backend),
        model=model,
        output=output,
        overwrite=overwrite,
        dry_run=dry_run,
        **_options(negative_prompt=negative_prompt, size=size, ratio=ratio, duration=duration, seed=seed),
        **params,
    )
    return result


def query(backend: str, job_id: str, *, output: str | Path | None = None, overwrite: bool = False) -> MediaResult:
    """Check a job once and save any completed files."""
    result: MediaResult = _api().query(backend, job_id, output=output, overwrite=overwrite)
    return result
