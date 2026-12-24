# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [3.0.3] - 2026-12-24

### Fixed

- `split-parts` and `concat --window` cut the sound where the pictures are cut in clips with a held frame or
  another uneven rhythm. They used the average frame rate, which could move the sound by seconds. The parts of
  such a clip also keep sound from before its first frame and after its last.
- `concat` and `merge-by-gap` keep every frame, at its own time, of clips whose frames are too unevenly spaced for
  any common rate. The result then has a variable frame rate. Other joins still use the rate of the first clip,
  and now say on stderr how many frames of a later, faster clip are left out, unless it is under 1% because the
  rates are nearly equal.
- Commands that cannot keep every frame of such a clip in the output format, such as AVI, TS or MPG, fail and say
  how many would be lost. They used to leave frames out without a word.
- `merge-by-gap` adds at most 240 frames a second in the holds and gaps of such joins, whatever rate a header claims.
- Warnings are one plain line on the command line, without a Python path.
- `split-parts`, `dub`, `dub-folder`, `predub`, `reverb` and `grain` encode mono sound at 128k instead of 192k, at
  which FFmpeg's AAC encoder can hang. Stereo sound keeps 192k.
- `predub` gives every frame of a clip with a held frame its own time when it speeds the clip up. For other clips
  it says how many frames FFmpeg lost or gave the same time, if that is 1% or more.
- FFmpeg 8.0 no longer loses frames of a clip with a held one in M4V, WMV, ASF, F4V, 3GP, OGV, MXF and MPG output.
  It drops about as many frames after a pause as it repeats during it.
- MXF and MPG need frames of equal length, so held frames are repeated there, and in OGV. `reverse`, `shorten`, `split-parts` and
  `predub` count frames and fail with an explanation instead, as does `encode --compare`. So does a clip that no
  common rate fits, and MPEG-1 in MPG above 60 frames a second, of which FFmpeg dropped the rest without a word.

### Documentation

- `AGENTS.md` describes the layout, rules, checks and release of this package.
- Finished and outdated entries are gone from the planning files.

## [3.0.2] - 2026-12-23

### Fixed

- `encode --compare` no longer rejects a clip that was cut, without re-encoding, inside a frame that
  stays on screen for a second or more ("holds 16.0s but declares 17.8s"), if the file lists all its frames.
- `encode --compare` checks picture and sound of MP4 and MOV originals separately, so a long subtitle can no
  longer hide a missing end.
- `images-to-video` works on Windows, where FFmpeg cannot expand `*.png` itself. It also accepts names with
  `%d` or `*` in them, skips hidden files, and fails if an image cannot be read instead of leaving it out.
  It says so when the images have different formats. A dry run shows `<list of images>` for the temporary list.
- `encode --codec av1` uses libaom when FFmpeg has no SVT-AV1, as in some Windows builds, and says so
  when it has neither.
- Commands that re-encode no longer lose frames, or give several the same time, when a video states too low
  a frame rate. An example is an MKV cut or copied without re-encoding in which one frame stays on screen for
  a while, or a clip with a burst of fast frames. This covers `encode`, `negate`, `crop-scale`, `half`, `mask-half`, `grain`, `in-out` with fades only,
  `shorten`, `reverse`, `split-parts` and `predub`. If you converted such files with an earlier version, do it
  again with `--overwrite`. Commands for videos with a steady rate are unchanged.
- `concat` and `merge-by-gap` use the real frame rate of a first clip with a held frame instead of its average,
  which lost frames. A first clip with a burst of fast frames can raise the output to 120 or 240 fps.
  `concat --window` cuts such clips at the frames it compared.
- `framedrop` chooses from the frames that a video really has, even if they are not evenly spaced.
- `predub` keeps the part of the picture after a held frame, which FFmpeg 9.1 could cut off.
- Names, tags and errors from FFmpeg are read as UTF-8, so non-English ones survive on Windows.

## [3.0.1] - 2026-12-23

### Added

- `grain` picks a preset from the picture when `--preset` is omitted, and `grain-info`
  (`analyze_grain`) prints the measurements and the recommendation.
- `encode --auto-crf` chooses the CRF by SSIM (`--min-ssim`), `--compare` checks the picture and sound
  of the output against the original (`--max-mse`), and `--min-saving` discards an output that is
  not worth keeping. Originals are never changed or deleted.
- `encode` accepts a folder, optionally `--recursive`, and skips finished outputs so that an
  interrupted run can continue.
- `fix-srt` accepts a folder and an output folder.
- `extract-subtitles` accepts several files and folders. `--list-tracks` lists the tracks
  (`list_subtitles` in Python).
- `merge-by-gap --title SECONDS` shows a card with the filename before each clip, in a font that
  has its characters (`--font`).

### Fixed

- Cover art is no longer taken for the video.
- `encode` no longer repeats frames of variable-rate videos on FFmpeg 6.1 and 7.0, and a single frame encodes to h265 reliably.
- SIGTERM stops FFmpeg and removes the temporary file, as Ctrl-C does.
- `pyproject.toml`: corrected `all` optional-dependency group — entries were mistakenly
  referencing extras group names (`test`, `dev`, etc.) as PyPI package names, causing
  `uv` dependency resolution to fail.
- Removed stray `src/font_organizer/` tree (leftover from a prior refactor; the canonical
  copy lives in `twat_font`).
- `tests/test_cli.py`: subprocess helper `_run` now injects the project `src/` directory
  via `PYTHONPATH` so the dev-version `twat_video` is always used, not an older
  system-installed copy.

### Changed

- The `encode` command refuses an existing video as its second argument. To write over
  one, use `--output FILE --overwrite`.
- `grain` no longer defaults to preset 3. Pass `--preset 3` for the earlier result.
- Folder runs skip symbolic links and unfinished temporary files. This includes `half`, `fps`,
  `first-last`, `sample-frames` and `merge-by-gap`.
- A folder passed to `encode_video` in Python raises `IsADirectoryError` instead of reaching FFmpeg.
- The `image` extra needs Pillow 10.1 or later.
- `README.md`: rewritten to describe `twat-video` video utilities; removed obsolete
  font-organizer preservation note.
- `mkdocs.yml`: corrected site name, URLs, and nav structure from font-organizer to
  twat-video.
- `src_docs/index.md`: replaced font-organizer content with twat-video documentation
  covering API, CLI, and twat ecosystem role.
- Added `src_docs/api.md` with mkdocstrings directives for the three public modules.
- The `genai` extra requires `twat-genai` 3.0.1, which fixes lost and mismatched generation jobs.

## [3.0.0]

### Added

- Generate video from text or a still image with `generate` and `animate`
  (`generate_video` and `animate_image` in Python). Select a backend with
  `--backend` or `TWAT_VIDEO_BACKEND`. The `genai` extra installs `twat-genai[all]>=3.0.0`.
- Use `animate --last_frame IMAGE` or `animate_image(..., last_frame=...)` for
  models that need both frames, including Chutes `wan-flf2v`.
- Pass a folder to `half`, `fps`, `first-last` or `sample-frames` to process
  videos in name order. Each command reports failures and finishes the folder before exiting.
- Discover video backends and models with `backends` and `models`. Models that a backend labels as
  image or audio are hidden. An empty `--backend` is an error. A reply without a video,
  such as a Pika quote, is printed on stderr and exits with status 1. When only part of a job
  fails, saved paths stay on stdout, the failures go to stderr and the exit status is 1. Use `query`
  to collect a pending job without submitting it again. Each command also has
  a standalone `twat-video-<verb>` script.
- Verbs ported from personal video scripts: `half`, `mask-half`, `negate`, `shorten`, `in-out`,
  `framedrop`, `split-parts`, `merge-by-gap`, `dub`, `dub-folder`, `predub`, `images-to-video`,
  `frame`, `first-last`, `sample-frames`, `apng`, `encode`, `fix-srt`, `match`.
- Extras `image`, `reverb`, `similarity`, `genai`, `all`.
- Render tests on synthetic clips.

### Changed

- Require FFmpeg and ffprobe 6.1 or newer. Unsupported frame metadata and frame sync options
  now report the minimum version.
- Python 3.12 or later. All entry points use the shared launcher from `twat>=3.0.0`.
  Use full options except `-h`. Unknown or repeated options fail before dispatch.
  Help never runs the command. Paths stay literal and booleans accept only true or false (any case).
- No verb replaces an existing file without `--overwrite`.
- `crop-scale` takes geometry specs (pixels, %, ratios, side paddings), not raw FFmpeg filters.
- `concat` scales to the first clip, accepts silent clips and can match frames with `--window`.
- `fps` and `reverse` handle silent input; `fps` gained `--retime`.
- `reverb` uses pedalboard room reverb and presets instead of `aecho`.
- `extract-subtitles` writes every text track with language-tagged names.
- `ken-burns` also builds slideshows from a folder.
- `grain` takes presets.
- `split-parts` deliberately re-encodes even three-way splits for frame-exact cuts.
  By default it writes `<stem>_01.ext`, `<stem>_02.ext`, etc. beside the source.
- `shorten` re-encodes the first N displayed frames and verifies the decoded count.
- `reverse` cuts by frame number in 10-second chunks at CRF 8 and checks the final frame count.
  Audio reverses independently at full length. GIF, variable rates and broken timestamps use one pass with a memory warning.
  `split-parts` and `predub` use CRF 18. `grain` restores film tuning and x264 settings.
- `in-out` uses 30-frame ramps, accepts # colours and defaults the fade-out colour to
  the fade-in colour. The first audio track plays at its original speed and length
  even if video speed changes. Use `--mute` to omit it.
- `framedrop` keeps three of six frames by default. `crop-scale` uses Lanczos.
  `ken-burns` restores a 1.5 zoom limit by default and centres short soundtracks.
- `encode --target-size` rejects `--audio copy` and previews both H.264 and H.265 passes.

### Fixed

- Re-encoding with FFmpeg 8.0 keeps a chroma sample position other than left.
- `sample-frames` measures short clips by decoding them, so the last sample never falls past the final frame.
- Read named frame timestamps and durations even when ffprobe 6.1 returns both duration fields.
- Use stream durations for `match`, `predub`, `sample-frames` and target-size encoding.
  Decode only tracks with missing or ambiguous timing when calculating durations.
- Deduct the full audio track at the requested bitrate and 2% container overhead before
  allocating the video bitrate. Reject targets too small for both tracks.
- Keep the decoded frame count in `split-parts` across timestamp gaps, including the final frame on FFmpeg 7.0.
- Keep video and container duration separate. `probe` reports an unknown video duration as
  `null`. `predub`, `match`, `sample-frames` and target-size encoding use displayed video timing.
- Preserve colour tags and supported static HDR metadata across reverse chunks, frame dropping
  and generated gaps. One-pass reversal uses the same colour settings.
- Name image-folder outputs from the supplied directory, including symlinks. Handle `.` and
  `..` when deriving a default name for `ken-burns`.
- Protect input aliases, including hard links and case variants. Render to a temporary
  sibling so a failed overwrite preserves the previous file. Create missing output folders.
- Use displayed frames for splits, sampling, fades and last-frame extraction. `probe` prints valid JSON without counting frames.
  Pad odd dimensions for encoding. Name the default video from `images-to-video .` after the current folder.
- Preserve modes on replacement, including in-place SRT repairs, and support filesystems without hard links.
- Show the final path in render results. Preview `first-last` without a file and mark the unknown last frame.
- Handle relative paths with colons or leading dashes, and literal image folder names
  containing brackets or dots.
- `match` warns and skips unreadable files and recognises FLV and WMV.
  `fix-srt` preserves encoding and line endings. `extract-subtitles` accepts language names.
- Clarify gaps at clip boundaries and name the `genai` extra in the installation error.

### Removed

- The placeholder `genai` verb and `twat-video-genai` script.
- `import-audio` (use `dub`), `--max-gap`, `VideoClip`, `repair_srt_text`, `twat_video.operations`.
- Developer extras, font-organizer test stubs, old scripts and agent files.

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
