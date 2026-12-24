<!-- this_file: AGENTS.md -->

# Working on twat-video

FFmpeg-based video tools for the twat plugin ecosystem. This package is a plugin of [twat](https://github.com/twardoch/twat), registered
under the `twat.plugins` entry point as `video`. It needs Python 3.12 or newer.

## Layout of `src/twat_video/`

- `__main__.py`: The command line.
- `apng_export.py`: Low-bit-depth looping APNG from a video (needs the `image` extra).
- `audio.py`: Audio replacement and retiming; every verb muxes through `mux_args`.
- `batch.py`: Folder and multi-file runs of `encode`, `fix-srt` and `extract-subtitles`.
- `color.py`: Preserve video signalling across intermediates that discard frame metadata.
- `editing.py`: Splitting, gluing and merging clips.
- `effects.py`: Film grain and Ken Burns pan/zoom.
- `encode.py`: One re-encoder with codec presets, CRF or a target file size.
- `ffmpeg.py`: FFmpeg commands, media metadata and verified file output.
- `folders.py`: Find the files of a folder and process several inputs without stopping at a failure.
- `frames.py`: Video to stills and stills to video.
- `genai.py`: Thin optional video adapters to twat_genai.
- `integrity.py`: Measure what a media file really holds, whatever its header says.
- `joints.py`: Find where one clip continues another most smoothly.
- `noise.py`: Measure existing grain and colour to recommend a grain preset.
- `quality.py`: Pick a CRF by SSIM and compare videos with their originals.
- `ramp.py`: Speed ramps and fade in/out, built from ffmpeg `setpts` and `fade`.
- `rates.py`: Keep every frame of a video that states too low a frame rate.
- `room.py`: Room reverb on a video's sound, using pedalboard (the `reverb` extra).
- `sharpest.py`: Keep the sharpest frames of each window (needs the `image` extra).
- `similarity.py`: Rename videos after the reference video they look most like (`similarity` extra).
- `subtitles.py`: Subtitle extraction and SRT timing repair.
- `timing.py`: Frame rate, trimming and reversal.
- `titles.py`: Draw title cards in a font that has every character (needs the `image` extra).
- `transform.py`: Geometry and pixel operations: crop/scale, halving, half masks and negatives.

## Rules

- `rates.py` keeps every frame and its time. FFmpeg versions differ: 8.0 drops frames after a pause at a constant frame rate, and versions before 7.1 write MP4 at one. Run the suite on 6.1, 7.x, 8.0 and the current version before a release that touches timing.
- Count pictures, not only frames, in tests. An output can have the right number of frames and still have lost some.
- Render through `render()` in `ffmpeg.py`, which replaces a file only after the new one succeeds. Nothing deletes an original.
- AI work belongs in `twat-genai`; `genai.py` is a thin adapter.
- Results go to stdout, messages to stderr. Keep `--help` and imports offline.
- Use the shared launcher and `twat.common.files`. Never replace a file without `--overwrite`.
- Code and tests must work on Linux, macOS and Windows: name the encoding of text files, and compare paths as `Path` objects.
- Keep credentials, private paths and real provider calls out of code, tests and documentation.

## Check a change

```bash
uvx ruff check --no-fix src tests
uvx ruff format --check src tests
uvx hatch test
```

The tests need `ffmpeg` and `ffprobe` on `PATH`.

These are the checks that CI runs on Linux. The host repository's `windows.yml` workflow runs the tests of all
packages on Windows. To test against a host checkout, put its `src` first on `PYTHONPATH`. If Hatch reports
missing `twat` features, its environment is old: run `uvx hatch env prune`.

## Release

The version comes from the Git tag; `__version__.py` is generated. **Pushing a `vX.Y.Z` tag publishes to PyPI**, and
a published version cannot be replaced. Before tagging, move the `[Unreleased]` entries of `CHANGELOG.md` under
the new version. `uvx gitnextver` commits everything in the folder, tags the next patch version and pushes both.
