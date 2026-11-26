"""
core/media_group.py
-------------------
Filtering and grouping of images for the Tagger grid and the Uploader queue (no Tk, no database).

    Filters(tags, site, kind, age)      what to keep
    keep(path, filters, n_tags, mtime)  does one image pass?
    GROUPS                              (key, label) for the "Group by" menu
    arrange(paths, group, ...)          [(label, [paths]), ...] groups in order, order kept inside
    site_of / kind_of                   what an image is (read from its path / extension)

The callers pass in what they already know (number of tags, modification time), so this module
reads nothing itself.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

from app.features.duplicates.dupes import VIDEO_EXT
from app.core.data.post_url import site_of as _site_of

ANY, WITH, WITHOUT = "any", "with", "without"
TAG_CHOICES = [(ANY, "All"), (WITH, "With tags"), (WITHOUT, "Without tags")]
KIND_CHOICES = [("", "All"), ("image", "Images"), ("gif", "GIFs"), ("video", "Videos")]
AGE_CHOICES = [(0, "Any time"), (1, "Today"), (7, "Last 7 days"), (30, "Last 30 days"),
               (365, "Last year")]
NONE = "none"
GROUPS = [(NONE, "No grouping"), ("day", "Day"), ("month", "Month"), ("year", "Year"),
          ("site", "Site"), ("kind", "Type"), ("folder", "Folder")]
NEEDS_DATE = {"day", "month", "year"}
UNKNOWN = "Unknown"


@dataclass(frozen=True)
class Filters:
    tags: str = ANY            # any | with | without
    site: str = ""             # "" = every site
    kind: str = ""             # "" | image | gif | video
    age: int = 0               # 0 = any time, else modified within the last N days

    @property
    def active(self) -> bool:
        return self != Filters()

    @property
    def needs_date(self) -> bool:
        return self.age > 0


def site_of(path: str | Path) -> str:
    return _site_of(path) or "other"


def kind_of(path: str | Path) -> str:
    ext = Path(str(path)).suffix.lower()
    if ext == ".gif":
        return "gif"
    return "video" if ext in VIDEO_EXT else "image"


def keep(path: Path, f: Filters, n_tags: int | None = None, mtime: float | None = None,
         now: float | None = None) -> bool:
    """`n_tags` / `mtime` are only used when the matching filter is on."""
    if f.tags != ANY and n_tags is not None:
        if (n_tags > 0) != (f.tags == WITH):
            return False
    if f.site and site_of(path) != f.site:
        return False
    if f.kind and kind_of(path) != f.kind:
        return False
    if f.age > 0:
        if not mtime:
            return False
        if mtime < (now if now is not None else time.time()) - f.age * 86400:
            return False
    return True


def _day(mtime: float | None) -> str:
    if not mtime:
        return UNKNOWN
    try:
        return datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")
    except (OSError, OverflowError, ValueError):
        return UNKNOWN


def group_label(path: Path, group: str, mtime: float | None = None, base: Path | None = None) -> str:
    if group == "day":
        return _day(mtime)
    if group == "month":
        return _day(mtime)[:7] if mtime else UNKNOWN
    if group == "year":
        return _day(mtime)[:4] if mtime else UNKNOWN
    if group == "site":
        return site_of(path)
    if group == "kind":
        return {"image": "Images", "gif": "GIFs", "video": "Videos"}[kind_of(path)]
    if group == "folder":
        parent = path.parent
        if base is not None:
            try:
                parent = parent.relative_to(base)
            except ValueError:
                pass
        return str(parent).replace("\\", "/") or "."
    return ""


def arrange(paths: Iterable[Path], group: str = NONE, descending: bool = False,
            mtime_of: Callable[[Path], float | None] | None = None,
            base: Path | None = None) -> list[tuple[str, list[Path]]]:
    """Split `paths` (already in the wanted order) into groups.

    Inside a group the given order is kept. `descending` is the order of the GROUPS only (the
    sort direction is separate): dates oldest first (newest first when `descending`),
    everything else A to Z (Z to A); "Unknown" is always last. Without grouping there is one group with an empty label.
    """
    paths = list(paths)
    if group == NONE or not group:
        return [("", paths)] if paths else []
    buckets: dict[str, list[Path]] = {}
    for p in paths:
        label = group_label(p, group, mtime_of(p) if mtime_of else None, base)
        buckets.setdefault(label, []).append(p)
    known = sorted((k for k in buckets if k != UNKNOWN), key=lambda s: s.lower(),
                   reverse=descending)
    order = known + ([UNKNOWN] if UNKNOWN in buckets else [])
    return [(k, buckets[k]) for k in order]


def sites_in(paths: Iterable[Path]) -> list[str]:
    return sorted({site_of(p) for p in paths}, key=str.lower)