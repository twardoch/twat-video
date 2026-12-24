---
this_file: PLAN.md
---

# Plan

`twat_video` holds the video tools that need only FFmpeg. AI work lives in `twat_genai`.

## MXF with short sound

FFmpeg writes only complete blocks of picture and sound, so a clip with 8 s of picture and 7 s of PCM sound loses
the last second of picture. Pad the sound, or compare the frame counts and fail.

## Gap colour in irregular joins

Very irregular clips are joined without a common frame rate, and `drawbox` paints their gaps with BT.601. Convert
the colour for BT.709 clips, or paint with the `color` source as ordinary joins do.
