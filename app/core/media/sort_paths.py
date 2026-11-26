"""
core/sort_paths.py
------------------
How the Tagger grid and the Uploader queue are ordered (no Tk, no database).

    MODES                    (key, label) for the "Sort" menu
    sort_paths(paths, mode, descending, meta, tags_of)
    file_meta(paths)         {path: (mtime_ns, size)} for the date / size sorts

Names sort "naturally" (img2 before img10) and ignore case. Ties always fall back to the name,
so the order is stable and never jumps around.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, Iterable

NAME, DATE, SIZE, TAGS = "name", "date", "size", "tags"

MODES = [(NAME, "Name"), (DATE, "Date modified"), (SIZE, "File size")]
MODES_WITH_TAGS = MODES + [(TAGS, "Number of tags")]

_DIGITS = re.compile(r"(\d+)")


def natural(text: str) -> tuple:
    """'img10' -> ('img', 10, ''): numbers compare as numbers."""
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in _DIGITS.split(text.lower()) if p != "")


def name_key(path: Path) -> tuple:
    return natural(str(path).replace("\\", "/"))


def file_meta(paths: Iterable[Path]) -> dict[Path, tuple[int, int]]:
    out: dict[Path, tuple[int, int]] = {}
    for p in paths:
        try:
            st = os.stat(p)
            out[p] = (st.st_mtime_ns, st.st_size)
        except OSError:
            out[p] = (0, 0)
    return out


def needs_meta(mode: str) -> bool:
    return mode in (DATE, SIZE)


def sort_paths(paths: list[Path], mode: str = NAME, descending: bool = False,
               meta: dict[Path, tuple[int, int]] | None = None,
               tags_of: Callable[[Path], int] | None = None) -> list[Path]:
    """`paths` ordered by `mode`; `descending` flips the whole order (names included)."""
    meta = meta or {}
    if mode == DATE:
        primary = lambda p: meta.get(p, (0, 0))[0]
    elif mode == SIZE:
        primary = lambda p: meta.get(p, (0, 0))[1]
    elif mode == TAGS and tags_of is not None:
        primary = tags_of
    else:
        return sorted(paths, key=name_key, reverse=descending)
    # ties by name in the same direction as the main key: ordering by (primary, name)
    return sorted(paths, key=lambda p: (primary(p), name_key(p)), reverse=descending)
