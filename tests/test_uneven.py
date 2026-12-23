"""Clips with a held frame, and clips too irregular for any common frame rate."""
# this_file: tests/test_uneven.py

import subprocess
import sys
import warnings
from itertools import pairwise
from pathlib import Path

import pytest
from conftest import gray_values, make_clip
from test_rates import FILTERS, FRAMES, different, frame_times, make_steps

from twat_video import concat, dub, encode_video, grain, merge_by_gap, negate, predub, split_parts
from twat_video.ffmpeg import CommandResult, count_frames, media_info, run_ffmpeg
from twat_video.rates import _packets

WILD, TRIPLES = 120, 40  # frames 2 ms apart in threes, a tenth of a second between the threes
SOUND_RATE = 8000
AUDIO_FRAME = 0.024
STEPS = "color=black:size=64x64:rate=25,geq=lum='20+9*mod(N,24)':cb=128:cr=128"
SWEEP = "aevalsrc='0.5*sin(2*PI*(200*t+40*t*t))':s=48000"  # never sounds the same twice


@pytest.fixture(scope="module")
def uneven(tmp_path_factory: pytest.TempPathFactory, clips: dict) -> Path:  # noqa: ARG001
    """A folder with the clips of this module."""
    folder = tmp_path_factory.mktemp("uneven")
    held = "select='not(between(n,60,129))'"
    run_ffmpeg([
        "-f", "lavfi", "-i", STEPS, "-f", "lavfi", "-i", SWEEP, "-vf", held, "-fps_mode", "vfr", "-frames:v", "230",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "12", str(folder / "held.mp4"),
    ])  # fmt: skip
    run_ffmpeg(["-i", str(folder / "held.mp4"), "-c", "copy", str(folder / "held.mkv")])
    # The sound starts half a second before the picture and ends a second after it.
    run_ffmpeg([
        "-itsoffset", "0.5", "-i", str(folder / "held.mp4"), "-f", "lavfi", "-i", f"{SWEEP}:d=13.5",
        "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", str(folder / "early.mkv"),
    ])  # fmt: skip
    run_ffmpeg(["-i", str(folder / "early.mkv"), "-c", "copy", str(folder / "early.ts")])
    # Made without setpts, after which FFmpeg 7.0 hides the last frame.
    threes = "color=black:size=64x64:rate=500,select='lt(mod(n,50),3)*not(between(n,1000,1999))'"
    run_ffmpeg([
        "-f", "lavfi", "-i", f"{threes},{STEPS.split(',', 1)[1]}", "-f", "lavfi", "-i", f"{SWEEP}:d=6",
        "-fps_mode", "passthrough", "-frames:v", str(WILD), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        str(folder / "wild.mp4"),
    ])  # fmt: skip
    run_ffmpeg(["-i", str(folder / "wild.mp4"), "-c", "copy", str(folder / "wild.mkv")])
    run_ffmpeg(["-i", str(folder / "wild.mp4"), "-an", "-c", "copy", str(folder / "silent.mp4")])
    make_steps(folder / "steady.mp4", hold=False)
    make_clip(folder / "short.mp4", size="64x64", audio=False)
    return folder


def samples(path: Path) -> list[int]:
    """The sound as 16-bit samples, with silence where a track starts late."""
    np = pytest.importorskip("numpy")
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0",
        "-ac", "1", "-ar", str(SOUND_RATE), "-f", "s16le", "-",
    ])  # fmt: skip
    return np.frombuffer(raw, "<i2").astype(float)


def own_values(path: Path) -> dict[float, int]:
    """When each new picture starts, and its brightness. Repeats of a picture are left out."""
    found: dict[float, int] = {}
    last = -100
    for time, value in zip(frame_times(path), gray_values(path), strict=True):
        if abs(value - last) > 4:
            found[time] = last = value
    return found


def own_times(path: Path) -> list[float]:
    """Times of the frames as they play, so with the start of the file as zero."""
    log = run_ffmpeg(["-i", str(path), "-map", "0:v:0", "-map", "0:a:0?", "-vf", "showinfo", "-f", "null", "-"]).stderr
    return [float(line.split("pts_time:")[1].split()[0]) for line in log.splitlines() if "pts_time:" in line]


@pytest.mark.parametrize("name", ["held.mp4", "held.mkv", "early.mkv", "early.ts", "wild.mp4"])
@pytest.mark.parametrize("parts", [1, 2, 5])
def test_split_parts_when_clip_is_uneven_then_sound_is_cut_at_the_frames(
    tmp_path: Path, uneven: Path, name: str, parts: int
) -> None:
    np = pytest.importorskip("numpy")
    source = uneven / name
    times, whole = own_times(source), samples(source)
    results = [result.outputs[0] for result in split_parts(source, tmp_path, parts=parts)]
    sounds = [samples(path) for path in results]
    assert sum(map(count_frames, results)) == len(times)
    edges = [0, *(times[round(i * len(times) / parts)] for i in range(1, parts)), len(whole) / SOUND_RATE]
    for (begin, end), sound in zip(pairwise(edges), sounds, strict=True):
        assert len(sound) / SOUND_RATE == pytest.approx(end - begin, abs=2 * AUDIO_FRAME)
        at, size = round(begin * SOUND_RATE), len(sound) - round(2 * AUDIO_FRAME * SOUND_RATE)
        # TS and MKV can leave in the 5 to 10 ms that an MP2 or AC-3 encoder puts first.
        late = [0] if source.suffix == ".mp4" else range(100)
        likeness = [np.corrcoef(whole[at : at + size], sound[skip : skip + size])[0, 1] for skip in late]
        assert max(likeness) > 0.8  # a shift of a millisecond or two would spoil it
    assert sum(map(len, sounds)) / SOUND_RATE == pytest.approx(len(whole) / SOUND_RATE, abs=(parts + 1) * AUDIO_FRAME)
    assert own_times(results[0])[0] == pytest.approx(times[0], abs=AUDIO_FRAME)


def test_concat_when_window_meets_a_held_frame_then_sound_is_cut_at_the_frames(tmp_path: Path, uneven: Path) -> None:
    result = concat(tmp_path / "a.mp4", uneven / "held.mp4", uneven / "short.mp4", window=3, dry_run=True)
    graph = result.command[result.command.index("-filter_complex") + 1]
    start, end = (int(edge.split("=")[1]) for edge in graph.split("trim=")[1].split(",")[0].split(":"))
    times = [*own_times(uneven / "held.mp4"), 12]
    assert f"atrim={times[start]:.6f}:{times[end]:.6f}" in graph


@pytest.mark.parametrize("ext", ["mp4", "mov", "mkv"])
@pytest.mark.parametrize("order", [("wild.mp4", "steady.mp4"), ("steady.mp4", "wild.mkv"), ("silent.mp4", "short.mp4")])
def test_concat_when_no_common_rate_fits_then_keeps_every_frame_and_time(
    tmp_path: Path, uneven: Path, order: tuple[str, str], ext: str
) -> None:
    first, second = (uneven / name for name in order)
    target = tmp_path / f"out.{ext}"
    concat(target, first, second)
    before, after, joined = frame_times(first), frame_times(second), frame_times(target)
    assert len(set(joined)) == len(before) + len(after)
    assert joined[: len(before)] == pytest.approx(before, abs=0.0015)
    rest = joined[len(before) :]
    assert [time - rest[0] for time in rest] == pytest.approx(after, abs=0.0015)
    length = media_info(first, need_duration=True).require_duration()
    assert rest[0] == pytest.approx(length, abs=0.06)
    if order[0] != "silent.mp4":
        total = length + media_info(second, need_duration=True).require_duration()
        assert media_info(target, need_audio_duration=True).audio_duration == pytest.approx(total, abs=0.1)


def test_concat_when_window_and_no_common_rate_then_keeps_the_frames_between(tmp_path: Path, uneven: Path) -> None:
    result = concat(tmp_path / "out.mp4", uneven / "wild.mp4", uneven / "wild.mkv", window=4)
    graph = result.command[result.command.index("-filter_complex") + 1]
    spans = [part.split(",")[0].split(":") for part in graph.split("trim=start_frame=")[1:]]
    assert count_frames(tmp_path / "out.mp4") == sum(int(end.split("=")[1]) - int(start) for start, end in spans)


@pytest.mark.parametrize(("hold", "gap", "title"), [(1, 0.5, 0), (0.33, 0.47, 0.61), (0, 0.5, 0.5)])
def test_merge_by_gap_when_no_common_rate_fits_then_keeps_every_frame_and_sync(
    tmp_path: Path, uneven: Path, hold: float, gap: float, title: float
) -> None:
    np = pytest.importorskip("numpy")
    if title:
        pytest.importorskip("PIL")
    target = tmp_path / "out.mp4"
    merge_by_gap(target, uneven / "wild.mp4", uneven / "steady.mp4", hold=hold, gap=gap, title=title, color="808080")
    times, source = frame_times(target), frame_times(uneven / "wild.mp4")
    first = next(i for i, (a, b) in enumerate(pairwise(times)) if b - a < 0.003)  # the first two are 2 ms apart
    assert [time - times[first] for time in times[first : first + WILD]] == pytest.approx(source, abs=0.0015)
    assert times[first] == pytest.approx(hold + gap + title, abs=0.06)
    assert count_frames(target) >= WILD + 300 and different(target) >= WILD
    sound = samples(target)
    assert not np.abs(sound[: round((times[first] - 0.03) * SOUND_RATE)]).max() > 200
    original = samples(uneven / "wild.mp4")[: 5 * SOUND_RATE]
    begin = round(times[first] * SOUND_RATE)
    assert np.corrcoef(original, sound[begin : begin + len(original)])[0, 1] > 0.8


@pytest.mark.parametrize("ext", ["avi", "ts", "mpg", "mxf"])
@pytest.mark.parametrize("verb", ["negate", "encode", "concat", "merge_by_gap"])
def test_command_when_format_cannot_hold_the_frames_then_fails_and_says_why(
    tmp_path: Path, uneven: Path, verb: str, ext: str
) -> None:
    source, target = uneven / "silent.mp4", tmp_path / f"out.{ext}"
    run = {
        "negate": lambda: negate(source, target),
        "encode": lambda: encode_video(source, target, codec="h264"),
        "concat": lambda: concat(target, uneven / "short.mp4", source),
        "merge_by_gap": lambda: merge_by_gap(target, source, hold=0.2, gap=0.2),
    }[verb]
    with pytest.raises(
        ValueError,
        match=f"{ext.upper()} needs" if ext in {"mxf", "mpg"} else rf"{ext.upper()} would lose \d+ of {WILD} ",
    ):
        run()
    assert not list(tmp_path.iterdir())


def test_negate_when_format_cannot_hold_the_frames_then_command_line_says_so(tmp_path: Path, uneven: Path) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "twat_video", "negate", str(uneven / "silent.mp4"), str(tmp_path / "out.avi")],
        capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    assert done.returncode and not done.stdout
    assert "AVI would lose" in done.stderr and "Traceback" not in done.stderr


def test_concat_when_first_clip_is_slower_then_says_how_many_frames_go(tmp_path: Path, uneven: Path) -> None:
    fast = make_steps(tmp_path / "fast.mp4", rate="50", hold=False)
    with pytest.warns(RuntimeWarning, match=r"1[45]\d frames of .*fast.mp4 are left out"):
        concat(tmp_path / "out.mp4", uneven / "steady.mp4", fast, dry_run=True)


@pytest.mark.parametrize("ext", ["mp4", "mkv", "mov"])
@pytest.mark.parametrize("name", ["held.mp4", "held.mkv"])
@pytest.mark.parametrize("seconds", [1, 5, 20])
def test_predub_when_a_frame_is_held_then_every_frame_has_its_time(
    tmp_path: Path, uneven: Path, name: str, ext: str, seconds: int
) -> None:
    tone, target = tmp_path / "tone.wav", tmp_path / f"out.{ext}"
    run_ffmpeg(["-f", "lavfi", "-i", f"sine=duration={seconds}", str(tone)])
    predub(uneven / name, tone, target)
    scale = seconds / media_info(uneven / name, need_duration=True).require_duration()
    times = frame_times(target)
    assert len(set(times)) == 230
    # Half a frame, for clips that FFmpeg still handles as before.
    assert times == pytest.approx(
        [time * scale for time in frame_times(uneven / name)], abs=0.0015 if scale < 1 else 0.03
    )


def test_predub_when_format_is_too_coarse_then_fails(tmp_path: Path, uneven: Path, clips: dict) -> None:
    predub(uneven / "wild.mp4", clips["tone"], tmp_path / "fine.mp4")
    assert len(set(frame_times(tmp_path / "fine.mp4"))) == WILD
    with pytest.raises(ValueError, match=r"MKV would lose \d+ of 120 frames"):
        predub(uneven / "wild.mp4", clips["tone"], tmp_path / "coarse.mkv")
    assert [path.name for path in tmp_path.iterdir()] == ["fine.mp4"]


@pytest.mark.parametrize("ext", ["mkv", "mp4"])
def test_predub_when_clip_is_steady_then_command_is_unchanged_and_lost_frames_are_reported(
    tmp_path: Path, uneven: Path, clips: dict, ext: str
) -> None:
    target = tmp_path / f"out.{ext}"
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = predub(uneven / "steady.mp4", clips["tone"], target)
    lost = 300 - len(set(frame_times(target)))  # none with FFmpeg 7.0
    messages = [str(item.message) for item in caught]
    assert messages == (
        [f"{lost} of 300 frames of {uneven / 'steady.mp4'} were lost or have the same time as another"] if lost else []
    )
    assert "-shortest" in result.command and "-enc_time_base:v" not in result.command


@pytest.mark.parametrize("ext", ["mxf", "mpg"])
@pytest.mark.parametrize("name", ["held.mkv", "held.mp4"])
@pytest.mark.parametrize("verb", FILTERS)
def test_command_when_format_needs_equal_frames_then_repeats_the_held_frame_or_fails(
    tmp_path: Path, uneven: Path, verb: str, name: str, ext: str
) -> None:
    source, target = tmp_path / name, tmp_path / f"out.{ext}"
    run_ffmpeg(["-i", str(uneven / name), "-an", "-c", "copy", str(source)])
    try:
        FILTERS[verb](source, target)
    except (ValueError, RuntimeError) as error:
        # FFmpeg from 8.0 refuses H.264 in MXF with more than 128 frames between keyframes, whatever the clip.
        gop = ext == "mxf" and "Please reduce encoder GOP size" in str(error)
        assert gop or "Use MP4, MOV or MKV instead" in str(error)
        assert gop or verb in {"reverse", "shorten"}
        assert not target.exists()
    else:
        assert count_frames(target) == 300
        if verb not in {"grain", "in_out"}:  # which change the brightness
            assert different(target) == different(source)


@pytest.mark.parametrize("ext", ["mxf", "mpg"])
@pytest.mark.parametrize("held", [0, 2, 40])
def test_filter_when_format_needs_equal_frames_then_every_frame_is_kept(tmp_path: Path, held: int, ext: str) -> None:
    source, target = tmp_path / "held.mp4", tmp_path / f"out.{ext}"
    skip = f"select='not(between(n,40,{39 + held}))'" if held else "null"
    run_ffmpeg([
        "-f", "lavfi", "-i", STEPS, "-vf", skip, "-fps_mode", "vfr", "-frames:v", "80",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
    ])  # fmt: skip
    negate(source, target)
    assert count_frames(target) == 80 + held
    assert different(target) == different(source)
    values = gray_values(target)
    assert max(abs(value - values[39]) for value in values[39 : 40 + held]) <= 4


def make_gap(path: Path, *options: str, rate: str = "25", hold: int = 40, frames: int = 150) -> Path:
    """A silent clip in which frame 40 stays on screen for `hold` more frames."""
    run_ffmpeg([
        "-f", "lavfi", "-i", STEPS.replace("rate=25", f"rate={rate}"), "-vf", f"select='not(between(n,41,{40 + hold}))'",
        "-fps_mode", "vfr", "-frames:v", str(frames), *(options or ("-c:v", "libx264")), "-pix_fmt", "yuv420p", str(path),
    ])  # fmt: skip
    return path


def pictures(path: Path) -> list[int]:
    """The brightness of each picture, without repeats of the one before."""
    values = gray_values(path)
    return values[:1] + [b for a, b in pairwise(values) if abs(b - a) > 4]


@pytest.mark.parametrize(("ext", "sound"), [("mpg", "mp2"), ("mxf", "pcm_s16le")])
@pytest.mark.parametrize("rate", ["24000/1001", "30000/1001"])
def test_filter_when_picture_starts_late_then_every_frame_is_kept(
    tmp_path: Path, rate: str, ext: str, sound: str
) -> None:
    held = make_gap(tmp_path / "held.mkv", rate=rate)
    for offset in range(480, 522, 3):  # MKV rounds to milliseconds, so some land halfway between two frames
        late, target = tmp_path / f"late{offset}.mkv", tmp_path / f"out{offset}.{ext}"
        run_ffmpeg([
            "-itsoffset", str(offset / 1000), "-i", str(held), "-f", "lavfi", "-i", "sine=d=9:r=48000",
            "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", sound, str(late),
        ])  # fmt: skip
        negate(late, target)
        assert pictures(target) == pytest.approx([255 - value for value in pictures(held)], abs=6), offset


@pytest.mark.parametrize("ext", ["m4v", "f4v", "3gp", "wmv", "asf", "avi", "ts"])
def test_filter_when_format_holds_gaps_then_every_frame_has_its_time(tmp_path: Path, ext: str) -> None:
    held, target = make_gap(tmp_path / "held.mp4"), tmp_path / f"out.{ext}"
    if ext == "3gp" and "h263" in run_ffmpeg(["-h", "muxer=3gp"]).stdout:
        pytest.skip("this FFmpeg writes H.263, which has few sizes")
    negate(held, target)
    assert count_frames(target) == different(target) == 150
    assert frame_times(target) == pytest.approx(frame_times(held), abs=0.002)


def test_filter_when_output_is_ogv_then_repeats_the_held_frame(tmp_path: Path) -> None:
    if "libtheora" not in run_ffmpeg(["-encoders"]).stdout:
        pytest.skip("this FFmpeg cannot write Theora")
    held, target = make_gap(tmp_path / "held.mp4"), tmp_path / "out.ogv"
    negate(held, target)
    shown, original = own_values(target), own_values(held)
    assert len(shown) == 150
    assert list(shown) == pytest.approx(list(original), abs=0.002)  # where each new picture starts


@pytest.mark.parametrize("ext", ["mpg", "vob"])
@pytest.mark.parametrize("verb", ["shorten", "reverse", "negate"])
def test_command_when_mpg_leaves_out_times_then_a_steady_clip_works(tmp_path: Path, verb: str, ext: str) -> None:
    source, target = tmp_path / f"steady.{ext}", tmp_path / f"out.{ext}"
    make_gap(source, "-c:v", "mpeg2video", "-bf", "2", "-s", "352x288", "-b:v", "300k", hold=0, frames=FRAMES)
    assert None in _packets(source)[1], "the clip has all its times and tests nothing"
    FILTERS[verb](source, target)
    assert count_frames(target) == FRAMES
    assert different(target) >= different(source) - 1  # at this size, two of the dark steps look the same


def test_filter_when_rate_is_too_high_for_mpg_then_fails(tmp_path: Path) -> None:
    fast = make_gap(tmp_path / "fast.mp4", rate="90", hold=0)
    with pytest.raises(ValueError, match=r"at most 60 frames a second, and .* has 90"):
        negate(fast, tmp_path / "out.mpg")
    negate(fast, tmp_path / "out.vob")  # MPEG-2, which has no such limit
    assert different(tmp_path / "out.vob") == 150
    encode_video(fast, tmp_path / "h264.mpg", codec="h264")
    assert different(tmp_path / "h264.mpg") == 150


def test_filter_when_average_rate_is_just_above_60_then_mpg_works(tmp_path: Path) -> None:
    source, target = tmp_path / "phone.mkv", tmp_path / "out.mpg"
    run_ffmpeg([
        "-f", "lavfi", "-i", STEPS, "-vf", "settb=1/90000,setpts='N/60.05/TB'", "-enc_time_base:v", "1/90000",
        "-fps_mode", "passthrough", "-frames:v", "300", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        str(tmp_path / "phone.mp4"),
    ])  # fmt: skip
    run_ffmpeg(["-i", str(tmp_path / "phone.mp4"), "-c", "copy", str(source)])
    negate(source, target)
    assert different(target) == 300


def test_filter_when_frames_jitter_and_one_is_missing_then_mpg_keeps_the_others(tmp_path: Path) -> None:
    source, target = tmp_path / "phone.mp4", tmp_path / "out.mpg"
    jitter = "select='not(eq(n,50))',settb=1/90000,setpts='3600*(PTS*TB*25)+mod(N*617,900)'"
    run_ffmpeg([
        "-f", "lavfi", "-i", STEPS, "-vf", jitter, "-enc_time_base:v", "1/90000", "-fps_mode", "passthrough",
        "-frames:v", "150", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
    ])  # fmt: skip
    negate(source, target)
    assert different(target) == 150


def test_encode_when_mpg_repeats_frames_then_compare_says_why_it_cannot(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="cannot compare: MPG needs the held frames"):
        encode_video(make_gap(tmp_path / "held.mp4"), tmp_path / "out.mpg", codec="h264", compare=True)


@pytest.fixture(scope="module")
def hot(uneven: Path) -> Path:
    """A silent clip for which FFmpeg assumes 90,000 frames a second: 300 frames, about 100 a second."""
    target = uneven / "hot.mp4"
    times = "settb=1/90000,setpts='90000*0.0301*floor(N/3)+61*mod(N,3)+mod(7*N,5)'"
    run_ffmpeg([
        "-f", "lavfi", "-i", STEPS, "-vf", times, "-enc_time_base:v", "1/90000", "-fps_mode", "passthrough",
        "-frames:v", "300", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-video_track_timescale", "90000", str(target),
    ])  # fmt: skip
    return target


@pytest.mark.parametrize("title", [0, 0.5])
def test_merge_by_gap_when_header_rate_is_huge_then_padding_has_few_frames(
    tmp_path: Path, uneven: Path, hot: Path, title: float
) -> None:
    if title:
        pytest.importorskip("PIL")
    target = tmp_path / "out.mp4"
    merge_by_gap(target, hot, uneven / "short.mp4", hold=0.5, gap=0.5, title=title, color="204080")
    times, source = frame_times(target), frame_times(hot)
    first = next(i for i, (a, b) in enumerate(pairwise(times)) if b - a < 0.002)
    assert first <= (1 + title) * 240 + 1
    assert times[first] == pytest.approx(1 + title, abs=0.01)
    kept = times[first : first + len(source)]
    assert [time - kept[0] for time in kept] == pytest.approx(source, abs=0.0001)
    assert len(times) < len(source) + 25 + 2 * (2 + title) * 240 + 4
    assert times[-1] == pytest.approx(source[-1] + 1 + 2 * (2 + title), abs=0.15)
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-nostdin", "-i", str(target), "-vf", "format=gray", "-fps_mode", "passthrough",
        "-f", "rawvideo", "-",
    ])  # fmt: skip
    size = 64 * 64
    start, card, held, shown, after = (
        raw[size * i : size * (i + 1)]
        for i, _ in (
            min(enumerate(times), key=lambda item, at=at: abs(item[1] - at))
            for at in (0.25, 0.5 + title / 2, 0.75 + title, 1 + title, times[first] + source[-1] + 0.75)
        )
    )
    assert max(start) - min(start) < 8 and abs(start[0] - after[0]) < 4  # the plain colour
    assert abs(held[0] - shown[0]) < 6 and abs(held[0] - start[0]) > 10
    assert not title or max(card) > 150


def test_concat_when_window_and_silent_then_keeps_frames_at_the_joint(tmp_path: Path, uneven: Path) -> None:
    result = concat(tmp_path / "out.mp4", uneven / "silent.mp4", uneven / "short.mp4", window=4)
    graph = result.command[result.command.index("-filter_complex") + 1]
    spans = [part.split(",")[0].split(":end_frame=") for part in graph.split("trim=start_frame=")[1:]]
    assert len(set(frame_times(tmp_path / "out.mp4"))) == sum(int(end) - int(start) for start, end in spans)


@pytest.mark.parametrize("verb", ["concat", "predub"])
def test_command_when_frames_are_left_out_then_command_line_prints_one_line(
    tmp_path: Path, uneven: Path, clips: dict, verb: str
) -> None:
    fast = make_steps(tmp_path / "fast.mp4", rate="50", hold=False)
    target, steady = tmp_path / "out.mp4", uneven / "steady.mp4"
    args = [verb, target, steady, fast] if verb == "concat" else [verb, steady, clips["tone"], target]
    done = subprocess.run(
        [sys.executable, "-m", "twat_video", *map(str, args)],
        capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    assert done.returncode == 0 and done.stdout.strip() == str(target)
    lines = done.stderr.splitlines()
    if verb == "concat" or 300 > len(set(frame_times(target))):  # FFmpeg 7.0 keeps all in predub
        assert len(lines) == 1 and lines[0].startswith("Warning: ") and " frames of " in lines[0]
    assert ".py" not in done.stderr and "warnings.warn" not in done.stderr


@pytest.mark.parametrize(("first", "second"), [("30000/1001", "30"), ("30", "30000/1001")])
def test_concat_when_rates_are_nearly_equal_then_no_warning(tmp_path: Path, first: str, second: str) -> None:
    paths = [tmp_path / "a.mp4", tmp_path / "b.mp4"]
    for path, rate in zip(paths, (first, second), strict=True):
        source = f"color=size=16x16:rate={rate}:duration=100"
        run_ffmpeg(["-f", "lavfi", "-i", source, "-c:v", "libx264", "-preset", "ultrafast", str(path)])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        concat(tmp_path / "out.mp4", *paths, dry_run=True)


def test_predub_when_tempo_changes_little_then_no_warning(tmp_path: Path) -> None:
    source, tone, target = tmp_path / "a.mp4", tmp_path / "a.wav", tmp_path / "out.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=size=16x16:rate=25:duration=20", str(source)])
    run_ffmpeg(["-f", "lavfi", "-i", "sine=duration=19.9", str(tone)])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        predub(source, tone, target)


@pytest.mark.parametrize(
    ("layout", "bitrate"), [(["mono"], "128k"), (["stereo"], "192k"), (["mono", "stereo"], "192k")]
)
def test_sound_when_mono_then_bitrate_suits_one_channel(
    tmp_path: Path, clips: dict, layout: list[str], bitrate: str
) -> None:
    source = tmp_path / "a.mp4"
    tracks = [
        part for name in layout for part in ("-f", "lavfi", "-i", f"anoisesrc=d=1,aformat=channel_layouts={name}")
    ]
    maps = [part for i in range(len(layout) + 1) for part in ("-map", str(i))]
    run_ffmpeg(["-i", str(clips["silent"]), *tracks, *maps, "-c:v", "copy", str(source)])

    def chosen(result: CommandResult) -> str:
        return result.command[result.command.index("-b:a") + 1]

    # FFmpeg picks the track with the most channels here,
    assert chosen(split_parts(source, tmp_path / "parts", parts=1, dry_run=True)[0]) == bitrate
    assert chosen(grain(source, preset=3, dry_run=True)) == bitrate
    # and these commands name the first.
    first = "128k" if layout[0] == "mono" else "192k"
    assert chosen(dub(clips["silent"], source, tmp_path / "b.mp4")) == first
    assert chosen(predub(clips["silent"], source, dry_run=True)) == first
