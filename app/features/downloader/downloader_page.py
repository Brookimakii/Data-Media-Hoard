"""
ui/downloader_page.py
---------------------
The Downloader page of the navigation shell. Nothing on it scrolls:

    filter · tags ▾ · selection count · Invert / None / All
    ┌───────────────────────────────┐
    │  artists, as many as fit      │   paged (‹ 1 / 4 ›, or the mouse wheel)
    └───────────────────────────────┘
    all sources        ▕████░░░░▏  12 / 40 sources
    current artist     ▕██░░░░░░▏   2 / 5 sources
    current site       ▕██████░░▏  34 / 60 files
    ▶ Download Selected · ⬇ Download All · ■ Stop · ⏸ Pause          📋 Logs

The settings live in the header (ui/downloader_settings_ui.py): ⚙ for the download itself,
🎨 for the artist list. The 📋 Logs button opens a window with the output of the downloads
and the per-site status; closing it only hides it, so nothing is lost.

What the three bars measure is in core/download_progress.py.
"""

from __future__ import annotations

import logging
import math
import queue
import time
import tkinter as tk
from tkinter import messagebox, ttk

from app.features.downloader import downloader_settings as ds
from app.core.data.catalogue import (
    CatalogueError, ConfigError, get_downloadable_sites, load_artists, load_config,
)
from app.features.downloader.download import DownloadController
from app.features.downloader.download_progress import Bar, RunProgress
from app.core.data.file_db import get_db
from app.core.data.jobs import build_jobs, build_run_summary
from app.core.shell.placement import center_over
from app.features.artists.artists_page import _Button
from app.core.widgets.sources_panel import SourcesPanel
from app.core.shell.taskbar import (
    clear_taskbar_progress, set_taskbar_error, set_taskbar_indeterminate,
    set_taskbar_paused, set_taskbar_progress,
)
from app.core.shell.theme import (
    ACCENT, BORDER, COLOR_FAIL, COLOR_RUNNING, ENTRY_BG, FG, FG_DIM, FONT_BOLD, FONT_BTN,
    FONT_MONO, FONT_STRI, PANEL, ROW_ALT, SEL_BG,
)
from app.core.widgets.widgets import ArtistList, StatusPanel, Tooltip
from app.utils.logger import SessionLogger

log = logging.getLogger(__name__)

_UI = FONT_BTN[0]
_CELL_W, _CELL_H = 210, 34          # one artist cell
_QUIET_S = 10                      # seconds without output before "no output for…" shows
_POLL_MS = 50
_EVENTS_PER_TICK = 400              # keep the window responsive during a flood of output
_LOG_MAX_LINES = 20000
_WHEEL_GAP_MS = 180                 # one wheel notch flips one page, not ten


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


class _BarRow:
    """caption · progress bar · value, one line."""

    def __init__(self, parent: tk.Misc, row: int) -> None:
        self.caption = tk.Label(parent, text="", bg=PANEL, fg=FG, font=(_UI, 10, "bold"),
                                anchor="w", width=34)
        self.caption.grid(row=row, column=0, sticky="w", pady=3)
        self.bar = ttk.Progressbar(parent, mode="determinate", maximum=1, value=0,
                                   style="Download.Horizontal.TProgressbar")
        self.bar.grid(row=row, column=1, sticky="ew", padx=10, pady=3)
        self.value = tk.Label(parent, text="", bg=PANEL, fg=FG_DIM, font=FONT_MONO,
                              anchor="e", width=20)
        self.value.grid(row=row, column=2, sticky="e", pady=3)
        self._busy = False

    def idle(self, title: str) -> None:
        self._stop_busy()
        self.caption.config(text=title)
        self.bar.config(mode="determinate", maximum=1, value=0)
        self.value.config(text="")

    def show(self, title: str, bar: Bar, unit: str, running: bool) -> None:
        name = "" if bar.label in ("-", "all sources") else f" · {bar.label}"
        self.caption.config(text=_clip(title + name, 40))
        if bar.known or not running:
            self._stop_busy()
            self.bar.config(mode="determinate", maximum=max(1, bar.total), value=bar.done)
            self.value.config(
                text=f"{bar.done} / {bar.total} {unit}" if bar.known and bar.total
                else (f"{bar.done} {unit}" if bar.done else ""))
        else:                                     # total not known (first run of a site)
            if not self._busy:
                self.bar.config(mode="indeterminate")
                self.bar.start(40)
                self._busy = True
            self.value.config(text=f"{bar.done} {unit}")

    def _stop_busy(self) -> None:
        if self._busy:
            self.bar.stop()
            self._busy = False


class DownloaderPage(tk.Frame):
    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, bg=PANEL)
        self._settings = ds.load()
        self._artists: list[dict] = []
        self._shown: list[dict] = []
        self._dl_sites: set[str] = set()
        self._config: dict | None = None
        self._checked: dict[str, bool] = {}
        self._tag_vars: dict[str, tk.BooleanVar] = {}
        self._problem = ""                         # why the artist list is empty, if it failed
        self._page_no = 0
        self._cols = 3
        self._page_size = 30
        self._last_wheel = 0.0
        self._events: queue.Queue = queue.Queue()
        self._controller: DownloadController | None = None
        self._running = False
        self._polling = False
        self._artist_counts: dict[tuple, tuple[int, int]] = {}
        self._progress = RunProgress(total_of=self._db_total)
        self._last_line = ""                  # last line of output, shown above the bars
        self._last_at = 0.0
        self._sources_hidden = False          # the user closed the panel: do not reopen on a run

        self._build_filter_bar()
        self._build_artist_area()
        self._build_progress()
        self._build_actions()
        self._build_log_window()
        self._layout()
        self._reset_bars()

        ds.subscribe(self._on_setting_event)
        self._load_config()
        self._load_catalogue()

    # ══ layout ════════════════════════════════════════════════════════════════
    def _build_filter_bar(self) -> None:
        self._filter_bar = bar = tk.Frame(self, bg=PANEL)

        box = tk.Frame(bar, bg=ENTRY_BG, highlightthickness=1, highlightbackground=BORDER)
        box.pack(side="left")
        tk.Label(box, text="🔍", bg=ENTRY_BG, fg=FG_DIM, font=(_UI, 10)).pack(side="left", padx=(8, 0))
        self._q = tk.StringVar()
        self._q.trace_add("write", lambda *_: self._filter_changed())
        tk.Entry(box, textvariable=self._q, width=26, bg=ENTRY_BG, fg=FG, insertbackground=FG,
                 relief="flat", font=(_UI, 10)).pack(side="left", padx=6, pady=6)

        self._tags_btn = tk.Menubutton(bar, text="Tags ▾", bg=ENTRY_BG, fg=FG, font=FONT_BTN,
                                       activebackground=SEL_BG, activeforeground=FG,
                                       relief="flat", padx=12, pady=6, cursor="hand2",
                                       highlightthickness=0)
        self._tags_btn.pack(side="left", padx=(8, 0))
        self._tags_menu = tk.Menu(self._tags_btn, tearoff=0, bg=ENTRY_BG, fg=FG,
                                  activebackground=SEL_BG, activeforeground=FG,
                                  selectcolor=ACCENT, font=(_UI, 10))
        self._tags_btn.config(menu=self._tags_menu)

        self._count = tk.Label(bar, text="", bg=PANEL, fg=FG_DIM, font=FONT_MONO)
        self._count.pack(side="left", padx=(14, 0))
        for text, cmd in (("All", self._select_all), ("None", self._select_none),
                          ("Invert", self._invert)):
            _Button(bar, text, cmd).pack(side="right", padx=(6, 0))

    def _build_artist_area(self) -> None:
        self._pager_row = pager = tk.Frame(self, bg=PANEL)
        self._prev = _Button(pager, "‹", lambda: self._flip(-1))
        self._prev.pack(side="left")
        self._next = _Button(pager, "›", lambda: self._flip(1))
        self._next.pack(side="right")
        self._pager = tk.Label(pager, text="", bg=PANEL, fg=FG_DIM, font=(_UI, 10))
        self._pager.pack(expand=True)

        # The artists live in a frame that never asks for more room than it is given:
        # how many fit decides the page size.
        self._area = tk.Frame(self, bg=PANEL, height=1)
        self._area.pack_propagate(False)
        self._area.bind("<Configure>", self._on_area_resize)
        self._cells = tk.Frame(self._area, bg=PANEL)
        self._cells.pack(fill="both", expand=True)

    def _layout(self) -> None:
        """Top to bottom: filter bar, artists (all the spare room), pager, bars, buttons."""
        self._filter_bar.pack(side="top", fill="x", padx=24, pady=(16, 8))
        self._actions.pack(side="bottom", fill="x", padx=24, pady=(6, 16))
        self._prog.pack(side="bottom", fill="x", padx=24, pady=(6, 0))
        self._lastbar.pack(side="bottom", fill="x", padx=24, pady=(6, 0), before=self._prog)
        self._pager_row.pack(side="bottom", fill="x", padx=24, pady=(6, 0))
        self._sources = SourcesPanel(self, self._progress, on_close=self._close_sources)
        self._area.pack(side="top", fill="both", expand=True, padx=24)

    def set_sources_visible(self, on: bool) -> None:
        if on == bool(self._sources.winfo_manager()):
            return
        if on:
            self._sources.pack(side="right", fill="y", before=self._area, padx=(0, 24))
        else:
            self._sources.pack_forget()

    def toggle_sources(self) -> None:
        show = not self._sources.winfo_manager()
        self._sources_hidden = not show
        self.set_sources_visible(show)

    def _close_sources(self) -> None:
        self._sources_hidden = True
        self.set_sources_visible(False)

    def _build_progress(self) -> None:
        # last line of output + how long ago it came: tells a pause from a stuck extractor
        self._lastbar = tk.Frame(self, bg=PANEL)
        self._idle = tk.Label(self._lastbar, text="", bg=PANEL, fg=FG_DIM, font=FONT_MONO)
        self._idle.pack(side="right", padx=(10, 0))
        self._last = tk.Label(self._lastbar, text="", bg=PANEL, fg=FG_DIM, font=FONT_MONO,
                              anchor="w")
        self._last.pack(side="left", fill="x", expand=True)
        self._last.bind("<Configure>", lambda _e: self._show_last())
        self._prog = tk.Frame(self, bg=PANEL)
        self._prog.columnconfigure(1, weight=1)
        self._row_all = _BarRow(self._prog, 0)
        self._row_artist = _BarRow(self._prog, 1)
        self._row_site = _BarRow(self._prog, 2)

    def _build_actions(self) -> None:
        self._actions = tk.Frame(self, bg=PANEL)
        self._btn_sel = _Button(self._actions, "▶  Download Selected",
                                lambda: self._start(False), "primary")
        self._btn_sel.pack(side="left")
        self._btn_all = _Button(self._actions, "⬇  Download All", lambda: self._start(True),
                                "primary")
        self._btn_all.pack(side="left", padx=(8, 0))
        self._btn_stop = _Button(self._actions, "■  Stop", self._stop, "danger")
        self._btn_stop.pack(side="left", padx=(8, 0))
        self._btn_pause = _Button(self._actions, "⏸  Pause", self._toggle_pause)
        self._btn_pause.pack(side="left", padx=(8, 0))
        self._btn_stop.set_enabled(False)
        self._btn_pause.set_enabled(False)

        _Button(self._actions, "📋  Logs", self.toggle_logs).pack(side="right")
        _Button(self._actions, "☰  Sources", self.toggle_sources).pack(side="right", padx=(0, 8))
        self._stats = tk.Label(self._actions, text="", bg=PANEL, fg=FG_DIM, font=FONT_MONO)
        self._stats.pack(side="right", padx=(0, 14))

    # ── logs window ───────────────────────────────────────────────────────────
    def _build_log_window(self) -> None:
        win = tk.Toplevel(self.winfo_toplevel())
        win.title("Downloader — Logs")
        win.configure(bg=PANEL)
        win.geometry("940x560")
        win.minsize(560, 320)
        win.transient(self.winfo_toplevel())
        win.protocol("WM_DELETE_WINDOW", win.withdraw)      # closing only hides it
        win.bind("<Escape>", lambda _e: win.withdraw())
        win.withdraw()
        self._log_win = win

        top = tk.Frame(win, bg=PANEL)
        top.pack(side="top", fill="x", padx=14, pady=(12, 6))
        tk.Label(top, text="📋  Logs", bg=PANEL, fg=FG, font=(_UI, 14, "bold")).pack(side="left")
        _Button(top, "Close", win.withdraw).pack(side="right")
        _Button(top, "Clear output", self._clear_log).pack(side="right", padx=(0, 8))

        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        out = tk.Frame(nb, bg=ENTRY_BG)
        nb.add(out, text="  Output  ")
        self._log = tk.Text(out, bg="#0a0a10", fg=FG_DIM, insertbackground=ACCENT, relief="flat",
                            font=FONT_MONO, wrap="word", state="disabled")
        sb = ttk.Scrollbar(out, command=self._log.yview)
        self._log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._log.pack(fill="both", expand=True, padx=4, pady=4)

        stat = tk.Frame(nb, bg=ENTRY_BG)
        nb.add(stat, text="  Status  ")
        self._status = StatusPanel(stat)
        self._status.pack(fill="both", expand=True, padx=4, pady=4)

    def _raise_logs(self) -> None:
        win = self._log_win
        if not win.winfo_exists() or win.state() == "withdrawn":
            return
        win.lift()
        win.attributes("-topmost", True)               # in front now ...
        win.after(250, lambda: win.winfo_exists() and win.attributes("-topmost", False))
        win.focus_force()                              # ... and keyboard (Escape) goes to it
        self._log.focus_set()

    def toggle_logs(self) -> None:
        if self._log_win.state() == "withdrawn":
            if not getattr(self, "_log_placed", False):       # first time: over this window
                self._log_placed = True
                center_over(self._log_win, self.winfo_toplevel())
            self._log_win.deiconify()
            self._log.see("end")
            # The click that pressed the button is still being handled by the main window,
            # which would pull itself back to the front: raise the log a moment later.
            self.after(80, self._raise_logs)
        else:
            self._log_win.withdraw()

    def _append_log(self, text: str) -> None:
        if not text:
            return
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if lines:
            self._last_line, self._last_at = lines[-1], time.monotonic()
        t = self._log
        t.config(state="normal")
        t.insert("end", text)
        extra = int(t.index("end-1c").split(".")[0]) - _LOG_MAX_LINES
        if extra > 0:
            t.delete("1.0", f"{extra + 1}.0")
        t.see("end")
        t.config(state="disabled")

    def _show_last(self) -> None:
        """Last output line, cut to the room there is, and the time since it appeared."""
        line = self._last_line
        room = max(20, self._last.winfo_width() // 7)       # ~7 px per mono character
        if len(line) > room:
            line = line[:room - 1] + "…"
        self._last.config(text=line)
        if not (self._running and self._last_at):
            self._idle.config(text="")
            return
        waited = int(time.monotonic() - self._last_at)
        paused = bool(getattr(self._controller, "is_paused", False))
        if paused:
            self._idle.config(text="paused", fg=ACCENT)
        elif waited >= _QUIET_S:
            self._idle.config(text=f"no output for {waited} s", fg=COLOR_RUNNING)
        else:
            self._idle.config(text="", fg=FG_DIM)

    def _clear_log(self) -> None:
        self._log.config(state="normal")
        self._log.delete("1.0", "end")
        self._log.config(state="disabled")

    # ══ settings, files ═══════════════════════════════════════════════════════
    def _on_setting_event(self, kind: str) -> None:
        if not self.winfo_exists():
            return
        old, self._settings = self._settings, ds.load()
        if kind == "config" or self._settings.config_path != old.config_path:
            self._load_config()
            self._render_page()                      # tooltips show downloadable links
        if kind == "catalogue" or self._settings.catalogue_path != old.catalogue_path:
            self._load_catalogue()

    def _load_config(self) -> None:
        try:
            self._config = load_config(self._settings.config_path)
            self._dl_sites = get_downloadable_sites(self._config)
        except (ConfigError, OSError):
            self._config, self._dl_sites = None, set()

    def _load_catalogue(self) -> None:
        path = self._settings.catalogue_path
        self._problem = ""
        try:
            self._artists = load_artists(path)
        except CatalogueError as e:
            self._artists, self._problem = [], str(e)
        except OSError as e:
            self._artists, self._problem = [], f"Cannot read {path}: {e}"
        names = {a.get("name", "") for a in self._artists}
        self._checked = {n: v for n, v in self._checked.items() if n in names}
        self._rebuild_tag_menu()
        self._page_no = 0
        self._apply_filter()

    @staticmethod
    def _db_total(artist: str, site: str) -> int:
        db = get_db()
        return db.total(artist=artist, site=site) if db else 0

    # ══ filter, selection, paging ═════════════════════════════════════════════
    def _rebuild_tag_menu(self) -> None:
        tags = sorted({t.lower() for a in self._artists for t in (a.get("tags") or [])})
        self._tag_vars = {t: tk.BooleanVar(value=self._tag_vars[t].get() if t in self._tag_vars
                                           else False) for t in tags}
        m = self._tags_menu
        m.delete(0, "end")
        if not tags:
            m.add_command(label="(no tags)", state="disabled")
        else:
            m.add_command(label="Clear tag filter", command=self._clear_tags)
            m.add_separator()
            for i, t in enumerate(tags):
                m.add_checkbutton(label=t, variable=self._tag_vars[t], command=self._filter_changed,
                                  columnbreak=bool(i and i % 18 == 0))
        self._update_tags_button()

    def _clear_tags(self) -> None:
        for v in self._tag_vars.values():
            v.set(False)
        self._filter_changed()

    def _active_tags(self) -> list[str]:
        return [t for t, v in self._tag_vars.items() if v.get()]

    def _update_tags_button(self) -> None:
        n = len(self._active_tags())
        self._tags_btn.config(text=f"Tags ({n}) ▾" if n else "Tags ▾", fg=ACCENT if n else FG)

    def _matches(self, a: dict) -> bool:
        q = self._q.get().strip().lower()
        if q and q not in a.get("name", "").lower():
            return False
        want = self._active_tags()
        if want:
            have = {t.lower() for t in (a.get("tags") or [])}
            return all(t in have for t in want)
        return True

    def _filter_changed(self) -> None:
        self._update_tags_button()
        self._page_no = 0
        self._apply_filter()

    def _apply_filter(self) -> None:
        self._shown = [a for a in self._artists if self._matches(a)]
        self._render_page()

    def _on_area_resize(self, e: tk.Event) -> None:
        cols = max(1, e.width // _CELL_W)
        rows = max(1, e.height // _CELL_H)
        if (cols, cols * rows) != (self._cols, self._page_size):
            self._cols, self._page_size = cols, cols * rows
            self.after_idle(self._render_page)

    def _flip(self, step: int) -> None:
        self._page_no += step
        self._render_page()

    def _wheel(self, e: tk.Event) -> None:
        now = time.monotonic() * 1000
        if now - self._last_wheel < _WHEEL_GAP_MS:
            return
        self._last_wheel = now
        up = getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0
        self._flip(-1 if up else 1)

    def _render_page(self) -> None:
        self._cells.destroy()                       # a fresh grid: no column left over
        self._cells = tk.Frame(self._area, bg=PANEL)
        self._cells.pack(fill="both", expand=True)
        pages = max(1, math.ceil(len(self._shown) / self._page_size))
        self._page_no = max(0, min(self._page_no, pages - 1))
        start = self._page_no * self._page_size
        batch = self._shown[start:start + self._page_size]

        for c in range(self._cols):
            self._cells.columnconfigure(c, weight=1, uniform="cell")
        if not batch:
            msg = self._problem or ("No artist matches the filter." if self._artists else
                                    "No artists found. Pick your artist list in 🎨 Artist settings.")
            tk.Label(self._cells, text=msg, bg=PANEL, fg=COLOR_FAIL if self._problem else FG_DIM,
                     font=(_UI, 11), wraplength=600, justify="center").pack(expand=True, pady=40)
        for i, a in enumerate(batch):
            self._add_cell(a, i)

        for w in (self._cells, self._area):
            w.bind("<MouseWheel>", self._wheel)
            w.bind("<Button-4>", self._wheel)
            w.bind("<Button-5>", self._wheel)
        self._pager.config(text=f"{self._page_no + 1} / {pages}")
        self._prev.set_enabled(self._page_no > 0)
        self._next.set_enabled(self._page_no < pages - 1)
        self._update_count()

    def _add_cell(self, a: dict, i: int) -> None:
        name = a.get("name", "???")
        r, c = divmod(i, self._cols)
        lbl = tk.Label(self._cells, text="", anchor="w", padx=10, cursor="hand2")
        lbl.grid(row=r, column=c, sticky="nsew", padx=1, pady=1)
        self._cells.rowconfigure(r, minsize=_CELL_H)
        self._style_cell(lbl, name, i)
        lbl.bind("<Button-1>", lambda _e, l=lbl, n=name, k=i: self._toggle(l, n, k))
        lbl.bind("<MouseWheel>", self._wheel)
        lbl.bind("<Button-4>", self._wheel)
        lbl.bind("<Button-5>", self._wheel)
        Tooltip(lbl, ArtistList._make_tooltip_fn(a, self._dl_sites))

    def _style_cell(self, lbl: tk.Label, name: str, i: int) -> None:
        on = self._checked.get(name, False)
        lbl.config(text=f"{'☑' if on else '☐'}  {name}",
                   bg=SEL_BG if on else (ENTRY_BG if (i // self._cols) % 2 == 0 else ROW_ALT),
                   fg=FG if on else FG_DIM, font=FONT_BOLD if on else FONT_STRI)

    def _toggle(self, lbl: tk.Label, name: str, i: int) -> None:
        self._checked[name] = not self._checked.get(name, False)
        self._style_cell(lbl, name, i)
        self._update_count()

    def _update_count(self) -> None:
        sel = sum(1 for a in self._artists if self._checked.get(a.get("name", ""), False))
        shown = "" if len(self._shown) == len(self._artists) else f"  ({len(self._shown)} shown)"
        self._count.config(text=f"{sel} / {len(self._artists)} selected{shown}")

    def _set_shown(self, fn) -> None:
        for a in self._shown:                       # the filter decides who is affected
            n = a.get("name", "")
            self._checked[n] = fn(self._checked.get(n, False))
        self._render_page()

    def _select_all(self) -> None:
        self._set_shown(lambda _v: True)

    def _select_none(self) -> None:
        self._set_shown(lambda _v: False)

    def _invert(self) -> None:
        self._set_shown(lambda v: not v)

    def selected(self) -> list[dict]:
        return [a for a in self._artists if self._checked.get(a.get("name", ""), False)]

    # ══ running ═══════════════════════════════════════════════════════════════
    def _reset_bars(self) -> None:
        self._row_all.idle("All sources")
        self._row_artist.idle("Current artist")
        self._row_site.idle("Current site")
        self._stats.config(text="")

    def _refresh_bars(self) -> None:
        self._show_last()
        p, run = self._progress, self._running
        self._row_all.show("All sources", p.overall(), "sources", run)
        self._row_artist.show("Artist", p.artist(), "sources", run)
        self._row_site.show("Site", p.site(), "files", run)
        text = f"↓ {p.downloaded}   ~{p.skipped} skipped"
        if p.failed:
            text += f"   ✗ {p.failed} failed"
        self._stats.config(text=text, fg=COLOR_FAIL if p.failed else FG_DIM)

    def _set_running(self, running: bool) -> None:
        self._running = running
        self._btn_sel.set_enabled(not running)
        self._btn_all.set_enabled(not running)
        self._btn_stop.set_enabled(running)
        self._btn_pause.set_enabled(running)
        if not running:
            self._btn_pause.config(text="⏸  Pause")

    def _start(self, everyone: bool) -> None:
        if self._running:
            return
        if everyone:
            if not self._shown:
                messagebox.showwarning("No artists", "There is no artist to download.")
                return
            self._select_all()
        chosen = self.selected()
        if not chosen:
            messagebox.showwarning("No selection", "Please select at least one artist.")
            return

        self._settings = s = ds.load()
        try:
            cfg = load_config(s.config_path)
        except ConfigError as e:
            messagebox.showerror("Config error", str(e))
            return
        sites = get_downloadable_sites(cfg)
        if not sites:
            messagebox.showwarning("No sites", "No downloadable_sites configured in the config file.")
            return
        jobs = build_jobs(chosen, sites, s.resolve_output(cfg), cfg.get("gdl_config", "./config.json"),
                         cfg.get("archives_dir") or "./archives")
        if not jobs:
            messagebox.showinfo("Nothing to do",
                                "No matching downloadable sites found for the selected artists.")
            return

        self._status.populate(jobs)
        self._progress.start(jobs)
        if not self._sources_hidden:
            self.set_sources_visible(True)
        self._artist_counts.clear()
        self._reset_bars()
        self._last_line, self._last_at = "", time.monotonic()
        self._append_log(build_run_summary(jobs, cfg, s.parallel, max_parallel=s.max_parallel))
        self._set_running(True)
        self._refresh_bars()
        top = self.winfo_toplevel()
        set_taskbar_indeterminate(top)

        self._controller = DownloadController(
            on_event=self._events.put, logger=SessionLogger(log_dir=cfg.get("log_dir") or "./logs"))
        self._controller.start(jobs, parallel=s.parallel, max_parallel=s.max_parallel)
        if not self._polling:
            self._polling = True
            self.after(_POLL_MS, self._poll)

    def _stop(self) -> None:
        if self._controller is not None:
            self._controller.stop()

    def _toggle_pause(self) -> None:
        c = self._controller
        if c is None:
            return
        top = self.winfo_toplevel()
        if c.is_paused:
            c.resume()
            self._btn_pause.config(text="⏸  Pause")
            set_taskbar_indeterminate(top)
        else:
            c.pause()
            self._btn_pause.config(text="▶  Resume")
            set_taskbar_paused(top)

    # ── events from the download thread ───────────────────────────────────────
    def _poll(self) -> None:
        try:
            finished = self._drain()
        except Exception:                           # never kill the timer
            log.exception("downloader page: poll failed")
            finished = False
        if finished:
            self._polling = False
            return
        self.after(_POLL_MS, self._poll)

    def _drain(self) -> bool:
        """Handle the pending events. True once the run is over."""
        text: list[str] = []
        done_payload = None
        finished = False
        top = self.winfo_toplevel()
        for _ in range(_EVENTS_PER_TICK):
            try:
                kind, p = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                text.append(p)
            elif kind == "status_site":
                artist, site, url, status = p
                self._status.set_site_status(artist, site, url, status)
                if status == "running":
                    self._progress.job_started((artist, site, url))
                elif status in ("ok", "fail"):
                    self._progress.job_finished((artist, site, url), status == "ok")
            elif kind == "worker_start":
                idx, (artist, site, url) = p
                self._status.set_worker_start(idx, artist, site, url)
                self._status.set_site_status(artist, site, url, "running")
                self._status.set_artist_status(artist, "running")
                self._progress.job_started((artist, site, url))
            elif kind == "worker_file_count":
                idx, (artist, site, url, count, skipped) = p
                self._status.set_worker_progress(idx, artist, site, url, count, skipped)
            elif kind == "worker_done":
                idx, key, success = p
                self._status.set_worker_done(idx, *key, success)
                if success is not None:
                    self._status.set_site_status(*key, "ok" if success else "fail")
                self._progress.job_finished(key, success)
            elif kind == "status_artist":
                self._status.set_artist_status(*p)
            elif kind == "progress":
                set_taskbar_progress(top, *p)
            elif kind == "error_line":
                self._progress.error_line((p[0], p[1], p[2]), p[3])
            elif kind == "error_count":
                self._status.set_site_error_count(*p)
                try:
                    self._progress.error_count((p[0], p[1], p[2]), p[3])
                except (IndexError, TypeError):
                    pass
            elif kind == "file_count":
                artist, site, url, count, skipped = p
                self._status.set_site_file_count(artist, site, url, count, skipped)
                self._progress.file_count((artist, site, url), count, skipped)
                self._artist_counts[(artist, site, url)] = (count, skipped)
                mine = [v for k, v in self._artist_counts.items() if k[0] == artist]
                self._status.set_artist_file_count(artist, sum(c for c, _ in mine),
                                                   sum(s for _, s in mine))
            elif kind == "done":
                done_payload, finished = p, True
                break
        self._append_log("".join(text))
        if finished:
            self._finish(done_payload or [])
        self._refresh_bars()
        return finished

    def _finish(self, recap: list) -> None:
        try:                                        # output queued behind "done"
            while True:
                kind, p = self._events.get_nowait()
                if kind == "log":
                    self._append_log(p)
        except queue.Empty:
            pass
        self._progress.end_run()
        self._set_running(False)
        self._append_log("\n── All downloads finished ──\n")
        top = self.winfo_toplevel()
        if any(errs for _l, _c, errs in recap):
            set_taskbar_error(top)
            sep = "═" * 60
            lines = [f"\n{sep}", "  ERROR / WARNING RECAP", sep]
            for label, cmd_str, errs in recap:
                lines += [f"\n  {label}", f"  $ {cmd_str}", *[f"    {e}" for e in errs]]
            lines.append(sep + "\n")
            self._append_log("\n".join(lines))
        else:
            clear_taskbar_progress(top)
            self._append_log("\n── No errors or warnings ──\n")


def build_downloader_page(parent: tk.Frame) -> None:
    DownloaderPage(parent).pack(fill="both", expand=True)