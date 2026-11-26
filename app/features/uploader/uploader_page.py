"""
ui/uploader_page.py
-------------------
The Uploader: send your tagged media to the booru, one image at a time.

    ⟳ Load queue    12 image(s) pending                         uploaded 3 · skipped 1 …
    ┌────────────┐  TAGS (from the .txt sidecar)
    │  preview   │  CHARACTER TAGS        COPYRIGHT TAGS
    │            │  RATING  ○ Safe ○ Questionable ○ Explicit
    └────────────┘  SOURCES (one url per line)      DESCRIPTION
    last line of the log ........................................ no output for 12 s
    Queue            ███████░░░░░░░░░░░░░░░░░░░░░░░░░░   4 / 12 images
    Current upload   ░░░░░░░░ (busy while sending) ░░░░░   sending…  3 s
    ⬆ Upload   Skip   Do Not Upload                               ☰ Queue   📋 Logs

Nothing scrolls. The server, login and scan folder are in the header's ⚙ (see
ui/uploader_settings_ui.py). ☰ Queue shows the state of every image of the queue (pending,
uploading, uploaded, skipped, do not upload, failed); 📋 Logs the output of the session.
What each state means is in core/upload_progress.py.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog
from datetime import datetime
from pathlib import Path
from tkinter import ttk

from app.core.media import media_group as mg
from app.core.media import name_search
from app.core.media import sort_paths as sp
from app.features.downloader import downloader_settings as ds
from app.features.uploader import uploader_settings as us
from app.features.tags.booru_settings import load_settings
from app.core.data.catalogue import load_config
from app.features.downloader.download_progress import Bar
from app.core.data.dnu import DoNotUpload
from app.core.data.dupe_flags import DupeFlags
from app.core.data.file_db import get_db
from app.features.uploader.upload import RATING_OPTIONS, rating_label_to_code, upload_image
from app.features.uploader.upload_data import (
    UploadedDNU, _description_from_sidecar, derive_source_url, expected_tag_path,
    fetch_description, find_tag_file, load_character_tags, load_copyright_tags,
    TagFileIndex, read_tag_file, scan_upload_folder,
)
from app.features.uploader.upload_progress import (
    DNU, FAILED, PENDING, SKIPPED, UPLOADED, UPLOADING, UploadQueue,
)
from app.core.widgets.filter_bar import FilterBar
from app.core.shell.placement import center_over
from app.features.artists.artists_page import _Button
from app.features.downloader.downloader_page import _BarRow
from app.core.widgets.sources_panel import SourcesPanel
from app.core.shell.theme import (
    ACCENT, ACCENT2, BORDER, COLOR_FAIL, COLOR_OK, COLOR_RUNNING, ENTRY_BG, FG, FG_DIM,
    FONT_BODY, FONT_BOLD, FONT_BTN, FONT_MONO, FONT_TAGS, PANEL,
)
from ui.uploader_tab import TagPicker

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
_UI = FONT_BTN[0]
_POLL_MS = 150
_QUIET_S = 10                       # seconds of silence before "no output for…" shows
_LOG_MAX_LINES = 5000
_PREVIEW = 320


class _Registry:
    """The uploaded / do-not-upload registry, always keyed on the download folder.

    scan_upload_folder asks about files relative to the folder it scans, while uploads are
    recorded relative to the download folder; scanning a sub-folder would then miss the
    records. This adapter makes both use the download folder.
    """

    def __init__(self, reg, base: Path, dnu: DoNotUpload) -> None:
        self._r, self._base, self._dnu = reg, base, dnu

    def is_uploaded(self, _folder: Path, f: Path) -> bool:
        return self._r.is_uploaded(self._base, f)

    def is_dnu(self, _folder: Path, f: Path) -> bool:
        return self._dnu.is_dnu(f)


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def _label(parent: tk.Misc, text: str) -> tk.Label:
    return tk.Label(parent, text=text, bg=PANEL, fg=ACCENT2, font=FONT_BOLD, anchor="w")


def _text(parent: tk.Misc, height: int, font=FONT_MONO, wrap: str = "word") -> tk.Text:
    border = tk.Frame(parent, bg=BORDER, padx=1, pady=1)
    t = tk.Text(border, bg=ENTRY_BG, fg=FG, insertbackground=ACCENT, relief="flat", font=font,
                height=height, wrap=wrap, highlightthickness=0)
    t.pack(fill="both", expand=True, padx=4, pady=3)
    t.border = border                                   # type: ignore[attr-defined]
    return t


class UploaderPage(tk.Frame):
    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, bg=PANEL)
        self._queue = UploadQueue()
        self._all: list[Path] = []              # every pending image of the loaded queue
        self._files: list[Path] = []            # ...narrowed by the search box: what the wizard walks
        self._q_job = None
        self._idx = 0
        self._base: Path | None = None
        self._reg = None
        self._dnu: DoNotUpload | None = None
        self._chars = None
        self._copys = None
        self._current: Path | None = None
        self._meta: dict[Path, tuple[int, int]] = {}      # (mtime, size) for the date / size sorts
        self._sort_mode, self._sort_desc = self._load_sort()
        self._groups: dict[Path, str] = {}                # image -> its group label (when grouping)
        self._tagged: dict[Path, bool] = {}               # has a real tag file? (for the Tags filter)
        self._tag_index: TagFileIndex | None = None       # every tag file, listed once
        self._photo = None
        self._busy = False                      # an upload is in flight
        self._sent_at = 0.0
        self._results: queue.Queue = queue.Queue()
        self._last_line = ""
        self._last_at = 0.0
        self._stats = {UPLOADED: 0, SKIPPED: 0, DNU: 0, FAILED: 0}

        self._build_top()
        self._fbar = FilterBar(self, self._filters_changed, with_tags=True, group=self._load_group(),
                               group_desc=self._load_group_desc())
        self._build_folder()
        self._build_wizard()
        self._build_bottom()
        self._build_log_window()
        self._layout()
        self._clear_wizard()
        self._refresh()
        self.after(_POLL_MS, self._tick)

    # ══ build ═════════════════════════════════════════════════════════════════
    def _build_top(self) -> None:
        self._top = tk.Frame(self, bg=PANEL)
        self._v_scan = tk.StringVar(value=us.load().scan_dir)
        _Button(self._top, "⟳  Load queue", self._load_queue, "primary").pack(side="left")
        tk.Label(self._top, text="Sort", bg=PANEL, fg=FG_DIM, font=FONT_MONO).pack(side="left", padx=(16, 6))
        self._v_sort = tk.StringVar(value=dict(sp.MODES)[self._sort_mode])
        menu = tk.OptionMenu(self._top, self._v_sort, *[label for _k, label in sp.MODES],
                             command=lambda _v: self._on_sort())
        menu.config(bg=ENTRY_BG, fg=FG, activebackground=ACCENT, activeforeground=FG,
                    highlightthickness=0, relief="flat", font=FONT_MONO, width=13, anchor="w")
        menu.pack(side="left")
        self._btn_dir = _Button(self._top, "▼" if self._sort_desc else "▲", self._flip_sort)
        self._btn_dir.pack(side="left", padx=(6, 0))
        self._queue_lbl = tk.Label(self._top, text="No queue loaded.", bg=PANEL, fg=FG_DIM,
                                   font=FONT_MONO)
        self._queue_lbl.pack(side="left", padx=14)
        self._counts = tk.Label(self._top, text="", bg=PANEL, fg=FG_DIM, font=FONT_MONO)
        self._counts.pack(side="right")
        self._v_search = tk.StringVar()
        sbox = tk.Frame(self._top, bg=PANEL)
        sbox.pack(side="right", padx=(0, 16))
        tk.Label(sbox, text="Search name", bg=PANEL, fg=FG_DIM, font=FONT_MONO).pack(side="left")
        ent = tk.Entry(sbox, textvariable=self._v_search, width=22, bg=ENTRY_BG, fg=FG,
                       insertbackground=FG, relief="flat", highlightthickness=1,
                       highlightbackground=BORDER, highlightcolor=ACCENT, font=FONT_MONO)
        ent.pack(side="left", padx=6, ipady=3)
        ent.bind("<Escape>", lambda _e: self._v_search.set(""))
        self._v_search.trace_add("write", lambda *_a: self._search_changed())

    def _build_folder(self) -> None:
        """Folder to scan (was in the ⚙ settings): empty = the Downloader's download folder."""
        self._folder = tk.Frame(self, bg=PANEL)
        tk.Label(self._folder, text="Scan folder", bg=PANEL, fg=FG_DIM, font=FONT_MONO
                 ).pack(side="left")
        ent = tk.Entry(self._folder, textvariable=self._v_scan, bg=ENTRY_BG, fg=FG,
                       insertbackground=FG, relief="flat", highlightthickness=1,
                       highlightbackground=BORDER, highlightcolor=ACCENT, font=FONT_MONO)
        ent.pack(side="left", fill="x", expand=True, padx=8, ipady=3)
        ent.bind("<FocusOut>", lambda _e: self._save_scan())
        ent.bind("<Return>", lambda _e: (self._save_scan(), self._load_queue()))
        _Button(self._folder, "Browse…", self._browse_scan).pack(side="left")
        tk.Label(self._folder, text="empty = download folder", bg=PANEL, fg=FG_DIM,
                 font=FONT_MONO).pack(side="left", padx=(10, 0))

    def _save_scan(self) -> None:
        s = us.load()
        if self._v_scan.get().strip() != s.scan_dir:
            s.scan_dir = self._v_scan.get()
            us.save(s)

    def _browse_scan(self) -> None:
        start = self._v_scan.get().strip() or str(self._download_base())
        d = filedialog.askdirectory(parent=self.winfo_toplevel(), initialdir=start,
                                    title="Select folder to scan")
        if d:
            self._v_scan.set(d)
            self._save_scan()

    def _build_wizard(self) -> None:
        self._wizard = w = tk.Frame(self, bg=PANEL)
        w.columnconfigure(1, weight=1)
        w.rowconfigure(0, weight=1)

        left = tk.Frame(w, bg=PANEL)
        left.grid(row=0, column=0, sticky="n", padx=(0, 20))
        self._progress_lbl = tk.Label(left, text="", bg=PANEL, fg=FG_DIM, font=FONT_MONO,
                                      anchor="w")
        self._progress_lbl.pack(fill="x")
        # move around without uploading, skipping or flagging anything (⏮ ⏭ jump a group)
        nav = tk.Frame(left, bg=PANEL)
        nav.pack(fill="x", pady=(2, 6))
        self._btn_gprev = _Button(nav, "⏮", lambda: self._go_group(-1))
        self._btn_prev = _Button(nav, "◀  Previous", lambda: self._go(-1))
        self._btn_prev.pack(side="left")
        self._btn_next = _Button(nav, "Next  ▶", lambda: self._go(1))
        self._btn_next.pack(side="left", padx=(6, 0))
        self._btn_gnext = _Button(nav, "⏭", lambda: self._go_group(1))
        outer = tk.Frame(left, bg=BORDER, padx=1, pady=1, width=_PREVIEW + 2, height=_PREVIEW + 2)
        outer.pack()
        outer.pack_propagate(False)
        inner = tk.Frame(outer, bg=ENTRY_BG)
        inner.pack(fill="both", expand=True)
        self._preview = tk.Label(inner, bg=ENTRY_BG, fg=FG_DIM, text="No image loaded",
                                 font=FONT_MONO)
        self._preview.place(relx=0.5, rely=0.5, anchor="center")
        self._filename = tk.Label(left, text="", bg=PANEL, fg=FG_DIM, font=FONT_TAGS, anchor="w",
                                  justify="left", wraplength=_PREVIEW)
        self._filename.pack(fill="x", pady=(6, 0))

        form = tk.Frame(w, bg=PANEL)
        form.grid(row=0, column=1, sticky="nsew")
        form.columnconfigure(0, weight=1, uniform="half")
        form.columnconfigure(1, weight=1, uniform="half")

        _label(form, "TAGS  (from the .txt sidecar)").grid(row=0, column=0, columnspan=2,
                                                           sticky="ew")
        self._tags = _text(form, 3)
        self._tags.border.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 6))

        self._char = TagPicker(form, "CHARACTER TAGS")
        self._char.grid(row=2, column=0, sticky="new", padx=(0, 8))
        self._copy = TagPicker(form, "COPYRIGHT TAGS")
        self._copy.grid(row=2, column=1, sticky="new", padx=(8, 0))

        _label(form, "RATING").grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self._rating = tk.StringVar(value="Safe")
        rr = tk.Frame(form, bg=PANEL)
        rr.grid(row=4, column=0, columnspan=2, sticky="w")
        for text, _code in RATING_OPTIONS:
            tk.Radiobutton(rr, text=text, variable=self._rating, value=text, bg=PANEL, fg=FG,
                           selectcolor="#2a2040", activebackground=PANEL, activeforeground=ACCENT,
                           font=FONT_BODY, highlightthickness=0, bd=0
                           ).pack(side="left", padx=(0, 16))

        _label(form, "SOURCES  (one url per line; extra lines come from discarded duplicates)"
               ).grid(row=5, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self._src = _text(form, 2, FONT_BODY, "none")
        self._src.border.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(2, 6))

        _label(form, "DESCRIPTION  (caption from the source)").grid(
            row=7, column=0, columnspan=2, sticky="ew")
        self._desc = _text(form, 3)
        self._desc.border.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(2, 4))

        self._status = tk.Label(form, text="", bg=PANEL, fg=FG_DIM, font=FONT_MONO, anchor="w",
                                justify="left", wraplength=560)
        self._status.grid(row=9, column=0, columnspan=2, sticky="ew")

    def _build_bottom(self) -> None:
        self._lastbar = tk.Frame(self, bg=PANEL)
        self._idle = tk.Label(self._lastbar, text="", bg=PANEL, fg=FG_DIM, font=FONT_MONO)
        self._idle.pack(side="right", padx=(10, 0))
        self._last = tk.Label(self._lastbar, text="", bg=PANEL, fg=FG_DIM, font=FONT_MONO,
                              anchor="w")
        self._last.pack(side="left", fill="x", expand=True)
        self._last.bind("<Configure>", lambda _e: self._show_last())

        self._prog = tk.Frame(self, bg=PANEL)
        self._prog.columnconfigure(1, weight=1)
        self._row_queue = _BarRow(self._prog, 0)
        self._row_send = _BarRow(self._prog, 1)

        self._actions = tk.Frame(self, bg=PANEL)
        self._btn_up = _Button(self._actions, "⬆  Upload", self._on_upload, "primary")
        self._btn_up.pack(side="left")
        self._btn_skip = _Button(self._actions, "Skip", self._on_skip)
        self._btn_skip.pack(side="left", padx=(8, 0))
        self._btn_dnu = _Button(self._actions, "⊘  Do Not Upload", self._on_dnu, "danger")
        self._btn_dnu.pack(side="left", padx=(8, 0))
        _Button(self._actions, "📋  Logs", self.toggle_logs).pack(side="right")
        _Button(self._actions, "☰  Queue", self.toggle_queue).pack(side="right", padx=(0, 8))

        self._panel = SourcesPanel(self, self._queue, on_close=self._close_queue, width=400)

    def _layout(self) -> None:
        self._folder.pack(side="top", fill="x", padx=24, pady=(16, 6))      # folder first, then Load queue
        self._top.pack(side="top", fill="x", padx=24, pady=(0, 6))
        self._fbar.pack(side="top", fill="x", padx=24, pady=(0, 10))
        self._actions.pack(side="bottom", fill="x", padx=24, pady=(6, 16))
        self._prog.pack(side="bottom", fill="x", padx=24, pady=(6, 0))
        self._lastbar.pack(side="bottom", fill="x", padx=24, pady=(6, 0), before=self._prog)
        self._wizard.pack(side="top", fill="both", expand=True, padx=24)

    # ── queue panel, logs ─────────────────────────────────────────────────────
    def set_queue_visible(self, on: bool) -> None:
        if on == bool(self._panel.winfo_manager()):
            return
        if on:
            self._panel.pack(side="right", fill="y", before=self._wizard, padx=(0, 24))
        else:
            self._panel.pack_forget()

    def toggle_queue(self) -> None:
        self.set_queue_visible(not self._panel.winfo_manager())

    def _close_queue(self) -> None:
        self.set_queue_visible(False)

    def _build_log_window(self) -> None:
        win = tk.Toplevel(self.winfo_toplevel())
        win.title("Uploader — Logs")
        win.configure(bg=PANEL)
        win.geometry("860x480")
        win.minsize(520, 300)
        win.transient(self.winfo_toplevel())
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        win.bind("<Escape>", lambda _e: win.withdraw())
        win.withdraw()
        self._log_win = win
        top = tk.Frame(win, bg=PANEL)
        top.pack(side="top", fill="x", padx=14, pady=(12, 6))
        tk.Label(top, text="📋  Logs", bg=PANEL, fg=FG, font=(_UI, 14, "bold")).pack(side="left")
        _Button(top, "Close", win.withdraw).pack(side="right")
        _Button(top, "Clear output", self._clear_log).pack(side="right", padx=(0, 8))
        out = tk.Frame(win, bg=ENTRY_BG)
        out.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self._log_text = tk.Text(out, bg="#0a0a10", fg=FG_DIM, insertbackground=ACCENT,
                                 relief="flat", font=FONT_MONO, wrap="word", state="disabled")
        sb = ttk.Scrollbar(out, command=self._log_text.yview)
        self._log_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._log_text.pack(fill="both", expand=True, padx=4, pady=4)

    def _raise_logs(self) -> None:
        win = self._log_win
        if not win.winfo_exists() or win.state() == "withdrawn":
            return
        win.lift()
        win.attributes("-topmost", True)               # in front now ...
        win.after(250, lambda: win.winfo_exists() and win.attributes("-topmost", False))
        win.focus_force()                              # ... and keyboard (Escape) goes to it
        self._log_text.focus_set()

    def toggle_logs(self) -> None:
        if self._log_win.state() == "withdrawn":
            if not getattr(self, "_log_placed", False):       # first time: over this window
                self._log_placed = True
                center_over(self._log_win, self.winfo_toplevel())
            self._log_win.deiconify()
            self._log_text.see("end")
            # The click that pressed the button is still being handled by the main window,
            # which would pull itself back to the front: raise the log a moment later.
            self.after(80, self._raise_logs)
        else:
            self._log_win.withdraw()

    def _clear_log(self) -> None:
        self._log_text.config(state="normal")
        self._log_text.delete("1.0", "end")
        self._log_text.config(state="disabled")

    def _say(self, line: str) -> None:
        """Append a line to the log window and show it above the bars."""
        stamp = datetime.now().strftime("%H:%M:%S")
        t = self._log_text
        t.config(state="normal")
        t.insert("end", f"[{stamp}] {line}\n")
        extra = int(t.index("end-1c").split(".")[0]) - _LOG_MAX_LINES
        if extra > 0:
            t.delete("1.0", f"{extra + 1}.0")
        t.see("end")
        t.config(state="disabled")
        self._last_line, self._last_at = line.strip().splitlines()[-1] if line.strip() else "", \
            time.monotonic()
        self._show_last()
        log.info("uploader: %s", line)

    def _show_last(self) -> None:
        room = max(20, self._last.winfo_width() // 7)
        self._last.config(text=_clip(self._last_line, room))
        if self._busy and self._last_at:
            waited = int(time.monotonic() - self._last_at)
            if waited >= _QUIET_S:
                self._idle.config(text=f"no answer for {waited} s", fg=COLOR_RUNNING)
                return
        self._idle.config(text="")

    # ══ queue ═════════════════════════════════════════════════════════════════
    def _download_base(self) -> Path:
        s = ds.load()
        try:
            out = s.resolve_output(load_config(s.config_path))
        except Exception as e:                           # no config: the default folder
            log.warning("uploader: config unreadable (%s)", e)
            out = ds.DEFAULT_OUTPUT
        return (ROOT / out).resolve()

    def _load_queue(self) -> None:
        if self._busy:
            return
        base = self._download_base()
        self._save_scan()
        scan = Path(us.load().scan_dir or base)
        try:
            base.mkdir(parents=True, exist_ok=True)
            scan.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._queue_lbl.config(text=f"Cannot use the folder: {e}", fg=COLOR_FAIL)
            return
        self._base = base
        self._reg = get_db() or UploadedDNU(base)
        self._chars = load_character_tags(base)
        self._copys = load_copyright_tags(base)
        self._char.set_known(self._chars.tags)
        self._copy.set_known(self._copys.tags)

        self._queue_lbl.config(text="Scanning the folder…", fg=FG_DIM)
        self.update_idletasks()                        # show it before the (blocking) scan
        db = get_db()
        self._dnu = DoNotUpload(db, base, None if db else self._reg)   # same flag as the duplicate finder
        stats: dict = {}
        self._all = scan_upload_folder(scan, _Registry(self._reg, base, self._dnu), stats=stats)
        self._meta = {}
        self._tagged = {}
        self._tag_index = None
        self._fbar.set_sites(mg.sites_in(self._all))
        self._files = self._sorted(list(self._all))
        self._idx = 0
        self._stats = {UPLOADED: 0, SKIPPED: 0, DNU: 0, FAILED: 0}
        self._queue.load(self._all, base)
        hidden = ""
        self._say(f"Queue loaded from {scan}: {len(self._files)} image(s) pending, "
                  f"{stats.get('uploaded', 0)} already uploaded, {stats.get('dnu', 0)} "
                  f"flagged do-not-upload (here or in the duplicate finder).")
        if not self._all:
            self._queue_lbl.config(text=f"Queue empty, nothing pending.{hidden}", fg=FG_DIM)
            self._clear_wizard()
        elif self._v_search.get().strip() or self._fbar.filters.active or self._fbar.group != mg.NONE:
            self._apply_search()
        else:
            self._queue_lbl.config(text=f"{len(self._files)} image(s) pending.{hidden}",
                                   fg=COLOR_OK)
            self._show_current()
        self._refresh()

    # ══ sort ══════════════════════════════════════════════════════════════════
    def _load_sort(self) -> tuple[str, bool]:
        try:
            db = get_db()
            mode, _, desc = DupeFlags(db.connection).get_pref("uploader.sort", "name|0").partition("|")
            return (mode if mode in dict(sp.MODES) else sp.NAME), desc == "1"
        except Exception:                               # noqa: BLE001  (no database: default order)
            return sp.NAME, False

    def _save_sort(self) -> None:
        try:
            DupeFlags(get_db().connection).set_pref(
                "uploader.sort", f"{self._sort_mode}|{int(self._sort_desc)}")
        except Exception as e:                          # noqa: BLE001
            log.debug("uploader: sort not saved: %s", e)

    def _sorted(self, files: list[Path]) -> list[Path]:
        if sp.needs_meta(self._sort_mode):
            missing = [f for f in files if f not in self._meta]
            if missing:
                self._meta.update(sp.file_meta(missing))
        return sp.sort_paths(files, self._sort_mode, self._sort_desc, self._meta)

    def _on_sort(self) -> None:
        by_label = {label: key for key, label in sp.MODES}
        self._sort_mode = by_label.get(self._v_sort.get(), sp.NAME)
        self._save_sort()
        self._apply_search()

    def _flip_sort(self) -> None:
        self._sort_desc = not self._sort_desc
        self._btn_dir.config(text="▼" if self._sort_desc else "▲")
        self._save_sort()
        self._apply_search()

    # ══ filter + group ════════════════════════════════════════════════════════
    def _load_group(self) -> str:
        try:
            g = DupeFlags(get_db().connection).get_pref("uploader.group", mg.NONE)
            return g if g in dict(mg.GROUPS) else mg.NONE
        except Exception:                               # noqa: BLE001
            return mg.NONE

    def _load_group_desc(self) -> bool:
        try:
            return DupeFlags(get_db().connection).get_pref("uploader.group_desc", "0") == "1"
        except Exception:                               # noqa: BLE001
            return False

    def _filters_changed(self) -> None:
        self._tag_index, self._tagged = None, {}          # tag files may have changed: list again
        try:
            DupeFlags(get_db().connection).set_pref(
                "uploader.group_desc", "1" if self._fbar.group_desc else "0")
            DupeFlags(get_db().connection).set_pref("uploader.group", self._fbar.group)
        except Exception as e:                          # noqa: BLE001
            log.debug("uploader: group not saved: %s", e)
        self._apply_search()

    def _is_tagged(self, img: Path) -> bool:
        """A tag file with more than the artist name (the same test as the 'empty' warning)."""
        got = self._tagged.get(img)
        if got is None:
            try:
                if self._tag_index is None:               # one walk, not one search per image
                    self._tag_index = TagFileIndex(self._base)
                got = len(read_tag_file(img, self._base, self._tag_index)) > 1
            except Exception:                           # noqa: BLE001  (unreadable file = no tags)
                got = False
            self._tagged[img] = got
        return got

    def _mtime(self, img: Path) -> float | None:
        ns = self._meta.get(img, (0, 0))[0]
        return ns / 1e9 if ns else None

    def _progress_text(self) -> str:
        text = f"Image {self._idx + 1} of {len(self._files)}"
        label = self._groups.get(self._current) if self._current is not None else ""
        return f"{text} · {label}" if label else text

    # ══ search ════════════════════════════════════════════════════════════════
    def _search_changed(self) -> None:
        if self._q_job:
            self.after_cancel(self._q_job)
        self._q_job = self.after(250, self._apply_search)

    def _apply_search(self) -> None:
        """Walk only the images whose name matches (same syntax as the duplicate finder).
        Images already uploaded / skipped / flagged this session stay out."""
        self._q_job = None
        if not self._all:
            return
        if self._busy:                                   # never swap the list under an upload
            self._q_job = self.after(400, self._apply_search)
            return
        inc, exc = name_search.parse(self._v_search.get())
        todo = (PENDING, FAILED)
        shown = self._current if self._files else None          # the image being worked on
        if self._dnu is not None:                        # flagged since the queue was loaded
            self._dnu.refresh()
        pending = [f for f in self._all if self._queue.status(str(f)) in todo
                   and not (self._dnu is not None and self._dnu.is_dnu(f))]
        named = [f for f in pending if name_search.matches(str(f), inc, exc)]
        flt, group = self._fbar.filters, self._fbar.group
        if flt.needs_date or group in mg.NEEDS_DATE:
            missing = [f for f in named if f not in self._meta]
            if missing:
                self._meta.update(sp.file_meta(missing))
        now = time.time()
        kept = [f for f in named
                if mg.keep(f, flt, self._is_tagged(f) if flt.tags != mg.ANY else None,
                           self._mtime(f), now)]
        groups = mg.arrange(self._sorted(kept), group, self._fbar.group_desc, self._mtime, self._base)
        self._files = [f for _label, fs in groups for f in fs]
        self._groups = {f: label for label, fs in groups for f in fs} if group != mg.NONE else {}
        narrowed = bool(inc or exc or flt.active)
        if narrowed:
            self._queue_lbl.config(text=f"{len(self._files)} of {len(pending)}"
                                        " pending image(s) match.",
                                   fg=COLOR_OK if self._files else FG_DIM)
        else:
            self._queue_lbl.config(text=f"{len(self._files)} image(s) pending.", fg=COLOR_OK)
        if shown is not None and shown in self._files:
            # still in the list: stay on it (what you typed for it is kept), only the counter moves
            self._idx = self._files.index(shown)
            self._progress_lbl.config(text=self._progress_text())
            self._update_nav()
            self._refresh()
        elif self._files:
            self._idx = 0
            self._show_current()
        else:
            self._idx = 0
            self._clear_wizard()
            self._queue.set_current(None)
            self._refresh()

    # ══ move without acting ═══════════════════════════════════════════════════
    def _update_nav(self) -> None:
        """Previous / Next work whenever there is something to move to, even while an upload runs."""
        have = bool(self._files) and self._current is not None
        self._btn_prev.set_enabled(have and self._idx > 0)
        self._btn_next.set_enabled(have and self._idx < len(self._files) - 1)
        grouped = bool(self._groups)
        for b in (self._btn_gnext, self._btn_gprev):
            b.pack_forget()
        if grouped:
            self._btn_gprev.pack(side="left", padx=(0, 6), before=self._btn_prev)
            self._btn_gnext.pack(side="left", padx=(6, 0), after=self._btn_next)
            label = self._groups.get(self._current, "")
            start = self._idx
            while start > 0 and self._groups.get(self._files[start - 1]) == label:
                start -= 1
            end = self._idx
            while end < len(self._files) - 1 and self._groups.get(self._files[end + 1]) == label:
                end += 1
            self._btn_gprev.set_enabled(have and start > 0)
            self._btn_gnext.set_enabled(have and end < len(self._files) - 1)

    def _go(self, step: int) -> None:
        """Show the previous / next image. Nothing is uploaded, skipped or flagged."""
        if not self._files or self._current is None:
            return
        i = max(0, min(len(self._files) - 1, self._idx + step))
        if i != self._idx:
            self._idx = i
            self._show_current()

    def _go_group(self, step: int) -> None:
        """Jump to the first image of the next (or previous) group."""
        if not self._groups or self._current is None:
            return
        label = self._groups.get(self._current)
        i = self._idx
        if step > 0:
            while i < len(self._files) and self._groups.get(self._files[i]) == label:
                i += 1
            if i >= len(self._files):
                return
        else:
            while i >= 0 and self._groups.get(self._files[i]) == label:
                i -= 1
            if i < 0:
                return
            prev = self._groups.get(self._files[i])
            while i > 0 and self._groups.get(self._files[i - 1]) == prev:
                i -= 1
        self._idx = i
        self._show_current()

    # ══ wizard ════════════════════════════════════════════════════════════════
    def _buttons(self, on: bool) -> None:
        for b in (self._btn_up, self._btn_skip, self._btn_dnu):
            b.set_enabled(on)

    def _clear_wizard(self) -> None:
        self._current = None
        self._preview.config(image="", text="No image loaded")
        self._photo = None
        self._filename.config(text="")
        self._progress_lbl.config(text="")
        self._tags.delete("1.0", "end")
        self._char.clear()
        self._copy.clear()
        self._src.delete("1.0", "end")
        self._set_desc("")
        self._rating.set("Safe")
        self._status.config(text="", fg=FG_DIM)
        self._buttons(False)
        self._update_nav()

    def _set_desc(self, text: str) -> None:
        self._desc.config(state="normal")
        self._desc.delete("1.0", "end")
        self._desc.insert("end", text)

    def _show_current(self) -> None:
        if not self._files or self._idx >= len(self._files):
            self._clear_wizard()
            self._queue.set_current(None)
            self._queue_lbl.config(text="All done! Queue exhausted.", fg=COLOR_OK)
            self._refresh()
            return
        img = self._files[self._idx]
        self._current = img
        self._queue.set_current(img)
        self._progress_lbl.config(text=self._progress_text())
        self._filename.config(text=_clip(str(img), 160))
        self._status.config(text="", fg=FG_DIM)
        self._load_preview(img)

        tags = read_tag_file(img, self._base)
        self._tags.delete("1.0", "end")
        self._tags.insert("end", " ".join(tags))
        if find_tag_file(img, self._base) is None:
            self._status.config(text=f"No tag file found, expected: "
                                     f"{expected_tag_path(img, self._base)}", fg=COLOR_FAIL)
        elif len(tags) <= 1:
            self._status.config(text="Tag file found but is empty.", fg=COLOR_RUNNING)

        src = self._own_source(img)
        extra = self._discarded_sources(img)
        lines = list(dict.fromkeys(s for s in [src, *extra] if s))
        self._src.delete("1.0", "end")
        self._src.insert("end", "\n".join(lines))
        if extra and not self._status.cget("text"):
            self._status.config(text=f"{len(extra)} source(s) added from discarded duplicates.",
                                fg=FG_DIM)

        try:
            side = _description_from_sidecar(img)
        except Exception:
            side = None
        if side:
            self._set_desc(side)
        else:
            self._set_desc("Fetching description…")
            threading.Thread(target=self._fetch_desc, args=(src, img), daemon=True).start()

        self._char.clear()
        self._copy.clear()
        self._rating.set("Safe")
        self._buttons(not self._busy)                    # moving around is allowed mid-upload
        self._update_nav()
        self._refresh()

    def _fetch_desc(self, url: str, path: Path) -> None:
        try:
            desc = fetch_description(url, image_path=path)
        except Exception as e:                           # noqa: BLE001
            desc = ""
            log.warning("uploader: description fetch failed: %s", e)
        self._results.put(("desc", path, desc))

    def _own_source(self, img: Path) -> str:
        """The image's own post (never the artist's page): sidecar, else read from its file name."""
        db = get_db()
        try:
            if db is not None:
                return DupeFlags(db.connection).own_source(str(img))
            return derive_source_url(img, self._base)
        except Exception as e:                           # noqa: BLE001
            log.warning("uploader: own source unavailable: %s", e)
            return ""

    def _discarded_sources(self, img: Path) -> list[str]:
        db = get_db()
        if db is None:
            return []
        try:
            return DupeFlags(db.connection).sources_for(str(img))
        except Exception as e:
            log.warning("uploader: discarded sources unavailable: %s", e)
            return []

    def _load_preview(self, img: Path) -> None:
        try:
            from PIL import Image, ImageTk
            with Image.open(img) as im:
                im.thumbnail((_PREVIEW - 2, _PREVIEW - 2))
                self._photo = ImageTk.PhotoImage(im)
            self._preview.config(image=self._photo, text="")
        except ImportError:
            self._preview.config(image="", text="Install Pillow\nfor previews")
            self._photo = None
        except Exception as exc:                         # noqa: BLE001
            self._preview.config(image="", text=f"Preview error:\n{exc}")
            self._photo = None

    def _advance(self) -> None:
        self._idx += 1
        self._show_current()

    def _collect_tags(self) -> list[str]:
        tags = (self._tags.get("1.0", "end").split() + self._char.get_selected()
                + self._copy.get_selected())
        return list(dict.fromkeys(t.strip().strip(",") for t in tags if t.strip().strip(",")))

    # ══ actions ═══════════════════════════════════════════════════════════════
    def _on_skip(self) -> None:
        if self._current is None or self._busy:
            return
        self._queue.mark(self._current, SKIPPED)
        self._stats[SKIPPED] += 1
        self._say(f"Skipped {self._current.name}")
        self._advance()

    def _on_dnu(self) -> None:
        if self._current is None or self._busy or self._dnu is None:
            return
        self._dnu.mark(self._current)                    # the same flag the duplicate finder sets
        self._queue.mark(self._current, DNU)
        self._stats[DNU] += 1
        self._say(f"Marked do-not-upload: {self._current.name}")
        self._advance()

    def _on_upload(self) -> None:
        if self._current is None or self._busy or self._reg is None:
            return
        b = load_settings()
        if not b.server:
            self._status.config(text="Set the server URL in the ⚙ settings.", fg=COLOR_FAIL)
            return
        if not b.username or not b.api_key:
            self._status.config(text="Set the username and API key in the ⚙ settings.",
                                fg=COLOR_FAIL)
            return
        img = self._current
        tags = self._collect_tags()
        rating = rating_label_to_code(self._rating.get())
        source = "\n".join(ln.strip() for ln in self._src.get("1.0", "end").splitlines()
                           if ln.strip())
        description = self._desc.get("1.0", "end").strip()
        if description == "Fetching description…":
            description = ""

        for cat, picker in ((self._chars, self._char), (self._copys, self._copy)):
            if cat:                                      # remember newly typed tags
                for t in picker.get_selected():
                    cat.add(t)
                cat.save()

        self._busy = True
        self._sending = img
        self._sent_at = time.monotonic()
        self._buttons(False)
        self._queue.mark(img, UPLOADING)
        self._status.config(text="Uploading…", fg=COLOR_RUNNING)
        self._say(f"Uploading {img.name} to {b.server} ({len(tags)} tags, rating {rating})")

        def work() -> None:
            try:
                res = upload_image(server=b.server, username=b.username, api_key=b.api_key,
                                   image_path=img, tags=tags, rating=rating, source=source,
                                   description=description)
            except Exception as e:                       # noqa: BLE001 - never lose the thread
                from app.features.uploader.upload import UploadResult
                res = UploadResult(False, message=f"{type(e).__name__}: {e}")
            self._results.put(("upload", img, res))

        threading.Thread(target=work, daemon=True).start()
        self._refresh()

    def _upload_done(self, img: Path, res) -> None:
        self._busy = False
        if res.success:
            self._reg.mark_uploaded(self._base, img)
            self._reg.save()
            self._queue.mark(img, UPLOADED, f"post #{res.post_id}" if res.post_id else res.message)
            self._stats[UPLOADED] += 1
            self._say(f"Uploaded {img.name}: {res.message}")
            if img == self._current:
                self._status.config(text=res.message, fg=COLOR_OK)
                self.after(600, self._advance_if_current(img))
            else:                                        # you moved on meanwhile: just drop it
                self._drop(img)
        else:
            self._queue.mark(img, FAILED, res.message)
            self._stats[FAILED] += 1
            self._say(f"FAILED {img.name}: {res.message}")
            if img == self._current:
                self._status.config(text=f"Failed: {res.message}", fg=COLOR_FAIL)
        # over: act again, except on an image that just went up (it advances by itself)
        self._buttons(self._current is not None and not (res.success and img == self._current))
        self._update_nav()
        self._refresh()

    def _drop(self, img: Path) -> None:
        """Take an already uploaded image out of the list without moving the current one."""
        if img not in self._files:
            return
        i = self._files.index(img)
        self._files.remove(img)
        if i < self._idx:
            self._idx -= 1
        self._progress_lbl.config(text=self._progress_text())

    def _advance_if_current(self, img: Path):
        def go() -> None:
            if self.winfo_exists() and self._current == img and not self._busy:
                self._advance()
        return go

    # ══ polling, display ══════════════════════════════════════════════════════
    def _tick(self) -> None:
        if not self.winfo_exists():
            return
        try:
            while True:
                kind, path, payload = self._results.get_nowait()
                if kind == "upload":
                    self._upload_done(path, payload)
                elif kind == "desc" and path == self._current and not self._busy:
                    self._set_desc(payload)
        except queue.Empty:
            pass
        except Exception:                                # never kill the timer
            log.exception("uploader page: poll failed")
        self._refresh_bars()
        self._show_last()
        self.after(_POLL_MS, self._tick)

    def _refresh(self) -> None:
        self._refresh_bars()
        c = self._stats
        self._counts.config(
            text=f"uploaded {c[UPLOADED]} · skipped {c[SKIPPED]} · dnu {c[DNU]}"
                 + (f" · failed {c[FAILED]}" if c[FAILED] else ""),
            fg=COLOR_FAIL if c[FAILED] else FG_DIM)

    def _refresh_bars(self) -> None:
        q = self._queue
        if q.total:
            self._row_queue.show("Queue", Bar("-", q.handled, q.total), "images", False)
        else:
            self._row_queue.idle("Queue")
        if self._busy:
            self._row_send.show("Current upload", Bar(self._sending.name if getattr(self, "_sending", None) else "-",
                                                      0, 0, known=False), "", True)
            self._row_send.value.config(text=f"sending… {int(time.monotonic() - self._sent_at)} s")
        else:
            self._row_send.idle("Current upload")


def build_uploader_page(parent: tk.Frame) -> None:
    UploaderPage(parent).pack(fill="both", expand=True)