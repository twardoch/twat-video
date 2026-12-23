"""Geometry and pixel operations: crop/scale, halving, half masks and negatives."""
# this_file: src/twat_video/transform.py

import re
from pathlib import Path
from typing import NamedTuple

from twat_video.ffmpeg import EVEN_SIZE, CommandResult, media_info, render
from twat_video.rates import keep_frames

Measure = str | int


class Rect(NamedTuple):
    """A crop rectangle in ffmpeg's `crop=w:h:x:y` order."""

    width: int
    height: int
    x: int
    y: int


def default_output(input_path: str | Path, suffix: str, ext: str | None = None) -> Path:
    """`clip.mp4` -> `clip<suffix>.mp4` beside the input."""
    source = Path(input_path)
    return source.with_name(f"{source.stem}{suffix}{ext or source.suffix}")


def parse_measure(value: Measure, axis: int, *, allow_zero: bool = False) -> int:
    """Pixels (`640`) or a percentage of `axis` (`50%`)."""
    text = str(value).strip()
    if text.endswith("%"):
        number = int(axis * float(text[:-1]) / 100)
    else:
        number = int(text)
    if number < 0 or (number == 0 and not allow_zero):
        msg = f"expected a {'non-negative' if allow_zero else 'positive'} size: {value}"
        raise ValueError(msg)
    return number


def parse_geometry(spec: str) -> tuple[str | None, str | None]:
    """Split `WIDTHx`, `WIDTHxHEIGHT` or `xHEIGHT`."""
    match = re.fullmatch(r"\s*([\d.]+%?)?x([\d.]+%?)?\s*", str(spec))
    if not match or not any(match.groups()):
        msg = f"invalid size spec (use WIDTHx, WIDTHxHEIGHT or xHEIGHT): {spec}"
        raise ValueError(msg)
    return match.group(1), match.group(2)


def _even(value: int, label: str) -> int:
    if value <= 0 or value % 2:
        msg = f"{label} must be positive and even, got {value}"
        raise ValueError(msg)
    return value


def resolve_scale(spec: str, frame: tuple[int, int], original: tuple[int, int]) -> tuple[int, int]:
    """Target size for `spec`; a missing side keeps the aspect of `frame`."""
    width_token, height_token = parse_geometry(spec)
    width = parse_measure(width_token, original[0]) if width_token else None
    height = parse_measure(height_token, original[1]) if height_token else None
    if width is None:
        assert height is not None  # noqa: S101  # parse_geometry guarantees one side
        width = max(2, round(frame[0] * height / frame[1] / 2) * 2)
    if height is None:
        height = max(2, round(frame[1] * width / frame[0] / 2) * 2)
    return _even(width, "scale width"), _even(height, "scale height")


def _axis(size: int, start: int | None, end: int | None, target: int | None, name: str) -> tuple[int, int]:
    """(offset, length) along one axis from fixed paddings and/or a target length."""
    if (start is not None and end is not None) or target is None:
        length = size - (start or 0) - (end or 0)
        return start or 0, _even(length, f"{name} crop size")
    target = _even(target, f"{name} crop size")
    spare = size - target
    if spare < 0 or (start or 0) > spare or (end or 0) > spare:
        msg = f"{name} crop of {target} does not fit in {size}"
        raise ValueError(msg)
    if start is not None:
        return start, target
    if end is not None:
        return spare - end, target
    return spare // 2, target


def resolve_crop(
    frame: tuple[int, int],
    crop: str | None = None,
    *,
    top: Measure | None = None,
    right: Measure | None = None,
    bottom: Measure | None = None,
    left: Measure | None = None,
) -> Rect:
    """Crop rectangle from a `W:H` ratio or `WxH` size plus optional side paddings.

    Unset (or `auto`) sides are flexible, so the crop is centred on that axis.
    """
    width, height = frame
    sides = [
        None if side is None or str(side) == "auto" else parse_measure(side, axis, allow_zero=True)
        for side, axis in ((top, height), (right, width), (bottom, height), (left, width))
    ]
    up, after, down, before = sides
    target_w = target_h = None
    free_w = width - (before or 0) - (after or 0)
    free_h = height - (up or 0) - (down or 0)
    if free_w <= 0 or free_h <= 0:
        msg = "side paddings leave nothing to crop"
        raise ValueError(msg)
    if crop and ":" in crop:
        ratio_w, ratio_h = (int(part) for part in crop.split(":"))
        if ratio_w <= 0 or ratio_h <= 0:
            msg = f"invalid crop ratio: {crop}"
            raise ValueError(msg)
        if free_w * ratio_h <= free_h * ratio_w:
            target_w, target_h = free_w, free_w * ratio_h // ratio_w
        else:
            target_w, target_h = free_h * ratio_w // ratio_h, free_h
        target_w, target_h = target_w // 2 * 2, target_h // 2 * 2
    elif crop:
        width_token, height_token = parse_geometry(crop)
        target_w = parse_measure(width_token, width) if width_token else None
        target_h = parse_measure(height_token, height) if height_token else None
    x, crop_w = _axis(width, before, after, target_w, "horizontal")
    y, crop_h = _axis(height, up, down, target_h, "vertical")
    return Rect(crop_w, crop_h, x, y)


def crop_scale_filter(
    frame: tuple[int, int],
    *,
    crop: str | None = None,
    scale: str | None = None,
    top: Measure | None = None,
    right: Measure | None = None,
    bottom: Measure | None = None,
    left: Measure | None = None,
    post_scale: bool = False,
) -> str:
    """The `-vf` chain. Scale runs first unless `post_scale`, which crops first."""
    cropping = crop is not None or any(s is not None for s in (top, right, bottom, left))
    if not cropping and scale is None:
        msg = "nothing to do: give --scale, --crop or a side padding"
        raise ValueError(msg)
    sides = {"top": top, "right": right, "bottom": bottom, "left": left}
    filters: list[str] = []
    current = frame
    if scale is not None and not post_scale:
        current = resolve_scale(scale, frame, frame)
        filters.append(f"scale={current[0]}:{current[1]}:flags=lanczos")
    if cropping:
        rect = resolve_crop(current, crop, **sides)
        filters.append(f"crop={rect.width}:{rect.height}:{rect.x}:{rect.y}")
        current = rect.width, rect.height
    if scale is not None and post_scale:
        width, height = resolve_scale(scale, current, frame)
        filters.append(f"scale={width}:{height}:flags=lanczos")
    return ",".join(filters)


def crop_scale(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    crop: str | None = None,
    scale: str | None = None,
    top: Measure | None = None,
    right: Measure | None = None,
    bottom: Measure | None = None,
    left: Measure | None = None,
    post_scale: bool = False,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Scale and/or crop a video.

    `scale` is `WIDTHx`, `WIDTHxHEIGHT` or `xHEIGHT` (pixels or %); `crop` is the
    same, or a ratio such as `4:3`. Sides are pixels, %, or `auto`.
    """
    sides = (top, right, bottom, left)
    # A plain WxH scale needs no probe; everything else depends on the source size.
    fixed = scale is not None and re.fullmatch(r"\d+x\d+", str(scale))
    if fixed and crop is None and all(side is None for side in sides):
        width, height = (int(part) for part in str(scale).split("x"))
        chain = f"scale={_even(width, 'scale width')}:{_even(height, 'scale height')}:flags=lanczos"
    else:
        info = media_info(input_path)
        chain = crop_scale_filter(
            (info.width, info.height),
            crop=crop,
            scale=scale,
            top=top,
            right=right,
            bottom=bottom,
            left=left,
            post_scale=post_scale,
        )
    output = output_path or default_output(input_path, "_cropscale")
    args = ["-i", str(input_path), "-vf", chain, "-c:a", "copy"]
    return render(
        keep_frames(args, input_path, output), output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run
    )


def half(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    sharpen: bool = False,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Halve both dimensions with Lanczos, optionally sharpening slightly."""
    output = output_path or default_output(input_path, "-50")
    chain = r"scale=max(2\,trunc(iw/4)*2):max(2\,trunc(ih/4)*2):flags=lanczos"
    if sharpen:
        chain += ",unsharp=3:3:0.5"
    args = [
        "-i", str(input_path), "-map", "0:V:0", "-map", "0:a?",
        "-vf", chain, "-pix_fmt", "yuv420p", "-c:a", "copy",
    ]  # fmt: skip
    return render(
        keep_frames(args, input_path, output), output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run
    )


def color_hex(value: str | int) -> str:
    """Parse six hex digits with an optional #, allowing Fire's integer conversion."""
    digits = f"{value:06d}" if isinstance(value, int) else str(value).removeprefix("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", digits):
        msg = f"color must be six hex digits, got {value}"
        raise ValueError(msg)
    return digits


def mask_half(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    half: str = "L",
    crop: bool = False,
    color: str = "FFFFFF",
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Paint the left (`L`) or right (`R`) half with `color`, or crop it away."""
    side = str(half).upper()
    if side not in {"L", "R"}:
        msg = f"half must be L or R, got {half}"
        raise ValueError(msg)
    hex_color = color_hex(color)
    if crop:
        x = "iw/2" if side == "L" else "0"
        chain = f"crop=trunc(iw/4)*2:ih:{x}:0"
        suffix = f"_cropped_{side.lower()}"
    else:
        x = "0" if side == "L" else "iw/2"
        chain = f"drawbox=x={x}:y=0:w=iw/2:h=ih:color=0x{hex_color}:t=fill"
        suffix = f"_{hex_color}_{side.lower()}"
    output = output_path or default_output(input_path, suffix)
    args = ["-i", str(input_path), "-vf", f"{chain},{EVEN_SIZE}", "-c:a", "copy"]
    return render(
        keep_frames(args, input_path, output), output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run
    )


def negate(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Invert the colours of a video."""
    output = output_path or default_output(input_path, "_neg")
    args = ["-i", str(input_path), "-vf", f"negate,{EVEN_SIZE}", "-c:a", "copy"]
    return render(
        keep_frames(args, input_path, output), output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run
    )
