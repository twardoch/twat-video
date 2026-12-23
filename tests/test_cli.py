"""CLI verbs, entry points and core-only imports."""
# this_file: tests/test_cli.py

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import twat_video
from twat_video import __main__ as cli

_ROOT = Path(__file__).resolve().parents[1]
_ENV = {**os.environ, "PYTHONPATH": os.pathsep.join([str(_ROOT / "src"), *sys.path]), "PAGER": "cat"}


def _run(*args: str, code: str | None = None) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-c", code] if code else [sys.executable, "-m", "twat_video", *args]
    return subprocess.run(command, capture_output=True, text=True, check=False, env=_ENV)


def test_help_when_top_level_then_lists_every_verb() -> None:
    result = _run("--help")
    assert result.returncode == 0, result.stderr
    for verb in cli.COMMANDS:
        assert verb in result.stdout + result.stderr, f"{verb} missing from --help"


@pytest.mark.parametrize("verb", sorted(cli.COMMANDS))
def test_help_when_verb_then_exits_zero(verb: str) -> None:
    result = _run(verb, "--help")
    assert result.returncode == 0, result.stderr


def test_script_entry_points(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    scripts = tomllib.loads((_ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    expected = {f"twat-video-{v}": f"twat_video.__main__:cmd_{v.replace('-', '_')}" for v in cli.COMMANDS}
    expected["twat-video"] = "twat_video.__main__:main"
    assert scripts == expected
    for name, target in scripts.items():
        monkeypatch.setattr(sys, "argv", [name, "--help"])
        getattr(cli, target.split(":")[1])()
        assert name in capsys.readouterr().out


def test_version_when_run_then_prints_version() -> None:
    result = _run("version")
    assert twat_video.__version__ in result.stdout


@pytest.mark.parametrize(
    "args",
    [
        ("crop-scale", "a.mp4", "b.mp4", "--scale", "320x240"),
        ("fps", "a.mp4", "b.mp4", "12"),
        ("split", "a.mp4", "b.mp4", "--start", "1", "--duration", "2"),
        ("reverse", "a.mp4", "b.mp4"),
        ("negate", "a.mp4"),
        ("grain", "a.mp4", "b.mp4"),
        ("dub", "a.mp4", "b.wav", "c.mp4"),
        ("apng", "a.mp4", "b.png"),
        ("probe", "a.mp4"),
        ("first-last", "a.mp4"),
        ("images-to-video", "absent"),
        ("in-out", "a.mp4", "--fadein", "3"),
    ],
)
def test_dry_run_when_missing_files_then_prints_command(args: tuple[str, ...]) -> None:
    result = _run(*args, "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "ff" in result.stdout
    assert "-count_frames" not in result.stdout
    if args[0] == "first-last":
        assert "unknown" in result.stdout.lower() and "a-n.png" in result.stdout


@pytest.mark.parametrize(("flag", "status"), [("--oops", 2), ("-o", 2), ("--help", 0), ("--dry-run=false", 0)])
def test_cli_validates_before_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str, status: int) -> None:
    monkeypatch.chdir(tmp_path)
    Path("2024_01").touch()
    result = _run("fix-srt", "2024_01", "out.srt", flag)
    assert result.returncode == status, result.stderr
    assert Path("out.srt").exists() == (flag == "--dry-run=false")


def test_error_when_output_exists_then_message_without_traceback(tmp_path: Path) -> None:
    (tmp_path / "b.mp4").write_bytes(b"x")
    result = _run("negate", "a.mp4", str(tmp_path / "b.mp4"), "--overwrite=false")
    assert result.returncode != 0
    assert "exists" in result.stderr and "Traceback" not in result.stderr


@pytest.mark.parametrize(
    ("verb", "options", "own_output"),
    [
        ("half", ("--sharpen",), "old-50.mp4"),
        ("fps", ("--fps", "12", "--retime"), "old-24fps.mp4"),
        ("first-last", (), None),
        ("sample-frames", ("--count", "1"), None),
    ],
)
def test_batch_verb_when_folder_then_processes_shallow_videos_in_name_order(
    tmp_path: Path,
    clips: dict[str, Path],
    verb: str,
    options: tuple[str, ...],
    own_output: str | None,
) -> None:
    folder = tmp_path / verb
    folder.mkdir()
    first = folder / "a.mp4"
    second = folder / "b.MOV"
    first.write_bytes(clips["silent"].read_bytes())
    second.write_bytes(clips["silent"].read_bytes())
    nested = folder / "nested"
    nested.mkdir()
    (nested / "nested.mp4").write_bytes(clips["silent"].read_bytes())
    (folder / "notes.txt").write_text("not video")
    if own_output:
        (folder / own_output).write_bytes(clips["silent"].read_bytes())

    result = _run(verb, str(folder), *options, "--dry-run")

    assert result.returncode == 0, result.stderr
    assert result.stdout.index(str(first)) < result.stdout.index(str(second))
    assert str(nested / "nested.mp4") not in result.stdout
    assert str(folder / "notes.txt") not in result.stdout
    if own_output:
        assert str(folder / own_output) not in result.stdout


def test_batch_verb_when_outputs_exist_then_reports_every_failure(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / f"{name}.mp4").touch()
        (tmp_path / f"{name}-50.mp4").touch()

    result = _run("half", str(tmp_path), "--sharpen")

    assert result.returncode == 1
    # Python doubles the backslashes of a Windows path in an OSError, so look for the names.
    assert "a-50.mp4" in result.stderr
    assert "b-50.mp4" in result.stderr
    assert "2 inputs failed" in result.stderr


@pytest.mark.parametrize("verb", ["half", "fps"])
def test_batch_verb_when_explicit_output_then_refuses_one_target_for_folder(tmp_path: Path, verb: str) -> None:
    result = _run(verb, str(tmp_path), str(tmp_path / "one.mp4"), "--dry-run")

    assert result.returncode == 1
    assert "output path" in result.stderr.lower()


@pytest.mark.parametrize(("verb", "suffix"), [("half", "-50.mp4"), ("first-last", "-0.png")])
def test_batch_verb_when_output_aliases_another_input_then_preserves_input(
    tmp_path: Path, clips: dict[str, Path], verb: str, suffix: str
) -> None:
    first = tmp_path / "a.mp4"
    second = tmp_path / "b.mp4"
    first.write_bytes(clips["silent"].read_bytes())
    second.write_bytes(clips["silent"].read_bytes())
    (tmp_path / f"a{suffix}").symlink_to(second)

    result = _run(verb, str(tmp_path), "--overwrite")

    assert result.returncode == 1
    assert "also an input" in result.stderr
    assert second.read_bytes() == clips["silent"].read_bytes()
    assert (tmp_path / f"b{suffix}").stat().st_size
    assert str(tmp_path / f"b{suffix}") in result.stdout


def test_import_when_only_core_dependencies_then_works() -> None:
    code = (
        "import sys\n"
        "for m in ('numpy', 'PIL', 'pedalboard', 'twat_genai'): sys.modules[m] = None\n"
        "from twat_video import main\n"
        "sys.argv = ['twat-video', '--help']\n"
        "main()\n"
    )
    result = _run(code=code)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("call", "extra"),
    [("twat_video.match('.', '.')", "similarity"), ("twat_video.framedrop('a.mp4', dry_run=False)", "image")],
)
def test_missing_extra_when_used_then_error_names_it(tmp_path: Path, call: str, extra: str) -> None:
    video = tmp_path / "a.mp4"
    video.write_bytes(b"x")
    call = call.replace("'.'", repr(str(tmp_path))).replace("'a.mp4'", repr(str(video)))
    code = (
        "import sys\nsys.modules['numpy'] = None\nimport twat_video, twat_video.ffmpeg as f\n"
        "info = f.MediaInfo(4, 4, 1.0, 25.0, True, False)\n"
        "import twat_video.similarity as s, twat_video.sharpest as h\n"
        "s.media_info = h.media_info = lambda _: info\n"
        f"{call}\n"
    )
    result = _run(code=code)
    assert f"twat-video[{extra}]" in result.stderr, result.stderr


def test_genai_when_missing_then_names_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "twat_genai", None)
    with pytest.raises(RuntimeError, match=r"twat-video\[genai\]"):
        twat_video.generate_video("offline")


def test_negate_when_dash_filename_then_default_output(
    tmp_path: Path, clips: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("-dash.mp4").write_bytes(clips["silent"].read_bytes())
    result = _run("negate", "./-dash.mp4")
    assert result.returncode == 0, result.stderr
    assert Path("-dash_neg.mp4").stat().st_size
    assert json.loads(_run("probe", "./-dash_neg.mp4").stdout)["streams"][0]["codec_type"] == "video"


@pytest.mark.parametrize("seconds", [0.08, 1])
def test_probe_when_mkv_has_no_video_duration_then_reports_unknown(tmp_path: Path, seconds: float) -> None:
    from conftest import make_ramp

    source = make_ramp(tmp_path / "long.mkv", seconds=seconds, audio_seconds=4)
    data = json.loads(_run("probe", str(source)).stdout)
    assert float(data["format"]["duration"]) >= 4
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    assert video["duration"] is None


def test_batch_when_two_inputs_share_outputs_then_keep_the_first(tmp_path: Path, clips: dict) -> None:
    folder = tmp_path / "clips"
    folder.mkdir()
    for name, clip in (("a.mov", "silent"), ("a.mp4", "sound")):
        (folder / name).write_bytes(clips[clip].read_bytes())
    result = _run("first-last", str(folder), str(tmp_path / "stills"), "--overwrite")
    assert result.returncode == 1
    assert "already belongs to" in result.stderr and "1 inputs failed" in result.stderr
    assert sorted(p.name for p in (tmp_path / "stills").iterdir()) == ["a-0.png", "a-n.png"]
