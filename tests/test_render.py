"""Regression cases for rendered frames and FFmpeg file handling."""
# this_file: tests/test_render.py

import subprocess
import sys
from pathlib import Path

import pytest
from conftest import gray_values, make_ramp

import twat_video as video
from twat_video.ffmpeg import media_info, run_ffmpeg


@pytest.fixture(scope="module")
def odd(clips: dict) -> Path:
    source = clips["sound"].parent / "odd.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=161x121:rate=25:duration=0.4",
        "-c:v", "ffv1", "-pix_fmt", "yuv420p", str(source),
    ], check=True)  # fmt: skip
    return source


@pytest.mark.parametrize(
    "verb",
    [
        "h264",
        "h265",
        "negate",
        "mask_half",
        "grain",
        "change_fps",
        "reverse_video",
        "split_parts",
        "in_out",
        "predub",
        "shorten",
    ],
)
def test_reencode_when_odd_then_pads(tmp_path: Path, odd: Path, clips: dict, verb: str) -> None:
    target = tmp_path / "out.mp4"
    if verb in {"h264", "h265"}:
        video.encode_video(odd, target, codec=verb, speed="ultrafast")
    elif verb == "predub":
        video.predub(odd, clips["tone"], target)
    elif verb == "split_parts":
        target = video.split_parts(odd, tmp_path, parts=2)[0].outputs[0]
    elif verb == "shorten":
        video.shorten(odd, 5, target)
    elif verb == "in_out":
        video.in_out(odd, target, fadein=3)
    else:
        getattr(video, verb)(odd, target)
    info = media_info(target, exact=True)
    assert (info.width, info.height) == (162, 122)
    assert info.frames > 0


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize("ext", ["mp4", "mkv"])
def test_first_last_when_audio_outlasts_video_then_pixels_match(tmp_path: Path, ext: str) -> None:
    source = make_ramp(tmp_path / f"long.{ext}", seconds=1, audio_seconds=4)
    video.first_last_frames(source)
    values = gray_values(source)
    assert gray_values(tmp_path / "long-0.png") == pytest.approx(values[:1], abs=2)
    assert gray_values(tmp_path / "long-n.png") == pytest.approx(values[-1:], abs=2)


@pytest.mark.usefixtures("clips")
def test_mkv_when_long_audio_then_uses_video_frames(tmp_path: Path) -> None:
    source = make_ramp(tmp_path / "long.mkv", seconds=1, audio_seconds=4)
    assert media_info(source).frames == 0  # metadata only
    parts = video.split_parts(source, parts=2)
    assert [len(gray_values(part.outputs[0])) for part in parts] == [12, 13]
    video.in_out(source, tmp_path / "fade.mp4", fadeout=10)
    assert gray_values(tmp_path / "fade.mp4")[-1] < 15
    samples = video.sample_frames(source, count=4)
    assert len(samples) == 4 and all(s.outputs[0].is_file() for s in samples)


@pytest.mark.parametrize("name", ["st[1]", "v1.2", "current"])
def test_images_to_video_when_folder_has_special_chars_then_literal(
    tmp_path: Path, clips: dict, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / name
    video.sample_frames(clips["sound"], folder, count=2, ext="png")
    monkeypatch.chdir(folder)
    video.images_to_video("." if name == "current" else folder)
    assert media_info(tmp_path / f"{name}.mp4").frames == 2


def _write_grays(folder: Path, grays: dict[str, int], sizes: tuple[str, ...] = ("64x48",)) -> None:
    """One flat picture per name. FFmpeg would expand `%d` in an output name, so rename afterwards."""
    folder.mkdir()
    for i, (name, gray) in enumerate(grays.items()):
        plain = folder.parent / f"plain{Path(name).suffix}"
        color = f"color=0x{gray:02x}{gray:02x}{gray:02x}:s={sizes[i % len(sizes)]}"
        run_ffmpeg(["-f", "lavfi", "-i", color, "-frames:v", "1", str(plain)])
        plain.rename(folder / name)


@pytest.mark.usefixtures("clips")
def test_images_to_video_when_names_are_special_then_all_in_name_order(tmp_path: Path) -> None:
    names = ["#c.png", "-i.png", "a%d.png", "b {x} [1].png", "it's.png", "\u4e2d.png"]
    if sys.platform != "win32":  # Windows does not allow these
        names += ["*.png", "g\\n.png", "h:h.png", "line\nbreak.png", "what?.png"]
    names.sort()
    grays = {name: 30 + 20 * i for i, name in enumerate(names)}
    folder = tmp_path / "it's 100%d"
    _write_grays(folder, dict(reversed(grays.items())))
    (folder / ".hidden.png").write_bytes(b"not a picture")  # such as the ._ files of macOS
    result = video.images_to_video(folder, tmp_path / "out.mp4")
    assert gray_values(tmp_path / "out.mp4") == pytest.approx(list(grays.values()), abs=8)
    assert "glob" not in result.command  # FFmpeg for Windows is built without it


@pytest.mark.usefixtures("clips")
@pytest.mark.parametrize("fps", [0.5, 24, 29.97, 60])
def test_images_to_video_when_rate_and_sizes_vary_then_one_frame_each(tmp_path: Path, fps: float) -> None:
    grays = {f"{i:02}.png": 30 + 20 * i for i in range(8)}
    _write_grays(tmp_path / "in", grays, ("64x48", "33x21"))
    video.images_to_video(tmp_path / "in", fps=fps)
    info = media_info(tmp_path / "in.mp4")
    assert gray_values(tmp_path / "in.mp4") == pytest.approx(list(grays.values()), abs=8)
    assert info.fps == pytest.approx(fps, rel=0.001) and info.duration == pytest.approx(8 / fps, rel=0.01)


@pytest.mark.usefixtures("clips")
def test_images_to_video_when_one_image_is_broken_then_no_output(tmp_path: Path) -> None:
    _write_grays(tmp_path / "in", {"a.png": 40, "b.png": 80, "c.png": 120})
    (tmp_path / "in" / "b.png").write_bytes(b"not a picture")
    with pytest.raises(RuntimeError, match="expected 3"):
        video.images_to_video(tmp_path / "in")
    assert not (tmp_path / "in.mp4").exists()


@pytest.mark.usefixtures("clips")
def test_images_to_video_when_one_png_is_animated_then_uses_its_first_frame(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    _write_grays(folder, {"a.png": 40, "c.png": 120})
    moving = "color=black:size=64x48:rate=5,geq=lum='80+40*N':cb=128:cr=128,format=gray"
    run_ffmpeg(["-f", "lavfi", "-i", moving, "-frames:v", "4", "-f", "apng", str(folder / "b.png")])
    video.images_to_video(folder)
    assert gray_values(tmp_path / "in.mp4") == pytest.approx([40, 80, 120], abs=10)


@pytest.mark.usefixtures("clips")
def test_images_to_video_when_formats_are_mixed_then_names_the_cause(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    _write_grays(folder, {"a.png": 40, "b.jpg": 80})
    for dry_run in (True, False):
        with pytest.raises(ValueError, match=r"a\.png is PNG and b\.jpg is JPEG"):
            video.images_to_video(folder, pattern="*", dry_run=dry_run)
    (folder / "b.jpg").rename(folder / "b.jpeg")
    _write_grays(tmp_path / "more", {"c.jpg": 120})
    (tmp_path / "more" / "c.jpg").rename(folder / "c.jpg")
    video.images_to_video(folder, pattern="*.jp*g")
    assert media_info(tmp_path / "in.mp4").frames == 2


@pytest.mark.usefixtures("clips")
def test_images_to_video_when_jpeg_holds_the_mark_of_animated_png_then_reads_it_as_jpeg(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    _write_grays(folder, {"a.jpg": 40, "b.jpg": 80})
    with (folder / "b.jpg").open("ab") as file:
        file.write(b"acTL")
    video.images_to_video(folder, pattern="*.jpg")
    assert gray_values(tmp_path / "in.mp4") == pytest.approx([40, 80], abs=10)


@pytest.mark.usefixtures("clips")
def test_images_to_video_when_suffixes_name_one_format_then_accepts_them(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    _write_grays(folder, {"a.tif": 40, "b.tiff": 80})
    video.images_to_video(folder, pattern="*.tif*")
    assert media_info(tmp_path / "in.mp4").frames == 2


def test_images_to_video_when_dry_run_then_list_is_a_placeholder(tmp_path: Path) -> None:
    (tmp_path / "a.png").touch()
    command = video.images_to_video(tmp_path, tmp_path / "out.mp4", dry_run=True).command
    assert command[command.index("-i") + 1] == "file:<list of images>"


def test_images_to_video_when_folder_is_symlink_then_output_beside_link(
    tmp_path: Path, clips: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "deep" / "real"
    video.extract_frame(clips["sound"], folder / "still.png")
    (tmp_path / "linkdir").symlink_to(folder, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    video.images_to_video("linkdir")
    assert not (folder.parent / "real.mp4").exists()
    assert media_info(tmp_path / "linkdir.mp4").frames == 1


@pytest.mark.parametrize("relative", [".", ".."])
def test_ken_burns_when_dot_folder_then_output_beside_folder(
    tmp_path: Path, clips: dict, monkeypatch: pytest.MonkeyPatch, relative: str
) -> None:
    folder = tmp_path / "stills"
    video.extract_frame(clips["sound"], folder / "still.png")
    child = folder / "child"
    child.mkdir()
    monkeypatch.chdir(folder if relative == "." else child)
    video.ken_burns(relative, duration=1, size="160x120")
    assert media_info(tmp_path / "stills_kenburns.mp4").frames == 30


def test_target_size_when_audio_copy_then_error(clips: dict) -> None:
    with pytest.raises(ValueError, match="copy"):
        video.encode_video(clips["sound"], target_size=1, audio="copy", dry_run=True)


def test_target_size_when_preview_then_both_passes(tmp_path: Path, clips: dict) -> None:
    from twat_video.__main__ import COMMANDS

    target = tmp_path / "file.mp4"
    preview = COMMANDS["encode"](clips["sound"], target, target_size=1, dry_run=True)
    assert "-pass 1" in preview and "-pass 2" in preview
    assert not target.exists()


def test_framedrop_when_defaults_then_keeps_three_in_six(tmp_path: Path, clips: dict) -> None:
    pytest.importorskip("numpy")
    target = tmp_path / "half.mp4"
    video.framedrop(clips["ramp"], target)
    assert len(gray_values(target)) == 30


@pytest.mark.parametrize("codec", ["h264", "h265"])
def test_encode_when_odd_yuv444_then_pads_for_yuv420(tmp_path: Path, odd: Path, codec: str) -> None:
    source = tmp_path / "odd444.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(odd), "-c:v", "ffv1", "-pix_fmt", "yuv444p", str(source)],
        check=True,
    )
    target = tmp_path / "even.mp4"
    video.encode_video(source, target, codec=codec, speed="ultrafast")
    info = media_info(target)
    assert (info.width, info.height) == (162, 122)


def test_displayed_frames_after_split(tmp_path: Path, clips: dict) -> None:
    segment = tmp_path / "seg.mp4"
    video.split_segment(clips["ramp"], segment, start=0.5, duration=0.6)
    values = gray_values(segment)
    video.first_last_frames(segment)
    assert gray_values(tmp_path / "seg-n.png") == pytest.approx(values[-1:], abs=2)
    parts = [len(gray_values(p.outputs[0])) for p in video.split_parts(segment, parts=2)]
    assert sum(parts) == len(values) and abs(parts[0] - parts[1]) <= 1
