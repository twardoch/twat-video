"""Clips with a held frame, and clips too irregular for any common frame rate."""
# this_file: tests/test_uneven.py

import subprocess
import sys
import warnings
from itertools import pairwise
from pathlib import Path

import pytest
from conftest import make_clip
from test_rates import FILTERS, different, frame_times, make_steps

from twat_video import concat, encode_video, merge_by_gap, negate, predub, split_parts
from twat_video.ffmpeg import count_frames, media_info, run_ffmpeg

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
def test_command_when_format_cannot_hold_the_frames_then_fails_and_says_how_many(
    tmp_path: Path, uneven: Path, verb: str, ext: str
) -> None:
    source, target = uneven / "silent.mp4", tmp_path / f"out.{ext}"
    run = {
        "negate": lambda: negate(source, target),
        "encode": lambda: encode_video(source, target, codec="h264"),
        "concat": lambda: concat(target, uneven / "short.mp4", source),
        "merge_by_gap": lambda: merge_by_gap(target, source, hold=0.2, gap=0.2),
    }[verb]
    with pytest.raises(ValueError, match="MXF needs" if ext == "mxf" else rf"{ext.upper()} would lose \d+ of {WILD} "):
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


@pytest.mark.parametrize("name", ["held.mkv", "held.mp4"])
@pytest.mark.parametrize("verb", FILTERS)
def test_command_when_output_is_mxf_then_keeps_the_held_frame_or_fails(
    tmp_path: Path, uneven: Path, verb: str, name: str
) -> None:
    source, target = tmp_path / name, tmp_path / "out.mxf"
    run_ffmpeg(["-i", str(uneven / name), "-an", "-c", "copy", str(source)])
    try:
        FILTERS[verb](source, target)
    except (ValueError, RuntimeError) as error:
        # FFmpeg 9.1 refuses H.264 in MXF with more than 128 frames between keyframes, whatever the clip.
        reasons = ("Use MP4, MOV or MKV instead", "Please reduce encoder GOP size")
        assert any(reason in str(error) for reason in reasons)
        assert not target.exists()
    else:
        assert name == "held.mp4" and frame_times(target)[-1] == pytest.approx(11.96, abs=0.05)
