"""Dubbing, retiming and reverb."""
# this_file: tests/test_audio.py

import shutil
import subprocess
from pathlib import Path

import pytest

from twat_video import dub, dub_folder, predub, reverb
from twat_video.audio import match_targets
from twat_video.ffmpeg import media_info
from twat_video.room import settings, shift_samples


def test_dub_when_silent_video_then_gets_audio_and_is_shortest(tmp_path: Path, clips: dict) -> None:
    dub(clips["silent"], clips["tone"], tmp_path / "d.mp4")
    info = media_info(tmp_path / "d.mp4")
    assert info.has_audio and info.duration == pytest.approx(1, abs=0.15)


def test_predub_when_audio_longer_then_video_stretched(tmp_path: Path, clips: dict) -> None:
    result = predub(clips["silent"], clips["tone"], tmp_path / "p.mp4")
    assert media_info(tmp_path / "p.mp4").duration == pytest.approx(2, abs=0.15)
    assert result.command[result.command.index("-crf") + 1] == "18"


def test_predub_when_old_mkv_audio_outlasts_picture_then_retimes_all_frames(tmp_path: Path, clips: dict) -> None:
    from conftest import make_ramp

    source = make_ramp(tmp_path / "long.mkv", seconds=1, audio_seconds=4)
    output = tmp_path / "dub.mp4"
    predub(source, clips["tone"], output)
    info = media_info(output)
    assert info.duration == pytest.approx(2, abs=0.1)
    assert info.frames == 25


def test_dub_folder_when_names_match_then_one_output_each(tmp_path: Path, clips: dict) -> None:
    source, target = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    target.mkdir()
    shutil.copy(clips["sound"], source / "shot.mp4")
    shutil.copy(clips["silent"], target / "shot_v2.mp4")
    dub_folder(source, target, tmp_path / "audio")
    assert media_info(tmp_path / "audio" / "shot_v2.mp4").has_audio
    with pytest.raises(FileExistsError):
        dub_folder(source, target, tmp_path / "audio")


def test_match_targets_when_prefix_then_paired() -> None:
    assert match_targets([Path("a.mp4")], [Path("a-1.mp4"), Path("b.mp4")]) == [(Path("a.mp4"), Path("a-1.mp4"))]


def test_settings_when_delay_only_then_dry() -> None:
    assert settings(delay_ms=100)["wet_level"] == 0
    assert settings("church")["room_size"] == 0.7
    assert settings("church", room_size=0.1)["room_size"] == 0.1


def test_settings_when_bad_then_raises() -> None:
    with pytest.raises(ValueError, match="preset"):
        settings("cave")
    with pytest.raises(ValueError, match="between"):
        settings(damping=2)


def test_shift_samples_when_both_directions_then_same_length() -> None:
    np = pytest.importorskip("numpy")
    audio = np.array([[1.0, 2.0, 3.0]])
    assert shift_samples(audio, 1).tolist() == [[0, 1, 2]]
    assert shift_samples(audio, -1).tolist() == [[2, 3, 0]]
    assert shift_samples(audio, 9).tolist() == [[0, 0, 0]]


def test_reverb_when_pedalboard_present_then_keeps_length(tmp_path: Path, clips: dict) -> None:
    pytest.importorskip("pedalboard")
    reverb(clips["sound"], tmp_path / "r.mp4", preset="large", delay_ms=50)
    info = media_info(tmp_path / "r.mp4")
    assert info.has_audio and info.duration == pytest.approx(1, abs=0.15)
    with pytest.raises(ValueError, match="no audio"):
        reverb(clips["silent"], tmp_path / "s.mp4")


def test_predub_when_audio_comes_from_longer_video_track_then_uses_audio_length(tmp_path: Path, clips: dict) -> None:
    reference = tmp_path / "ref.mp4"  # 1 s of picture, 2 s of sound
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clips["silent"]), "-i", str(clips["tone"]),
         "-c:v", "copy", "-c:a", "aac", str(reference)],
        check=True,
    )  # fmt: skip
    predub(clips["silent"], reference, tmp_path / "p.mp4")
    assert media_info(tmp_path / "p.mp4").duration == pytest.approx(2, abs=0.15)
