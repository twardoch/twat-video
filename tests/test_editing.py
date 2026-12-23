"""Splitting, gluing and merging."""
# this_file: tests/test_editing.py

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from twat_video import concat, merge_by_gap, split_parts
from twat_video.editing import split_bounds
from twat_video.ffmpeg import media_info
from twat_video.joints import best_cut
from twat_video.timing import count_frames


def test_split_bounds_when_modes_then_cover_all_frames() -> None:
    assert split_bounds(10, 25, parts=3) == [(0, 3), (3, 7), (7, 10)]
    assert split_bounds(10, 25, frames=4) == [(0, 4), (4, 8), (8, 10)]
    assert split_bounds(50, 25, seconds=1) == [(0, 25), (25, 50)]


@pytest.mark.parametrize("modes", [{}, {"parts": 2, "frames": 3}, {"parts": 0}, {"parts": 99}])
def test_split_bounds_when_invalid_then_raises(modes: dict) -> None:
    with pytest.raises(ValueError):
        split_bounds(10, 25, **modes)


@pytest.mark.parametrize("name", ["sound", "silent"])
def test_split_parts_when_rendered_then_frame_exact(tmp_path: Path, clips: dict, name: str) -> None:
    results = split_parts(clips[name], tmp_path, parts=2)
    assert [count_frames(p) for p in sorted(tmp_path.iterdir())] == [12, 13]
    for result in results:
        assert result.command[result.command.index("-crf") + 1] == "18"


@pytest.mark.usefixtures("clips")
def test_split_parts_when_remuxed_mkv_then_three_equal_pieces_beside_input(tmp_path: Path) -> None:
    from conftest import gray_values, make_ramp

    mp4 = make_ramp(tmp_path / "source.mp4", seconds=3, audio_seconds=3)
    movie = mp4.with_suffix(".mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(mp4), "-c", "copy", str(movie)], check=True)
    split_parts(movie, parts=3)
    parts = [gray_values(tmp_path / f"source_{i:02}.mkv") for i in range(1, 4)]
    assert [len(part) for part in parts] == [25, 25, 25]
    assert [value for part in parts for value in part] == pytest.approx(gray_values(mp4), abs=2)


def test_best_cut_when_frames_match_then_found() -> None:
    assert best_cut([b"\x00", b"\x10", b"\x90"], [b"\x50", b"\x11"]) == (1, 1)


def test_concat_when_mixed_audio_and_size_then_joined(tmp_path: Path, clips: dict) -> None:
    from conftest import make_clip

    other = make_clip(tmp_path / "wide.mp4", audio=False, size="320x120")
    concat(tmp_path / "all.mp4", clips["sound"], other)
    info = media_info(tmp_path / "all.mp4")
    assert (info.width, info.height, info.has_audio) == (160, 120, True)
    assert info.duration == pytest.approx(2, abs=0.15)


def test_concat_when_window_then_overlap_removed(tmp_path: Path, clips: dict) -> None:
    concat(tmp_path / "glued.mp4", clips["silent"], clips["silent"], window=5)
    assert count_frames(tmp_path / "glued.mp4") < 50


def test_merge_by_gap_when_folder_then_adds_holds_and_gaps(tmp_path: Path, clips: dict) -> None:
    folder = tmp_path / "in"
    folder.mkdir()
    for name in ("a.mp4", "b.mp4"):
        (folder / name).write_bytes(clips["silent"].read_bytes())
    merge_by_gap(tmp_path / "m.mp4", folder, hold=0.2, gap=0.4)
    info = media_info(tmp_path / "m.mp4")
    assert info.duration == pytest.approx(2 * (1 + 2 * 0.6), abs=0.15) and not info.has_audio


def test_concat_when_no_inputs_then_raises() -> None:
    with pytest.raises(ValueError, match="at least one"):
        concat("out.mp4")


@pytest.mark.parametrize("count", [8, 11, 30])
def test_sample_frames_when_header_overstates_duration_then_all_images(tmp_path: Path, clips: dict, count: int) -> None:
    from twat_video import sample_frames, split_segment

    segment = tmp_path / "seg.mp4"
    split_segment(clips["ramp"], segment, start=0.5, duration=0.6)
    sample_frames(segment, tmp_path / "stills", count=count)
    assert len(list((tmp_path / "stills").iterdir())) == count


@pytest.mark.parametrize("gap", [0.4, 0])
def test_merge_by_gap_when_title_then_card_precedes_each_clip(tmp_path: Path, clips: dict, gap: float) -> None:
    pytest.importorskip("PIL")
    folder = tmp_path / "in"
    folder.mkdir()
    for name in ("one", "a very long name that has to shrink to fit the picture"):
        shutil.copy(clips["sound"], folder / f"{name}.mp4")
    (folder / "link.mp4").symlink_to(folder / "one.mp4")
    target = tmp_path / "m.mp4"
    merge_by_gap(target, folder, hold=0.2, gap=gap, title=0.4, color="204080")
    each = 1 + 2 * 0.2 + 2 * gap + 0.4
    info = media_info(target, exact=True, need_audio_duration=True)
    assert info.frames == round(2 * each * 25)
    assert info.audio_duration == pytest.approx(2 * each, abs=0.05)

    raw = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(target), "-vf", "format=gray", "-f", "rawvideo", "-"]
    )
    size = info.width * info.height
    frames = [raw[i : i + size] for i in range(0, len(raw), size)]
    for start in (0, round(each * 25)):
        card = frames[start + round(gap * 25) + 5]
        edges = card[:: info.width] + card[info.width - 1 :: info.width]
        assert max(card) > 200 and max(edges) - min(edges) < 12  # white text, clear of both sides
        if gap:
            blank = frames[start + 5]
            assert max(blank) - min(blank) < 8 and abs(blank[0] - card[0]) < 4


def test_merge_by_gap_when_title_preview_then_needs_no_card(tmp_path: Path, clips: dict) -> None:
    result = merge_by_gap(tmp_path / "m.mp4", clips["sound"], title=1, dry_run=True)
    assert "overlay" in " ".join(result.command) and not list(tmp_path.iterdir())
    with pytest.raises(ValueError, match="title"):
        merge_by_gap(tmp_path / "m.mp4", clips["sound"], title=-1)


def test_title_when_script_needs_another_font_then_finds_one_or_fails(tmp_path: Path) -> None:
    pytest.importorskip("PIL")
    from PIL import Image

    from twat_video.titles import find_font, missing_characters, title_card

    default = find_font("Film")(32)
    assert missing_characters(default, "Film 1") == ""
    assert missing_characters(default, "a\u4e2d\u4e2d") == "\u4e2d"
    for title in ("Za\u017c\u00f3\u0142\u0107", "\u041f\u0440\u0438\u0432\u0435\u0442", "\u4e2d\u6587"):
        try:
            title_card(tmp_path / "a.png", title, (320, 240), "000000")
        except ValueError as exc:
            assert "--font" in str(exc)  # this machine has no suitable font
        else:
            assert Image.open(tmp_path / "a.png").getbbox()
    with pytest.raises(ValueError, match="--font"):
        title_card(tmp_path / "b.png", "\U00013000", (320, 240), "000000")
    assert not (tmp_path / "b.png").exists()


def test_title_when_font_is_named_then_uses_only_that(tmp_path: Path, clips: dict) -> None:
    pytest.importorskip("PIL")
    from PIL import ImageFont

    from twat_video.titles import clean_title

    small = tmp_path / "small.ttf"
    small.write_bytes(ImageFont.load_default(size=20).font_bytes)
    # Windows does not allow a line break in a filename.
    name = "two lines.mp4" if sys.platform == "win32" else "two\nlines.mp4"
    source = Path(shutil.copy(clips["silent"], tmp_path / name))
    assert clean_title("two\nlines") == "two lines" and clean_title("o\u0301") == "\u00f3"
    target = tmp_path / "m.mp4"
    merge_by_gap(target, source, title=0.2, hold=0, gap=0, font=str(small))
    assert target.exists()
    foreign = Path(shutil.copy(clips["silent"], tmp_path / "\u4e2d.mp4"))
    with pytest.raises(ValueError, match=r"small[.]ttf has no \u4e2d"):
        merge_by_gap(tmp_path / "n.mp4", foreign, title=0.2, font=str(small))
    with pytest.raises(ValueError, match="cannot open the font"):
        merge_by_gap(tmp_path / "n.mp4", source, title=0.2, font="absent.ttf")


@pytest.mark.parametrize("title", ["\u05e9\u05dc\u05d5\u05dd", "film \u0645\u0631"])
def test_title_when_right_to_left_then_refuses(tmp_path: Path, title: str) -> None:
    pytest.importorskip("PIL")
    from twat_video.titles import title_card

    with pytest.raises(ValueError, match="right-to-left"):
        title_card(tmp_path / "a.png", title, (320, 240), "000000")
