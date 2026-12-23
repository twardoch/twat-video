"""Grain analysis, automatic CRF, output comparison and replacing originals."""
# this_file: tests/test_quality.py

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from twat_video import analyze_grain, encode_video, grain
from twat_video.encode import PRESETS, video_args
from twat_video.ffmpeg import ffprobe_json, media_info, parse_media_info, run_command, run_ffmpeg
from twat_video.integrity import same_length, sound_levels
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


def test_encode_when_comparison_fails_then_nothing_is_written(tmp_path: Path, fat: Path) -> None:
    before = fat.read_bytes()
    with pytest.raises(RuntimeError, match="max-mse"):
        encode_video(fat, codec="h264", crf=51, compare=True)
    assert fat.read_bytes() == before and list(tmp_path.iterdir()) == [fat]
    assert encode_video(fat, codec="h264", crf=51, compare=True, max_mse=5000).outputs


def test_same_length_when_long_or_unknown_then_tolerance_stays_fixed() -> None:
    assert same_length(7200, 7200.4) and not same_length(7200, 7130)
    assert not same_length(None, 1) and not same_length(1, None) and not same_length(0, 0)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (["-af", "volume=0:enable='between(t,2,4)'"], "audio level"),
        (["-af", "volume=0.3"], "audio level"),
        (["-af", "atrim=0:5"], "audio length"),
        (["-af", "asetpts=PTS+0.4/TB"], "audio starts"),
        (["-bsf:v", "setts=pts=2*PTS:dts=2*DTS"], "length"),
    ],
)
@pytest.mark.usefixtures("clips")
def test_compare_when_only_timing_or_sound_differs_then_raises(tmp_path: Path, change: list[str], reason: str) -> None:
    from conftest import make_clip

    source = make_clip(tmp_path / "a.mp4", seconds=6)
    bad = tmp_path / "bad.mp4"
    run_ffmpeg(["-i", str(source), *change, "-c:v", "libx264", "-crf", "10", str(bad)])
    assert media_info(bad, exact=True).frames == 150  # nothing else gives the change away
    with pytest.raises(RuntimeError, match=f"original: {reason}"):
        compare_videos(source, bad)


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize(("ext", "flags"), [("mp4", ["-movflags", "+faststart"]), ("mkv", [])])
def test_compare_when_original_is_truncated_then_raises(tmp_path: Path, ext: str, flags: list[str]) -> None:
    from conftest import make_clip

    whole = make_clip(tmp_path / "whole.mp4", seconds=6)
    source = tmp_path / f"a.{ext}"
    run_ffmpeg(["-i", str(whole), "-c", "copy", *flags, str(source)])
    source.write_bytes(source.read_bytes()[: source.stat().st_size // 2])
    with pytest.raises(RuntimeError, match=r"damaged|declares"):
        encode_video(source, codec="h264", speed="ultrafast", crf=18, compare=True)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([source.name, "whole.mp4"])


@pytest.mark.usefixtures("clips")
def test_compare_when_original_is_damaged_inside_then_raises(tmp_path: Path) -> None:
    from conftest import make_clip

    source = make_clip(tmp_path / "a.mp4", seconds=6)
    data = bytearray(source.read_bytes())
    middle = len(data) // 2
    data[middle : middle + 3000] = b"\x55" * 3000
    source.write_bytes(data)
    with pytest.raises(RuntimeError, match="damaged"):
        encode_video(source, codec="h264", speed="ultrafast", crf=18, compare=True)


def test_sound_levels_when_silent_part_then_floor(tmp_path: Path, clips: dict[str, Path]) -> None:
    target = tmp_path / "a.wav"
    run_ffmpeg(["-i", str(clips["tone"]), "-af", "volume=0:enable='gte(t,1)'", str(target)])
    start, levels = sound_levels(target)
    assert start == 0 and len(levels) == 8 and levels[0] > -30 and levels[-1] == -50


@pytest.mark.usefixtures("clips")
def test_choose_crf_when_only_the_middle_is_hard_then_samples_it(tmp_path: Path) -> None:
    from dataclasses import replace

    source = tmp_path / "a.mp4"
    noise = "noise=alls=60:allf=t:enable='between(t,9,15)'"
    graph = f"color=gray:size=320x240:rate=10:duration=24,{noise}"
    run_ffmpeg(["-f", "lavfi", "-i", graph, "-c:v", "libx264", "-crf", "5", "-pix_fmt", "yuv420p", str(source)])
    fast = replace(PRESETS["h264"], speed="ultrafast")

    def build(crf: int) -> list[str]:
        return video_args(replace(fast, crf=crf))

    with pytest.warns(RuntimeWarning, match="SSIM"):
        assert choose_crf(source, build, (30, 45), min_ssim=0.97) == 30


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize("name", ["one.mp4", "one.h265"])
def test_encode_when_one_frame_then_works(tmp_path: Path, name: str) -> None:
    source = tmp_path / name
    picture = "testsrc=size=64x64:rate=25"
    run_ffmpeg(["-f", "lavfi", "-i", picture, "-frames:v", "1", "-c:v", "libx265", str(source)])
    for options in ({"auto_crf": True, "compare": True}, {"target_size": 1}):
        target = encode_video(source, codec="h264", max_mse=100, overwrite=True, **options).outputs[0]
        assert media_info(target, exact=True).frames == 1
    command = encode_video(source, tmp_path / "preview.mp4", dry_run=True).command
    assert command[command.index("-bf") + 1] == "0"  # without this x265 fails, but only now and then
    for _ in range(3):
        target = encode_video(source, max_mse=100, speed="ultrafast", compare=True, overwrite=True).outputs[0]
        assert media_info(target, exact=True).frames == 1


def test_encode_when_cover_art_and_extra_tracks_then_keeps_first_video_and_audio(tmp_path: Path, fat: Path) -> None:
    cover, words, source = tmp_path / "cover.png", tmp_path / "a.srt", tmp_path / "film.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=red:size=32x32", "-frames:v", "1", str(cover)])
    words.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")
    inputs = ["-i", str(cover), "-i", str(fat), "-i", str(words)]
    maps = ["-map", "0:v", "-map", "1:v", "-map", "1:a", "-map", "1:a", "-map", "2:s"]
    run_ffmpeg([*inputs, *maps, "-c", "copy", "-c:s", "mov_text", "-disposition:v:0", "attached_pic", str(source)])
    info = media_info(source, exact=True)
    assert (info.width, info.frames) == (160, 25)
    options = {"codec": "h264", "speed": "ultrafast"}
    for extra in ({"compare": True}, {"auto_crf": True}, {"target_size": 1}):
        target = encode_video(source, overwrite=True, **options, **extra).outputs[0]
        data = ffprobe_json(target)
        assert [s["codec_type"] for s in data["streams"]] == ["video", "audio"] and data["streams"][0]["width"] == 160


def test_encode_when_cover_art_comes_first_then_picks_the_video() -> None:
    cover = {"codec_type": "video", "width": 32, "height": 32, "disposition": {"attached_pic": 1}}
    film = {"codec_type": "video", "width": 160, "height": 120, "codec_name": "h264"}
    info = parse_media_info({"streams": [cover, film]})
    assert (info.width, info.video_codec) == (160, "h264")
    assert parse_media_info({"streams": [cover]}).width == 32
    # FFmpeg writes cover art last, so only the command shows that its order does not matter.
    command = encode_video("a.mp4", dry_run=True).command
    assert command[command.index("-map") + 1] == "0:V:0"


def _cut_with_held_frame(source: Path, target: Path, *, start: float, duration: float) -> Path:
    """Copy a part, without re-encoding, of a video whose frame at 2.4 s stays on screen for 2.8 s."""
    from twat_video import split_segment

    held = target.parent.parent / "held.mp4"
    gap = ["-vf", "select='not(between(n,60,129))'", "-fps_mode", "vfr", "-an", "-g", "250"]
    run_ffmpeg(["-i", str(source), *gap, "-c:v", "libx264", str(held)])
    split_segment(held, target, start=start, duration=duration)
    return target


@pytest.fixture(params=["split", "held", "held-mkv", "avi", "variable"])
def awkward(request: pytest.FixtureRequest, tmp_path: Path, clips: dict[str, Path]) -> Path:
    """Hidden packets before time 0, a cut inside a held frame, no presentation times, or a gap between frames."""
    from conftest import make_clip

    from twat_video import split_segment

    del clips
    long = tmp_path / "long.mp4"
    clip = make_clip(tmp_path / "clip.mp4", seconds=12)
    run_ffmpeg(["-i", str(clip), "-c:v", "libx264", "-g", "100", "-c:a", "copy", str(long)])
    folder = tmp_path / "in"
    folder.mkdir()
    if request.param == "split":
        split_segment(long, folder / "a.mp4", start=4.4, duration=5)
        return folder / "a.mp4"
    if request.param.startswith("held"):
        suffix = ".mkv" if request.param == "held-mkv" else ".mp4"
        return _cut_with_held_frame(long, folder / f"a{suffix}", start=3, duration=6)
    if request.param == "avi":
        run_ffmpeg(["-i", str(long), "-t", "4", "-c:v", "copy", "-c:a", "pcm_s16le", str(folder / "a.avi")])
        return folder / "a.avi"
    gap = ["-vf", "select='not(between(n,20,45))'", "-fps_mode", "vfr"]
    run_ffmpeg(["-i", str(long), "-t", "4", *gap, "-c:a", "aac", str(folder / "a.mkv")])
    return folder / "a.mkv"


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize("codec", ["h264", "h265"])
@pytest.mark.parametrize("size", [None, 0.2])
def test_encode_when_held_frame_lowers_the_mkv_rate_then_keeps_every_frame_and_time(
    tmp_path: Path, codec: str, size: float | None
) -> None:
    from conftest import make_clip

    from twat_video.integrity import picture_times

    source = tmp_path / "a.mkv"
    held = ["-vf", "select='not(between(n,60,129))'", "-fps_mode", "vfr", "-an"]
    run_ffmpeg(["-i", str(make_clip(tmp_path / "clip.mp4", seconds=12)), *held, str(tmp_path / "held.mp4")])
    run_ffmpeg(["-i", str(tmp_path / "held.mp4"), "-c", "copy", str(source)])  # stores the average rate
    target = tmp_path / "b.mp4"
    encode_video(source, target, codec=codec, speed="ultrafast", target_size=size)
    (count, shown), (encoded, encoded_shown) = picture_times(source), picture_times(target)
    assert (count, encoded) == (230, 230)
    assert encoded_shown == pytest.approx(shown, abs=0.002)


@pytest.mark.parametrize("rate", ["24000/1001", "25", "60000/1001", "120"])
@pytest.mark.parametrize("ext", ["mkv", "mp4"])
@pytest.mark.usefixtures("clips")
def test_encode_when_rate_is_steady_then_time_base_is_left_alone(tmp_path: Path, rate: str, ext: str) -> None:
    source = tmp_path / f"a.{ext}"
    run_ffmpeg(["-f", "lavfi", "-i", f"testsrc=size=64x64:rate={rate}:duration=8", str(source)])
    result = encode_video(source, dry_run=True)
    assert "-enc_time_base" not in result.command


def test_encode_when_timestamps_are_awkward_then_compares_and_resumes(awkward: Path) -> None:
    from test_cli import _run

    first = _run("encode", str(awkward.parent), "--compare", "--crf", "18", "--speed", "ultrafast")
    assert first.returncode == 0 and first.stdout.strip().endswith("a_h265.mp4"), first.stderr
    again = _run("encode", str(awkward.parent), "--speed", "ultrafast")
    assert again.returncode == 0 and "already finished" in again.stderr, again.stderr


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize("start", [3, 7.6])  # inside the held frame, and long after it
def test_check_intact_when_cut_clip_is_truncated_then_hidden_packets_do_not_make_up_for_it(
    tmp_path: Path, start: float
) -> None:
    from conftest import make_clip

    from twat_video.ffmpeg import CommandResult
    from twat_video.integrity import check_intact

    clip = make_clip(tmp_path / "clip.mp4", seconds=20)
    folder = tmp_path / "in"
    folder.mkdir()
    whole = _cut_with_held_frame(clip, folder / "whole.mp4", start=start, duration=12)
    source = tmp_path / "a.mp4"
    run_ffmpeg(["-i", str(whole), "-c", "copy", "-movflags", "+faststart", str(source)])
    check_intact(source)
    source.write_bytes(source.read_bytes()[: source.stat().st_size * 6 // 10])
    with pytest.raises(RuntimeError, match=r"damaged|declares"):
        check_intact(source)
    # The length alone must show it too, as not every decoder reports missing data.
    silent = CommandResult([], 0, "", "")
    with (
        patch("twat_video.integrity.run_ffmpeg", return_value=silent),
        pytest.raises(RuntimeError, match="declares"),
    ):
        check_intact(source)


def _cut_film(folder: Path, *, held: bool, tracks: str) -> Path:
    """Copy 35 s, from inside a group of pictures, of a film with the tracks v(ideo), a(udio) and s(ubtitles)."""
    words, film, cut = folder / "a.srt", folder / "film.mp4", folder / "cut.mp4"
    words.write_text("".join(f"{i + 1}\n00:00:{8 * i:02},000 --> 00:00:{8 * i + 3:02},000\nHi\n\n" for i in range(7)))
    gap = ["-vf", "select='not(between(n,60,129))'", "-fps_mode", "vfr"] if held else []
    run_ffmpeg([
        "-f", "lavfi", "-i", "testsrc=size=64x64:rate=25:duration=50", "-f", "lavfi", "-i", "sine=duration=50",
        "-i", str(words), "-map", "0:v", "-map", "1:a", "-map", "2:s", *gap,
        "-c:v", "libx264", "-g", "250", "-pix_fmt", "yuv420p", "-c:a", "aac", "-c:s", "mov_text", str(film),
    ])  # fmt: skip
    maps = [arg for track in tracks for arg in ("-map", f"0:{track}")]
    run_ffmpeg(["-ss", "3", "-i", str(film), "-t", "35", *maps, "-c", "copy", "-movflags", "+faststart", str(cut)])
    return cut


def _drop_tail(path: Path, seconds: float, track: str = "") -> None:
    """End the file before the packet, of any track or one, that starts `seconds` before the end."""
    select = ["-select_streams", track] if track else []
    listing = run_command([
        "ffprobe", "-v", "error", *select, "-show_entries", "packet=pts_time,pos", "-of", "csv=p=0", str(path),
    ]).stdout.split()  # fmt: skip
    packets = [(float(time), int(pos)) for time, pos in (line.split(",")[:2] for line in listing)]
    limit = max(time for time, _ in packets) - seconds
    path.write_bytes(path.read_bytes()[: min(pos for time, pos in packets if time > limit)])


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize("tracks", ["v", "va", "vas"])
@pytest.mark.parametrize("held", [False, True])
@pytest.mark.parametrize("missing", [0, 1.5, 3.5])
def test_check_intact_when_film_ends_at_a_packet_boundary_then_only_the_whole_one_passes(
    tmp_path: Path, tracks: str, held: bool, missing: float
) -> None:
    from twat_video.ffmpeg import CommandResult
    from twat_video.integrity import check_intact

    source = _cut_film(tmp_path, held=held, tracks=tracks)
    if missing:
        _drop_tail(source, missing, "v:0")
    # Nothing is damaged, so only what the file declares gives the loss away.
    with patch("twat_video.integrity.run_ffmpeg", return_value=CommandResult([], 0, "", "")):
        if not missing:
            check_intact(source)
            return
        with pytest.raises(RuntimeError, match=r"declares|declared"):
            check_intact(source)


@pytest.mark.usefixtures("clips")
def test_encode_compare_when_tail_is_missing_behind_subtitles_then_publishes_nothing(tmp_path: Path) -> None:
    source = _cut_film(tmp_path, held=False, tracks="vas")
    _drop_tail(source, 3.5)
    with pytest.raises(RuntimeError, match=r"damaged|declares"):
        encode_video(source, tmp_path / "out.mp4", codec="h264", speed="ultrafast", crf=18, compare=True)
    assert not (tmp_path / "out.mp4").exists()


def test_check_intact_when_a_held_frame_may_hide_a_loss_then_says_so(tmp_path: Path) -> None:
    from twat_video.ffmpeg import CommandResult
    from twat_video.integrity import Spans, Track, check_intact

    def check(video: Track, sound: Track | None = None) -> None:
        found = Spans((0, 32), (0, 35), (0, 35), 35, video, sound)
        with (
            patch("twat_video.integrity.spans", return_value=found),
            patch("twat_video.integrity.run_ffmpeg", return_value=CommandResult([], 0, "", "")),
        ):
            check_intact(tmp_path / "a.mp4")

    check(Track(declared=35, held=3, packets=800, expected=800))
    with pytest.raises(RuntimeError, match="800 of 850 declared frames"):
        check(Track(declared=35, held=3, packets=800, expected=850))
    with pytest.raises(RuntimeError, match="cannot tell"):
        check(Track(declared=35, held=3, packets=800))
    with pytest.raises(RuntimeError, match="picture but declares"):
        check(Track(declared=35, packets=800, expected=800))
    with pytest.raises(RuntimeError, match="sound but declares"):
        check(Track(declared=32, packets=800, expected=800), Track(declared=40))


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize("late", ["0:v", "0:a"])
def test_check_intact_when_a_track_starts_late_then_passes(tmp_path: Path, late: str) -> None:
    from conftest import make_clip

    from twat_video.integrity import check_intact

    clip, source = str(make_clip(tmp_path / "clip.mp4", seconds=5)), tmp_path / "a.mp4"
    other = "1:a" if late == "0:v" else "1:v"
    run_ffmpeg(["-itsoffset", "2", "-i", clip, "-i", clip, "-map", late, "-map", other, "-c", "copy", str(source)])
    check_intact(source)


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize(
    ("rate", "sound"),
    [
        (8000, "sine=duration=4:sample_rate=8000"),
        (48000, "anoisesrc=duration=4:sample_rate=48000:color=white:amplitude=0.3:seed=1"),
        (48000, "anoisesrc=duration=4:sample_rate=48000:color=violet:amplitude=0.5:seed=1"),
        (44100, "anoisesrc=duration=4:sample_rate=44100:amplitude=0.5:seed=1,highpass=f=15000,highpass=f=15000"),
    ],
)
def test_compare_when_sound_is_low_rate_or_bright_then_only_real_changes_fail(
    tmp_path: Path, rate: int, sound: str
) -> None:
    source = tmp_path / "a.mkv"
    picture = ["-f", "lavfi", "-i", "testsrc=size=64x64:rate=25:duration=4", "-f", "lavfi", "-i", sound]
    run_ffmpeg([*picture, "-c:v", "libx264", "-qp", "0", "-c:a", "pcm_s16le", "-ar", str(rate), str(source)])
    encode_video(source, tmp_path / "good.mp4", codec="h264", crf=10, compare=True)
    for change, reason in (("volume=0:enable='between(t,1,3)'", "level"), ("asetpts=PTS+0.4/TB", "starts")):
        bad = tmp_path / f"{reason}.mp4"
        run_ffmpeg(["-i", str(source), "-c:v", "copy", "-af", change, "-c:a", "aac", str(bad)])
        with pytest.raises(RuntimeError, match=f"audio {reason}"):
            compare_videos(source, bad)


def test_check_intact_when_only_timestamps_repeat_then_passes(tmp_path: Path) -> None:
    from twat_video.ffmpeg import CommandResult
    from twat_video.integrity import Spans, check_intact

    source = tmp_path / "a.avi"
    note = "Application provided invalid, non monotonically increasing dts to muxer in stream 0: 101 >= 101\n"
    empty = Spans(None, None, None, None)
    with (
        patch("twat_video.integrity.spans", return_value=empty),
        patch("twat_video.integrity.run_ffmpeg") as run,
    ):
        run.return_value = CommandResult([], 0, "", note * 2)
        check_intact(source)
        assert "repeat+error" in run.call_args.args[0]  # FFmpeg would shorten the second line
        run.return_value = CommandResult([], 0, "", note + "Invalid data found\n")
        with pytest.raises(RuntimeError, match="Invalid data"):
            check_intact(source)
