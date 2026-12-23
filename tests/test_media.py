"""Effects, stills, APNG, encoding, subtitles and matching."""
# this_file: tests/test_media.py

import shutil
import subprocess
from itertools import pairwise
from pathlib import Path

import pytest

from twat_video import (
    apng,
    encode_video,
    extract_frame,
    extract_subtitles,
    first_last_frames,
    fix_srt,
    grain,
    images_to_video,
    ken_burns,
    match,
    sample_frames,
)
from twat_video.effects import plan_shots
from twat_video.encode import audio_args, video_bitrate
from twat_video.ffmpeg import media_info
from twat_video.similarity import rename_plan
from twat_video.subtitles import Cue, fix_timing, format_srt, parse_srt, subtitle_names


def test_grain_when_dry_run_then_noise_from_preset() -> None:
    assert "noise=alls=10:allf=t" in " ".join(grain("a.mp4", "b.mp4", preset=2, dry_run=True).command)
    with pytest.raises(ValueError, match="preset"):
        grain("a.mp4", preset=9, dry_run=True)


def test_stills_when_extracted_then_images_exist(tmp_path: Path, clips: dict) -> None:
    extract_frame(clips["sound"], tmp_path / "f.jpg", frame=3)
    first_last_frames(clips["sound"], tmp_path / "ends")
    sample_frames(clips["silent"], tmp_path / "some", count=3)
    assert media_info(tmp_path / "f.jpg").width == 160
    assert sorted(p.name for p in (tmp_path / "ends").iterdir()) == ["sound-0.png", "sound-n.png"]
    assert len(list((tmp_path / "some").iterdir())) == 3
    with pytest.raises(RuntimeError):
        extract_frame(clips["sound"], tmp_path / "beyond.jpg", frame=999)


def test_images_to_video_and_ken_burns_when_folder_then_durations(tmp_path: Path, clips: dict) -> None:
    stills = tmp_path / "stills"
    sample_frames(clips["sound"], stills, count=5, ext="png")
    images_to_video(stills, tmp_path / "seq.mp4", fps=5)
    assert media_info(tmp_path / "seq.mp4").duration == pytest.approx(1, abs=0.1)
    ken_burns(stills, tmp_path / "kb.mp4", audio=clips["tone"], size="160x120", seed=1)
    info = media_info(tmp_path / "kb.mp4")
    assert (info.width, info.has_audio) == (160, True)
    assert info.duration == pytest.approx(2, abs=0.15)
    ken_burns(next(stills.iterdir()), tmp_path / "one.mp4", duration=1, size="160x120")
    assert media_info(tmp_path / "one.mp4").duration == pytest.approx(1, abs=0.1)


def test_plan_shots_when_seeded_then_fills_duration() -> None:
    shots = plan_shots([Path("a"), Path("b")], 20, seed=3)
    assert sum(s.seconds for s in shots) == pytest.approx(20)
    assert shots == plan_shots([Path("a"), Path("b")], 20, seed=3)


def test_apng_when_rendered_then_one_bit(tmp_path: Path, clips: dict) -> None:
    pytest.importorskip("PIL")
    apng(clips["sound"], tmp_path / "a.png", width=32, height=24, fps=4)
    data = (tmp_path / "a.png").read_bytes()
    assert data[24] == 1 and b"acTL" in data
    apng(clips["sound"], tmp_path / "b.png", width=32, height=24, bits=4, method="dither")
    with pytest.raises(ValueError, match="bits"):
        apng(clips["sound"], bits=3)


@pytest.mark.parametrize("codec", ["h264", "h265", "av1"])
def test_encode_video_when_codec_then_stream_matches(tmp_path: Path, clips: dict, codec: str) -> None:
    encode_video(clips["sound"], tmp_path / "e.mp4", codec=codec, speed=12 if codec == "av1" else "ultrafast")
    info = media_info(tmp_path / "e.mp4")
    assert info.audio_codec == "aac" and info.duration == pytest.approx(1, abs=0.15)


@pytest.mark.parametrize("codec", ["h264", "h265"])
def test_encode_video_when_target_size_then_fits(tmp_path: Path, clips: dict, codec: str) -> None:
    encode_video(clips["sound"], tmp_path / "t.mp4", codec=codec, target_size=0.05, audio_bitrate="32k")
    assert (tmp_path / "t.mp4").stat().st_size < 0.1 * 1024 * 1024


def test_encode_helpers_when_edge_values_then_checked() -> None:
    assert video_bitrate(10, 60, 128) == 1242
    assert audio_args("auto", "aac", "96k") == ["-c:a", "copy"]
    assert audio_args("auto", "pcm_s16le", "96k")[-1] == "96k"
    with pytest.raises(ValueError, match="too small"):
        video_bitrate(0.1, 600, 128)
    with pytest.raises(ValueError, match="audio"):
        audio_args("mp3", "", "1k")
    with pytest.raises(ValueError, match="either"):
        encode_video("a.mp4", crf=1, target_size=1)


SRT = "1\n00:00:00,000 --> 00:00:00,100\nHi\n\n2\n00:00:02,000 --> 00:00:05,000\nThere\nfriend\n"


def test_srt_when_round_tripped_then_equal() -> None:
    assert format_srt(parse_srt("\ufeff" + SRT.replace("\n", "\r\n"))) == SRT
    with pytest.raises(ValueError, match="SRT"):
        parse_srt("1\nnonsense")


def test_fix_timing_when_short_or_overlapping_then_repaired() -> None:
    cues = [Cue(0, 100, ("a",)), Cue(2000, 5000, ("b",)), Cue(4000, 4100, ("c",))]
    fixed = fix_timing(cues)
    assert all(c.end - c.start >= 800 for c in fixed)
    assert all(a.end <= b.start for a, b in pairwise(fixed))


def test_fix_srt_when_default_output_then_original_untouched(tmp_path: Path) -> None:
    source = tmp_path / "a.srt"
    source.write_text(SRT)
    assert fix_srt(source) == tmp_path / "a.fixed.srt"
    assert source.read_text() == SRT
    with pytest.raises(FileExistsError):
        fix_srt(source)
    with pytest.raises(ValueError, match="also an input"):
        fix_srt(source, source)
    fix_srt(source, source, overwrite=True)
    assert "00:00:00,800" in source.read_text()


def test_subtitle_names_when_flags_and_repeats_then_unique() -> None:
    eng = {"tags": {"language": "eng"}}
    forced = {"tags": {"language": "fre"}, "disposition": {"forced": 1}}
    assert subtitle_names("m", [eng, eng, forced, {}]) == ["m.en.srt", "m.en.2.srt", "m.fr.forced.srt", "m.track3.srt"]


def test_extract_subtitles_when_track_present_then_written(tmp_path: Path, clips: dict) -> None:
    srt = tmp_path / "in.srt"
    srt.write_text(SRT)
    movie = tmp_path / "movie.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clips["sound"]), "-i", str(srt), "-map", "0", "-map", "1",
         "-c", "copy", "-c:s", "srt", "-metadata:s:s:0", "language=eng", str(movie)],
        check=True,
    )  # fmt: skip
    extract_subtitles(movie, tmp_path / "subs", lang="en")
    assert "Hi" in (tmp_path / "subs" / "movie.en.srt").read_text()
    with pytest.raises(ValueError, match="no matching"):
        extract_subtitles(movie, lang="de")


def test_rename_plan_when_reference_reused_then_numbered() -> None:
    plan = rename_plan([Path("d/x.mp4"), Path("d/y.mp4")], [Path("r/best.mov")], [0, 0])
    assert [new.name for _, new in plan] == ["best.mp4", "best_1.mp4"]


def test_match_when_visual_match_then_renamed_without_clobbering(tmp_path: Path, clips: dict) -> None:
    pytest.importorskip("numpy")
    from conftest import make_clip

    source, refs = tmp_path / "in", tmp_path / "refs"
    source.mkdir()
    refs.mkdir()
    shutil.copy(clips["sound"], refs / "pattern.mp4")
    make_clip(refs / "other.mp4", audio=False, size="120x120")
    shutil.copy(clips["silent"], source / "clip7.mp4")
    assert "would rename" in match(source, refs, dry_run=True)
    assert (source / "clip7.mp4").exists()
    match(source, refs)
    assert [p.name for p in source.iterdir()] == ["pattern.mp4"]
