<!-- this_file: src_docs/index.md -->
# twat-video

FFmpeg-based video tools for the [twat](https://pypi.org/project/twat/) plugin ecosystem: one command per chore, instead of another half-remembered `ffmpeg` incantation.

Needs FFmpeg 6.1 or newer, with `ffmpeg` and `ffprobe` on `PATH`, and Python 3.12 or later.

## Install

```bash
uv pip install twat-video            # includes twat 3
uv pip install 'twat-video[all]'     # every extra
```

| Extra | Adds | Needed for |
|---|---|---|
| `image` | numpy, Pillow | `framedrop`, `apng`, `merge-by-gap --title` |
| `reverb` | pedalboard, numpy | `reverb` |
| `similarity` | numpy | `match` |
| `genai` | twat-genai with all backends | `generate`, `animate`, `backends`, `models`, `query` |

## Use

```bash
twat-video crop-scale in.mp4 out.mp4 --scale 1280x --crop 4:3
twat-video encode in.mov --codec h265 --target-size 20
twat-video concat all.mp4 a.mp4 b.mp4 --window 12
twat-video dub clip.mp4 voice.wav
twat-video-reverse clip.mp4          # every verb also has its own script
```

Every verb accepts `--help`. FFmpeg verbs accept `--dry-run`, which prints the command instead of running it. **Existing files are never replaced** unless you pass `--overwrite`.

| Verb | What it does |
|---|---|
| `crop-scale` | Scale and/or crop: pixels, percentages, ratios, side paddings |
| `half` | Halve both dimensions, optionally sharpening |
| `mask-half` | Paint or crop away the left or right half |
| `negate` | Invert colours |
| `fps` | Change frame rate; `--retime` keeps every frame and changes speed |
| `split` | Extract one segment (`--start`, `--duration`) without re-encoding |
| `split-parts` | Frame-exact pieces by `--parts`, `--seconds` or `--frames` |
| `shorten` | Keep the first N frames |
| `reverse` | Play backwards; `--chunk` for long videos |
| `in-out` | Fades and speed ramps |
| `framedrop` | Keep the sharpest frames of each window |
| `concat` | Glue clips; `--window` finds the smoothest joint |
| `merge-by-gap` | Merge clips or a folder with held frames and solid gaps |
| `dub` | Replace the audio |
| `dub-folder` | Dub every file named after a source file |
| `predub` | Retime the video to the new audio, then dub |
| `reverb` | Room reverb and audio delay |
| `grain` | Film grain presets 1 to 4, chosen from the picture by default |
| `grain-info` | Measured grain and colour with the recommended preset |
| `ken-burns` | Pan and zoom over an image or a folder of images |
| `images-to-video` | Image folder to H.264 |
| `frame` | Save one frame |
| `first-last` | Save the first and last frames |
| `sample-frames` | Save N evenly spaced frames |
| `apng` | Looping 1, 2 or 4-bit APNG |
| `encode` | h265, h264 or av1 by CRF or target size (MiB) |
| `extract-subtitles` | Text subtitle tracks to SRT, `--lang en,fr` |
| `fix-srt` | Repair overlapping or too-short cues |
| `match` | Rename videos after their visually closest reference |
| `probe` | ffprobe metadata as JSON |
| `generate` | Turn a prompt into a video |
| `animate` | Animate a still image from a local path or URL |
| `backends`, `models` | List video backends or the models for one backend |
| `query` | Check a job once and save any finished videos |
| `version` | Print the version |

## Keep every frame

Phone clips, screen recordings and cut videos often hold one frame for longer than the others. Every command that
re-encodes keeps each frame at its own time, or stops and says why it cannot.

- MP4, MOV, MKV, WebM, M4V, WMV, AVI, TS and FLV store the pause.
- MXF, MPG, VOB and OGV need frames of equal length, so the held frame is repeated. `reverse`, `shorten`, `split-parts`
  and `predub` cannot do that and fail. So does `encode --compare`.
- MPG holds at most 60 frames a second unless you `encode` it with H.264 or H.265.
- `concat` and `merge-by-gap` use the frame rate of the first clip, and say how many frames of a faster clip are left out.

## From Python

```python
from twat_video import crop_scale, encode_video

crop_scale("in.mp4", "out.mp4", scale="50%x", crop="1:1")
encode_video("in.mov", codec="av1", crf=32)
```
