"""Folders and several inputs through the real command line."""
# this_file: tests/test_batch.py

import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_cli import _ENV, _run

from twat_video.ffmpeg import media_info, run_ffmpeg
from twat_video.folders import scan_folder

SRT = "1\n00:00:00,000 --> 00:00:00,100\nHi\n\n2\n00:00:02,000 --> 00:00:05,000\nThere\n"
FAST = ("--speed", "ultrafast")


def make_movie(path: Path, clip: Path, *languages: str) -> Path:
    """A clip with one text track per language."""
    srt = path.with_name("track.txt")
    srt.write_text(SRT)
    command = ["ffmpeg", "-v", "error", "-i", str(clip)]
    for _ in languages:
        command += ["-f", "srt", "-i", str(srt)]
    for i in range(len(languages) + 1):
        command += ["-map", str(i)]
    for i, language in enumerate(languages):
        command += [f"-metadata:s:s:{i}", f"language={language}"]
    subprocess.run([*command, "-c", "copy", str(path)], check=True)
    srt.unlink()
    return path


def test_scan_folder_when_links_and_leftovers_then_skips_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    nested = tmp_path / "b" / "deep"
    nested.mkdir(parents=True)
    for path in (tmp_path / "z.MP4", tmp_path / "a.mp4", nested / "c.mov", tmp_path / "n.txt"):
        path.touch()
    (tmp_path / ".twat-123.mp4").touch()
    (tmp_path / "._a.mp4").touch()
    (tmp_path / "link.mp4").symlink_to(tmp_path / "a.mp4")
    (tmp_path / "linked").symlink_to(nested, target_is_directory=True)
    assert scan_folder(tmp_path) == [tmp_path / "a.mp4", tmp_path / "z.MP4"]
    assert scan_folder(tmp_path, recursive=True) == [tmp_path / "a.mp4", nested / "c.mov", tmp_path / "z.MP4"]
    assert "link.mp4" in capsys.readouterr().err
    assert scan_folder(tmp_path, recursive=True, exclude=tmp_path / "b") == [tmp_path / "a.mp4", tmp_path / "z.MP4"]


def test_encode_when_folder_then_resumes_where_it_stopped(tmp_path: Path, clips: dict[str, Path]) -> None:
    deep = tmp_path / "deep"
    deep.mkdir()
    shutil.copy(clips["silent"], tmp_path / "a.mp4")
    shutil.copy(clips["silent"], deep / "b.mp4")
    first = _run("encode", str(tmp_path), *FAST)
    assert first.returncode == 0, first.stderr
    done = tmp_path / "a_h265.mp4"
    assert first.stdout.splitlines() == [str(done)] and not (deep / "b_h265.mp4").exists()
    stamp = done.stat().st_mtime_ns

    second = _run("encode", str(tmp_path), "--recursive", *FAST)
    assert second.returncode == 0, second.stderr
    assert second.stdout.splitlines() == [str(deep / "b_h265.mp4")]
    assert "already finished" in second.stderr and done.stat().st_mtime_ns == stamp
    assert not list(tmp_path.rglob("*_h265_h265*"))
    assert _run("encode", str(tmp_path), *FAST, "--overwrite").returncode == 0
    assert done.stat().st_mtime_ns != stamp


def test_encode_when_folder_has_broken_output_then_reports_it(tmp_path: Path, clips: dict[str, Path]) -> None:
    from conftest import make_clip

    shutil.copy(clips["silent"], tmp_path / "a.mp4")
    (tmp_path / "a_h265.mp4").write_bytes(b"half a file")
    make_clip(tmp_path / "b.mp4", audio=False, seconds=3)
    _run("encode", str(clips["silent"]), str(tmp_path / "b_h265.mp4"), *FAST)
    result = _run("encode", str(tmp_path), *FAST)
    assert result.returncode == 1 and "2 inputs failed" in result.stderr
    assert "unreadable" in result.stderr and "different length of picture" in result.stderr
    assert (tmp_path / "a_h265.mp4").read_bytes() == b"half a file"
    result = _run("encode", str(tmp_path), "--codec", "h264", "--crf", "30", *FAST)
    assert "already h264" in result.stderr


def test_encode_when_folder_outputs_collide_then_keeps_the_first(tmp_path: Path, clips: dict[str, Path]) -> None:
    for name, clip in (("a.mov", "silent"), ("a.mp4", "sound")):
        shutil.copy(clips[clip], tmp_path / name)
    result = _run("encode", str(tmp_path), "--overwrite", *FAST)
    assert result.returncode == 1 and "already belongs to" in result.stderr
    assert not media_info(tmp_path / "a_h265.mp4").has_audio
    again = _run("encode", str(tmp_path), *FAST)
    assert again.returncode == 1 and "already belongs to" in again.stderr and "already finished" in again.stderr


def test_encode_when_not_worth_keeping_then_note_not_failure(tmp_path: Path, clips: dict[str, Path]) -> None:
    shutil.copy(clips["silent"], tmp_path / "a.mp4")
    options = ("--crf", "0", "--min-saving", "50", "--recursive=false", *FAST)
    result = _run("encode", str(tmp_path), *options)
    assert result.returncode == 0 and result.stdout == "" and "50%" in result.stderr
    assert [p.name for p in tmp_path.iterdir()] == ["a.mp4"]


@pytest.mark.parametrize("verb", ["encode", "fix-srt", "extract-subtitles"])
def test_batch_when_folder_empty_then_fails(tmp_path: Path, verb: str) -> None:
    result = _run(verb, str(tmp_path))
    assert result.returncode == 1 and "no " in result.stderr and "Traceback" not in result.stderr
    assert _run(verb, str(tmp_path), "--recursive=maybe").returncode == 2


def test_encode_when_file_and_recursive_then_refuses(tmp_path: Path) -> None:
    result = _run("encode", str(tmp_path / "a.mp4"), "--recursive", "--dry-run")
    assert result.returncode == 1 and "folder" in result.stderr


def test_fix_srt_when_folder_then_repairs_the_tree(tmp_path: Path) -> None:
    subs = tmp_path / "subs"
    deep = subs / "deep"
    deep.mkdir(parents=True)
    for path in (subs / "a.srt", deep / "b.SRT"):
        path.write_text(SRT)
    (subs / "link.srt").symlink_to(subs / "a.srt")
    shallow = _run("fix-srt", str(subs), "--recursive=false")
    assert shallow.stdout.splitlines() == [str(subs / "a.fixed.srt")], shallow.stderr
    result = _run("fix-srt", str(subs))
    assert result.returncode == 1 and "exists" in result.stderr
    assert result.stdout.splitlines() == [str(deep / "b.fixed.srt")]
    assert (subs / "a.srt").read_text() == SRT and not list(subs.rglob("*.fixed.fixed.srt"))


def test_fix_srt_when_folder_output_then_mirrors_or_repairs_in_place(tmp_path: Path) -> None:
    subs = tmp_path / "subs"
    (subs / "deep").mkdir(parents=True)
    for path in (subs / "a.srt", subs / "deep" / "a.srt"):
        path.write_text(SRT)
    assert _run("fix-srt", str(subs), str(subs / "out")).returncode == 0
    assert _run("fix-srt", str(subs), str(subs / "out"), "--overwrite").returncode == 0
    assert sorted(p.relative_to(subs / "out").as_posix() for p in (subs / "out").rglob("*.srt")) == [
        "a.srt",
        "deep/a.srt",
    ]
    assert _run("fix-srt", str(subs), str(subs)).returncode == 1
    assert (subs / "a.srt").read_text() == SRT
    (subs / "bad.srt").write_text("nonsense\n")
    result = _run("fix-srt", str(subs), str(subs), "--overwrite")
    assert result.returncode == 1 and "bad.srt" in result.stderr and "1 inputs failed" in result.stderr
    assert "00:00:00,800" in (subs / "a.srt").read_text() and "00:00:00,800" in (subs / "deep" / "a.srt").read_text()


def test_extract_subtitles_when_files_and_folder_then_all_tracks(tmp_path: Path, clips: dict[str, Path]) -> None:
    folder = tmp_path / "films"
    (folder / "deep").mkdir(parents=True)
    one = make_movie(tmp_path / "one.mkv", clips["silent"], "eng", "pol")
    make_movie(folder / "two.mkv", clips["silent"], "eng")
    make_movie(folder / "deep" / "three.mkv", clips["silent"], "ger")
    shutil.copy(clips["silent"], folder / "plain.mp4")
    out = tmp_path / "out"
    result = _run("extract-subtitles", str(one), str(folder), str(folder / "two.mkv"), "--output-dir", str(out))
    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in out.iterdir()) == ["one.en.srt", "one.pl.srt", "two.en.srt"]
    assert "plain.mp4" in result.stderr
    result = _run("extract-subtitles", str(folder), "--recursive", "--lang", "de")
    assert result.returncode == 0 and result.stdout.splitlines() == [str(folder / "deep" / "three.de.srt")]
    assert _run("extract-subtitles", str(folder), "--lang", "ja").returncode == 1


def test_extract_subtitles_when_two_arguments_then_second_can_be_the_output(tmp_path: Path, clips: dict) -> None:
    one = make_movie(tmp_path / "one.mkv", clips["silent"], "eng")
    two = make_movie(tmp_path / "two.mkv", clips["silent"], "eng")
    assert _run("extract-subtitles", str(one), str(tmp_path / "subs")).returncode == 0
    assert (tmp_path / "subs" / "one.en.srt").exists()
    assert _run("extract-subtitles", str(one), str(two)).returncode == 0
    assert (tmp_path / "two.en.srt").exists()
    missing = _run("extract-subtitles", str(one), str(tmp_path / "typo.mkv"), "--overwrite")
    assert missing.returncode == 1 and "typo.mkv" in missing.stderr and not (tmp_path / "typo.mkv").exists()


def test_extract_subtitles_when_names_collide_then_keeps_the_first(tmp_path: Path, clips: dict) -> None:
    for name, language in (("a", "eng"), ("b", "eng")):
        (tmp_path / name).mkdir()
        make_movie(tmp_path / name / "film.mkv", clips["silent"], language)
    out = tmp_path / "out"
    result = _run(
        "extract-subtitles", str(tmp_path / "a"), str(tmp_path / "b"), "--output-dir", str(out), "--overwrite"
    )
    assert result.returncode == 1 and "already belongs to" in result.stderr
    assert [p.name for p in out.iterdir()] == ["film.en.srt"]


def test_extract_subtitles_when_listing_then_writes_nothing(tmp_path: Path, clips: dict) -> None:
    film = make_movie(tmp_path / "film.mkv", clips["silent"], "eng", "pol")
    shutil.copy(clips["silent"], tmp_path / "plain.mp4")
    result = _run("extract-subtitles", str(tmp_path), "--list-tracks")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        str(film), "  0: [subrip] en (tag eng) default", "  1: [subrip] pl (tag pol)",
        str(tmp_path / "plain.mp4"), "  no subtitle tracks",
    ]  # fmt: skip
    assert len(list(tmp_path.iterdir())) == 2


def test_encode_when_neighbour_is_done_then_name_stays_free(tmp_path: Path, clips: dict[str, Path]) -> None:
    _run("encode", str(clips["silent"]), str(tmp_path / "a.mkv.mp4"), *FAST)
    (tmp_path / "a.mkv.mp4").rename(tmp_path / "a.m4v")
    shutil.copy(clips["silent"], tmp_path / "a.mp4")
    lone = Path(shutil.copy(clips["silent"], tmp_path / "talk_h264.mp4"))  # no talk.*, so not an earlier output
    result = _run("encode", str(tmp_path), *FAST)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [str(tmp_path / "a_h265.mp4"), str(lone.with_name("talk_h264_h265.mp4"))]


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize("kind", ["truncated", "short sound", "no sound", "damaged end"])
def test_encode_when_resuming_over_bad_output_then_reports_it(tmp_path: Path, kind: str) -> None:
    from conftest import make_clip

    folder = tmp_path / "in"
    folder.mkdir()
    whole = make_clip(tmp_path / "whole.mp4", seconds=6)
    # Matroska does not say how long each track is.
    run_ffmpeg(["-i", str(whole), "-c", "copy", str(folder / "a.mkv")])
    changes = {"short sound": ["-af", "atrim=0:4"], "no sound": ["-an"]}
    options = ["-c:v", "libx265", "-preset", "ultrafast", "-tag:v", "hvc1", "-movflags", "+faststart"]
    run_ffmpeg(["-i", str(whole), *options, *changes.get(kind, []), str(folder / "a_h265.mp4")])
    done = folder / "a_h265.mp4"
    good = _run("encode", str(folder), *FAST)
    if kind in ("truncated", "damaged end"):
        assert good.returncode == 0 and "already finished" in good.stderr
        data = bytearray(done.read_bytes())
        if kind == "truncated":
            del data[len(data) * 2 // 3 :]
        else:
            data[-6000:-1000] = b"\x55" * 5000
        done.write_bytes(data)
    before = done.read_bytes()
    result = _run("encode", str(folder), *FAST)
    assert result.returncode == 1 and "use --overwrite" in result.stderr and "finished" not in result.stderr
    assert done.read_bytes() == before
    if kind in ("short sound", "no sound"):
        assert "length of sound" in result.stderr


def test_encode_when_second_argument_is_a_video_then_refuses(tmp_path: Path, clips: dict[str, Path]) -> None:
    first, second = (Path(shutil.copy(clips["silent"], tmp_path / name)) for name in ("a.mp4", "b.mp4"))
    before = second.read_bytes()
    result = _run("encode", str(first), str(second), "--overwrite", *FAST)
    assert result.returncode == 1 and "--output" in result.stderr and second.read_bytes() == before
    assert _run("encode", str(first), str(tmp_path / "new.mp4"), *FAST).returncode == 0
    assert _run("encode", str(first), "--output", str(second), *FAST).returncode == 1
    assert second.read_bytes() == before
    result = _run("encode", str(first), "--output", str(second), "--overwrite", *FAST)
    assert result.returncode == 0 and second.read_bytes() != before, result.stderr
    assert _run("encode", str(tmp_path), "--output", str(second), "--overwrite").returncode == 1


def test_encode_when_names_look_like_outputs_then_one_note(tmp_path: Path, clips: dict) -> None:
    for name in ("trip.mov", "trip_h264.mp4", "a.mp4", "b.mp4"):
        shutil.copy(clips["silent"], tmp_path / name)
    result = _run("encode", str(tmp_path), *FAST)
    note = "that look like encodes of the video beside them"
    assert result.returncode == 0
    assert result.stderr.splitlines() == [f"Skipped 1 {note}: {tmp_path / 'trip_h264.mp4'}"]
    again = _run("encode", str(tmp_path), *FAST).stderr
    assert again.count(note) == 1 and f"Skipped 4 {note}: {tmp_path / 'trip_h264.mp4'}\n" in again
    assert again.count("already finished") == 3


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no folder permission bits")
@pytest.mark.parametrize("mode", [0o000, 0o600])
def test_batch_when_subfolder_unreadable_then_continues_and_fails(tmp_path: Path, mode: int) -> None:
    for name in ("a", "locked", "z"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "x.srt").write_text(SRT)
    locked = tmp_path / "locked"
    locked.chmod(mode)
    try:
        result = _run("fix-srt", str(tmp_path))
    finally:
        locked.chmod(0o700)
    assert result.returncode == 1 and "locked" in result.stderr and "1 inputs failed" in result.stderr
    assert (tmp_path / "a" / "x.fixed.srt").exists() and (tmp_path / "z" / "x.fixed.srt").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends the process without a signal")
@pytest.mark.usefixtures("clips")
def test_encode_when_terminated_then_stops_ffmpeg_and_cleans_up(tmp_path: Path) -> None:
    from conftest import make_clip

    source = make_clip(tmp_path / "a.mp4", seconds=20, size="1280x720")
    command = [sys.executable, "-m", "twat_video", "encode", str(source), "--speed", "placebo"]
    process = subprocess.Popen(command, env=_ENV, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 20
        while not list(tmp_path.glob(".twat-*")) and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.5)
        assert process.poll() is None and list(tmp_path.glob(".twat-*"))
        process.send_signal(signal.SIGTERM)
        assert process.wait(10) == 128 + signal.SIGTERM
    finally:
        process.kill()
        process.communicate()
    assert list(tmp_path.iterdir()) == [source]
    listing = subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True, check=True).stdout
    assert str(tmp_path) not in listing
