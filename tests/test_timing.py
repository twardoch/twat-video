"""Frame rate, trimming, reversal, ramps and frame dropping."""
# this_file: tests/test_timing.py

import subprocess
from pathlib import Path

import pytest
from conftest import gray_values, make_ramp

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


@pytest.mark.parametrize(("frames", "suffix"), [(10, "mp4"), (11, "mkv")])
def test_shorten_when_b_frames_then_first_displayed_frames(
    tmp_path: Path, clips: dict, frames: int, suffix: str
) -> None:
    output = tmp_path / f"short.{suffix}"
    shorten(clips["ramp"], frames, output)
    assert count_frames(output) == frames
    assert gray_values(output) == pytest.approx(gray_values(clips["ramp"])[:frames], abs=2)


def test_shorten_when_too_few_frames_then_does_not_replace_output(tmp_path: Path, clips: dict) -> None:
    output = tmp_path / "short.mkv"
    output.write_bytes(b"old")
    with pytest.raises(RuntimeError, match="expected 26"):
        shorten(clips["silent"], 26, output, overwrite=True)
    assert output.read_bytes() == b"old"


@pytest.mark.parametrize("name", ["sound", "silent"])
@pytest.mark.parametrize("chunk", [0.4, 10])
def test_reverse_video_when_clip_then_same_length(tmp_path: Path, clips: dict, name: str, chunk: float) -> None:
    target = tmp_path / "rev.mp4"
    reverse_video(clips[name], target, chunk=chunk)
    info = media_info(target)
    assert count_frames(target) == 25 and info.duration == pytest.approx(1, abs=0.1)
    assert info.has_audio == (name == "sound")


@pytest.mark.parametrize("options", [{}, {"chunk": 0.7}])
def test_reverse_video_when_b_frames_then_reverses_order(tmp_path: Path, clips: dict, options: dict) -> None:
    output = tmp_path / "rev.mp4"
    reverse_video(clips["ramp"], output, **options)
    assert gray_values(output) == pytest.approx(gray_values(clips["ramp"])[::-1], abs=2)
    assert media_info(output).has_audio


def test_reverse_video_when_short_then_uses_source_quality(clips: dict) -> None:
    result = reverse_video(clips["sound"], dry_run=True)
    assert not isinstance(result, list)
    assert result.command[result.command.index("-crf") + 1] == "8"


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize(("ext", "rate"), [("mkv", "5"), ("ts", "25"), ("mkv", "30000/1001"), ("flv", "25")])
def test_reverse_video_when_long_then_uses_ten_second_chunks(tmp_path: Path, ext: str, rate: str) -> None:
    audio = 9 if ext == "ts" else 15
    source = make_ramp(tmp_path / f"long.{ext}", seconds=12, audio_seconds=audio, rate=rate)
    output = tmp_path / "rev.mp4"
    preview = reverse_video(source, output, dry_run=True)
    assert isinstance(preview, list) and preview[-1].command[-1] == str(output)
    first = preview[0].command
    assert int(first[first.index("-segment_frames") + 1]) == int(10 * media_info(source).fps)
    reverse_video(source, output)
    assert gray_values(output) == pytest.approx(gray_values(source)[::-1], abs=2)
    info = media_info(output)
    assert info.audio_duration == pytest.approx(audio, abs=0.1)
    assert info.duration == pytest.approx(12, abs=0.05)


@pytest.mark.parametrize("ext", ["gif", "mp4", "h264"])
def test_reverse_when_gif_vfr_or_missing_pts_then_warns(tmp_path: Path, clips: dict, ext: str) -> None:
    source, target = tmp_path / f"in.{ext}", tmp_path / f"out.{ext}"
    vfr = ["-vf", r"setpts=PTS+gte(N\,20)*0.2/TB", "-fps_mode", "vfr"]
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(clips["ramp"]), *vfr, str(source)], check=True)
    with pytest.warns(RuntimeWarning, match="memory"):
        reverse_video(source, target, chunk=0.4)
    assert gray_values(target) == pytest.approx(gray_values(source)[::-1], abs=2)


def test_reverse_when_count_mismatch_then_no_output(
    tmp_path: Path, clips: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "out.mp4"
    monkeypatch.setattr("twat_video.ffmpeg.count_frames", lambda _: 0)
    with pytest.raises(RuntimeError, match="expected 25"):
        reverse_video(clips["silent"], target)
    assert not target.exists()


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
    in_out(clips["sound"], tmp_path / "slow.mp4", start_speed=50, mid_speed=50, end_speed=50, fadein=5, fadeout=5)
    info = media_info(tmp_path / "slow.mp4")
    assert info.duration == pytest.approx(2, abs=0.15)
    assert info.has_audio and info.audio_duration == pytest.approx(1, abs=0.05)
    in_out(clips["sound"], tmp_path / "fade.mp4", fadein=5)
    assert media_info(tmp_path / "fade.mp4").has_audio
    with pytest.raises(ValueError, match="nothing"):
        in_out(clips["sound"], tmp_path / "none.mp4")


def test_in_out_when_default_ramp_then_30_frames_and_mute(tmp_path: Path, clips: dict) -> None:
    output = tmp_path / "ramped.mp4"
    in_out(clips["ramp"], output, start_speed=50, mute=True)
    info = media_info(output)
    assert not info.has_audio
    assert info.duration == pytest.approx(Ramp(60, 0.5, 30, 1, 1, 30).time(60) / 25, abs=0.08)


def test_in_out_when_hex_fade_then_both_ends_use_same_color(tmp_path: Path, clips: dict) -> None:
    output = tmp_path / "white.mp4"
    in_out(clips["ramp"], output, fadein_color="#ffffff", fadein=5, fadeout=5)
    pixels = gray_values(output)
    assert pixels[0] > 245 and pixels[-1] > 235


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


@pytest.mark.parametrize("verb", ["shorten", "reverse", "in-out"])
def test_timing_when_webm_then_keeps_playable_streams(tmp_path: Path, clips: dict, verb: str) -> None:
    target = tmp_path / "out.webm"
    if verb == "shorten":
        shorten(clips["sound"], 10, target)
    elif verb == "reverse":
        reverse_video(clips["sound"], target, chunk=0.4)
    else:
        in_out(clips["sound"], target, fadein=3)
    info = media_info(target)
    assert info.has_audio and count_frames(target) == (10 if verb == "shorten" else 25)
