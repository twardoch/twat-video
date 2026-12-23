"""Output guards, probing and command running."""
# this_file: tests/test_ffmpeg.py

import errno
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from twat_video import crop_scale, dub, negate
from twat_video.ffmpeg import parse_media_info, run_command, run_ffmpeg


def test_render_when_dry_run_then_checks_output_and_overwrite(tmp_path: Path) -> None:
    target = tmp_path / "out.mp4"
    command = negate("a.mp4", target, dry_run=True).command
    assert "-n" in command and "-y" not in command and "-nostdin" in command
    target.touch()
    with pytest.raises(FileExistsError):
        negate("a.mp4", target, dry_run=True)
    assert "-y" in negate("a.mp4", target, overwrite=True, dry_run=True).command
    with pytest.raises(ValueError, match="also an input"):
        negate(target, target, overwrite=True, dry_run=True)


def test_render_without_hardlinks_then_publishes_final_name(tmp_path: Path, clips: dict) -> None:
    target = tmp_path / "out.mp4"
    with patch.object(os, "link", side_effect=OSError(errno.ENOTSUP, "no links")):
        result = negate(clips["silent"], target)
    assert target.stat().st_size and result.command[-1] == str(target)
    assert target.stat().st_mode == clips["silent"].stat().st_mode


@pytest.mark.usefixtures("clips")
def test_render_when_ffmpeg_fails_then_leaves_no_partial_output(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError):
        crop_scale(tmp_path / "missing.mp4", tmp_path / "out.mp4", scale="64x64")
    assert not (tmp_path / "out.mp4").exists()


def test_run_command_when_failing_then_raises_stderr() -> None:
    with pytest.raises(RuntimeError, match=r"exit code|No such"):
        run_command([sys.executable, "-c", "raise SystemExit(1)"])


@pytest.mark.parametrize(
    ("program", "error"),
    [("ffprobe", "No match for section 'frame_side_data'"), ("ffmpeg", "Unrecognized option 'fps_mode'.")],
)
def test_run_command_when_unsupported_feature_then_names_minimum_version(program: str, error: str) -> None:
    with patch("twat_video.ffmpeg.subprocess.run") as run:
        run.return_value.returncode = 1
        run.return_value.stderr = error
        with pytest.raises(RuntimeError, match=r"6\.1") as exc:
            run_command([program])
        assert error in str(exc.value)
        run.assert_called_once()


def test_parse_media_info_when_rotated_then_swaps_size() -> None:
    info = parse_media_info(
        {
            "streams": [
                {"codec_type": "video", "width": 1920, "height": 1080, "avg_frame_rate": "30000/1001",
                 "side_data_list": [{"rotation": -90}]},
            ],
            "format": {"duration": "2.5"},
        }
    )  # fmt: skip
    assert (info.width, info.height, info.has_audio) == (1080, 1920, False)
    assert info.fps == pytest.approx(29.97, abs=0.01)


@pytest.mark.parametrize("seconds", [0.08, 1])
def test_media_info_when_audio_outlasts_mkv_picture_then_duration_requires_exact(
    tmp_path: Path, seconds: float
) -> None:
    from conftest import make_ramp

    from twat_video.ffmpeg import media_info

    source = make_ramp(tmp_path / "long.mkv", seconds=seconds, audio_seconds=4)
    assert media_info(source, exact=True).duration == pytest.approx(seconds)
    with patch("twat_video.ffmpeg._display_span", side_effect=AssertionError("fast probe decoded video")):
        assert media_info(source).duration is None


@pytest.mark.parametrize("kind", ["hardlink", "case"])
def test_overwrite_when_alias_then_preserves_input(tmp_path: Path, clips: dict, kind: str) -> None:
    source = tmp_path / "own.mp4"
    original = clips["sound"].read_bytes()
    source.write_bytes(original)
    alias = tmp_path / "OWN.mp4" if kind == "case" else tmp_path / "alias.mp4"
    if kind == "hardlink":
        alias.hardlink_to(source)
    elif not alias.exists():
        pytest.skip("case-sensitive filesystem")
    with pytest.raises(ValueError, match="also an input"):
        negate(source, alias, overwrite=True)
    assert source.read_bytes() == original


def test_overwrite_when_alias_of_second_input_then_refused(tmp_path: Path) -> None:
    audio = tmp_path / "track.wav"
    audio.touch()
    target = tmp_path / "output.mp4"
    target.hardlink_to(audio)
    with pytest.raises(ValueError, match="also an input"):
        dub("missing.mp4", audio, target, overwrite=True, dry_run=True)


def test_overwrite_when_encoder_fails_then_old_file_survives(tmp_path: Path, clips: dict) -> None:
    from twat_video import encode_video

    target = tmp_path / "old.mp4"
    target.write_bytes(b"old")
    with pytest.raises(RuntimeError):
        encode_video(clips["sound"], target, codec="h264", speed="invalid", overwrite=True)
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


def test_predub_when_parent_missing_then_created_only_on_render(tmp_path: Path, clips: dict) -> None:
    from twat_video import predub

    target = tmp_path / "new" / "sub" / "out.mp4"
    predub(clips["sound"], clips["tone"], target, dry_run=True)
    assert not target.parent.exists()
    predub(clips["sound"], clips["tone"], target)
    assert target.stat().st_size


NO_COLON = pytest.mark.skipif(sys.platform == "win32", reason="Windows does not allow a colon in a filename")


@pytest.mark.parametrize("name", [pytest.param("12:30.mp4", marks=NO_COLON), "-dash.mp4", "odd ' [%d].mp4"])
def test_render_when_special_name_then_probes_and_writes(
    tmp_path: Path, clips: dict, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from twat_video.ffmpeg import media_info

    monkeypatch.chdir(tmp_path)
    source = Path(name)
    source.write_bytes(clips["silent"].read_bytes())
    result = negate(name)
    assert media_info(result.outputs[0]).frames == media_info(name).frames == 25


def test_still_when_no_frame_written_then_keeps_old_output(tmp_path: Path, clips: dict) -> None:
    from twat_video import extract_frame

    target = tmp_path / "frame.png"
    target.write_bytes(b"old")
    with pytest.raises(RuntimeError):
        extract_frame(clips["sound"], target, frame=999, overwrite=True)
    assert target.read_bytes() == b"old"


def test_images_to_video_when_output_aliases_image_then_refused(tmp_path: Path, clips: dict) -> None:
    from twat_video import extract_frame, images_to_video

    source = tmp_path / "in.png"
    extract_frame(clips["silent"], source)
    target = tmp_path / "alias.mp4"
    target.hardlink_to(source)
    with pytest.raises(ValueError, match="also an input"):
        images_to_video(tmp_path, target, overwrite=True)


def test_media_info_when_variable_rate_then_counts_the_timestamp_gap(tmp_path: Path) -> None:
    import subprocess

    from twat_video.ffmpeg import media_info

    source = tmp_path / "variable.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:r=25:d=1",
        "-f", "lavfi", "-i", "sine=d=4", "-vf", r"setpts=PTS+gte(N\,12)*1/TB",
        "-fps_mode", "vfr", "-c:v", "libx264", "-c:a", "aac", str(source),
    ], check=True)  # fmt: skip
    info = media_info(source, exact=True)
    assert info.frames == 25
    assert info.duration == pytest.approx(2)


def test_display_span_when_frame_fields_vary_then_reads_them_by_name() -> None:
    from twat_video.ffmpeg import _display_span

    outputs = [
        {
            "frames": [
                {"best_effort_timestamp_time": "1.0"},
                {
                    "pkt_duration_time": "0.04",
                    "duration_time": "0.05",
                    "best_effort_timestamp_time": "2.0",
                    "side_data_list": [{}],
                },
            ]
        },
        {
            "frames": [
                {"best_effort_timestamp_time": "1.0"},
                {"pkt_duration_time": "0.04", "best_effort_timestamp_time": "2.0"},
            ]
        },
        {"frames": [{}, {"side_data_list": [{}]}]},
    ]
    with patch("twat_video.ffmpeg.run_command") as probe:
        probe.return_value.stdout = json.dumps(outputs[0])
        assert _display_span("clip.mp4", 25) == (2, 1.05)
        probe.return_value.stdout = json.dumps(outputs[1])
        assert _display_span("clip.mp4", 25) == (2, 1.04)
        probe.return_value.stdout = json.dumps(outputs[2])
        assert _display_span("clip.mp4", 25) == (2, 0.08)
    assert probe.call_args.args[0][probe.call_args.args[0].index("-of") + 1] == "json"


def _run_with_ascii_locale(code: str, *args: str) -> str:
    """Run Python where text is not UTF-8 by default, as on Windows."""
    env = {**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}
    return subprocess.run([sys.executable, "-c", code, *args], check=True, capture_output=True, env=env).stdout.decode()


def test_run_command_when_locale_is_not_utf8_then_text_survives() -> None:
    stub = r"import sys; sys.stdout.buffer.write(b'\xe4\xb8\xad \xc3\x81 \xff'); sys.stderr.buffer.write(b'\xd0\x9f')"
    code = """if True:
        import sys
        from twat_video.ffmpeg import run_command
        done = run_command([sys.executable, "-c", sys.argv[1]])
        print(ascii([done.stdout, done.stderr]))
        try:
            run_command([sys.executable, "-c", sys.argv[1] + "; sys.exit(1)"])
        except RuntimeError as exc:
            print(ascii(str(exc)))
    """
    first, second = _run_with_ascii_locale(code, stub).splitlines()
    assert first == ascii(["\u4e2d \u00c1 \ufffd", "\u041f"])
    assert second == ascii("\u041f")


def test_ffprobe_json_when_locale_is_not_utf8_then_name_and_tag_survive(
    tmp_path: Path, clips: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    title = "\u4e2d\u6587 \u0141\u00f3d\u017a \u00c1"
    source = tmp_path / f"{title}.mp4"
    run_ffmpeg(["-i", str(clips["silent"]), "-c", "copy", "-metadata", f"title={title}", str(source)])
    code = """if True:
        import os
        from twat_video.ffmpeg import ffprobe_json
        name, = os.listdir()
        facts = ffprobe_json(name)["format"]
        print(ascii([facts["filename"], facts["tags"]["title"]]))
    """
    monkeypatch.chdir(tmp_path)
    found = _run_with_ascii_locale(code)
    assert found.strip() == ascii([f"file:{source.name}", title])
