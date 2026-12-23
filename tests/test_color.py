"""Colour signalling on generated clips, including the lossless NUT path."""
# this_file: tests/test_color.py

import json
import subprocess
from pathlib import Path

import pytest

from twat_video import framedrop, merge_by_gap, reverse_video

pytestmark = pytest.mark.usefixtures("clips")
_TAGS = ("color_range", "color_primaries", "color_transfer", "color_space", "chroma_location")
_DISPLAY = "G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1)"


def _clip(path: Path, tags: tuple[str, ...], *, hdr: bool = False) -> Path:
    level, primaries, transfer, matrix, location = tags
    params = f"setparams=range={level}:color_primaries={primaries}:color_trc={transfer}:colorspace={matrix}"
    # FFmpeg 8.0 ignores the encoder option when the filter graph sets no location.
    supported = subprocess.run(["ffmpeg", "-hide_banner", "-h", "filter=setparams"], capture_output=True, check=True)
    if b"chroma_location" in supported.stdout:
        params = f"format=yuv420p,{params}:chroma_location={location}"
    extra = ["-x264-params", f"mastering-display={_DISPLAY}:cll=1000,400"] if hdr else []
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=96x64:r=5:d=12",
        "-vf", params, "-c:v", "libx264", "-chroma_sample_location", location, *extra, str(path),
    ], check=True)  # fmt: skip
    return path


def _probe(path: Path) -> tuple[tuple[str | None, ...], dict]:
    data = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
        "-show_entries", f"stream={','.join(_TAGS)}:frame_side_data", "-of", "json", str(path),
    ]))  # fmt: skip
    tags = tuple(data["streams"][0].get(key) for key in _TAGS)
    side = {
        s["side_data_type"]: s for s in data["frames"][0].get("side_data_list", []) if "metadata" in s["side_data_type"]
    }
    return tags, side


@pytest.mark.parametrize("chunk", [10, 20])
@pytest.mark.parametrize(
    "tags",
    [
        ("tv", "bt709", "bt709", "bt709", "left"),
        ("pc", "smpte170m", "smpte170m", "smpte170m", "center"),
        ("tv", "bt2020", "arib-std-b67", "bt2020nc", "left"),
    ],
    ids=["bt709", "bt601", "hlg"],
)
def test_reverse_when_tagged_then_preserves_color(tmp_path: Path, tags: tuple[str, ...], chunk: int) -> None:
    source = _clip(tmp_path / "source.mp4", tags)
    target = tmp_path / "rev.mp4"
    assert _probe(source)[0] == tags
    result = reverse_video(source, target, chunk=chunk)
    assert _probe(target)[0] == tags
    if chunk == 20:
        assert "-color_trc" in result.command


@pytest.mark.parametrize("verb", ["chunked", "one-pass", "framedrop", "merge-by-gap"])
def test_reencode_when_hdr_then_keeps_static_metadata(tmp_path: Path, verb: str) -> None:
    tags = ("tv", "bt2020", "smpte2084", "bt2020nc", "left")
    source = _clip(tmp_path / "hdr.mp4", tags, hdr=True)
    target = tmp_path / "out.mp4"
    before = _probe(source)
    assert before[0] == tags and len(before[1]) == 2
    if verb == "framedrop":
        framedrop(source, target)
    elif verb == "merge-by-gap":
        merge_by_gap(target, source)
    else:
        result = reverse_video(source, target, chunk=10 if verb == "chunked" else 20)
        if verb == "one-pass":
            assert _DISPLAY in " ".join(result.command) and "1000,400" in " ".join(result.command)
    assert _probe(target) == before


def test_reverse_when_chunked_then_reads_source_tags_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = _clip(tmp_path / "source.mp4", ("tv", "bt709", "bt709", "bt709", "left"))
    commands = []
    run = subprocess.run

    def record(args: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        if args[0] == "ffprobe" and ("-show_streams" in args or any("color_range" in arg for arg in args)):
            commands.append(args)
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", record)
    reverse_video(source, tmp_path / "out.mp4")
    assert len(commands) == 1
