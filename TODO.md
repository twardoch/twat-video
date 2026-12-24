---
this_file: TODO.md
---

# TODO

- [ ] MXF output ends the picture where PCM sound ends, if the sound is shorter, because FFmpeg writes only complete blocks. Pad the sound or fail.
- [ ] `concat` and `merge-by-gap`: a gap colour other than black is slightly off when very irregular BT.709 clips are joined, because `drawbox` uses BT.601.
