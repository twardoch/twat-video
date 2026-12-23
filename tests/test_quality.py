"""Grain analysis, automatic CRF, output comparison and replacing originals."""
# this_file: tests/test_quality.py

import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from twat_video import analyze_grain, encode_video, grain
from twat_video.encode import PRESETS, video_args
from twat_video.ffmpeg import media_info, run_ffmpeg
from twat_video.quality import choose_crf, compare_videos


def make_noise(path: Path, *, noise: int = 0, saturation: float = 1, seconds: float = 1, crf: int = 16) -> Path:
    """A colour pattern with a known amount of grain."""
    source = f"testsrc2=size=320x240:rate=25:duration={seconds},noise=alls={noise}:allf=t,eq=saturation={saturation}"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, "-c:v", "libx264", "-crf", str(crf),
         "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )  # fmt: skip
    return path


@pytest.fixture
def fat(tmp_path: Path, clips: dict[str, Path]) -> Path:
    """A clip with sound whose picture is stored losslessly, so any re-encode is smaller."""
    path = tmp_path / "fat.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clips["sound"]), "-c:v", "libx264", "-qp", "0", "-preset", "ultrafast",
         "-c:a", "copy", str(path)],
        check=True,
    )  # fmt: skip
    return path


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize(("noise", "saturation", "preset"), [(20, 1, 1), (0, 1, 2), (20, 0, 3), (0, 0, 4)])
def test_grain_when_no_preset_then_follows_the_picture(
    tmp_path: Path, noise: int, saturation: float, preset: int
) -> None:
    source = make_noise(tmp_path / "a.mp4", noise=noise, saturation=saturation)
    info = analyze_grain(source)
    assert info["preset"] == preset, info
    assert info["width"] == 320 and info["codec"] == "h264" and info["duration"] == pytest.approx(1, abs=0.1)
    assert grain(source, dry_run=True).outputs == (tmp_path / f"a_grain{preset}.mp4",)


@pytest.mark.usefixtures("clips")
def test_analyze_grain_when_audio_outlasts_picture_then_uses_the_first_frame(tmp_path: Path) -> None:
    from conftest import make_ramp

    assert analyze_grain(make_ramp(tmp_path / "a.mkv", seconds=0.2, audio_seconds=4))["preset"] == 4


def test_grain_when_input_missing_then_only_a_preview_works(tmp_path: Path) -> None:
    missing = tmp_path / "missing.mp4"
    assert grain(missing, dry_run=True).outputs == (tmp_path / "missing_grain3.mp4",)
    with pytest.raises(FileNotFoundError):
        grain(missing)


@pytest.mark.usefixtures("clips")
def test_choose_crf_when_detail_varies_then_quality_varies(tmp_path: Path) -> None:
    from dataclasses import replace

    fast = replace(PRESETS["h265"], speed="ultrafast")

    def build(crf: int) -> list[str]:
        return video_args(replace(fast, crf=crf))

    source = make_noise(tmp_path / "a.mp4", noise=12)
    candidates = (23, 26, 28, 30)
    assert choose_crf(source, build, candidates, min_ssim=0.1) == 30
    with pytest.warns(RuntimeWarning, match="SSIM"):
        assert choose_crf(source, build, candidates, min_ssim=0.9999) == 23


def test_encode_when_auto_crf_then_uses_the_choice(tmp_path: Path, clips: dict[str, Path]) -> None:
    with patch("twat_video.encode.choose_crf", return_value=28) as choose:
        preview = encode_video(clips["sound"], tmp_path / "a.mp4", auto_crf=True, dry_run=True)
        assert not choose.called and "<auto>" in preview.command
        result = encode_video(clips["sound"], tmp_path / "a.mp4", auto_crf=True, min_ssim=0.95, speed="ultrafast")
    assert result.command[result.command.index("-crf") + 1] == "28"
    assert choose.call_args.kwargs["min_ssim"] == 0.95


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"auto_crf": True, "crf": 20}, "auto"),
        ({"auto_crf": True, "target_size": 1}, "auto"),
        ({"auto_crf": True, "min_ssim": 97}, "between 0 and 1"),
        ({"min_saving": 100}, "min-saving"),
        ({"min_saving": -1}, "min-saving"),
        ({"replace": True}, "--overwrite"),
        ({"replace": True, "overwrite": True, "output_path": "b.mp4"}, "output path"),
    ],
)
def test_encode_when_options_conflict_then_refuses(options: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        encode_video("a.mp4", dry_run=True, **options)


def test_encode_when_folder_then_never_reaches_ffmpeg(tmp_path: Path) -> None:
    with patch("twat_video.encode.render", side_effect=AssertionError), pytest.raises(IsADirectoryError):
        encode_video(tmp_path)


def test_encode_when_saving_too_small_then_discards_output(tmp_path: Path, fat: Path) -> None:
    target = tmp_path / "out.mp4"
    target.write_bytes(b"old")
    result = encode_video(fat, target, crf=0, codec="h264", min_saving=99, overwrite=True)
    assert result.outputs == () and "99%" in result.stderr
    assert target.read_bytes() == b"old"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fat.mp4", "out.mp4"]
    assert encode_video(fat, target, min_saving=10, speed="ultrafast", overwrite=True).outputs == (target,)


def test_compare_when_picture_or_length_differs_then_raises(tmp_path: Path, clips: dict[str, Path]) -> None:
    source = clips["sound"]
    good = encode_video(source, tmp_path / "good.mp4", codec="h264", crf=18, compare=True).outputs[0]
    compare_videos(source, good)
    changes = {
        "frames": ["-frames:v", "20"],
        "picture": ["-vf", "drawbox=enable='eq(n,12)':color=white:t=fill"],
        "size": ["-vf", "scale=80:60"],
        "audio": ["-an"],
    }
    for word, change in changes.items():
        bad = tmp_path / f"{word}.mp4"
        run_ffmpeg(["-i", str(source), *change, "-crf", "10", str(bad)])
        with pytest.raises(RuntimeError, match=word):
            compare_videos(source, bad)
    compare_videos(source, tmp_path / "audio.mp4", audio=False)


def test_encode_when_comparison_fails_then_keeps_the_original(tmp_path: Path, fat: Path) -> None:
    before = fat.read_bytes()
    with pytest.raises(RuntimeError, match="max-mse"):
        encode_video(fat, codec="h264", crf=51, replace=True, overwrite=True)
    assert fat.read_bytes() == before and list(tmp_path.iterdir()) == [fat]
    assert encode_video(fat, codec="h264", crf=51, max_mse=5000, replace=True, overwrite=True).outputs == (fat,)


def test_replace_when_mp4_then_swaps_in_place(tmp_path: Path, fat: Path) -> None:
    size = fat.stat().st_size
    fat.chmod(0o640)
    mode = fat.stat().st_mode
    result = encode_video(fat, crf=18, speed="ultrafast", replace=True, overwrite=True)
    assert result.outputs == (fat,) and list(tmp_path.iterdir()) == [fat]
    assert fat.stat().st_size < size and media_info(fat).video_codec == "hevc" and fat.stat().st_mode == mode


def test_replace_when_other_container_then_original_goes_last(tmp_path: Path, fat: Path) -> None:
    movie = fat.rename(tmp_path / "clip.mov")
    taken = tmp_path / "clip.mp4"
    taken.write_bytes(b"unrelated")
    with pytest.raises(FileExistsError):
        encode_video(movie, crf=18, speed="ultrafast", replace=True, overwrite=True)
    assert taken.read_bytes() == b"unrelated" and movie.exists()
    taken.unlink()
    assert encode_video(movie, crf=18, speed="ultrafast", replace=True, overwrite=True).outputs == (taken,)
    assert list(tmp_path.iterdir()) == [taken]


def test_replace_when_saving_small_then_default_minimum_keeps_original(tmp_path: Path, clips: dict) -> None:
    source = Path(shutil.copy(clips["sound"], tmp_path / "a.mp4"))
    before = source.read_bytes()
    result = encode_video(source, codec="h264", crf=1, replace=True, overwrite=True)
    assert result.outputs == () and "10%" in result.stderr and source.read_bytes() == before


@pytest.mark.parametrize("kind", ["audio", "depth", "symlink"])
def test_replace_when_something_would_be_lost_then_refuses(tmp_path: Path, fat: Path, kind: str) -> None:
    source = tmp_path / "source.mp4"
    if kind == "symlink":
        source.symlink_to(fat)
    elif kind == "audio":
        run_ffmpeg(["-i", str(fat), "-map", "0:v", "-map", "0:a", "-map", "0:a", "-c", "copy", str(source)])
    else:
        run_ffmpeg(["-i", str(fat), "-pix_fmt", "yuv420p10le", "-c:v", "libx264", str(source)])
    before = source.read_bytes()
    with pytest.raises(ValueError, match="replace"):
        encode_video(source, replace=True, overwrite=True)
    assert source.read_bytes() == before


def test_replace_when_original_changes_during_encode_then_keeps_it(fat: Path) -> None:
    from twat_video import encode

    def render(*args: object, **kwargs: object) -> object:
        with fat.open("ab") as handle:
            handle.write(b"edit")
        return original(*args, **kwargs)

    original = encode.render
    with patch("twat_video.encode.render", render), pytest.raises(RuntimeError, match="changed"):
        encode_video(fat, speed="ultrafast", replace=True, overwrite=True)
    assert fat.read_bytes().endswith(b"edit")
