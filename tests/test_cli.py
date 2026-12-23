"""Fire CLI: every verb, entry points, and core-only imports."""
# this_file: tests/test_cli.py

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import twat_video
from twat_video.__main__ import COMMANDS

_ROOT = Path(__file__).resolve().parents[1]
_ENV = {**os.environ, "PYTHONPATH": str(_ROOT / "src"), "PAGER": "cat"}


def _run(*args: str, code: str | None = None) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-c", code] if code else [sys.executable, "-m", "twat_video", *args]
    return subprocess.run(command, capture_output=True, text=True, check=False, env=_ENV)


def test_help_when_top_level_then_lists_every_verb() -> None:
    result = _run("--help")
    assert result.returncode == 0, result.stderr
    for verb in COMMANDS:
        assert verb in result.stdout + result.stderr, f"{verb} missing from --help"


@pytest.mark.parametrize("verb", sorted(COMMANDS))
def test_help_when_verb_then_exits_zero(verb: str) -> None:
    result = _run(verb, "--help")
    assert result.returncode == 0, result.stderr


def test_scripts_when_declared_then_match_commands() -> None:
    scripts = tomllib.loads((_ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    expected = {f"twat-video-{v}": f"twat_video.__main__:cmd_{v.replace('-', '_')}" for v in COMMANDS}
    expected["twat-video"] = "twat_video.__main__:main"
    assert scripts == expected
    import twat_video.__main__ as cli

    for target in expected.values():
        assert callable(getattr(cli, target.split(":")[1]))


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
    ],
)
def test_dry_run_when_missing_files_then_prints_command(args: tuple[str, ...]) -> None:
    result = _run(*args, "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "ff" in result.stdout


def test_error_when_output_exists_then_message_without_traceback(tmp_path: Path) -> None:
    (tmp_path / "b.mp4").write_bytes(b"x")
    result = _run("negate", "a.mp4", str(tmp_path / "b.mp4"))
    assert result.returncode != 0
    assert "already exists" in result.stderr and "Traceback" not in result.stderr


def test_import_when_only_core_dependencies_then_works() -> None:
    code = (
        "import sys\n"
        "for m in ('numpy', 'PIL', 'pedalboard', 'twat_genai', 'twat'): sys.modules[m] = None\n"
        "from twat_video.__main__ import main\n"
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
