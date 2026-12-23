"""Effects, stills, APNG, encoding, subtitles and matching."""
# this_file: tests/test_media.py

import shutil
import subprocess
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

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
from twat_video.effects import plan_shots, shot_filter
from twat_video.encode import audio_args, video_bitrate
from twat_video.ffmpeg import ffprobe_json, media_info
from twat_video.similarity import rename_plan
from twat_video.subtitles import Cue, fix_timing, format_srt, parse_srt, subtitle_names


def test_grain_when_dry_run_then_noise_from_preset() -> None:
    command = " ".join(grain("a.mp4", "b.mp4", preset=2, dry_run=True).command)
    assert "noise=alls=10:allf=t" in command
    assert "-tune film" in command and "no-dct-decimate=1:no-fast-pskip=1" in command
    with pytest.raises(ValueError, match="preset"):
        grain("a.mp4", preset=9, dry_run=True)


def test_grain_when_uniform_then_luma_varies(tmp_path: Path, clips: dict) -> None:
    output = tmp_path / "grain.mp4"
    grain(clips["ramp"], output, strength=40)
    pixels = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(output), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    )
    assert max(pixels) - min(pixels) > 10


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


def test_ken_burns_when_short_audio_then_centred_with_silence(tmp_path: Path, clips: dict) -> None:
    still = tmp_path / "shot.png"
    extract_frame(clips["sound"], still)
    out = tmp_path / "kb.mp4"
    result = ken_burns(tmp_path, out, duration=3, audio=clips["tone"], size="65x65", seed=1)
    assert media_info(out).width == 66
    audio = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(out), "-ar", "8000", "-f", "u8", "-"])
    assert len(audio) == pytest.approx(24000, abs=250)
    assert max(audio[:3000]) < 131 and max(audio[-3000:]) < 131
    assert max(audio[4000:20000]) > 135
    shot = plan_shots([still], 3, zoom=1.5, seed=1)[0]
    assert shot_filter(shot, 30, 65, 65) in " ".join(result.command)


def test_ken_burns_when_output_aliases_unused_image_then_refused(tmp_path: Path) -> None:
    images = [tmp_path / "a.png", tmp_path / "b.png"]
    for path in images:
        path.touch()
    chosen = plan_shots(images, 1, seed=1)[0].image
    target = tmp_path / "movie.mp4"
    target.hardlink_to(next(path for path in images if path != chosen))
    with pytest.raises(ValueError, match="also an input"):
        ken_burns(tmp_path, target, duration=1, seed=1, dry_run=True, overwrite=True)


def test_apng_when_rendered_then_one_bit(tmp_path: Path, clips: dict) -> None:
    pytest.importorskip("PIL")
    apng(clips["sound"], tmp_path / "a.png", width=32, height=24, fps=4)
    data = (tmp_path / "a.png").read_bytes()
    assert data[24] == 1 and b"acTL" in data
    apng(clips["sound"], tmp_path / "b.png", width=32, height=24, bits=4, method="dither")
    with pytest.raises(ValueError, match="bits"):
        apng(clips["sound"], bits=3)


def _has_encoder(name: str) -> bool:
    if not shutil.which("ffmpeg"):
        return False
    return f" {name} " in subprocess.check_output(["ffmpeg", "-v", "error", "-encoders"], text=True)


NO_AV1 = pytest.mark.skipif(
    not (_has_encoder("libsvtav1") or _has_encoder("libaom-av1")), reason="this FFmpeg build cannot encode AV1"
)


@pytest.mark.skipif(not _has_encoder("libaom-av1"), reason="this FFmpeg build has no libaom-av1")
@pytest.mark.parametrize("options", [{"speed": 12}, {"auto_crf": True, "compare": True}, {"target_size": 0.05}])
def test_encode_video_when_svt_av1_is_missing_then_libaom_encodes(tmp_path: Path, clips: dict, options: dict) -> None:
    with patch("twat_video.encode._encoders", return_value={"libaom-av1"}):
        result = encode_video(clips["sound"], tmp_path / "e.mp4", codec="av1", **options)
    assert "libaom-av1" in result.command and media_info(tmp_path / "e.mp4").video_codec == "av1"


def test_encode_video_when_av1_encoder_differs_then_command_or_error_fits(tmp_path: Path, clips: dict) -> None:
    def command(*encoders: str) -> list[str]:
        with patch("twat_video.encode._encoders", return_value=set(encoders)):
            return encode_video(clips["sound"], tmp_path / "e.mp4", codec="av1", speed=12, dry_run=True).command

    assert "-cpu-used 8 -crf 30" in " ".join(command("libaom-av1"))
    both = " ".join(command("libaom-av1", "libsvtav1"))
    assert "-c:v libsvtav1 -preset 12 -crf 30" in both and "cpu-used" not in both
    with pytest.raises(RuntimeError, match="no AV1 encoder"):
        command("libx264")


@pytest.mark.parametrize("codec", ["h264", "h265", pytest.param("av1", marks=NO_AV1)])
def test_encode_video_when_codec_then_stream_matches(tmp_path: Path, clips: dict, codec: str) -> None:
    encode_video(clips["sound"], tmp_path / "e.mp4", codec=codec, speed=12 if codec == "av1" else "ultrafast")
    info = media_info(tmp_path / "e.mp4")
    data = ffprobe_json(tmp_path / "e.mp4")
    assert isinstance(data, dict)
    video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
    assert video["codec_name"] == ("hevc" if codec == "h265" else codec)
    assert info.audio_codec == "aac" and info.duration == pytest.approx(1, abs=0.15)


@pytest.mark.parametrize("codec", ["h264", "h265"])
def test_encode_video_when_target_size_then_fits(tmp_path: Path, clips: dict, codec: str) -> None:
    encode_video(clips["sound"], tmp_path / "t.mp4", codec=codec, target_size=0.05, audio_bitrate="32k")
    assert (tmp_path / "t.mp4").stat().st_size < 0.1 * 1024 * 1024


def test_encode_video_when_discarding_long_mkv_audio_then_budgets_for_picture(tmp_path: Path) -> None:
    from conftest import make_ramp

    source = make_ramp(tmp_path / "long.mkv", seconds=1, audio_seconds=4)
    passes = encode_video(source, codec="h264", target_size=1, audio="none", dry_run=True)
    assert isinstance(passes, list)
    for result in passes:
        assert result.command[result.command.index("-b:v") + 1] == f"{video_bitrate(1, 1, 0)}k"


def test_encode_video_when_audio_exceeds_target_then_refuses_before_first_pass(tmp_path: Path) -> None:
    from conftest import make_ramp

    source = make_ramp(tmp_path / "long.mkv", seconds=1, audio_seconds=4)
    with pytest.raises(ValueError, match="too small"):
        encode_video(source, codec="h264", target_size=0.05, dry_run=True)


@pytest.mark.parametrize(("picture", "sound"), [(1, 4), (4, 1)])
def test_encode_video_when_tracks_differ_then_budgets_for_each_length(tmp_path: Path, picture: int, sound: int) -> None:
    from conftest import make_ramp

    source = make_ramp(tmp_path / "clip.mp4", seconds=picture, audio_seconds=sound)
    passes = encode_video(source, codec="h264", target_size=1, audio_bitrate="64k", dry_run=True)
    expected = int((1024**2 * 8 * 0.98 / 1000 - 64 * sound) / picture)
    assert isinstance(passes, list)
    for result in passes:
        assert result.command[result.command.index("-b:v") + 1] == f"{expected}k"


def test_encode_video_when_mkv_audio_is_short_then_excludes_silent_tail(tmp_path: Path) -> None:
    from conftest import make_ramp

    source = make_ramp(tmp_path / "short.mkv", seconds=4, audio_seconds=1)
    passes = encode_video(source, codec="h264", target_size=0.05, dry_run=True)
    assert isinstance(passes, list)
    rate = passes[0].command[passes[0].command.index("-b:v") + 1]
    assert int(rate.removesuffix("k")) == pytest.approx(70, abs=2)  # AAC priming varies by version


def test_encode_video_when_audio_rate_in_bits_then_same_budget_as_kilobits(clips: dict) -> None:
    source = clips["sound"]
    passes = encode_video(source, target_size=1, audio_bitrate="64000", dry_run=True)
    assert isinstance(passes, list)
    assert f"{video_bitrate(1, 1, 64)}k" in passes[0].command


@pytest.mark.parametrize("rate", ["0k", "-1k"])
def test_encode_video_when_audio_rate_not_positive_then_refuses_budget(clips: dict, rate: str) -> None:
    with pytest.raises(ValueError, match="audio bitrate"):
        encode_video(clips["sound"], target_size=1, audio_bitrate=rate, dry_run=True)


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
    alias = tmp_path / "alias.srt"
    alias.hardlink_to(source)
    with pytest.raises(ValueError, match="also an input"):
        fix_srt(source, alias, overwrite=True)
    source.chmod(0o640)
    mode = source.stat().st_mode & 0o777  # Windows keeps only read-only
    fix_srt(source, source, overwrite=True)
    assert source.stat().st_mode & 0o777 == mode
    assert "00:00:00,800" in source.read_text()


@pytest.mark.parametrize("encoding", ["latin-1", "utf-8", "utf-8-sig"])
def test_fix_srt_when_crlf_then_preserves_encoding_and_endings(tmp_path: Path, encoding: str) -> None:
    source = tmp_path / "subs.srt"
    original = SRT.replace("Hi", "Hé").replace("\n", "\r\n").rstrip()
    source.write_bytes(original.encode(encoding))
    options = {"encoding": encoding} if encoding == "latin-1" else {}
    fix_srt(source, source, overwrite=True, **options)
    assert source.read_bytes() == original.replace(",100", ",800").encode(encoding)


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
    assert extract_subtitles(movie, lang="english", dry_run=True)[0].outputs == (tmp_path / "movie.en.srt",)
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


@pytest.mark.parametrize("verb", ["match", "predub", "sample-frames", "encode"])
def test_duration_when_mp4_has_stream_length_then_skips_full_decode(tmp_path: Path, clips: dict, verb: str) -> None:
    from twat_video import predub

    source = clips["sound"]
    with patch("twat_video.ffmpeg._display_span", side_effect=AssertionError("decoded a timed MP4")):
        if verb == "match":
            refs = tmp_path / "refs"
            refs.mkdir()
            shutil.copy(source, tmp_path / "input.mp4")
            shutil.copy(source, refs / "pattern.mp4")
            assert "would rename" in match(tmp_path, refs, dry_run=True)
        elif verb == "predub":
            predub(source, clips["tone"], dry_run=True)
        elif verb == "sample-frames":
            sample_frames(source, count=1, dry_run=True)
        else:
            encode_video(source, target_size=1, dry_run=True)


def test_match_when_mkv_audio_outlasts_picture_then_renames(tmp_path: Path) -> None:
    from conftest import make_ramp

    refs = tmp_path / "refs"
    refs.mkdir()
    make_ramp(tmp_path / "long.mkv", seconds=1, audio_seconds=4)
    make_ramp(refs / "pattern.mp4", seconds=1, audio_seconds=1)
    match(tmp_path, refs)
    assert (tmp_path / "pattern.mkv").exists()


def test_match_when_unreadable_then_warns_and_skips(tmp_path: Path, clips: dict) -> None:
    pytest.importorskip("numpy")
    refs = tmp_path / "refs"
    refs.mkdir()
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clips["silent"]), str(tmp_path / "old.flv"), str(refs / "new.wmv")],
        check=True,
    )
    (tmp_path / "bad.mp4").write_bytes(b"x")
    (refs / "broken.mov").write_bytes(b"x")
    with pytest.warns(RuntimeWarning) as warnings:
        match(tmp_path, refs)
    assert len(warnings) == 2
    assert (tmp_path / "new.flv").exists() and (tmp_path / "bad.mp4").read_bytes() == b"x"
