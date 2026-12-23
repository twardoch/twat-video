"""Every frame of a video that states too low a frame rate survives each command."""
# this_file: tests/test_rates.py

import shutil
import subprocess
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import pytest
from conftest import gray_values, make_clip

from twat_video import (
    concat,
    crop_scale,
    encode_video,
    first_last_frames,
    framedrop,
    grain,
    half,
    in_out,
    mask_half,
    merge_by_gap,
    negate,
    predub,
    reverse_video,
    shorten,
    split_parts,
)
from twat_video.ffmpeg import media_info, run_command, run_ffmpeg
from twat_video.rates import _collide, _steady_rate, real_rate

FRAMES, HELD = 230, 70  # shown, and left out while the last one stays on screen

FILTERS: dict[str, Callable[..., object]] = {
    "negate": negate,
    "half": half,
    "crop_scale": lambda source, target, **options: crop_scale(source, target, scale="50%x", **options),
    "mask_half": lambda source, target, **options: mask_half(source, target, crop=True, **options),
    "grain": lambda source, target, **options: grain(source, target, preset=3, **options),
    "in_out": lambda source, target, **options: in_out(source, target, fadein=3, **options),
    "shorten": lambda source, target, **options: shorten(source, FRAMES, target, **options),
    "reverse": reverse_video,
    "encode": lambda source, target, **options: encode_video(
        source, target, codec="h264", speed="ultrafast", **options
    ),
}


def make_steps(path: Path, *, rate: str = "25", hold: bool = True) -> Path:
    """Twelve seconds in which every frame differs in brightness from the next, one held for three seconds."""
    select = ["-vf", f"select='not(between(n,60,{59 + HELD}))'", "-fps_mode", "vfr"] if hold else []
    run_ffmpeg([
        "-f", "lavfi", "-i", f"color=black:size=64x64:rate={rate},geq=lum='20+9*mod(N,24)':cb=128:cr=128",
        "-f", "lavfi", "-i", "sine", *select, "-frames:v", str(FRAMES if hold else FRAMES + HELD), "-t", "13",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path),
    ])  # fmt: skip
    return path


@pytest.fixture(scope="module", params=["25", "30000/1001"])
def low_rate(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, clips: dict) -> Path:  # noqa: ARG001
    """An MKV copied from an MP4, which stores its average rate."""
    folder = tmp_path_factory.mktemp("low")
    make_steps(folder / "held.mp4", rate=request.param)
    run_ffmpeg(["-i", str(folder / "held.mp4"), "-c", "copy", str(folder / "low.mkv")])
    return folder / "low.mkv"


@pytest.fixture(scope="module")
def steady(tmp_path_factory: pytest.TempPathFactory, clips: dict) -> Path:  # noqa: ARG001
    return make_steps(tmp_path_factory.mktemp("steady") / "steady.mkv", hold=False)


def frame_times(path: Path) -> list[float]:
    """Times of the decoded frames, counted from the first."""
    listing = run_command([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time:frame_side_data=",
        "-of", "default=nw=1:nk=1", str(path),
    ]).stdout.split()  # fmt: skip
    return [float(time) - float(listing[0]) for time in listing]


def different(path: Path) -> int:
    """How many pictures the video shows, not counting repeats."""
    return 1 + sum(abs(a - b) > 4 for a, b in pairwise(gray_values(path)))


@pytest.mark.parametrize("ext", ["mp4", "mkv"])
@pytest.mark.parametrize("verb", FILTERS)
def test_filter_when_rate_is_too_low_then_keeps_every_frame_and_time(
    tmp_path: Path, low_rate: Path, verb: str, ext: str
) -> None:
    target = tmp_path / f"out.{ext}"
    FILTERS[verb](low_rate, target)
    assert frame_times(target) == pytest.approx(frame_times(low_rate), abs=0.0025)


@pytest.mark.parametrize("ext", ["avi", "ts", "webm", "gif", "mov"])
@pytest.mark.parametrize("verb", ["negate", "shorten"])
def test_filter_when_output_format_differs_then_keeps_every_frame(
    tmp_path: Path, low_rate: Path, verb: str, ext: str
) -> None:
    source, target = tmp_path / "silent.mkv", tmp_path / f"out.{ext}"
    run_ffmpeg(["-i", str(low_rate), "-an", "-c", "copy", str(source)])
    FILTERS[verb](source, target)
    times = frame_times(target)
    assert len(times) == FRAMES and all(b > a for a, b in pairwise(times))
    assert times[-1] == pytest.approx(frame_times(source)[-1], abs=0.05)
    assert target.stat().st_size < 2_000_000  # no thousand empty frames a second


def test_split_parts_when_rate_is_too_low_then_keeps_every_frame_and_time(tmp_path: Path, low_rate: Path) -> None:
    results = split_parts(low_rate, tmp_path, parts=2)
    times, middle = frame_times(low_rate), FRAMES // 2
    first, second = (frame_times(result.outputs[0]) for result in results)
    assert first == pytest.approx(times[:middle], abs=0.0025)
    assert second == pytest.approx([time - times[middle] for time in times[middle:]], abs=0.0025)


def test_predub_when_rate_is_too_low_then_no_frames_share_a_time(tmp_path: Path, low_rate: Path, clips: dict) -> None:
    predub(low_rate, clips["tone"], tmp_path / "out.mkv")
    times = frame_times(tmp_path / "out.mkv")
    assert len(times) == FRAMES and all(b > a for a, b in pairwise(times))
    assert times[-1] == pytest.approx(2, abs=0.05)
    predub(low_rate.with_name("held.mp4"), clips["tone"], tmp_path / "out.mp4")
    assert len(frame_times(tmp_path / "out.mp4")) == FRAMES


@pytest.mark.parametrize("ext", ["mkv", "mp4"])
@pytest.mark.parametrize("window", [0, 3])
def test_concat_when_first_clip_holds_a_frame_then_keeps_every_frame(
    tmp_path: Path, low_rate: Path, window: int, ext: str
) -> None:
    source, target = low_rate.with_name("low.mkv" if ext == "mkv" else "held.mp4"), tmp_path / "out.mp4"
    result = concat(target, source, make_clip(tmp_path / "next.mp4", size="64x64"), window=window)
    # The second clip changes too little to count.
    graph = result.command[result.command.index("-filter_complex") + 1]
    assert ("fps=25," if low_rate_is_25(low_rate) else "fps=29.97003,") in graph
    assert FRAMES - 2 * window <= different(target) <= FRAMES + 2
    gaps = [b - a for a, b in pairwise(frame_times(target))]
    assert max(gaps) < 0.09
    length = frame_times(source)[-1] + 1
    assert frame_times(target)[-1] == pytest.approx(length, abs=0.3)
    sound = media_info(target, need_audio_duration=True).audio_duration
    assert sound == pytest.approx(length, abs=0.3)


def low_rate_is_25(path: Path) -> bool:
    return frame_times(path)[1] == pytest.approx(0.04, abs=0.0015)


def test_concat_when_second_clip_states_a_low_rate_then_keeps_every_frame(
    tmp_path: Path, low_rate: Path, steady: Path
) -> None:
    if not low_rate_is_25(low_rate):
        pytest.skip("the first clip sets the rate, and a lower one drops frames")
    concat(tmp_path / "out.mp4", steady, low_rate)
    assert different(tmp_path / "out.mp4") == pytest.approx(2 * FRAMES + HELD, abs=1)


def test_merge_by_gap_when_rate_is_too_low_then_keeps_every_frame(tmp_path: Path, low_rate: Path) -> None:
    pytest.importorskip("PIL")
    target = tmp_path / "out.mp4"
    merge_by_gap(target, low_rate, hold=1, gap=1, title=1)
    assert different(target) >= FRAMES
    assert frame_times(target)[-1] == pytest.approx(frame_times(low_rate)[-1] + 5, abs=0.1)


def test_framedrop_when_rate_is_too_low_then_reads_every_frame_and_keeps_the_length(
    tmp_path: Path, low_rate: Path
) -> None:
    pytest.importorskip("numpy")
    for source in (low_rate, low_rate.with_name("held.mp4")):
        target = tmp_path / f"{source.stem}.mp4"
        framedrop(source, target, window=1, keep=1)
        assert different(target) == pytest.approx(FRAMES, abs=1)
        assert frame_times(target)[-1] == pytest.approx(frame_times(source)[-1], abs=0.1)


def test_framedrop_when_clip_has_a_fast_burst_then_windows_hold_real_frames(
    tmp_path: Path, burst: tuple[Path, int]
) -> None:
    pytest.importorskip("numpy")
    source, count = burst
    framedrop(source, tmp_path / "out.mp4", window=6, keep=1, keep_duration=True)
    kept = len(frame_times(tmp_path / "out.mp4"))
    assert kept == count // 6
    assert media_info(tmp_path / "out.mp4").duration == pytest.approx(6, abs=0.2)


def test_first_last_when_rate_is_too_low_then_saves_the_real_ends(tmp_path: Path, low_rate: Path) -> None:
    stills = [gray_values(result.outputs[0])[0] for result in first_last_frames(low_rate, tmp_path)]
    shown = gray_values(low_rate)
    assert stills == pytest.approx([shown[0], shown[-1]], abs=3)


@pytest.mark.parametrize("rate", ["24000/1001", "25", "60000/1001"])
@pytest.mark.parametrize("ext", ["mkv", "mp4"])
def test_commands_when_rate_is_steady_then_timing_is_left_alone(
    tmp_path: Path, clips: dict, rate: str, ext: str
) -> None:
    source = make_steps(tmp_path / f"a.{ext}", rate=rate, hold=False)
    results = [*split_parts(source, parts=2, dry_run=True), predub(source, clips["tone"], dry_run=True)]
    for verb, run in FILTERS.items():
        if verb != "encode":  # which always asks for the variable mode
            result = run(source, tmp_path / "out.mp4", dry_run=True)
            results += result if isinstance(result, list) else [result]
    for result in results:
        assert "-enc_time_base:v" not in result.command and "vfr" not in result.command
    assert real_rate(source, media_info(source).fps) == media_info(source).fps


def test_negate_when_clip_is_ordinary_then_command_is_unchanged(tmp_path: Path, clips: dict) -> None:
    command = negate(clips["sound"], tmp_path / "out.mp4", dry_run=True).command
    assert command[4:] == [
        "-i", str(clips["sound"]), "-vf", "negate,pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:a", "copy", str(tmp_path / "out.mp4"),
    ]  # fmt: skip


@pytest.mark.usefixtures("clips")
def test_reverse_when_rate_is_low_but_regular_then_chunks_keep_times(tmp_path: Path) -> None:
    long = make_steps(tmp_path / "long.mp4", hold=False)
    source, target = tmp_path / "low.mkv", tmp_path / "out.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(long), "-c", "copy", "-r", "24.5", str(source)], check=True)
    if real_rate(source, media_info(source).fps) == media_info(source).fps:
        pytest.skip("this FFmpeg does not store the rate given for a copy")
    assert isinstance(reverse_video(source, chunk=5, dry_run=True), list)
    reverse_video(source, target, chunk=5)
    gaps = [b - a for a, b in pairwise(frame_times(target))]
    assert len(gaps) == FRAMES + HELD - 1 and min(gaps) > 0.03


@pytest.mark.parametrize("rate", [12, 24000 / 1001, 24, 25, 30000 / 1001, 60000 / 1001, 120])
def test_steady_rate_when_times_are_rounded_then_no_frames_share_a_tick(rate: float) -> None:
    times = [round(n / rate, 3) for n in range(20_000) if not 60 <= n < 130]
    found = _steady_rate(times)
    assert found == pytest.approx(rate) and not _collide(times, float(found))


def test_steady_rate_when_frames_are_too_close_then_none() -> None:
    assert _steady_rate([0, 0.001, 0.003, 0.004]) is None


def test_negate_when_file_has_one_frame_or_no_video_then_probe_accepts_it(tmp_path: Path, clips: dict) -> None:
    still = tmp_path / "still.mkv"
    run_ffmpeg(["-i", str(clips["silent"]), "-frames:v", "1", str(still)])
    assert "-enc_time_base:v" not in negate(still, dry_run=True).command
    assert "-enc_time_base:v" not in negate(clips["tone"], dry_run=True).command
    shutil.rmtree(tmp_path)


@pytest.fixture(scope="module", params=["plain", "coded30"])
def burst(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, clips: dict) -> tuple[Path, int]:  # noqa: ARG001
    """A 30 fps clip with a second of 240 or 120 fps in it, for which FFmpeg assumes the average rate or the coded one."""
    folder = tmp_path_factory.mktemp("burst")
    rate, tag = (240, []) if request.param == "plain" else (120, ["-bsf:v", "h264_metadata=tick_rate=60"])
    picture = f"color=black:size=64x64:rate={rate}:duration=6,geq=lum='20+9*mod(N,24)':cb=128:cr=128"
    select = f"select='between(t,2,3)+not(mod(n,{rate // 30}))'"
    run_ffmpeg(
        ["-f", "lavfi", "-i", picture, "-vf", select, "-fps_mode", "vfr", "-c:v", "libx264", str(folder / "a.mp4")]
    )
    run_ffmpeg(["-i", str(folder / "a.mp4"), "-c", "copy", *tag, str(folder / "b.mp4")])
    return folder / "b.mp4", 150 + rate


@pytest.mark.parametrize("verb", ["encode", "negate", "half", "shorten"])
def test_filter_when_clip_has_a_fast_burst_then_keeps_every_frame_and_time(
    tmp_path: Path, burst: tuple[Path, int], verb: str
) -> None:
    source, count = burst
    target = tmp_path / "out.mp4"
    FILTERS[verb](source, target) if verb != "shorten" else shorten(source, count, target)
    assert len(frame_times(source)) == count
    assert frame_times(target) == pytest.approx(frame_times(source), abs=0.002)


def test_concat_when_clip_has_a_fast_burst_then_keeps_every_frame(tmp_path: Path, burst: tuple[Path, int]) -> None:
    source, _ = burst
    concat(tmp_path / "out.mp4", source)
    assert different(tmp_path / "out.mp4") == pytest.approx(different(source), abs=2)


@pytest.mark.parametrize(
    "times", [[0, 1 / 60, 2 / 60, 7 / 60, 17 / 60], [n * 0.5 + d for n in range(4) for d in (0, 1 / 60)]]
)
def test_steady_rate_when_middle_gaps_differ_then_uses_a_real_gap(times: list[float]) -> None:
    rate = _steady_rate(times)
    assert rate is None or not _collide(times, float(rate))


def test_concat_when_frames_come_in_pairs_then_joins(tmp_path: Path, clips: dict) -> None:
    pairs = tmp_path / "pairs.mp4"
    run_ffmpeg([
        "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=60", "-vf", "select='lt(mod(n,30),2)'", "-fps_mode", "vfr",
        "-frames:v", "25", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(pairs),
    ])  # fmt: skip
    steady = make_steps(tmp_path / "steady.mp4", hold=False)
    joined = tmp_path / "joined.mp4"
    concat(str(joined), str(pairs), str(steady))
    assert different(joined) >= FRAMES + HELD
