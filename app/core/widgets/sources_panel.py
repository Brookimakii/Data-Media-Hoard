"""
ui/sources_panel.py
-------------------
The status of every source (one URL of one site of one artist) of the current download run.

    Sources                                           ✕
    ┌──────┬────────┬────────┬────────┬────────┬───────┐
    │ All  │  ○     │  ▶     │  ✓     │  ↷     │  ✗    │   click a box to show only those
    │  40  │  12    │  1     │  30    │  5     │  2    │
    │      │not st. │started │success.│skipped │failed │
    └──────┴────────┴────────┴────────┴────────┴───────┘
     ✓  aaassstaro · pixiv              +12 new · ~40 already had
     ▶  aaassstaro · twitter            +3 new
     ○  Agitype01 · bluesky
     …                                              ‹  1 / 3  ›

Nothing scrolls: as many sources as fit are shown, the rest are on the next page (‹ ›, or the
mouse wheel). While "All" is shown the page follows the source being downloaded; flipping a
page yourself stops that until you click a box again.

The states come from core.download_progress.RunProgress, which this panel only reads.

The panel is not tied to downloads: any "model" with keys(), status(key), detail(key),
current and version works. It may also define STATES, LABELS, TITLE, name_of(key),
tip_of(key) and the empty-state texts EMPTY / NO_MATCH (the Uploader's queue does).
"""

from __future__ import annotations

import math
import time
import tkinter as tk
from tkinter import font as tkfont
from typing import Callable

from app.features.downloader.download_progress import (
    FAILED, LABELS, OK, RUNNING, SKIPPED, STATES, WAITING, RunProgress,
)
from app.features.artists.artists_page import _Button
from app.core.shell.theme import (
    ACCENT, ACCENT2, BORDER, COLOR_FAIL, COLOR_OK, COLOR_RUNNING, ENTRY_BG, FG, FG_DIM,
    FONT_BTN, FONT_MONO, PANEL, ROW_ALT, SEL_BG,
)

_UI = FONT_BTN[0]
ROW_H = 28
_REFRESH_MS = 150
_WHEEL_GAP_MS = 180

# glyph and colour of each state
LOOK: dict[str, tuple[str, str]] = {
    WAITING: ("○", FG_DIM),
    RUNNING: ("▶", COLOR_RUNNING),
    OK: ("✓", COLOR_OK),
    SKIPPED: ("↷", ACCENT2),
    FAILED: ("✗", COLOR_FAIL),
    # the Uploader's queue
    "pending": ("○", FG_DIM),
    "uploading": ("▶", COLOR_RUNNING),
    "uploaded": ("✓", COLOR_OK),
    "dnu": ("⊘", COLOR_FAIL),
}


class SourcesPanel(tk.Frame):
    def __init__(self, parent: tk.Misc, progress: RunProgress,
                 on_close: Callable[[], None] | None = None, width: int = 470) -> None:
        # what the model calls its states (default: the download ones)
        self._states = tuple(getattr(progress, "STATES", STATES))
        self._labels = dict(getattr(progress, "LABELS", LABELS))
        super().__init__(parent, bg=PANEL, highlightthickness=1, highlightbackground=BORDER,
                         width=width)
        self._p = progress
        self._font = tkfont.Font(font=FONT_MONO)
        self._filter: str | None = None          # None = every source
        self._page = 0
        self._follow = True
        self._capacity = 1
        self._seen = -1                          # RunProgress.version last drawn
        self._shown: list[tuple[str, str, str]] = []
        self._rows: list[dict] = []
        self._last_wheel = 0.0
        self._job: str | None = None
        self._tip_win: tk.Toplevel | None = None     # the one tooltip (never two at once)
        self._tip_idx = -1
        self._tip_hide_job: str | None = None

        head = tk.Frame(self, bg=PANEL)
        head.pack(side="top", fill="x", padx=12, pady=(10, 6))
        tk.Label(head, text=getattr(progress, "TITLE", "Sources"), bg=PANEL, fg=FG, font=(_UI, 12, "bold")).pack(side="left")
        if on_close:
            x = tk.Label(head, text="✕", bg=PANEL, fg=FG_DIM, font=(_UI, 11), cursor="hand2", padx=4)
            x.pack(side="right")
            x.bind("<Button-1>", lambda _e: on_close())
            x.bind("<Enter>", lambda _e: x.config(fg=ACCENT))
            x.bind("<Leave>", lambda _e: x.config(fg=FG_DIM))

        self._build_chips()
        self._summary = tk.Label(self, text="", bg=PANEL, fg=COLOR_FAIL, font=(_UI, 9),
                                 anchor="w", justify="left", wraplength=420)
        self._summary.pack(side="top", fill="x", padx=12)

        self._pager_row = tk.Frame(self, bg=PANEL)
        self._pager_row.pack(side="bottom", fill="x", padx=12, pady=(4, 10))
        self._prev = _Button(self._pager_row, "‹", lambda: self._flip(-1))
        self._prev.pack(side="left")
        self._next = _Button(self._pager_row, "›", lambda: self._flip(1))
        self._next.pack(side="right")
        self._pager = tk.Label(self._pager_row, text="", bg=PANEL, fg=FG_DIM, font=(_UI, 10))
        self._pager.pack(expand=True)

        # The list never asks for more room than it has: its height sets how many rows fit.
        self._area = tk.Frame(self, bg=PANEL, height=1)
        self._area.pack_propagate(False)
        self._area.pack(side="top", fill="both", expand=True, padx=12)
        self._area.bind("<Configure>", self._on_resize)
        self._hint = tk.Label(self._area, text="", bg=PANEL, fg=FG_DIM, font=(_UI, 10),
                              wraplength=360, justify="center")
        for w in (self, self._area, self._hint):
            self._bind_wheel(w)

        self.pack_propagate(False)
        self.bind("<Destroy>", lambda e: self._tip_close() if e.widget is self else None, add="+")
        self.refresh(force=True)
        self._tick()

    # ══ build ═════════════════════════════════════════════════════════════════
    def _build_chips(self) -> None:
        bar = tk.Frame(self, bg=PANEL)
        bar.pack(side="top", fill="x", padx=12)
        self._chips: dict[str | None, dict] = {}
        items = [(None, "All", FG, "")] + [(s, self._labels[s], LOOK[s][1], LOOK[s][0])
                                           for s in self._states]
        for c, (key, name, color, glyph) in enumerate(items):
            bar.columnconfigure(c, weight=1, uniform="chip")
            box = tk.Frame(bar, bg=ENTRY_BG, cursor="hand2", highlightthickness=1,
                           highlightbackground=BORDER)
            box.grid(row=0, column=c, sticky="nsew", padx=(0 if c == 0 else 3, 0))
            top = tk.Label(box, text=glyph, bg=ENTRY_BG, fg=color, font=(_UI, 10, "bold"))
            top.pack(pady=(4, 0))
            num = tk.Label(box, text="0", bg=ENTRY_BG, fg=color, font=(_UI, 13, "bold"))
            num.pack()
            cap = tk.Label(box, text=name, bg=ENTRY_BG, fg=FG_DIM, font=(_UI, 7))
            cap.pack(pady=(0, 4))
            for w in (box, top, num, cap):
                w.bind("<Button-1>", lambda _e, k=key: self.set_filter(k))
                self._bind_wheel(w)
            self._chips[key] = {"box": box, "num": num, "widgets": (top, num, cap)}

    def _make_row(self, idx: int) -> dict:
        row = tk.Frame(self._area, bg=ENTRY_BG, height=ROW_H)
        row.pack_propagate(False)
        glyph = tk.Label(row, text="", bg=ENTRY_BG, width=2, font=(_UI, 11, "bold"))
        glyph.pack(side="left", padx=(6, 0))
        detail = tk.Label(row, text="", bg=ENTRY_BG, fg=FG_DIM, font=FONT_MONO, anchor="e")
        detail.pack(side="right", padx=(6, 8))
        name = tk.Label(row, text="", bg=ENTRY_BG, fg=FG, font=(_UI, 10), anchor="w")
        name.pack(side="left", fill="x", expand=True, padx=(4, 0))
        d = {"row": row, "glyph": glyph, "name": name, "detail": detail, "idx": idx}
        for w in (row, glyph, name, detail):
            self._bind_wheel(w)
        for w in (row, glyph, name, detail):             # the whole row shows the tooltip
            w.bind("<Enter>", lambda _e, i=idx: self._tip_enter(i), add="+")
            w.bind("<Leave>", lambda _e: self._tip_leave(), add="+")
        return d

    # ══ filter, paging ════════════════════════════════════════════════════════
    def set_filter(self, state: str | None) -> None:
        self._filter = None if state == self._filter else state      # click again: all
        self._follow, self._page = True, 0
        self.refresh(force=True)

    def _flip(self, step: int) -> None:
        self._tip_close()
        self._follow = False
        self._page += step
        self.refresh(force=True)

    def _bind_wheel(self, w: tk.Misc) -> None:
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            w.bind(ev, self._wheel, add="+")

    def _wheel(self, e: tk.Event) -> None:
        now = time.monotonic() * 1000
        if now - self._last_wheel < _WHEEL_GAP_MS:
            return
        self._last_wheel = now
        up = getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0
        self._flip(-1 if up else 1)

    def _on_resize(self, e: tk.Event) -> None:
        cap = max(1, e.height // ROW_H)
        if cap != self._capacity:
            self._capacity = cap
            self.after_idle(lambda: self.refresh(force=True))

    # ══ drawing ═══════════════════════════════════════════════════════════════
    def _tick(self) -> None:
        """Redraw when the run changed (at most every _REFRESH_MS)."""
        if not self.winfo_exists():
            return
        try:
            self.refresh()
        finally:
            self._job = self.after(_REFRESH_MS, self._tick)

    def refresh(self, force: bool = False) -> None:
        if not force and self._p.version == self._seen:
            return
        self._seen = self._p.version
        keys = self._p.keys()
        status = {k: self._p.status(k) for k in keys}

        counts = {s: 0 for s in self._states}
        for s in status.values():
            counts[s] += 1
        self._chips[None]["num"].config(text=str(len(keys)))
        for s in self._states:
            self._chips[s]["num"].config(text=str(counts[s]))
        for key, chip in self._chips.items():
            on = key == self._filter
            for w in (chip["box"], *chip["widgets"]):
                w.config(bg=SEL_BG if on else ENTRY_BG)
            chip["box"].config(highlightbackground=ACCENT if on else BORDER)

        if hasattr(self._p, "summary"):                  # failed sources by kind of problem
            text = self._p.summary()
            self._summary.config(text=("✗ " + text) if text else "")
        self._shown = [k for k in keys if self._filter is None or status[k] == self._filter]
        cap = self._capacity
        pages = max(1, math.ceil(len(self._shown) / cap))
        cur = self._p.current
        if self._follow and self._filter is None and cur in self._shown:
            self._page = self._shown.index(cur) // cap
        self._page = max(0, min(self._page, pages - 1))

        while len(self._rows) < cap:
            self._rows.append(self._make_row(len(self._rows)))
        start = self._page * cap
        for i, d in enumerate(self._rows):
            if i < cap and start + i < len(self._shown):
                key = self._shown[start + i]
                glyph, color = LOOK[status[key]]
                bg = ENTRY_BG if i % 2 == 0 else ROW_ALT
                d["row"].config(bg=bg)
                d["glyph"].config(text=glyph, fg=color, bg=bg)
                d["name"].config(text=self._label_of(key), bg=bg,
                                 fg=FG_DIM if status[key] in (WAITING, "pending") else FG)
                d["detail"].config(text=self._fit(self._p.detail(key)), bg=bg,
                                   fg=COLOR_FAIL if status[key] == FAILED else FG_DIM)
                d["row"].place(x=0, y=i * ROW_H, relwidth=1.0, height=ROW_H - 2)
            else:
                d["row"].place_forget()

        if self._shown:
            self._hint.place_forget()
        else:
            self._hint.config(text=(getattr(self._p, "EMPTY",
                                            "Start a download to see the status of each source here.")
                                    if not keys else getattr(self._p, "NO_MATCH",
                                                             "No source has this status.")))
            self._hint.place(relx=0.5, rely=0.4, anchor="center")
        self._pager.config(text=f"{self._page + 1} / {pages}")
        self._prev.set_enabled(self._page > 0)
        self._next.set_enabled(self._page < pages - 1)

    # ══ tooltip ═══════════════════════════════════════════════════════════════
    # Moving between the row and its labels sends Leave then Enter. The hide is delayed a
    # moment and cancelled by the Enter, so the tooltip neither flickers nor doubles.
    def _tip_enter(self, idx: int) -> None:
        if self._tip_hide_job:
            self.after_cancel(self._tip_hide_job)
            self._tip_hide_job = None
        if self._tip_win is not None and self._tip_idx == idx:
            return
        self._tip_close()
        text = self._tip(idx)
        row = self._rows[idx]["row"] if idx < len(self._rows) else None
        if not text or row is None or not row.winfo_ismapped():
            return
        self._tip_idx = idx
        tw = self._tip_win = tk.Toplevel(self)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{row.winfo_rootx() + 20}+{row.winfo_rooty() + row.winfo_height() + 4}")
        tw.configure(bg=BORDER)
        tk.Label(tw, text=text, bg="#1a1a28", fg=FG, font=FONT_MONO, justify="left",
                 padx=10, pady=6, wraplength=420).pack()

    def _tip_leave(self) -> None:
        if self._tip_hide_job is None:
            self._tip_hide_job = self.after(60, self._tip_close)

    def _tip_close(self) -> None:
        if self._tip_hide_job:
            self.after_cancel(self._tip_hide_job)
        self._tip_hide_job = None
        if self._tip_win is not None:
            self._tip_win.destroy()
            self._tip_win = None
        self._tip_idx = -1

    def _fit(self, text: str) -> str:
        """Cut the detail to at most 55% of the row so it can never hide the name."""
        room = int(max(self._area.winfo_width(), 200) * 0.55) - 24
        if self._font.measure(text) <= room:
            return text
        while text and self._font.measure(text + "…") > room:
            text = text[:-1]
        return text.rstrip(" ·×") + "…"

    def _tip(self, idx: int) -> str:
        i = self._page * self._capacity + idx
        if i >= len(self._shown):
            return ""
        key = self._shown[i]
        if hasattr(self._p, "tip_of"):
            return self._p.tip_of(key)
        artist, site, url = key
        extra = self._p.tip_extra(key) if hasattr(self._p, "tip_extra") else ""
        return f"{LABELS[self._p.status(key)]}\n{artist} · {site}\n{url}{extra}"

    def _label_of(self, key) -> str:
        if hasattr(self._p, "name_of"):
            return self._p.name_of(key)
        return f"{key[0]} · {key[1]}"