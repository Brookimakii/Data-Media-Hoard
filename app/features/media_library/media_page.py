"""
ui/media_page.py
----------------
Media Library: look at all your downloaded media and decide what may be uploaded.

    ┌ folder  [Browse] [Load]                                   N images · M selected ┐
    │ Search ...                                      Sort ▾ ▲  [↻]                    │
    │ filters (tags, site, type, date) · Group by · Do Not Upload / Duplicates / Edits  │
    ├────────────────────────────────────────┬─────────────────────────────────────────┤
    │  thumbnail grid (click, Ctrl/Shift+     │  the image in detail (wheel = zoom,     │
    │  click, Ctrl+A). Badges: red DNU,       │  drag = move); drag the bar between     │
    │  amber DUP (thrown-away copy),          │  the two to resize                      │
    │  blue EDIT (marked "It's an edit")      │                                         │
    └────────────────────────────────────────┴─────────────────────────────────────────┘
    [⊘ Flag Do Not Upload] [✔ Remove flag]

The filters, sort and grouping are the Tagger's (core.media_group / core.sort_paths).
The flag is the ONE do-not-upload flag (core.dnu): the Uploader and the Tagger leave flagged
files out, the duplicate finder sets it too. Nothing is ever deleted from disk.
Duplicates and edits are the Duplicates page's decisions (core.media_marks): DUP = a copy
thrown away in the review (not the copy kept, not an edit); EDIT = marked "It's an edit". Filters "Duplicates" / "Edits": All, Only, Hide.
Keys: arrows move, D flag, U remove the flag, Ctrl+A select all, Esc clear the selection.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
import tkinter as tk
from collections import OrderedDict
from io import BytesIO
from pathlib import Path
from tkinter import filedialog

from PIL import Image, ImageTk

from app.core.media import media_group as mg, media_marks as dm, name_search, sort_paths as sp
from app.features.tagger import tagger_data as td
from app.core.data.dnu import DoNotUpload
from app.features.duplicates.dupes_meta import View
from app.core.data.file_db import get_db
from app.features.artists.artists_page import _Button, _entry
from app.core.widgets.canvas_list import CanvasList
from app.features.duplicates.dupes_compare import _Pane
from app.core.widgets.filter_bar import FilterBar
from app.features.tagger.tagger_page import _download_base
from app.core.shell.theme import (
    ACCENT, BORDER, COLOR_FAIL, COLOR_OK, ENTRY_BG, FG, FG_DIM, FONT_BTN, FONT_SUB, PANEL, SEL_BG,
)

_UI = FONT_BTN[0]
_CELL = 164
_HEAD_H = 34
_RED = "#d9534f"
_AMBER = "#d9a441"
_BLUE = "#4f8fd9"
_POLL_MS = 120
_PHOTO_CACHE = 500
_REASON = "flagged in the Media Library"
log = logging.getLogger(__name__)

_ACTIVE: "MediaPage | None" = None
_KEYS_BOUND = False
_KEYS = (("<Left>", "left"), ("<Right>", "right"), ("<Up>", "up"), ("<Down>", "down"),
         ("<Escape>", "escape"),
         ("<Control-a>", "all"), ("<Control-A>", "all"), ("<Key-d>", "flag"),
         ("<Key-u>", "unflag"))


def _activate(page: "MediaPage") -> None:
    global _ACTIVE, _KEYS_BOUND
    _ACTIVE = page
    if not _KEYS_BOUND:
        _KEYS_BOUND = True
        for seq, name in _KEYS:
            page.bind_all(seq, lambda _e, n=name: _ACTIVE and _ACTIVE.on_key(n), add="+")


class MediaPage(tk.Frame):
    def __init__(self, parent: tk.Misc, db, db_path: str | None) -> None:
        super().__init__(parent, bg=PANEL)
        self._db, self._db_path = db, db_path
        self._base = _download_base()
        self._dnu = DoNotUpload(db, self._base)
        self._paths: list[Path] = []
        self._tags: dict[Path, list[str]] = {}
        self._flagged: set[Path] = set()
        self._meta: dict[Path, tuple[int, int]] = {}
        self._view: list[Path] = []
        self._index: dict[Path, int] = {}
        self._sel = td.Selection()
        self._per_row = 1
        self._rows: list[tuple] = []
        self._row_of: list[int] = []
        self._spans: list[tuple[str, int, int]] = []
        self._jpgs: dict[Path, bytes | None] = {}
        self._photos: "OrderedDict[Path, ImageTk.PhotoImage]" = OrderedDict()
        self._viewing: Path | None = None
        self._marks = dm.Marks()
        self._marks_q: "queue.Queue | None" = None
        self._show_job: str | None = None
        self._loading: "queue.Queue | None" = None
        self._thumbs = td.ThumbStore(db_path) if db_path else None
        self._loader = td.ThumbLoader(self._thumbs) if self._thumbs else None
        self._vview = View()
        self._sort_mode, self._sort_desc = self._load_sort()
        self._build()
        _activate(self)
        self.after(_POLL_MS, self._poll)

    # ══ Layout ════════════════════════════════════════════════════════════════
    def _build(self) -> None:
        pad = {"padx": 20}
        top = tk.Frame(self, bg=PANEL)
        top.pack(fill="x", pady=(14, 6), **pad)
        self._v_folder = tk.StringVar(value=str(self._base))
        _entry(top, self._v_folder).pack(side="left", fill="x", expand=True, ipady=4)
        _Button(top, "Browse…", self._browse).pack(side="left", padx=(8, 0))
        _Button(top, "Load", self._load, "primary").pack(side="left", padx=(8, 0))
        self._count = tk.Label(top, text="", bg=PANEL, fg=FG_DIM, font=FONT_SUB)
        self._count.pack(side="left", padx=(14, 0))

        bar = tk.Frame(self, bg=PANEL)
        bar.pack(fill="x", pady=(0, 8), **pad)
        _Button(bar, "↻", self._reload_flags).pack(side="right", padx=(8, 0))
        self._btn_dir = _Button(bar, "▼" if self._sort_desc else "▲", self._flip_sort)
        self._btn_dir.pack(side="right", padx=(6, 0))
        labels = [label for _k, label in sp.MODES_WITH_TAGS]
        self._v_sort = tk.StringVar(value=dict(sp.MODES_WITH_TAGS)[self._sort_mode])
        menu = tk.OptionMenu(bar, self._v_sort, *labels, command=lambda _v: self._on_sort())
        menu.config(bg=ENTRY_BG, fg=FG, activebackground=ACCENT, activeforeground=FG,
                    highlightthickness=0, relief="flat", font=FONT_BTN, width=13, anchor="w")
        menu.pack(side="right")
        tk.Label(bar, text="Sort", bg=PANEL, fg=FG_DIM, font=FONT_SUB).pack(side="right", padx=(8, 6))
        tk.Label(bar, text="Search", bg=PANEL, fg=FG_DIM, font=FONT_SUB).pack(side="left", padx=(10, 6))
        self._v_query = tk.StringVar()
        _entry(bar, self._v_query).pack(side="left", fill="x", expand=True, ipady=4)
        self._v_query.trace_add("write", lambda *_a: self._query_changed())
        self._fbar = FilterBar(self, self._filters_changed, with_tags=True, group=self._load_group(),
                               group_desc=self._pref("media.group_desc", "0") == "1",
                               with_marks=True)
        self._fbar.pack(fill="x", padx=20, pady=(0, 8))

        # bottom first, so the grid takes what is left
        self._status = tk.Label(self, text="Pick a folder and press Load.", bg=PANEL, fg=FG_DIM,
                                font=FONT_SUB, anchor="w")
        self._status.pack(side="bottom", fill="x", padx=20, pady=(0, 8))
        acts = tk.Frame(self, bg=PANEL)
        acts.pack(side="bottom", fill="x", padx=20, pady=(0, 6))
        self._btn_flag = _Button(acts, "⊘  Flag Do Not Upload  (D)", self._flag, "danger")
        self._btn_flag.pack(side="left")
        self._btn_unflag = _Button(acts, "✔  Remove flag  (U)", self._unflag)
        self._btn_unflag.pack(side="left", padx=(8, 0))
        _Button(acts, "Select all", self._select_all).pack(side="left", padx=(8, 0))
        self._sel_info = tk.Label(acts, text="", bg=PANEL, fg=FG_DIM, font=FONT_SUB)
        self._sel_info.pack(side="left", padx=(14, 0))

        # grid on the left, the image in detail on the right, a draggable bar between them
        self._paned = tk.PanedWindow(self, orient="horizontal", bg=PANEL, bd=0, sashwidth=8,
                                     sashrelief="flat", opaqueresize=True)
        self._paned.pack(fill="both", expand=True, padx=20, pady=(0, 6))
        left = tk.Frame(self._paned, bg=PANEL, width=1, height=1)
        left.pack_propagate(False)
        self._viewer = tk.Frame(self._paned, bg=PANEL, width=1, height=1)
        self._viewer.pack_propagate(False)
        self._paned.add(left, stretch="always", minsize=260)
        self._paned.add(self._viewer, stretch="always", minsize=240)
        self._grid = CanvasList(left, _CELL, self._draw_row, self._grid_click, lambda _r, _x: None, PANEL)
        self._grid.pack(fill="both", expand=True)
        self._grid.canvas.bind("<Configure>", lambda _e: self._on_resize(), add="+")
        self._grid.canvas.bind("<Button-1>", lambda _e: self._grid.canvas.focus_set(), add="+")
        self._build_viewer()
        self.bind("<Map>", lambda _e: self.after(60, self._first_split), add="+")

    def _first_split(self) -> None:
        """Start with the detail view taking about 45 % of the width (once)."""
        if getattr(self, "_split_done", False) or self._paned.winfo_width() < 400:
            return
        self._split_done = True
        try:
            self._paned.sash_place(0, int(self._paned.winfo_width() * 0.55), 0)
        except tk.TclError:
            pass

    def _build_viewer(self) -> None:
        head = tk.Frame(self._viewer, bg=PANEL)
        head.pack(fill="x", pady=(0, 4))
        self._btn_vunflag = _Button(head, "✔ Remove flag", self._unflag)
        self._btn_vunflag.pack(side="right")
        self._btn_vflag = _Button(head, "⊘ Flag DNU", self._flag, "danger")
        self._btn_vflag.pack(side="right", padx=(0, 6))
        _Button(head, "Fit", lambda: self._vview.reset()).pack(side="right", padx=(0, 10))
        self._v_name = tk.Label(head, text="Click an image to see it here.", bg=PANEL, fg=FG,
                                font=FONT_SUB, anchor="w")
        self._v_name.pack(side="left", fill="x", expand=True)
        self._v_flag = tk.Label(self._viewer, text="", bg=PANEL, fg=_RED, font=(_UI, 10, "bold"),
                                anchor="w", justify="left")
        self._v_flag.pack(fill="x")
        self._v_flag.bind("<Configure>", lambda e: self._v_flag.config(wraplength=e.width))
        self._build_stats()
        self._pane = _Pane(self._viewer, self._vview, lambda pane: pane.request_redraw())
        self._pane.pack(fill="both", expand=True)

    def _build_stats(self) -> None:
        """Counts under the image: Do Not Upload / Duplicates / Edits for the whole library,
        what the filters show, and what is selected."""
        box = tk.Frame(self._viewer, bg=ENTRY_BG)
        box.pack(side="bottom", fill="x", pady=(6, 0))
        self._stat: dict[tuple[str, str], tk.Label] = {}
        heads = ("", "Library", "Shown", "Selected")
        rows = (("dnu", "⊘ Do Not Upload", _RED), ("dup", "Duplicates", _AMBER),
                ("edit", "Edits", _BLUE))
        for c, h in enumerate(heads):
            tk.Label(box, text=h, bg=ENTRY_BG, fg=FG_DIM, font=(_UI, 9)).grid(
                row=0, column=c, sticky="e" if c else "w", padx=(10, 10), pady=(4, 0))
        for r, (key, label, color) in enumerate(rows, start=1):
            tk.Label(box, text=label, bg=ENTRY_BG, fg=color, font=(_UI, 10, "bold")).grid(
                row=r, column=0, sticky="w", padx=(10, 10), pady=(0, 3 if r == len(rows) else 0))
            for c, col in enumerate(("lib", "view", "sel"), start=1):
                lab = tk.Label(box, text="–", bg=ENTRY_BG, fg=FG, font=(_UI, 10))
                lab.grid(row=r, column=c, sticky="e", padx=(10, 10),
                         pady=(0, 3 if r == len(rows) else 0))
                self._stat[(key, col)] = lab
        box.grid_columnconfigure(0, weight=1)

    def _update_stats(self) -> None:
        def counts(paths) -> tuple[int, int, int]:
            f = d = e = 0
            for p in paths:
                f += p in self._flagged
                d += p in self._marks.dupes
                e += p in self._marks.edits
            return f, d, e
        loaded = self._paths
        sel = self._selected_paths()
        for col, paths in (("lib", loaded), ("view", self._view), ("sel", sel)):
            shown = counts(paths) if (paths or col != "sel") else None
            for k, key in enumerate(("dnu", "dup", "edit")):
                self._stat[(key, col)].config(text=str(shown[k]) if shown else "–")

    # ══ Keys ══════════════════════════════════════════════════════════════════
    def _typing(self) -> bool:
        return isinstance(self.focus_get(), (tk.Entry, tk.Text))

    def on_key(self, name: str) -> None:
        if not self.winfo_ismapped() or self._typing():
            return
        if name == "all":
            self._select_all()
        elif name == "flag":
            self._flag()
        elif name == "unflag":
            self._unflag()
        elif name == "escape":
            self._changed_cells(self._sel.clear())
        elif name in ("left", "right", "up", "down"):
            self._arrow(name)

    def _arrow(self, name: str) -> None:
        if not self._view:
            return
        step = {"left": -1, "right": 1, "up": -1, "down": 1}[name]
        cur = self._sel.ordered()[-1] if len(self._sel) else (0 if step > 0 else len(self._view) - 1)
        if len(self._sel) and name in ("up", "down"):
            nxt = self._vertical(cur, step)
        else:
            nxt = max(0, min(len(self._view) - 1, cur + step if len(self._sel) else cur))
        self._changed_cells(self._sel.click(nxt))
        self._grid.see(self._row_of[nxt])

    def _vertical(self, i: int, d: int) -> int:
        row = self._row_of[i]
        col = i - self._rows[row][1]
        r = row + d
        while 0 <= r < len(self._rows) and self._rows[r][0] == "head":
            r += d
        if not 0 <= r < len(self._rows):
            return i
        _k, first, n = self._rows[r]
        return first + min(col, n - 1)

    # ══ Loading ═══════════════════════════════════════════════════════════════
    def _say(self, text: str, error: bool = False) -> None:
        self._status.config(text=text, fg=COLOR_FAIL if error else FG_DIM)

    def _browse(self) -> None:
        d = filedialog.askdirectory(initialdir=self._v_folder.get() or str(self._base))
        if d:
            self._v_folder.set(d)

    def _load(self) -> None:
        if self._loading is not None:
            return
        folder = Path(self._v_folder.get().strip() or str(self._base))
        if not folder.is_dir():
            self._say(f"Folder not found: {folder}", error=True)
            return
        self._say("Reading the folder…")
        self._loading = queue.Queue()
        out = self._loading

        def work() -> None:
            try:
                paths = td.scan_folder(folder)                  # flagged files are KEPT here
                dnu = DoNotUpload(self._db, self._base)
                flagged = {p for p in paths if dnu.is_dnu(p)}
                meta = sp.file_meta(paths) if sp.needs_meta(self._sort_mode) else {}
                out.put((paths, td.load_tags(self._db, self._base, paths), flagged, meta, None, dnu))
            except Exception as e:                              # noqa: BLE001
                out.put(([], {}, set(), {}, str(e), None))
        threading.Thread(target=work, name="media-load", daemon=True).start()

    def _loaded(self, paths, tags, flagged, meta, error, dnu) -> None:
        self._loading = None
        if error:
            self._say(f"Could not read the folder: {error}", error=True)
            return
        self._dnu = dnu
        self._paths, self._tags, self._flagged, self._meta = paths, tags, flagged, dict(meta)
        self._sel.clear()
        self._fbar.set_sites(mg.sites_in(paths))
        self._apply_filter(reset=True)
        self._marks = dm.Marks()
        self._say(f"{len(paths)} file(s) loaded, {len(flagged)} flagged do-not-upload. "
                  "Reading duplicates and edits…" if paths else "No images in that folder.")
        if paths:
            self._start_marks(paths)

    def _start_marks(self, paths: list[Path]) -> None:
        """Read what the Duplicates page decided (a thread). The badges and filters appear when
        it is done."""
        import sqlite3
        out = self._marks_q = queue.Queue()
        db_path = self._db_path

        def work() -> None:
            try:
                conn = sqlite3.connect(db_path, timeout=10) if db_path else self._db.connection
                try:
                    out.put((out, dm.analyse(conn, paths), None))
                finally:
                    if db_path:
                        conn.close()
            except Exception as e:                              # noqa: BLE001
                out.put((out, dm.Marks(), str(e)))
        threading.Thread(target=work, name="media-marks", daemon=True).start()

    def _marks_done(self, marks: "dm.Marks", error: str | None) -> None:
        self._marks_q = None
        self._marks = marks
        self._apply_filter()
        self._update_viewer_flag()
        if error:
            self._say(f"Duplicates and edits could not be checked: {error}", error=True)
            return
        note = ""
        self._say(f"{len(self._paths)} file(s): {len(self._flagged)} flagged do-not-upload, "
                  f"{len(marks.dupes)} duplicates, {len(marks.edits)} edits.{note}")

    def _reload_flags(self) -> None:
        """Read the flags again (the duplicate finder or the Uploader may have set some)."""
        self._dnu = DoNotUpload(self._db, self._base)
        self._flagged = {p for p in self._paths if self._dnu.is_dnu(p)}
        self._apply_filter()
        self._say(f"{len(self._flagged)} flagged do-not-upload.")

    # ══ Filter, sort, group ═══════════════════════════════════════════════════
    def _query_changed(self) -> None:
        if getattr(self, "_q_job", None):
            self.after_cancel(self._q_job)
        self._q_job = self.after(250, lambda: self._apply_filter(reset=True))

    def _pref(self, key: str, default: str) -> str:
        try:
            from app.core.data.dupe_flags import DupeFlags
            return DupeFlags(self._db.connection).get_pref(key, default)
        except Exception:                                       # noqa: BLE001
            return default

    def _set_pref(self, key: str, value: str) -> None:
        try:
            from app.core.data.dupe_flags import DupeFlags
            DupeFlags(self._db.connection).set_pref(key, value)
        except Exception as e:                                  # noqa: BLE001
            log.debug("media: %s not saved: %s", key, e)

    def _load_group(self) -> str:
        g = self._pref("media.group", mg.NONE)
        return g if g in dict(mg.GROUPS) else mg.NONE

    def _filters_changed(self) -> None:
        self._set_pref("media.group", self._fbar.group)
        self._set_pref("media.group_desc", "1" if self._fbar.group_desc else "0")
        self._apply_filter(reset=True)

    def _load_sort(self) -> tuple[str, bool]:
        mode, _, desc = self._pref("media.sort", "name|0").partition("|")
        return (mode if mode in dict(sp.MODES_WITH_TAGS) else sp.NAME), desc == "1"

    def _on_sort(self) -> None:
        by_label = {label: key for key, label in sp.MODES_WITH_TAGS}
        self._sort_mode = by_label.get(self._v_sort.get(), sp.NAME)
        self._set_pref("media.sort", f"{self._sort_mode}|{int(self._sort_desc)}")
        self._apply_filter(reset=True)

    def _flip_sort(self) -> None:
        self._sort_desc = not self._sort_desc
        self._btn_dir.config(text="▼" if self._sort_desc else "▲")
        self._set_pref("media.sort", f"{self._sort_mode}|{int(self._sort_desc)}")
        self._apply_filter(reset=True)

    def _mtime(self, p: Path) -> float | None:
        ns = self._meta.get(p, (0, 0))[0]
        return ns / 1e9 if ns else None

    def _sorted(self, paths: list[Path]) -> list[Path]:
        if sp.needs_meta(self._sort_mode):
            missing = [p for p in paths if p not in self._meta]
            if missing:
                self._meta.update(sp.file_meta(missing))
        return sp.sort_paths(paths, self._sort_mode, self._sort_desc, self._meta,
                             lambda p: len(self._tags.get(p, [])))

    def _apply_filter(self, reset: bool = False) -> None:
        dnu_mode = self._fbar.dnu
        tag_text, name_text = name_search.split_tagger_query(self._v_query.get())
        inc, exc = td.parse_query(tag_text)
        n_inc, n_exc = name_search.parse(name_text)
        keep: list[Path] = []
        dup_mode, edit_mode = self._fbar.marks
        for p in self._paths:
            flagged = p in self._flagged
            if (dnu_mode == dm.ONLY and not flagged) or (dnu_mode == dm.HIDE and flagged):
                continue
            if not dm.keep(p, self._marks, dup_mode, edit_mode):
                continue
            tags = self._tags.get(p, [])
            if inc or exc:
                full = str(p)
                if not all(td.matches(tags, [w], []) or name_search.matches(full, [w], [])
                           for w in inc):
                    continue
                if any(td.matches(tags, [], [w]) is False or not name_search.matches(full, [], [w])
                       for w in exc):
                    continue
            if (n_inc or n_exc) and not name_search.matches(str(p), n_inc, n_exc):
                continue
            keep.append(p)
        flt, group = self._fbar.filters, self._fbar.group
        if flt.needs_date or group in mg.NEEDS_DATE:
            missing = [p for p in keep if p not in self._meta]
            if missing:
                self._meta.update(sp.file_meta(missing))
        if flt.active:
            now = time.time()
            keep = [p for p in keep
                    if mg.keep(p, flt, len(self._tags.get(p, [])) if flt.tags != mg.ANY else None,
                               self._mtime(p), now)]
        groups = mg.arrange(self._sorted(keep), group, self._fbar.group_desc, self._mtime, self._base)
        keep = [p for _label, ps in groups for p in ps]
        self._spans = []
        if group != mg.NONE:
            at = 0
            for label, ps in groups:
                self._spans.append((label, at, at + len(ps)))
                at += len(ps)
        selected = {self._view[i] for i in self._sel.items if i < len(self._view)}
        self._view = keep
        self._index = {p: i for i, p in enumerate(keep)}
        self._sel.clear()
        for p in selected:
            if p in self._index:
                self._sel.items.add(self._index[p])
        self._relayout(reset)
        self._update_count()

    # ══ Grid ══════════════════════════════════════════════════════════════════
    def _relayout(self, reset: bool = False) -> None:
        width = max(self._grid.canvas.winfo_width(), _CELL)
        self._per_row = max(1, (width - 8) // _CELL)
        self._rows = []
        self._row_of = [0] * len(self._view)
        for label, a, b in (self._spans or [("", 0, len(self._view))]):
            if self._spans:
                self._rows.append(("head", label, b - a))
            i = a
            while i < b:
                n = min(self._per_row, b - i)
                for k in range(n):
                    self._row_of[i + k] = len(self._rows)
                self._rows.append(("cells", i, n))
                i += n
        heights = [_HEAD_H if r[0] == "head" else _CELL for r in self._rows]
        self._grid.set_count(len(self._rows), reset=reset, heights=heights if self._spans else None)

    def _on_resize(self) -> None:
        width = max(self._grid.canvas.winfo_width(), _CELL)
        if max(1, (width - 8) // _CELL) != self._per_row:
            self._relayout()

    def _photo(self, path: Path):
        ph = self._photos.get(path)
        if ph is not None:
            self._photos.move_to_end(path)
            return ph
        jpg = self._jpgs.get(path)
        if jpg:
            try:
                with Image.open(BytesIO(jpg)) as im:
                    ph = ImageTk.PhotoImage(im.copy())
            except Exception:                                   # noqa: BLE001
                self._jpgs[path] = None
                return None
            self._photos[path] = ph
            while len(self._photos) > _PHOTO_CACHE:
                self._photos.popitem(last=False)
            return ph
        if path not in self._jpgs and self._loader is not None:
            self._loader.request(path)
        return None

    def _draw_row(self, c: tk.Canvas, row: int, y: int, width: int, tag: str) -> None:
        if row >= len(self._rows):
            return
        kind, first, count = self._rows[row]
        if kind == "head":
            c.create_rectangle(0, y + 4, max(width, 1), y + _HEAD_H - 2, fill=ENTRY_BG, outline="",
                               tags=(tag,))
            c.create_text(14, y + _HEAD_H // 2 + 1, text=first, anchor="w", fill=FG,
                          font=(_UI, 11, "bold"), tags=(tag,))
            c.create_text(max(width, 1) - 14, y + _HEAD_H // 2 + 1, text=f"{count} · click to select",
                          anchor="e", fill=FG_DIM, font=(_UI, 9), tags=(tag,))
            return
        for col in range(count):
            i = first + col
            path = self._view[i]
            x = 4 + col * _CELL
            on, flagged = i in self._sel, path in self._flagged
            c.create_rectangle(x + 2, y + 2, x + _CELL - 2, y + _CELL - 2,
                               fill=SEL_BG if on else ENTRY_BG,
                               outline=ACCENT if on else (_RED if flagged else BORDER),
                               width=3 if on else (2 if flagged else 1), tags=(tag,))
            ph = self._photo(path)
            cx, cy = x + _CELL // 2, y + _CELL // 2 - 6
            if ph is not None:
                c.create_image(cx, cy, image=ph, tags=(tag,))
            else:
                c.create_text(cx, cy, text="…" if path not in self._jpgs else "?", fill=FG_DIM,
                              font=(_UI, 16), tags=(tag,))
            c.create_text(x + 10, y + _CELL - 12, text=path.name[:22], fill=FG_DIM, anchor="w",
                          font=(_UI, 8), tags=(tag,))
            bx = x + 6
            for text, color in self._badges(path):
                w = 12 + 7 * len(text)
                c.create_rectangle(bx, y + 6, bx + w, y + 24, fill=color, outline="", tags=(tag,))
                c.create_text(bx + w // 2, y + 15, text=text, fill="#ffffff", font=(_UI, 9, "bold"),
                              tags=(tag,))
                bx += w + 4

    def _item_at(self, row: int, x: int) -> int | None:
        if not 0 <= row < len(self._rows) or self._rows[row][0] != "cells":
            return None
        _k, first, count = self._rows[row]
        col = (x - 4) // _CELL
        return first + col if 0 <= col < count else None

    def _grid_click(self, row: int, x: int) -> None:
        if 0 <= row < len(self._rows) and self._rows[row][0] == "head":
            label = self._rows[row][1]
            span = next(((a, b) for lbl, a, b in self._spans if lbl == label), None)
            if span and span[1] > span[0]:
                self._changed_cells(self._sel.click(span[0]) | self._sel.click(span[1] - 1, shift=True))
            return
        i = self._item_at(row, x)
        if i is None:
            return
        state = self._grid.last_state
        self._changed_cells(self._sel.click(i, ctrl=bool(state & 0x4), shift=bool(state & 0x1)))

    def _select_all(self) -> None:
        self._changed_cells(self._sel.select_all(len(self._view)))

    def _changed_cells(self, idxs: set[int]) -> None:
        for r in {self._row_of[i] for i in idxs if i < len(self._row_of)}:
            self._grid.redraw_row(r)
        self._update_count()
        self._schedule_show()

    def _selected_paths(self) -> list[Path]:
        return [self._view[i] for i in self._sel.ordered() if i < len(self._view)]

    def _update_count(self) -> None:
        n, m = len(self._view), len(self._sel)
        flagged = sum(1 for p in self._view if p in self._flagged)
        self._count.config(text=(f"{n} images · {flagged} flagged" + (f" · {m} selected" if m else ""))
                           if self._paths else "")
        self._update_stats()

    # ══ Flags ═════════════════════════════════════════════════════════════════
    def _targets(self) -> list[Path]:
        return self._selected_paths()

    def _flag(self) -> None:
        self._set_flag(True)

    def _unflag(self) -> None:
        self._set_flag(False)

    def _set_flag(self, on: bool) -> None:
        paths = [p for p in self._targets() if (p in self._flagged) != on]
        if not self._targets():
            self._say("Select one or more images first.")
            return
        if not paths:
            self._say("Already " + ("flagged." if on else "without a flag."))
            return
        try:
            for p in paths:
                if on:
                    self._dnu.mark(p, _REASON)
                    self._flagged.add(p)
                else:
                    self._dnu.unmark(p)
                    self._flagged.discard(p)
        except Exception as e:                                  # noqa: BLE001
            log.exception("media: flag failed")
            self._say(f"Could not change the flag: {e}", error=True)
            return
        self._say((f"{len(paths)} image(s) flagged do-not-upload; the Uploader will leave them out."
                   if on else f"Flag removed from {len(paths)} image(s)."))
        if self._fbar.dnu == dm.ANY and self._fbar.marks == (dm.ANY, dm.ANY):
            for p in paths:
                i = self._index.get(p)
                if i is not None:
                    self._grid.redraw_row(self._row_of[i])
            self._update_count()
        else:                                    # the image may now belong to the other list
            self._apply_filter()
        self._update_viewer_flag()

    # ══ Detail view (next to the grid) ════════════════════════════════════════
    def _schedule_show(self) -> None:
        """Show the last selected image on the right (a moment after the last click)."""
        if self._show_job:
            self.after_cancel(self._show_job)
        self._show_job = self.after(60, self._show_current)

    def _show_current(self) -> None:
        self._show_job = None
        sel = self._selected_paths()
        a = self._view[self._sel.anchor] if self._sel.anchor is not None \
            and self._sel.anchor in self._sel and self._sel.anchor < len(self._view) else None
        path = a or (sel[-1] if sel else None)
        if path != self._viewing:
            self._viewing = path
            self._vview.reset()
            if path is not None:
                self._pane.show(str(path))
        self._update_viewer_flag()

    def _badges(self, path: Path) -> list[tuple[str, str]]:
        out = []
        if path in self._flagged:
            out.append(("DNU", _RED))
        if path in self._marks.dupes:
            out.append(("DUP", _AMBER))
        if path in self._marks.edits:
            out.append(("EDIT", _BLUE))
        return out

    def _update_viewer_flag(self) -> None:
        p = self._viewing
        if p is None:
            self._v_name.config(text="Click an image to see it here.")
            self._v_flag.config(text="")
            return
        n = len(self._sel)
        pos = self._index.get(p, -1) + 1
        self._v_name.config(text=f"{p.name}   ·   {pos} / {len(self._view)}"
                                 + (f"   ({n} selected)" if n > 1 else ""))
        lines = []
        if p in self._flagged:
            lines.append("⊘ DO NOT UPLOAD")
        if p in self._marks.dupes:
            lines.append(f"Duplicate thrown away in the review: {self._marks.dupes[p]}")
        if p in self._marks.edits:
            lines.append("Marked as an edit in the duplicate review.")
        self._v_flag.config(text="   ·   ".join(lines))

    # ══ Polling ═══════════════════════════════════════════════════════════════
    def _poll(self) -> None:
        if not self.winfo_exists():
            return
        if self._loading is not None:
            try:
                self._loaded(*self._loading.get_nowait())
            except queue.Empty:
                pass
        if self._marks_q is not None:
            try:
                q, marks, err = self._marks_q.get_nowait()
                if q is self._marks_q:
                    self._marks_done(marks, err)
            except queue.Empty:
                pass
        if self._loader is not None:
            for path, jpg in self._loader.poll():
                self._jpgs[path] = jpg
                i = self._index.get(path)
                if i is not None:
                    self._grid.redraw_row(self._row_of[i])
        self.after(_POLL_MS, self._poll)


def build_media_library(parent: tk.Frame) -> None:
    db = get_db()
    if db is None:
        tk.Label(parent, text="Database not available.", bg=PANEL, fg=COLOR_FAIL).pack(pady=40)
        return
    path = str(getattr(db, "_path", "")) or None
    MediaPage(parent, db, path).pack(fill="both", expand=True)