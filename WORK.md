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
