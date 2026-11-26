"""
core/dnu.py
-----------
"Do not upload" is ONE flag, whoever sets it.

The duplicate finder flags the files it throws away and the Uploader has a
"Do Not Upload" button: both now write the same flag (the `dupe_flags` table of hoard.db,
with a reason such as "lower resolution" or "marked in the Uploader"), and everything that
asks "may this image be uploaded?" (the Uploader's queue, the Tagger's scan) asks here.

Older marks still count: files the Uploader had marked in the previous way (status "ignored"
in the database, or the uploaded/DNU json file when there is no database) are read too.
Nothing is ever deleted from disk.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from app.core.data.dupe_flags import DupeFlags
from app.core.data.file_db import STATUS_IGNORED, FileDB
from app.features.duplicates.dupes import file_key

log = logging.getLogger(__name__)


def _norm(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


class DoNotUpload:
    def __init__(self, db: FileDB | None, base: Path, registry=None) -> None:
        """`registry`: without a database, the UploadedDNU object already in use (so that
        uploads and do-not-upload marks are written through the same object, not two
        copies of the same file)."""
        self._base = Path(base)
        self._db = db
        self._flags: DupeFlags | None = None
        self._keys: set[str] = set()                 # flagged files, by file_key
        self._names: set[str] = set()                # their file names (cheap pre-check)
        self._legacy: set[str] = set()               # old "ignored" marks in the database
        self._json = None                            # old uploaded/DNU file (no database)
        if db is not None:
            try:
                self._flags = DupeFlags(db.connection)
                self._keys = self._flags.flagged_keys()
                self._names = {os.path.basename(k) for k in self._keys}
                self._legacy = {_norm(r[0]) for r in db.connection.execute(
                    "SELECT filepath FROM artists_media WHERE upload_status = ?",
                    (STATUS_IGNORED,))}
            except Exception as e:                   # never block the Uploader / Tagger
                log.warning("do-not-upload flags unavailable: %s", e)
        else:
            from app.features.uploader.upload_data import UploadedDNU
            self._json = registry or UploadedDNU(self._base)

    def refresh(self) -> None:
        """Read the flags again: another page (the Media Library, the duplicate finder) may
        have set or cleared some since this object was made."""
        if self._flags is not None:
            try:
                self._keys = self._flags.flagged_keys()
                self._names = {os.path.basename(k) for k in self._keys}
            except Exception as e:                   # noqa: BLE001
                log.warning("do-not-upload flags not refreshed: %s", e)

    # ── ask ───────────────────────────────────────────────────────────────────
    def is_dnu(self, path: str | Path) -> bool:
        # file_key() resolves the real path (slow, once per file of a scan): only needed when
        # a flagged file has the same name
        if self._keys and os.path.normcase(os.path.basename(str(path))) in self._names \
                and file_key(path) in self._keys:
            return True
        if self._legacy and _norm(path) in self._legacy:
            return True
        return bool(self._json and self._json.is_dnu(self._base, Path(path)))

    __call__ = is_dnu                                # usable as a `skip` filter

    # ── set / clear ───────────────────────────────────────────────────────────
    def mark(self, path: str | Path, reason: str = "marked in the Uploader") -> None:
        if self._flags is not None:
            self._flags.flag(str(path), reason)
            self._keys.add(file_key(path))
            self._names.add(os.path.basename(file_key(path)))
        elif self._json is not None:
            self._json.mark_dnu(self._base, Path(path))
            self._json.save()

    def unmark(self, path: str | Path) -> None:
        if self._flags is not None:
            self._flags.unflag(str(path))
            self._keys.discard(file_key(path))
            self._legacy.discard(_norm(path))
            if self._db is not None:
                from app.core.data.file_db import STATUS_PENDING
                if self._db.get_status(str(path)) == STATUS_IGNORED:
                    self._db.set_status(str(path), STATUS_PENDING)
        elif self._json is not None:
            log.warning("cannot clear a do-not-upload mark without a database: %s", path)