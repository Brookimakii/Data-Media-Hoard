"""
core/media_marks.py
-------------------
Which files are DUPLICATES and which are EDITS (no Tk). Both are decisions you already made
in the Duplicates page; nothing is compared again here.

    duplicate  a copy that was thrown away in the duplicate review: it carries a do-not-upload
               flag whose reason is the duplicate finder's ("lower resolution", "identical
               copy", ...). The copy you KEPT is not a duplicate, an edit is not one, and
               a file you flagged by hand (Uploader / Media Library) is not one.
    edit       a file marked "It's an edit": it is in a pair stored in `dupe_ignored`.

    marks = analyse(conn, paths)
    marks.dupes     {path: reason it was thrown away}
    marks.edits     {path, ...}
"""

from __future__ import annotations

import logging
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from app.core.data.dupe_flags import DupeFlags
from app.features.duplicates.dupes import file_key

log = logging.getLogger(__name__)

ANY, ONLY, HIDE = "any", "only", "hide"
CHOICES = [(ANY, "All"), (ONLY, "Only"), (HIDE, "Hide")]

# reasons of flags set by hand: these are not duplicates
MANUAL_REASONS = ("marked in the Uploader", "flagged in the Media Library")


@dataclass
class Marks:
    dupes: dict[Path, str] = field(default_factory=dict)
    edits: set[Path] = field(default_factory=set)


def keep(path: Path, marks: Marks, dup: str = ANY, edit: str = ANY) -> bool:
    """Filter: `dup` / `edit` are ANY, ONLY (just those) or HIDE (leave them out)."""
    for mode, has in ((dup, path in marks.dupes), (edit, path in marks.edits)):
        if (mode == ONLY and not has) or (mode == HIDE and has):
            return False
    return True


def _is_manual(reason: str) -> bool:
    return reason.startswith(MANUAL_REASONS) or not reason.strip()


def analyse(conn: sqlite3.Connection, paths: list[Path]) -> Marks:
    out = Marks()
    flags = DupeFlags(conn)
    thrown = {k: r for k, r in conn.execute("SELECT key, reason FROM dupe_flags")
              if not _is_manual(r)}
    edit_keys = {k for pair in flags.ignored_pairs() for k in pair}
    names = {os.path.basename(k) for k in (*thrown, *edit_keys)}     # cheap pre-check
    for p in paths:
        if os.path.normcase(p.name) not in names:
            continue
        try:
            k = file_key(p)
        except OSError:
            continue
        if k in edit_keys:
            out.edits.add(p)
        elif k in thrown:
            out.dupes[p] = thrown[k]
    return out