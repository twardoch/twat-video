"""Find the files of a folder and process several inputs without stopping at a failure."""
# this_file: src/twat_video/folders.py

import sys
from collections.abc import Callable, Collection, Iterable, Sequence
from pathlib import Path

from twat.common.files import check_output

from twat_video.similarity import VIDEO_SUFFIXES


def scan_folder(
    folder: str | Path,
    suffixes: Collection[str] = VIDEO_SUFFIXES,
    *,
    recursive: bool = False,
    exclude: Path | None = None,
) -> list[Path]:
    """Files with these suffixes in name order, without symlinks or unfinished temporary files."""

    def fail(error: OSError) -> None:
        raise error

    found = []
    for parent, folders, names in Path(folder).walk(on_error=fail):
        if exclude and exclude.is_dir():
            folders[:] = [name for name in folders if not (parent / name).samefile(exclude)]
        for name in names:
            path = parent / name
            if path.suffix.lower() not in suffixes or name.startswith((".twat-", "._")):
                continue
            if path.is_symlink():
                sys.stderr.write(f"Skipped symbolic link {path}\n")
            elif path.is_file():
                found.append(path)
        if not recursive:
            break
    return sorted(found)


def run_batch(
    sources: Sequence[Path],
    targets: Callable[[Path], Iterable[Path]],
    run: Callable[[Path], object],
    *,
    overwrite: bool = False,
    in_place: bool = False,
) -> None:
    """Run every source and print its result, then fail if any of them failed.

    `targets` names the outputs first: an output may alias another input or belong
    to an earlier one. With `in_place` a source may be its own output.
    """
    failures = 0
    claimed: dict[str, Path] = {}
    for source in sources:
        try:
            for target in targets(source):
                if (owner := claimed.setdefault(str(target).casefold(), source)) != source:
                    msg = f"{target} already belongs to {owner}"
                    raise ValueError(msg)
                if overwrite and target.exists():
                    others = [path for path in sources if not (in_place and path == source)]
                    check_output(target, others, overwrite=True)
            text = run(source)
        except (OSError, ValueError, RuntimeError) as exc:
            failures += 1
            sys.stderr.write(f"Error: {source}: {exc}\n")
        else:
            if text is not None:
                sys.stdout.write(f"{text}\n")
                sys.stdout.flush()
    if failures:
        msg = f"{failures} inputs failed"
        raise RuntimeError(msg)
