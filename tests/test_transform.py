"""Geometry math and rendered geometry."""
# this_file: tests/test_transform.py

import subprocess
from pathlib import Path

import pytest

from twat_video import crop_scale, half, mask_half, negate
from twat_video.ffmpeg import media_info
from twat_video.transform import Rect, crop_scale_filter, parse_geometry, resolve_crop


def test_parse_geometry_when_one_side_then_other_is_none() -> None:
    assert parse_geometry("1280x") == ("1280", None)
    assert parse_geometry("x50%") == (None, "50%")
    for bad in ("x", "1280", "axb", "1x2x3"):
        with pytest.raises(ValueError, match="size spec"):
            parse_geometry(bad)


def test_resolve_crop_when_ratio_then_centred_and_even() -> None:
    assert resolve_crop((1920, 1080), "4:3") == Rect(1440, 1080, 240, 0)


def test_resolve_crop_when_side_fixed_then_anchored() -> None:
    assert resolve_crop((100, 100), "50x50", left=10, bottom="10%") == Rect(50, 50, 10, 40)
    assert resolve_crop((100, 100), None, left=10, right=20) == Rect(70, 100, 10, 0)


def test_resolve_crop_when_impossible_then_raises() -> None:
    with pytest.raises(ValueError, match="does not fit"):
        resolve_crop((100, 100), "200x")
    with pytest.raises(ValueError, match="even"):
        resolve_crop((100, 100), "51x")


def test_crop_scale_filter_when_post_scale_then_crop_first() -> None:
    assert crop_scale_filter((200, 100), crop="100x", scale="50%x", post_scale=True) == (
        "crop=100:100:50:0,scale=100:100:flags=lanczos"
    )
    assert crop_scale_filter((200, 100), scale="x50", crop="50x") == "scale=100:50:flags=lanczos,crop=50:50:25:0"
    assert "scale=100:50:flags=lanczos" in crop_scale("a.mp4", scale="100x50", dry_run=True).command


def test_crop_scale_when_nothing_asked_then_raises() -> None:
    with pytest.raises(ValueError, match="nothing to do"):
        crop_scale_filter((10, 10))


def test_crop_scale_when_rendered_then_has_size_and_audio(tmp_path: Path, clips: dict) -> None:
    out = tmp_path / "out.mp4"
    crop_scale(clips["sound"], out, scale="50%x", crop="1:1")
    info = media_info(out)
    assert (info.width, info.height, info.has_audio) == (60, 60, True)


@pytest.mark.parametrize("name", ["sound", "silent"])
def test_half_mask_negate_when_rendered_then_sized(tmp_path: Path, clips: dict, name: str) -> None:
    half(clips[name], tmp_path / "half.mp4", sharpen=True)
    mask_half(clips[name], tmp_path / "mask.mp4", half="R", color=0)
    mask_half(clips[name], tmp_path / "cut.mp4", crop=True)
    negate(clips[name], tmp_path / "neg.mp4")
    infos = {p.stem: media_info(p) for p in tmp_path.iterdir()}
    sizes = {name: (info.width, info.height) for name, info in infos.items()}
    assert sizes == {"half": (80, 60), "mask": (160, 120), "cut": (80, 120), "neg": (160, 120)}


def test_mask_half_when_bad_side_or_color_then_raises() -> None:
    with pytest.raises(ValueError, match="L or R"):
        mask_half("a.mp4", half="x", dry_run=True)
    with pytest.raises(ValueError, match="hex"):
        mask_half("a.mp4", color="red", dry_run=True)


def test_mask_and_negate_when_ramp_then_right_black_and_brightness_inverted(tmp_path: Path, clips: dict) -> None:
    from conftest import gray_values

    original = gray_values(clips["ramp"])
    neg, mask = tmp_path / "neg.mp4", tmp_path / "mask.mp4"
    negate(clips["ramp"], neg)
    mask_half(clips["ramp"], mask, half="R", color="#000000")
    assert gray_values(neg) == pytest.approx([255 - value for value in original], abs=7)
    pixels = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(mask), "-vf", "scale=2:1:flags=neighbor,format=gray",
         "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
    )  # fmt: skip
    assert list(pixels[::2]) == pytest.approx(original, abs=2)
    assert max(pixels[1::2]) <= 2
