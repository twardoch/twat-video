"""Subtitle extraction and SRT timing repair."""
# this_file: src/twat_video/subtitles.py

import codecs
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from twat.common.files import atomic_output, check_output

from twat_video.ffmpeg import CommandResult, ffprobe_json, render
from twat_video.similarity import VIDEO_SUFFIXES

SUBTITLE_SOURCES = VIDEO_SUFFIXES | {".ts", ".m2ts"}
TEXT_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
LANGUAGES = {
    "eng": "en", "fre": "fr", "fra": "fr", "ger": "de", "deu": "de", "spa": "es",
    "ita": "it", "por": "pt", "dut": "nl", "nld": "nl", "pol": "pl", "swe": "sv",
    "nor": "no", "nob": "no", "dan": "da", "fin": "fi", "gre": "el", "ell": "el",
    "tur": "tr", "heb": "he", "tha": "th", "vie": "vi", "hin": "hi", "rus": "ru",
    "jpn": "ja", "kor": "ko", "chi": "zh", "zho": "zh", "ara": "ar", "cze": "cs",
    "ces": "cs", "hun": "hu", "ukr": "uk",
    "english": "en", "french": "fr", "german": "de", "spanish": "es", "italian": "it",
    "portuguese": "pt", "dutch": "nl", "polish": "pl", "swedish": "sv", "norwegian": "no",
    "danish": "da", "finnish": "fi", "greek": "el", "turkish": "tr", "hebrew": "he",
    "thai": "th", "vietnamese": "vi", "hindi": "hi", "russian": "ru", "japanese": "ja",
    "korean": "ko", "chinese": "zh", "arabic": "ar", "czech": "cs", "hungarian": "hu",
    "ukrainian": "uk", "français": "fr", "deutsch": "de", "español": "es", "italiano": "it",
    "nederlands": "nl", "nb": "no",
}  # fmt: skip
_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{3})")


def language_code(tag: str) -> str:
    """Two-letter code where known, else the tag itself (`und` if empty)."""
    low = tag.strip().lower().replace("_", "-").split("-")[0]
    return LANGUAGES.get(low, low or "und")


def subtitle_names(stem: str, streams: list[dict[str, Any]]) -> list[str]:
    """Plex/Jellyfin names (`movie.en.forced.srt`), made unique."""
    names: list[str] = []
    for number, stream in enumerate(streams):
        tags = stream.get("tags", {})
        title = tags.get("title", "").lower()
        flags = stream.get("disposition", {})
        parts = [stem, language_code(tags.get("language", f"track{number}"))]
        if flags.get("forced") or "forced" in title:
            parts.append("forced")
        if flags.get("hearing_impaired") or "sdh" in title:
            parts.append("sdh")
        name = ".".join(parts)
        candidate, count = f"{name}.srt", 1
        while candidate in names:
            count += 1
            candidate = f"{name}.{count}.srt"
        names.append(candidate)
    return names


class NoSubtitlesError(ValueError):
    """A video has no text track that matches the request."""


def _tracks(source: Path) -> list[dict[str, Any]]:
    data = ffprobe_json(source)
    assert isinstance(data, dict)  # noqa: S101
    return [s for s in data.get("streams", []) if s.get("codec_type") == "subtitle"]


def list_subtitles(input_path: str | Path) -> list[str]:
    """One line per subtitle track with its codec, language, title and flags."""
    lines = []
    for number, track in enumerate(_tracks(Path(input_path))):
        tags, flags = track.get("tags", {}), track.get("disposition", {})
        tag = tags.get("language", "")
        code, codec = language_code(tag), track.get("codec_name", "unknown")
        parts = [f"{number}: [{codec}] {code}"]
        if tag and tag != code:
            parts.append(f"(tag {tag})")
        if title := tags.get("title"):
            parts.append(f'"{title}"')
        names = {"default": "default", "forced": "forced", "hearing_impaired": "sdh"}
        parts += [name for flag, name in names.items() if flags.get(flag)]
        if codec not in TEXT_CODECS:
            parts.append("(not text, needs OCR)")
        lines.append(" ".join(parts))
    return lines


def extract_subtitles(
    input_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    lang: str | tuple[str, ...] | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> list[CommandResult]:
    """Write text tracks to SRT. Filter with `--lang en,fr` or names like `--lang english`."""
    source = Path(input_path)
    tracks = _tracks(source)
    wanted = None
    if lang:
        items = lang.split(",") if isinstance(lang, str) else lang
        wanted = {language_code(item) for item in items}
    folder = Path(output_dir) if output_dir else source.parent
    chosen = [
        (track, folder / name)
        for track, name in zip(tracks, subtitle_names(source.stem, tracks), strict=True)
        if track.get("codec_name") in TEXT_CODECS
        and (wanted is None or language_code(track.get("tags", {}).get("language", "")) in wanted)
    ]
    if not chosen:
        msg = f"no matching text subtitle track in {source} (bitmap tracks need OCR)"
        raise NoSubtitlesError(msg)
    for _, target in chosen:
        check_output(target, [source], overwrite=overwrite)
    return [
        render(
            ["-i", str(source), "-map", f"0:{track['index']}", "-c:s", "srt"], target,
            inputs=[source], overwrite=overwrite, dry_run=dry_run,
        )
        for track, target in chosen
    ]  # fmt: skip


@dataclass(frozen=True)
class Cue:
    """One SRT entry; times in milliseconds."""

    start: int
    end: int
    lines: tuple[str, ...]


def parse_srt(text: str) -> list[Cue]:
    """Parse SRT text; raises ValueError on a block without a time line."""
    cues = []
    for block in re.split(r"\n\s*\n", text.lstrip("\ufeff").replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        if not block.strip():
            continue
        at = next((i for i, line in enumerate(lines[:2]) if "-->" in line), None)
        times = _TIME.findall(lines[at]) if at is not None else []
        if at is None or len(times) != 2:  # noqa: PLR2004
            msg = f"not an SRT entry: {block[:60]!r}"
            raise ValueError(msg)
        start, end = (((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms) for h, m, s, ms in times)
        cues.append(Cue(start, end, tuple(lines[at + 1 :])))
    return cues


def format_srt(cues: list[Cue]) -> str:
    """Render cues, renumbered from 1."""

    def stamp(ms: int) -> str:
        hours, rest = divmod(max(0, ms), 3_600_000)
        minutes, rest = divmod(rest, 60_000)
        seconds, millis = divmod(rest, 1000)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"

    return "".join(
        f"{i}\n{stamp(c.start)} --> {stamp(c.end)}\n" + "".join(f"{line}\n" for line in c.lines) + "\n"
        for i, c in enumerate(cues, 1)
    ).rstrip("\n") + ("\n" if cues else "")


def fix_timing(cues: list[Cue], *, min_duration: int = 800, min_gap: int = 1) -> list[Cue]:
    """Remove overlaps, then stretch short cues into gaps or longer neighbours."""
    fixed = list(cues)

    def move(i: int, start: int = 0, end: int = 0) -> None:
        fixed[i] = replace(fixed[i], start=fixed[i].start + start, end=fixed[i].end + end)

    def length(i: int) -> int:
        return fixed[i].end - fixed[i].start

    for i in range(1, len(fixed)):
        if fixed[i].start < fixed[i - 1].end:
            fixed[i - 1] = replace(fixed[i - 1], end=max(fixed[i].start, fixed[i - 1].start))
    last = len(fixed) - 1
    for i in range(len(fixed)):
        if i < last:
            room = fixed[i + 1].start - min_gap - fixed[i].end
            move(i, end=max(0, min(min_duration - length(i), room)))
        else:
            move(i, end=max(0, min_duration - length(i)))
        if i > 0:
            room = fixed[i].start - fixed[i - 1].end - min_gap
            move(i, start=-max(0, min(min_duration - length(i), room, fixed[i].start)))
    for i in range(len(fixed)):
        need = min_duration - length(i)
        # Take time from the neighbour with most to spare first.
        spare = sorted(
            ((length(j) - min_duration, j) for j in (i - 1, i + 1) if 0 <= j <= last),
            reverse=True,
        )
        for available, j in spare:
            take = max(0, min(need, available))
            if not take:
                continue
            if j < i:
                move(j, end=-take)
                move(i, start=-take)
            else:
                move(i, end=take)
                move(j, start=take)
            need -= take
    return fixed


def fix_srt(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    min_duration: int = 800,
    min_gap: int = 1,
    encoding: str = "utf-8-sig",
    overwrite: bool = False,
    dry_run: bool = False,
) -> Path | str:
    """Repair overlaps and too-short cues (milliseconds); writes `<name>.fixed.srt`.

    Pass the input as output, with `--overwrite`, to repair in place.
    On the command line both can be folders. Subfolders are included unless `--recursive=false`.
    """
    source = Path(input_path)
    output = Path(output_path or source.with_suffix(".fixed.srt"))
    data = source.read_bytes()
    if codecs.lookup(encoding).name in {"utf-8", "utf-8-sig"}:
        encoding = "utf-8-sig" if data.startswith(codecs.BOM_UTF8) else "utf-8"
    original = data.decode(encoding)
    newline = "\r\n" if "\r\n" in original else "\r" if "\r" in original else "\n"
    cues = parse_srt(original.replace(newline, "\n"))
    text = format_srt(fix_timing(cues, min_duration=min_duration, min_gap=min_gap))
    if not original.endswith(("\r", "\n")):
        text = text.removesuffix("\n")
    text = text.replace("\n", newline)
    if dry_run:
        return text
    inputs = [] if overwrite and output == source else [source]
    with atomic_output(output, inputs=inputs, overwrite=overwrite) as partial:
        partial.write_bytes(text.encode(encoding))
    return output
