# twat-video

FFmpeg-based video tools for the [twat](https://pypi.org/project/twat/) plugin ecosystem: one command per chore, instead of another half-remembered `ffmpeg` incantation.

Requires Python 3.12 or later and FFmpeg 6.1 or newer, with both `ffmpeg` and `ffprobe` on `PATH`.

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
twat-video-reverse clip.mp4 --no-audio  # every verb also has its own script
```

Every verb accepts `--help`. FFmpeg verbs accept `--dry-run`, which prints the command instead of running it. **Existing files are never replaced** unless you pass `--overwrite`.

Use full option names such as `--overwrite=false`. The only shortcut is `-h` for help.
Use `./-dash.mp4` for a filename starting with a dash. Numeric filenames stay literal.
Some previews need metadata. If the file is missing, `twat-video first-last in.mp4 --dry-run` marks the last frame as unknown.
Commands that re-encode read the times of all frames even for a preview, because videos with uneven frames need more options.
Renders create missing folders and replace an existing file only after the new file succeeds.
Input aliases are rejected even with `--overwrite`. To repair subtitles in place, use
`twat-video fix-srt film.srt film.srt --overwrite`.

| Verb | What it does |
|---|---|
| `crop-scale` | Scale and/or crop: pixels, percentages, ratios, side paddings |
| `half` | Halve both dimensions, optionally sharpening |
| `mask-half` | Paint or crop away the left or right half |
| `negate` | Invert colours |
| `fps` | Change frame rate; `--retime` keeps every frame and changes speed |
| `split` | Extract one segment (`--start`, `--duration`) without re-encoding |
| `split-parts` | Re-encode frame-exact pieces, with the sound cut at the same frames, by `--parts`, `--seconds` or `--frames` beside the source as `<stem>_01.ext`, `<stem>_02.ext`, etc. |
| `shorten` | Re-encode the first N displayed frames and verify their count |
| `reverse` | Reverse the picture in 10-second chunks by default. Reverse the full audio separately unless `--no-audio`. Both tracks keep their own length, so either can end first |
| `in-out` | Fades and 30-frame speed ramps. Audio keeps its original timing and can drift. Use `--mute` to omit it |
| `framedrop` | Keep the sharpest three frames of every six by default |
| `concat` | Glue clips at the size and frame rate of the first; `--window` finds the smoothest joint |
| `merge-by-gap` | Add a gap at each end of every clip, giving two gaps at each join. `--title 0.5` shows a card with the filename for half a second after the first gap of each clip. If no installed font has the characters, choose one with `--font`. Hebrew and Arabic names are refused, because their letters would be laid out wrongly |
| `dub` | Replace the audio |
| `dub-folder` | Dub every file named after a source file |
| `predub` | Retime the video to the new audio, then dub |
| `reverb` | Room reverb and audio delay |
| `grain` | Film grain presets 1 to 4. Without `--preset` the picture decides |
| `grain-info` | Measured grain and colour with the recommended preset, as JSON |
| `ken-burns` | Pan and zoom over an image or a folder of images |
| `images-to-video` | Image folder to H.264 |
| `frame` | Save one frame |
| `first-last` | Save the first and last frames |
| `sample-frames` | Save N evenly spaced frames |
| `apng` | Looping 1, 2 or 4-bit APNG |
| `encode` | h265, h264 or av1 by CRF or target size (MiB). Target size reserves 2% for the container and budgets for the full audio track. It excludes `--audio copy`. av1 needs SVT-AV1 or libaom in FFmpeg. See [Shrink videos](#shrink-videos) |
| `extract-subtitles` | Text subtitle tracks of files and folders to SRT, e.g. `--lang en,fr` or `--lang english`. `--list-tracks` lists every track |
| `fix-srt` | Repair overlapping or too-short cues in a file or folder |
| `match` | Rename videos after their visually closest reference |
| `probe` | ffprobe metadata as JSON |
| `generate` | Turn a prompt into a video |
| `animate` | Animate a still image from a local path or URL |
| `backends`, `models` | List video backends or the models for one backend |
| `query` | Check a job once and save any finished videos |
| `version` | Print the version |

`reverse` uses temporary disk space for lossless chunks and checks the decoded frame count before publishing.
GIFs, variable frame rates and unreliable timestamps trigger a warning because the whole video must fit in memory.

## Keep every frame

Phone clips, screen recordings and cut videos often hold one frame for longer than the others. Every command that
re-encodes keeps each frame at its own time, or stops and says why it cannot.

- MP4, MOV, MKV, WebM, M4V, WMV, AVI, TS and FLV store the pause.
- MXF, MPG, VOB and OGV need frames of equal length, so the held frame is repeated. `reverse`, `shorten`, `split-parts`
  and `predub` cannot do that and fail. So does `encode --compare`.
- MPG holds at most 60 frames a second unless you `encode` it with H.264 or H.265.
- `concat` and `merge-by-gap` use the frame rate of the first clip, and say how many frames of a faster clip are left out.

## Process a folder

These commands process a folder in filename order. Symbolic links are skipped. If a file fails,
the command reports it on stderr, continues and exits with status 1. When two inputs
would write the same file, the second is refused, even with `--overwrite`. A subfolder that cannot be read counts as a failed input.

```bash
twat-video half clips/ --sharpen --dry-run
twat-video fps clips/ --fps 24 --retime
twat-video first-last clips/ stills/
twat-video sample-frames clips/ samples/ --count 5
twat-video encode clips/ --recursive
twat-video fix-srt subs/ fixed/
twat-video extract-subtitles films/ more/film.mkv --recursive --output-dir subs/
```

`half` and `fps` write beside each source and skip their own output names
(`-50` and `-24fps` or other rates, respectively). The frame commands accept
an optional output folder. These four never enter subfolders. Each file follows
the usual `--dry-run` and `--overwrite` rules.

`fix-srt` includes subfolders unless `--recursive=false`. It writes `<name>.fixed.srt` beside each
file, or the same tree under an output folder. Repair a folder in place with `twat-video fix-srt subs/ subs/ --overwrite`.

`extract-subtitles film.mkv subs/` still writes to `subs/`. With more inputs, name the
output folder with `--output-dir`. Videos without text tracks are noted and skipped.

## Shrink videos

```bash
twat-video encode film.mov --auto-crf                 # highest CRF that keeps SSIM 0.97
twat-video encode film.mov --min-saving 20 --compare  # keep only a faithful, 20% smaller file
twat-video encode clips/ --recursive                  # run again to continue
```

- `--auto-crf` encodes eight seconds from the middle at several CRF values. Change the target with `--min-ssim`.
- `--compare` rejects an output whose size, length, frame count or picture differs from the original,
  or whose sound differs in start, length or level by the quarter second, below 10 kHz. Lengths may differ by half a second and
  levels by 3 dB. The picture may have a mean squared error of 13. Change that limit with `--max-mse`.
  A damaged or truncated original fails too.
- `--min-saving` is a percentage. An output that saves less is discarded with a note, and the exit status stays 0.
- To write over an existing video, use `--output old.mp4 --overwrite`. `encode a.mp4 b.mp4` is refused
  when `b.mp4` exists.

`encode` never changes or deletes an original. **Check the new file before you delete the old one yourself.** It holds only
the first video track and the first audio track, with 8-bit 4:2:0 colour. It does not keep

- other audio and video tracks, subtitles, attachments and cover art
- transparency, and more than 8 bits per colour, including the depth of HDR video
- lossless sound: `--audio auto` copies AAC and turns everything else into AAC at 128 kbit/s
- some camera metadata, such as timecode and sensor tracks

`--compare` does not notice these losses.

In a folder, videos already in the chosen codec, finished outputs and files that look like
earlier outputs (`trip_h264.mp4` beside `trip.mov`) are skipped with a note, and those of another codec are named. An existing output counts
as finished when it has the right codec, the packets of its picture and sound cover the same length
as the original, and its last two seconds decode without errors. Damage before that is not
checked. Anything else in the way is an error. Discarded encodes leave no trace, so the next run tries them again.

## Generate a video

Install the `genai` extra and choose a backend that supports text to video
(`t2v`) or image to video (`i2v`). Set `TWAT_VIDEO_BACKEND` for a default
or pass `--backend` for one request.

```bash
uv pip install 'twat-video[genai]'
twat-video backends
twat-video models chutes
export TWAT_VIDEO_BACKEND=chutes
twat-video generate --prompt "Waves at dusk" --output waves.mp4 --dry-run
twat-video-animate beach.png --prompt "The tide rolls in" --output tide.mp4 --dry-run
twat-video animate low.png --last_frame high.png --model wan-flf2v --prompt "Rising tide" --dry-run
```

For models that take two images, `--last_frame` sets the final frame
(`animate_image(..., last_frame="high.png")` in Python). Omit it to send only the first image.

The preview shows common options and the names of extra options. It omits
image URLs, extra option values and the raw backend response.
Configure the backend before removing `--dry-run`. **Submitting a request can
spend credits.** Some backends also need a signed-in account to list models.
Use `--model` to choose a model. Options such as `--duration`, `--ratio` and
`--seed` depend on the backend. Extra options go straight to it.

Saved paths and listings go to stdout, one per line. Previews and job
instructions go to stderr. If a job is still running, the command exits
non-zero. Use the backend and full ID from the message to check again without
resubmitting. For example, a pending Quotio Grok job can be collected with

```bash
twat-video query quotio-grok 't2v:REQUEST_ID' --output waves.mp4
```

## From Python

```python
from twat_video import crop_scale, encode_video

crop_scale("in.mp4", "out.mp4", scale="50%x", crop="1:1")
encode_video("in.mov", codec="av1", crf=32)
```
