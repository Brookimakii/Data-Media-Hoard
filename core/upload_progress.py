"""
core/upload_progress.py
-----------------------
The Uploader's queue as plain logic (no Tk): which image is where, and how each one ended.

An image is "pending" until it is shown and uploaded, skipped or marked do-not-upload.
The queue reads like the downloader's sources: it has `keys()`, `status(key)`,
`detail(key)`, `current` and `version`, so ui.sources_panel.SourcesPanel can show it.

    pending     in the queue, not handled yet
    uploading   being sent to the server right now
    uploaded    the server accepted it
    skipped     the user skipped it (it will be offered again next time)
    dnu         marked "do not upload" (never offered again)
    failed      the server refused it or the upload broke (can be retried)
"""

from __future__ import annotations

from pathlib import Path

PENDING, UPLOADING, UPLOADED, SKIPPED, DNU, FAILED = (
    "pending", "uploading", "uploaded", "skipped", "dnu", "failed")


class UploadQueue:
    STATES = (PENDING, UPLOADING, UPLOADED, SKIPPED, DNU, FAILED)
    LABELS = {PENDING: "Pending", UPLOADING: "Uploading", UPLOADED: "Uploaded",
              SKIPPED: "Skipped", DNU: "Do not up.", FAILED: "Failed"}
    TITLE = "Queue"
    EMPTY = "Load the queue to see every image waiting to be uploaded."
    NO_MATCH = "No image has this status."

    def __init__(self) -> None:
        self._version = 0
        self.clear()

    def clear(self) -> None:
        self._items: list[str] = []
        self._status: dict[str, str] = {}
        self._detail: dict[str, str] = {}
        self._base: Path | None = None
        self._current: str | None = None
        self._version += 1

    # ── events ────────────────────────────────────────────────────────────────
    def load(self, files: list[Path], base: Path | None = None) -> None:
        self.clear()
        self._base = base
        for f in files:
            k = str(f)
            if k not in self._status:
                self._items.append(k)
                self._status[k] = PENDING
        self._current = self._items[0] if self._items else None
        self._version += 1

    def set_current(self, path: Path | str | None) -> None:
        self._current = str(path) if path is not None else None
        self._version += 1

    def mark(self, path: Path | str, state: str, detail: str = "") -> None:
        k = str(path)
        if k not in self._status:
            return
        self._status[k] = state
        self._detail[k] = detail
        self._version += 1

    # ── what the panel and bars read ──────────────────────────────────────────
    @property
    def version(self) -> int:
        return self._version

    @property
    def current(self) -> str | None:
        return self._current

    def keys(self) -> list[str]:
        return list(self._items)

    def status(self, key: str) -> str:
        return self._status.get(key, PENDING)

    def detail(self, key: str) -> str:
        return self._detail.get(key, "")

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in self.STATES}
        for st in self._status.values():
            out[st] += 1
        return out

    @property
    def total(self) -> int:
        return len(self._items)

    @property
    def handled(self) -> int:
        """Images that need nothing more: uploaded, skipped or marked do-not-upload."""
        c = self.counts()
        return c[UPLOADED] + c[SKIPPED] + c[DNU]

    def name_of(self, key: str) -> str:
        """artist · site · file, from the path relative to the download folder."""
        p = Path(key)
        try:
            parts = p.relative_to(self._base).parts if self._base else (p.name,)
        except ValueError:
            parts = (p.name,)
        if len(parts) >= 3:
            return f"{parts[0]} · {parts[1]} · {parts[-1]}"
        return " · ".join(parts)

    def tip_of(self, key: str) -> str:
        return f"{self.LABELS[self.status(key)]}\n{key}" + (
            f"\n{self.detail(key)}" if self.detail(key) else "")
