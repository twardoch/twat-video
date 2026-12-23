"""Frame rate, trimming, reversal, ramps and frame dropping."""
# this_file: tests/test_timing.py

from pathlib import Path

import pytest

from twat_video import change_fps, framedrop, in_out, reverse_video, shorten, split_segment
from twat_video.ffmpeg import media_info
from twat_video.ramp import Ramp, fade_filters
from twat_video.sharpest import pick
from twat_video.timing import count_frames


def test_change_fps_when_resampling_then_duration_kept(tmp_path: Path, clips: dict) -> None:
    change_fps(clips["sound"], tmp_path / "a.mp4", 10)
    info = media_info(tmp_path / "a.mp4")
    assert info.fps == pytest.approx(10) and info.duration == pytest.approx(1, abs=0.15)


def test_change_fps_when_retime_then_speed_changes_and_silent(tmp_path: Path, clips: dict) -> None:
    change_fps(clips["sound"], tmp_path / "a.mp4", 50, retime=True)
    info = media_info(tmp_path / "a.mp4")
    assert info.duration == pytest.approx(0.5, abs=0.1) and not info.has_audio


def test_split_segment_and_shorten_when_rendered_then_lengths(tmp_path: Path, clips: dict) -> None:
    split_segment(clips["sound"], tmp_path / "part.mp4", start=0.4, duration=0.4)
    shorten(clips["silent"], 10, tmp_path / "ten.mp4")
    assert media_info(tmp_path / "part.mp4").duration < 0.8
    assert count_frames(tmp_path / "ten.mp4") == 10
    with pytest.raises(ValueError, match="positive"):
        shorten(clips["silent"], 0)


@pytest.mark.parametrize("name", ["sound", "silent"])
def test_reverse_video_when_clip_then_same_length(tmp_path: Path, clips: dict, name: str) -> None:
    reverse_video(clips[name], tmp_path / "rev.mp4")
    info = media_info(tmp_path / "rev.mp4")
    assert info.duration == pytest.approx(1, abs=0.1)
    assert info.has_audio == (name == "sound")


def test_reverse_video_when_chunked_then_keeps_all_frames(tmp_path: Path, clips: dict) -> None:
    reverse_video(clips["sound"], tmp_path / "rev.mp4", chunk=0.4)
    assert count_frames(tmp_path / "rev.mp4") == 25


def test_ramp_time_when_constant_speed_then_scales() -> None:
    ramp = Ramp(100, 1.0, 0, 2.0, 1.0, 0)
    assert ramp.time(100) == pytest.approx(50)
    assert Ramp(100, 0.5, 20, 1.0, 1.0, 0).time(100) == pytest.approx(80 + 20 * 2 * 0.6931, abs=0.01)


def test_ramp_when_frames_exceed_clip_then_raises() -> None:
    with pytest.raises(ValueError, match="fit"):
        Ramp(10, 0.5, 8, 1.0, 0.5, 8)


def test_fade_filters_when_both_then_out_starts_at_end() -> None:
    assert fade_filters(100, 10, 10, "000000", "ffffff")[1] == "fade=t=out:s=90:n=10:color=0xffffff"


def test_in_out_when_slowed_then_longer(tmp_path: Path, clips: dict) -> None:
    in_out(clips["sound"], tmp_path / "slow.mp4", mid_speed=50, fadein=5, fadeout=5)
    info = media_info(tmp_path / "slow.mp4")
    assert info.duration == pytest.approx(2, abs=0.15) and not info.has_audio
    in_out(clips["sound"], tmp_path / "fade.mp4", fadein=5)
    assert media_info(tmp_path / "fade.mp4").has_audio
    with pytest.raises(ValueError, match="nothing"):
        in_out(clips["sound"], tmp_path / "none.mp4")


def test_pick_when_window_short_then_keeps_proportionally() -> None:
    assert pick([1, 5, 2], keep=1, window=3) == [1]
    assert pick([3, 1, 9, 2], keep=2, window=4) == [0, 2]
    assert pick([4], keep=1, window=3) == [0]


def test_framedrop_when_rendered_then_third_of_frames(tmp_path: Path, clips: dict) -> None:
    pytest.importorskip("numpy")
    framedrop(clips["sound"], tmp_path / "d.mp4", window=5, keep=1)
    assert count_frames(tmp_path / "d.mp4") == 5
    framedrop(clips["sound"], tmp_path / "k.mp4", window=5, keep=1, keep_duration=True)
    assert media_info(tmp_path / "k.mp4").duration == pytest.approx(1, abs=0.2)
    with pytest.raises(ValueError, match="keep"):
        framedrop(clips["sound"], window=2, keep=3)


def test_in_out_when_only_fps_given_then_keeps_audio(tmp_path: Path, clips: dict) -> None:
    in_out(clips["sound"], tmp_path / "f.mp4", fps=50)
    info = media_info(tmp_path / "f.mp4")
    assert info.has_audio and info.fps == pytest.approx(50) and info.duration == pytest.approx(1, abs=0.15)


def test_in_out_when_ramped_at_both_ends_then_duration_matches_model(tmp_path: Path, clips: dict) -> None:
    in_out(clips["silent"], tmp_path / "r.mp4", start_speed=50, start_frames=10, end_speed=50, end_frames=10)
    expected = Ramp(25, 0.5, 10, 1.0, 0.5, 10).time(25) / 25
    assert expected > 1.2
    assert media_info(tmp_path / "r.mp4").duration == pytest.approx(expected, abs=0.1)
