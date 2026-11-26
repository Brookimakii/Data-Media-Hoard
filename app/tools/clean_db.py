"""
tools/clean_db.py
-----------------
Tidy hoard.db. Run it from the project root with the app CLOSED:

    python tools/clean_db.py                 # report only: changes nothing
    python tools/clean_db.py --apply         # back the database up, then clean it
    python tools/clean_db.py --apply --drop-missing    # also forget files that are gone

What it does, in this order (each step prints how many rows it touches):

  1. junk rows      "files" whose path is not a path (e.g. a line of YAML that was read as one)
  2. same file twice  rows that spell the path differently ("download\\X\\a.jpg" vs
                    "F:\\Data Media Hoard\\download\\X\\a.jpg"): merged into one, keeping the one
                    with the most information (status, tags, hashes), see core/dedupe_db_rows.py
  3. relative paths  every remaining relative path is rewritten as an absolute one (relative to
                    the project root, which is where the app runs)
  4. do-not-upload  old Uploader marks (status "ignored") are moved to the flag the duplicate
                    finder uses, so there is only one (core/dnu.py)
  5. missing files  rows whose file no longer exists. REPORTED always, removed only with
                    --drop-missing (you may just have moved the files). Also removes their
                    thumbnails, AI scores, duplicate-index and flag rows.
                    Skipped when more than 30% look missing (a disconnected drive?) unless --force.
  6. compaction     VACUUM + ANALYZE, then an integrity check, and the size before/after.

Nothing is deleted from disk, only database rows. `--apply` first writes
hoard.backup_YYYYmmdd_HHMMSS.db next to the database (restore = copy it back).

Options:  DB_PATH (default ./hoard.db)   --base-dir DIR (for relative paths; default: the folder
          of the database)   --apply   --drop-missing   --force   --no-vacuum
"""

from __future__ import annotations

import argparse
import contextlib
import io
import ntpath
import os
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.features.duplicates import dedupe_db_rows as dd                      # noqa: E402

MISSING_LIMIT = 0.30                    # more than this share missing: probably a drive problem
# tables keyed by a file path, besides artists_media: (table, path column)
_PATH_TABLES = (("dupe_index", "path"), ("tagger_thumbs", "filepath"),
                ("ai_scores", "filepath"), ("dupe_flags", "path"))


def _tables(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _mb(path: Path) -> str:
    return f"{path.stat().st_size / 1_048_576:.1f} MB"


def _line(n: int, text: str, note: str = "") -> None:
    print(f"  {n:>7}  {text}" + (f"   ({note})" if note else ""))


def is_junk(path: str) -> bool:
    """Not a path at all: no folder separator."""
    return "\\" not in path and "/" not in path


def clean(db_path: Path, apply: bool, base_dir: str, drop_missing: bool, force: bool,
          vacuum: bool) -> int:
    print(f"Database : {db_path}  ({_mb(db_path)})")
    print(f"Base dir : {base_dir}")
    print("Mode     : " + ("APPLY (changes the database)" if apply else "REPORT ONLY (use --apply)"))

    con = sqlite3.connect(str(db_path), timeout=2)
    con.row_factory = sqlite3.Row
    try:
        con.execute("BEGIN IMMEDIATE")              # fails if the app has the database open
        con.rollback()
    except sqlite3.OperationalError as e:
        print(f"\nThe database is in use ({e}). Close the app and run this again.")
        return 2
    ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    print(f"Integrity: {ok}")
    if ok != "ok":
        print("The database is damaged: restore a backup before cleaning it.")
        return 2

    size_before = db_path.stat().st_size
    if apply:
        backup = db_path.with_name(f"{db_path.stem}.backup_{datetime.now():%Y%m%d_%H%M%S}"
                                   f"{db_path.suffix}")
        dst = sqlite3.connect(str(backup))
        with dst:
            con.backup(dst)
        dst.close()
        print(f"Backup   : {backup}  ({_mb(backup)})")

    tables = _tables(con)
    rows = con.execute("SELECT * FROM artists_media").fetchall()
    print(f"\nartists_media: {len(rows)} rows\n")

    # ── 1. junk ───────────────────────────────────────────────────────────────
    print("1. Rows that are not files")
    junk = [r for r in rows if is_junk(r["filepath"])]
    _line(len(junk), "junk rows", ", ".join(repr(r["filepath"][:40]) for r in junk[:3]))
    if apply and junk:
        with con:
            con.executemany("DELETE FROM artists_media WHERE id=?", [(r["id"],) for r in junk])
        rows = con.execute("SELECT * FROM artists_media").fetchall()

    # ── 2. same file, several spellings ───────────────────────────────────────
    print("\n2. Same file listed more than once")
    groups = dd.find_groups_by_resolved_path(rows, base_dir)
    removable = sum(len(g) - 1 for g in groups.values())
    _line(removable, f"duplicate rows in {len(groups)} groups", "merged into the richest row")
    if apply and groups:
        with contextlib.redirect_stdout(io.StringIO()):
            for key, grp in groups.items():
                dd.merge_group(con, grp, False, label=key, rewrite_path=True, base_dir=base_dir)
        con.commit()
        rows = con.execute("SELECT * FROM artists_media").fetchall()

    if not apply and groups:                          # what steps 3-5 will see after step 2
        losers = {r["id"] for g in groups.values() for r in g} - {
            dd.pick_best_row(g)["id"] for g in groups.values()}
        rows = [r for r in rows if r["id"] not in losers]

    # ── 3. relative -> absolute ───────────────────────────────────────────────
    print("\n3. Relative paths")
    rel = [r for r in rows if not ntpath.isabs(r["filepath"]) and not is_junk(r["filepath"])
           and not r["filepath"].startswith("/")]
    _line(len(rel), "rows made absolute", "relative to the base dir")
    if apply and rel:
        with con:
            for r in rel:
                new = dd._normalize_for_storage(r["filepath"], base_dir)
                con.execute("UPDATE artists_media SET filepath=? WHERE id=?", (new, r["id"]))
        rows = con.execute("SELECT * FROM artists_media").fetchall()

    # ── 4. one do-not-upload flag ─────────────────────────────────────────────
    print("\n4. Do-not-upload marks")
    old = [r for r in rows if r["upload_status"] == "ignored"]
    _line(len(old), "old Uploader marks moved to the shared flag")
    if apply and old:
        from app.core.data.dupe_flags import DupeFlags
        flags = DupeFlags(con)
        for r in old:
            flags.flag(r["filepath"], "marked in the Uploader (migrated)")
        with con:
            con.execute("UPDATE artists_media SET upload_status='pending' "
                        "WHERE upload_status='ignored'")

    # ── 5. files that are gone ────────────────────────────────────────────────
    print("\n5. Files that no longer exist")
    missing = [r["filepath"] for r in rows if not os.path.exists(r["filepath"])]
    share = len(missing) / max(1, len(rows))
    _line(len(missing), f"rows whose file is missing ({share:.0%})")
    cache_missing: dict[str, list[str]] = {}
    for table, col in _PATH_TABLES:
        if table in tables:
            paths = [r[0] for r in con.execute(f'SELECT "{col}" FROM "{table}"')]
            gone = [p for p in paths if not os.path.exists(p)]
            cache_missing[table] = gone
            _line(len(gone), f"{table} rows whose file is missing")
    if missing and not drop_missing:
        print("      -> left alone (add --drop-missing to remove them)")
    elif missing and share > MISSING_LIMIT and not force:
        print(f"      -> SKIPPED: over {MISSING_LIMIT:.0%} missing looks like a disconnected "
              "drive. Check it, or add --force.")
    elif missing and apply:
        with con:
            con.executemany("DELETE FROM artists_media WHERE filepath=?", [(p,) for p in missing])
            for table, col in _PATH_TABLES:
                if table in tables and cache_missing.get(table):
                    con.executemany(f'DELETE FROM "{table}" WHERE "{col}"=?',
                                    [(p,) for p in cache_missing[table]])
        print("      -> removed")

    # ── 6. compaction ─────────────────────────────────────────────────────────
    print("\n6. Compaction")
    if apply and vacuum:
        con.commit()
        con.execute("VACUUM")
        con.execute("ANALYZE")
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        con.close()
        print(f"  integrity: {ok}")
        print(f"  size: {size_before / 1_048_576:.1f} MB -> {_mb(db_path)}")
    else:
        con.close()
        print("  (skipped)" if apply else "  (report only)")

    if not apply:
        print("\nNothing was changed. Run again with --apply to clean.")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Clean hoard.db (see the top of this file).")
    ap.add_argument("db", nargs="?", default="hoard.db")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--base-dir")
    ap.add_argument("--drop-missing", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-vacuum", action="store_true")
    a = ap.parse_args()
    db = Path(a.db)
    if not db.exists():
        print(f"Database not found: {db}\nRun this from the project root or pass the path.")
        sys.exit(1)
    base = a.base_dir or str(db.parent.resolve())
    sys.exit(clean(db, a.apply, base, a.drop_missing, a.force, not a.no_vacuum))


if __name__ == "__main__":
    main()
