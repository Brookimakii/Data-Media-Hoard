"""
core/dupe_flags.py
------------------
What the user decided during duplicate review, kept in hoard.db:

  dupe_flags    files flagged "do not upload" (+ the reason, e.g. "lower resolution")
  dupe_ignored  pairs the user marked "not duplicates" (never grouped again)
  dupe_sources  source URLs of discarded duplicates, attached to the file that was kept

Nothing is ever deleted from disk. The Uploader asks `is_flagged(path)`.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path

from app.features.duplicates.dupes import file_key


log = logging.getLogger(__name__)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


class DupeFlags:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._db = conn
        with self._db:
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS dupe_flags (
                    key TEXT PRIMARY KEY, path TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '', flagged_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS dupe_ignored (
                    a TEXT NOT NULL, b TEXT NOT NULL, ignored_at TEXT NOT NULL,
                    PRIMARY KEY (a, b));
                CREATE TABLE IF NOT EXISTS dupe_prefs (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS dupe_sources (
                    kept_key TEXT NOT NULL, source TEXT NOT NULL,
                    from_path TEXT NOT NULL DEFAULT '', added_at TEXT NOT NULL,
                    PRIMARY KEY (kept_key, source));
            """)

    # ── do not upload ─────────────────────────────────────────────────────────
    def flag(self, path: str, reason: str = "") -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO dupe_flags VALUES (?,?,?,?)",
                             (file_key(path), str(path), reason, _now()))

    def unflag(self, path: str) -> None:
        with self._db:
            self._db.execute("DELETE FROM dupe_flags WHERE key=?", (file_key(path),))

    def is_flagged(self, path: str) -> bool:
        return self._db.execute("SELECT 1 FROM dupe_flags WHERE key=?",
                                (file_key(path),)).fetchone() is not None

    def reason(self, path: str) -> str:
        r = self._db.execute("SELECT reason FROM dupe_flags WHERE key=?",
                             (file_key(path),)).fetchone()
        return r[0] if r else ""

    def flagged_keys(self) -> set[str]:
        return {r[0] for r in self._db.execute("SELECT key FROM dupe_flags")}

    # ── sources of discarded files ────────────────────────────────────────────
    # When a duplicate is thrown away, where it came from is not lost: its source URL
    # is attached to the file that was kept, and the Uploader adds it to that file's
    # sources.
    def add_source(self, kept_path: str, source: str, from_path: str = "") -> bool:
        """Attach `source` to the kept file. True if it was new."""
        key = file_key(kept_path)
        if self._db.execute("SELECT 1 FROM dupe_sources WHERE kept_key=? AND source=?",
                            (key, source)).fetchone():
            return False
        with self._db:
            self._db.execute("INSERT INTO dupe_sources VALUES (?,?,?,?)",
                             (key, source, str(from_path), _now()))
        return True

    def remove_source(self, kept_path: str, source: str) -> None:
        with self._db:
            self._db.execute("DELETE FROM dupe_sources WHERE kept_key=? AND source=?",
                             (file_key(kept_path), source))

    def sources_for(self, path: str) -> list[str]:
        """Sources of the discarded duplicates of this (kept) file, oldest first.
        Older versions stored the artist's page; that is replaced by the discarded image's own
        post when it can be told, and dropped otherwise."""
        rows = self._db.execute(
            "SELECT source, from_path FROM dupe_sources WHERE kept_key=? ORDER BY rowid",
            (file_key(path),)).fetchall()
        pages = self._artist_pages() if rows else set()
        out: list[str] = []
        for src, from_path in rows:
            if src.rstrip("/") in pages:
                src = self.own_source(from_path) if from_path else ""
            if src and src not in out:
                out.append(src)
        return out

    def _record_of(self, path: str) -> tuple[str, str]:
        """(site, artist page) of a downloaded file, from the download record."""
        try:
            rows = self._db.execute(
                "SELECT filepath, site, source_url FROM artists_media WHERE filepath=? OR filename=?",
                (str(path), Path(path).name)).fetchall()
        except sqlite3.Error:
            return "", ""
        key = file_key(path)
        for fp, site, url in rows:
            if str(fp) == str(path) or file_key(fp) == key:
                return str(site or ""), str(url or "")
        return (str(rows[0][1] or ""), str(rows[0][2] or "")) if rows else ("", "")

    def own_source(self, path: str) -> str:
        """The address of the image's own post (never the artist's page): its gallery-dl
        sidecar, else the post id read from the file name (core/post_url.py)."""
        try:
            from app.features.uploader.upload_data import derive_source_url
            url = derive_source_url(Path(path), None)
            if url:
                return url
        except Exception as e:                               # never block the review on this
            log.debug("own_source: sidecar lookup failed for %s: %s", path, e)
        from app.core.data.post_url import post_url, site_of
        site, page = self._record_of(path)
        return post_url(site or site_of(path), Path(path).name, page)

    def _artist_pages(self) -> set[str]:
        try:
            return {str(r[0]).rstrip("/") for r in self._db.execute(
                "SELECT DISTINCT source_url FROM artists_media "
                "WHERE source_url IS NOT NULL AND source_url != ''")}
        except sqlite3.Error:
            return set()

    def discard_sources(self, path: str) -> list[str]:
        """Everything worth remembering when `path` is thrown away: its own source plus the
        sources it had already collected from earlier discards (they move on to the new keeper)."""
        out = []
        own = self.own_source(path)
        if own:
            out.append(own)
        out += [s for s in self.sources_for(path) if s not in out]
        return out

    # ── not duplicates ────────────────────────────────────────────────────────
    @staticmethod
    def _pair(a: str, b: str) -> tuple[str, str]:
        ka, kb = file_key(a), file_key(b)
        return (ka, kb) if ka <= kb else (kb, ka)

    def ignore_pair(self, a: str, b: str) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO dupe_ignored VALUES (?,?,?)",
                             (*self._pair(a, b), _now()))

    def unignore_pair(self, a: str, b: str) -> None:
        with self._db:
            self._db.execute("DELETE FROM dupe_ignored WHERE a=? AND b=?", self._pair(a, b))

    def ignored_pairs(self) -> set[tuple[str, str]]:
        return {(r[0], r[1]) for r in self._db.execute("SELECT a,b FROM dupe_ignored")}

    # ── small preferences (last scanned folder, similarity) ───────────────────
    def get_pref(self, key: str, default: str = "") -> str:
        r = self._db.execute("SELECT value FROM dupe_prefs WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def set_pref(self, key: str, value: str) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO dupe_prefs VALUES (?,?)", (key, value))