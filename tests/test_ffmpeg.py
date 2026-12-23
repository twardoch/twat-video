"""Output guards, probing and command running."""
# this_file: tests/test_ffmpeg.py

from pathlib import Path

import pytest

from twat_video import crop_scale, negate
from twat_video.ffmpeg import check_outputs, parse_media_info, run_command


def test_check_outputs_when_exists_then_refuses_unless_overwrite(tmp_path: Path) -> None:
    target = tmp_path / "out.mp4"
    target.write_bytes(b"x")
    with pytest.raises(FileExistsError):
        check_outputs([target])
    check_outputs([target], overwrite=True)


def test_check_outputs_when_output_is_input_then_refuses_even_with_overwrite(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="also an input"):
        check_outputs([tmp_path / "a.mp4"], [tmp_path / "a.mp4"], overwrite=True)


def test_render_when_dry_run_then_never_overwrites_by_default() -> None:
    command = negate("in.mp4", "out.mp4", dry_run=True).command
    assert "-n" in command and "-y" not in command and "-nostdin" in command
    assert "-y" in negate("in.mp4", "out.mp4", overwrite=True, dry_run=True).command


@pytest.mark.usefixtures("clips")
def test_render_when_ffmpeg_fails_then_leaves_no_partial_output(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError):
        crop_scale(tmp_path / "missing.mp4", tmp_path / "out.mp4", scale="64x64")
    assert not (tmp_path / "out.mp4").exists()


def test_run_command_when_failing_then_raises_stderr() -> None:
    with pytest.raises(RuntimeError, match=r"exit code|No such"):
        run_command(["false"])


def test_parse_media_info_when_rotated_then_swaps_size() -> None:
    info = parse_media_info(
        {
            "streams": [
                {"codec_type": "video", "width": 1920, "height": 1080, "avg_frame_rate": "30000/1001",
                 "side_data_list": [{"rotation": -90}]},
            ],
            "format": {"duration": "2.5"},
        }
    )  # fmt: skip
    assert (info.width, info.height, info.has_audio) == (1080, 1920, False)
    assert info.fps == pytest.approx(29.97, abs=0.01)
