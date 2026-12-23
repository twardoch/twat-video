# Work

## 3.0.0 non-AI tools

Done: scripts ported, packaging on Python 3.12, `uvx hatch test` 116 passed, ruff and mypy clean.

## Task 10 review fixes

Addressed C1, I1–I6 and M1–M8. Reproduced alias overwrites, loss of a previous
output after encoder failure, incorrect MKV splits and B-frame trimming, and
odd-size failures. Regression tests compare decoded frames, codec names, audio
samples and original file bytes. Both case aliases and hard links were exercised.

With FFmpeg 9.1, `uvx hatch test` passed 170 tests on Python 3.14 in 19.17 s.
`uvx hatch test -py 3.12` passed 170 in 24.34 s. Both runs used the offline
cache and `PYTEST_ADDOPTS="-p no:rerunfailures"` because the sandbox denied
the plugin's localhost socket. No tests were skipped. Ruff check and format
passed for all 26 files. Mypy passed for all 18 source files.

The original `in-out` muxes the entire first audio track as AAC without time
stretching, trimming or padding. Faster video can end before the sound, and
slower video can continue in silence. The port keeps this timing unless muted.
Mux failures now preserve the previous output and surface the error. WebM uses
compatible codecs. Three-way splits intentionally re-encode and use the same
adjacent, numbered outputs as other splits.

## Task 10 re-review and shared helpers

With the host checkout, `PYTHONPATH="../../../src:src" PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q` passed 186 tests in 33.17 s on Python 3.14.
Both uvx Ruff gates and mypy passed. Offline `uvx hatch test` stopped before collection because the cache only offers twat through 2.7.21. N8 remains with the host.

## Task 10 re-review 2

P1 and P2 share a duration fix. A two-frame MKV with four seconds of sound
reported 4.023 seconds even in the video stream field. Fast probing now
reports the ambiguous length as unknown. Exact probing measured 0.08 seconds
and included a one-second timestamp gap in a variable-rate clip. The four
duration consumers are `predub`, `match`, `sample-frames` and `encode --target-size`.

For P3, ffprobe comparisons covered range, primaries, transfer, matrix and
chroma location for BT.709, BT.601 and HLG in both reversal paths. PQ tests
also compared mastering display and content light data. The same loss affected
`framedrop` and the generated opening frame in `merge-by-gap`, which uses
the first clip's colour settings. The other video filters, splits, joins,
retiming and H.265 encoding retained the tags in local checks.

P4 covered a named symlink for `images-to-video` and dot directories for
`ken-burns`. File-based defaults already use the input spelling.

With the host checkout on `PYTHONPATH`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q`
passed 208 tests on Python 3.13 and FFmpeg 9.1. All 22 new cases also passed
on FFmpeg 7.0. An additional 7.0 check reproduced the existing
`test_displayed_frames_after_split` failure on both the working tree and
`e991ea5` (19 frames across parts for a 17-frame segment).
Both uvx Ruff gates passed on 28 files and mypy passed on the source tree.
Offline `uvx hatch test` stopped before collection because the cache only
has twat through 2.7.21 and the project requires 3.0.0 or later.

## Final review I7 and I8

Reproduced missing folder traversal and the missing second animation image
before the fixes. Tested all four folder commands with valid and corrupt clips,
including an output symlink pointing to another input. Checked both Chutes
image payloads offline with submission blocked.

With the host checkout on `PYTHONPATH` and pytest plugin autoload disabled,
`python -m pytest -q` passed 257 tests. Both uvx Ruff gates and mypy passed.
The sandbox blocked the default uv cache lock for `uvx hatch test`, and the
writable offline cache lacked Hatch.
