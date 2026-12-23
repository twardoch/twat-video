# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.0.0]

### Added

- Verbs ported from personal video scripts: `half`, `mask-half`, `negate`, `shorten`, `in-out`,
  `framedrop`, `split-parts`, `merge-by-gap`, `dub`, `dub-folder`, `predub`, `images-to-video`,
  `frame`, `first-last`, `sample-frames`, `apng`, `encode`, `fix-srt`, `match`.
- Extras `image`, `reverb`, `similarity`, `genai`, `all`.
- Render tests on synthetic clips.

### Changed

- Python 3.12 or later. The only core dependency is `fire`.
- No verb replaces an existing file without `--overwrite`.
- `crop-scale` takes geometry specs (pixels, %, ratios, side paddings), not raw FFmpeg filters.
- `concat` scales to the first clip, accepts silent clips and can match frames with `--window`.
- `fps` and `reverse` handle silent input; `fps` gained `--retime`.
- `reverb` uses pedalboard room reverb and presets instead of `aecho`.
- `extract-subtitles` writes every text track with language-tagged names.
- `ken-burns` also builds slideshows from a folder.
- `grain` takes presets.

### Removed

- `import-audio` (use `dub`), `--max-gap`, `VideoClip`, `repair_srt_text`, `twat_video.operations`.
- The `twat` runtime dependency, developer extras, font-organizer test stubs, old scripts and agent files.

## [Unreleased]

### Fixed

- `pyproject.toml`: corrected `all` optional-dependency group — entries were mistakenly
  referencing extras group names (`test`, `dev`, etc.) as PyPI package names, causing
  `uv` dependency resolution to fail.
- Removed stray `src/font_organizer/` tree (leftover from a prior refactor; the canonical
  copy lives in `twat_font`).
- `tests/test_cli.py`: subprocess helper `_run` now injects the project `src/` directory
  via `PYTHONPATH` so the dev-version `twat_video` is always used, not an older
  system-installed copy.

### Changed

- `README.md`: rewritten to describe `twat-video` video utilities; removed obsolete
  font-organizer preservation note.
- `mkdocs.yml`: corrected site name, URLs, and nav structure from font-organizer to
  twat-video.
- `src_docs/index.md`: replaced font-organizer content with twat-video documentation
  covering API, CLI, and twat ecosystem role.
- Added `src_docs/api.md` with mkdocstrings directives for the three public modules.

## [2.7.6] - 2026-05-01

### Added

- Full Fire CLI with per-leaf entry-points for every operation.
- `dry_run=True` mode across all operations — returns constructed command without
  invoking ffmpeg, enabling tests without media binaries.
- `COMMANDS` dict in `__main__` as single source of truth for the CLI surface.

### Changed

- Package reoriented from font-organizer prototype to video utilities under the twat
  plugin ecosystem.

## [2.7.0] - 2025-12-01

### Added

- Initial `twat_video` package structure with `src/` layout.
- `ffmpeg.py`: `run_command`, `run_ffmpeg`, `ffprobe_json`, `CommandResult`.
- `operations.py`: `crop_scale`, `change_fps`, `split_segment`, `reverse_video`,
  `import_audio`, `extract_subtitles`, `repair_srt_text`, `ken_burns`, `add_grain`,
  `add_reverb`, `merge_by_gap`, `probe_video`, `VideoClip`.
- `genai.py`: narrow `generate_video` adapter delegating to `twat_genai`.
- `hatchling` + `hatch-vcs` build system; version sourced from VCS tags.
- MkDocs Material documentation scaffold.
- CI workflow for linting (ruff), type-checking (mypy), and multi-platform tests.

[2.7.0]: https://github.com/twardoch/twat-video/releases/tag/v2.7.0
[2.7.6]: https://github.com/twardoch/twat-video/compare/v2.7.0...v2.7.6
[unreleased]: https://github.com/twardoch/twat-video/compare/v2.7.6...HEAD
