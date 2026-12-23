"""Draw title cards in a font that has every character (needs the `image` extra)."""
# this_file: src/twat_video/titles.py

import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

# File names that Pillow looks up in the font folders of macOS, Linux and Windows.
_SYSTEM_FONTS = (
    "Arial Unicode.ttf",
    "NotoSans-Regular.ttf",
    "DejaVuSans.ttf",
    "NotoSansCJK-Regular.ttc",
    "Hiragino Sans GB.ttc",
    "AppleSDGothicNeo.ttc",
    "segoeui.ttf",
    "msyh.ttc",
    "YuGothM.ttc",
    "malgun.ttf",
)
_UNASSIGNED = "\U0010ffff"  # draws the box that stands for a missing character
_PROBE_SIZE = 32


def clean_title(text: str) -> str:
    """One line in composed form: macOS file names can hold line breaks and split accents."""
    composed = unicodedata.normalize("NFC", text)
    return " ".join("".join(char if char.isprintable() else " " for char in composed).split())


def missing_characters(font: Any, text: str) -> str:
    """The characters that `font` can only draw as a box."""

    def drawn(char: str) -> tuple[tuple[int, int], bytes]:
        mask = font.getmask(char)
        return mask.size, bytes(mask)

    box = drawn(_UNASSIGNED)
    return "".join(char for char in dict.fromkeys(text) if not char.isspace() and drawn(char) == box)


def find_font(text: str, name: str | None = None) -> Callable[[int], Any]:
    """A loader, by size, for the named font or the first one that has every character of `text`."""
    from PIL import ImageFont  # noqa: PLC0415

    def named(file: str) -> Callable[[int], Any]:
        return lambda size: ImageFont.truetype(file, size)

    if name:
        try:
            missing = missing_characters(named(name)(_PROBE_SIZE), text)
        except OSError as exc:
            msg = f"cannot open the font {name}"
            raise ValueError(msg) from exc
        if missing:
            msg = f"the font {name} has no {' '.join(missing)} for the title {text!r}"
            raise ValueError(msg)
        return named(name)
    missing = text
    for load in (lambda size: ImageFont.load_default(size=size), *map(named, _SYSTEM_FONTS)):
        try:
            lacking = missing_characters(load(_PROBE_SIZE), text)
        except OSError:
            continue  # not installed
        if not lacking:
            return load
        missing = min(missing, lacking, key=len)
    msg = f"no font found with {' '.join(missing)} for the title {text!r}. Choose one with --font"
    raise ValueError(msg)


def title_card(path: Path, text: str, size: tuple[int, int], color: str, font: str | None = None) -> None:
    """Write centred text on a transparent image, black or white to suit the background."""
    try:
        from PIL import Image, ImageDraw  # noqa: PLC0415
    except ImportError as exc:
        msg = "title cards need Pillow: pip install 'twat-video[image]'"
        raise ImportError(msg) from exc
    text = clean_title(text)
    if any(unicodedata.bidirectional(char) in {"R", "AL"} for char in text):
        msg = f"title cards cannot lay out right-to-left text such as {text!r}"
        raise ValueError(msg)
    load = find_font(text, font)
    red, green, blue = bytes.fromhex(color)
    fill = "black" if 0.299 * red + 0.587 * green + 0.114 * blue > 127.5 else "white"  # noqa: PLR2004
    image = Image.new("RGBA", size)
    draw = ImageDraw.Draw(image)
    points = max(1, size[1] // 15)
    points = max(1, int(points * min(1, 0.9 * size[0] / max(1, draw.textlength(text, load(points))))))
    draw.text((size[0] / 2, size[1] / 2), text, fill, load(points), anchor="mm")
    image.save(path)
