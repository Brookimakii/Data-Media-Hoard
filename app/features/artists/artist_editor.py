"""
ui/artist_editor.py
-------------------
The artist list editor (artists.yaml), shown in the Downloader's 🎨 Artist settings dialog.

    ┌ + Add  ⧉ Duplicate  🗑 Delete │ 🔍 search │ Tag ▾ │ Show ▾ ┐
    │ artists (list)      │  name            [● ON]                │
    │  ● aaassstaro       │  tags   a, b, c                    ▾   │
    │  ● Agitype01        │  notes  …                              │
    │  ○ …                │  LINKS  category ▾ │ site ▾ │ url  ↗ ✕ │
    │ ▲ ▼ A→Z             │                                        │
    └ ● unsaved changes                     ↺ Revert   💾 Save ────┘
    A second tab, "Raw YAML", edits the file as text.

Every dropdown is a native menu (tk.Menu) next to an entry: pick a suggestion or type
anything. Edits go into the in-memory list at once; nothing touches the file until Save,
which refuses empty or duplicate names, keeps a `.bak` of the file as it was and keeps any
keys this editor does not know about.

`ArtistEditorPanel.can_close()` asks what to do with unsaved changes; the dialog calls it
before closing.
"""

from __future__ import annotations

import copy
import shutil
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Callable

import yaml

from app.features.artists.artists_page import _Button
from app.core.widgets.scroll import register_scroll_canvas
from app.core.shell.theme import (
    ACCENT, ACCENT2, BORDER, COLOR_FAIL, COLOR_OK, COLOR_RUNNING, ENTRY_BG, FG, FG_DIM, FONT_BTN,
    FONT_MONO, PANEL, ROW_ALT, SEL_BG
)
from app.utils.yaml_io import YAMLError, read_yaml


_UI = FONT_BTN[0]
KNOWN_CATS = ["aggregators", "socials", "paid", "contacts", "streaming"]
FALLBACK_SITES = ["artstation", "bluesky", "danbooru", "deviantart", "furaffinity", "kemono",
                  "pawchive", "pixiv", "tumblr", "twitter"]
_OFF_FG = "#55556a"


# ── pure helpers (no Tk) ──────────────────────────────────────────────────────

def flat_links(media: Any) -> list[tuple[str, str, str]]:
    """media {category: {site: url | [urls]}} → rows (category, site, url), sorted A-Z."""
    out: list[tuple[str, str, str]] = []
    if isinstance(media, dict):
        for cat, sites in sorted(media.items(), key=lambda kv: str(kv[0])):
            if not isinstance(sites, dict):
                continue
            for site, val in sorted(sites.items(), key=lambda kv: str(kv[0])):
                for v in (val if isinstance(val, list) else [val]):
                    out.append((str(cat), str(site), "" if v is None else str(v)))
    return out


def pack_links(rows: list[tuple[str, str, str]]) -> dict:
    """Rows back to media. Rows without site or url are dropped; a site seen twice in a
    category becomes a list of urls."""
    media: dict[str, dict[str, Any]] = {}
    for cat, site, url in rows:
        cat, site, url = (cat.strip() or "socials"), site.strip(), url.strip()
        if not site or not url:
            continue
        sites = media.setdefault(cat, {})
        cur = sites.get(site)
        if cur is None:
            sites[site] = url
        elif isinstance(cur, list):
            cur.append(url)
        else:
            sites[site] = [cur, url]
    return {c: dict(sorted(s.items())) for c, s in sorted(media.items())}


def parse_tags(text: str) -> list[str]:
    seen: list[str] = []
    for t in text.split(","):
        t = t.strip()
        if t and t.lower() not in (s.lower() for s in seen):
            seen.append(t)
    return seen


def problems(artists: list[dict]) -> list[str]:
    """Reasons the list must not be saved."""
    out: list[str] = []
    names: dict[str, int] = {}
    for i, a in enumerate(artists, 1):
        n = str(a.get("name", "")).strip()
        if not n:
            out.append(f"Artist #{i} has no name.")
            continue
        names[n.lower()] = names.get(n.lower(), 0) + 1
    out += [f"The name “{n}” is used {c} times." for n, c in names.items() if c > 1]
    return out


def unique_name(base: str, artists: list[dict]) -> str:
    taken = {str(a.get("name", "")).strip().lower() for a in artists}
    if base.lower() not in taken:
        return base
    n = 2
    while f"{base} {n}".lower() in taken:
        n += 1
    return f"{base} {n}"


# ── widgets ───────────────────────────────────────────────────────────────────

def _menu(parent: tk.Misc, **kw: Any) -> tk.Menu:
    return tk.Menu(parent, tearoff=0, bg=ENTRY_BG, fg=FG, activebackground=SEL_BG,
                   activeforeground=FG, selectcolor=ACCENT, font=(_UI, 10), bd=0, **kw)


def _fill_columns(m: tk.Menu, count: int, i: int, per_col: int = 16) -> bool:
    """columnbreak flag for the i-th item so a long menu never runs off the screen."""
    return bool(i and i % per_col == 0)


class _Combo(tk.Frame):
    """An entry with a ▾ button. The button opens a menu of suggestions; the entry still
    takes any text. `choices()` gives (value, label) pairs, read each time it opens."""

    def __init__(self, parent: tk.Misc, var: tk.StringVar,
                 choices: Callable[[], list[tuple[str, str]]], width: int = 12) -> None:
        super().__init__(parent, bg=BORDER, padx=1, pady=1)
        self._var, self._choices = var, choices
        self.menu: tk.Menu | None = None
        self.entry = tk.Entry(self, textvariable=var, width=width, bg=ENTRY_BG, fg=FG,
                              insertbackground=FG, relief="flat", font=(_UI, 10),
                              highlightthickness=0)
        self.entry.pack(side="left", fill="x", expand=True, ipady=3, padx=(2, 0))
        self.arrow = tk.Label(self, text="▾", bg=ENTRY_BG, fg=FG_DIM, font=(_UI, 10),
                              padx=7, cursor="hand2")
        self.arrow.pack(side="left", fill="y")
        self.arrow.bind("<Button-1>", lambda _e: self.open())
        self.arrow.bind("<Enter>", lambda _e: self.arrow.config(fg=ACCENT))
        self.arrow.bind("<Leave>", lambda _e: self.arrow.config(fg=FG_DIM))

    def build_menu(self) -> tk.Menu:
        m = _menu(self)
        items = self._choices()
        for i, (value, label) in enumerate(items):
            m.add_command(label=label, columnbreak=_fill_columns(m, len(items), i),
                          command=lambda v=value: self._var.set(v))
        if not items:
            m.add_command(label="(nothing to pick)", state="disabled")
        return m

    def open(self) -> None:
        self.menu = m = self.build_menu()
        try:
            m.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())
        finally:
            m.grab_release()


# ── the editor ────────────────────────────────────────────────────────────────

class ArtistEditorPanel(tk.Frame):
    def __init__(self, parent: tk.Misc, path: str | Path,
                 downloadable: Callable[[], set[str]] | None = None,
                 on_saved: Callable[[], None] | None = None) -> None:
        super().__init__(parent, bg=PANEL)
        self._path = Path(path)
        self._downloadable = downloadable or (lambda: set())
        self._on_saved = on_saved
        self._artists: list[dict] = []
        self._view: list[int] = []            # indices (into _artists) shown by the filters
        self._sel: int | None = None
        self._loading = False                 # filling the form: do not treat as an edit
        self._dirty = False
        self._broken = ""                     # why the file could not be read, if so
        self._backed_up = False
        self._rows: list[dict] = []
        self._tag_pool: set[str] = set()
        self._tag_filter = tk.StringVar(value="")        # "" = every tag
        self._show = tk.StringVar(value="all")           # all | on | off
        self._q = tk.StringVar()

        self._build()
        self.load()
        top = self.winfo_toplevel()
        self._save_bind = top.bind("<Control-s>", lambda _e: (self.save(), "break")[1], add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, e: tk.Event) -> None:
        if e.widget is self:
            try:
                self.winfo_toplevel().unbind("<Control-s>", self._save_bind)
            except tk.TclError:
                pass

    # ══ layout ════════════════════════════════════════════════════════════════
    def _build(self) -> None:
        head = tk.Frame(self, bg=PANEL)
        head.pack(side="top", fill="x")
        self._path_lbl = tk.Label(head, text=str(self._path), bg=PANEL, fg=FG_DIM,
                                  font=(_UI, 9), anchor="w")
        self._path_lbl.pack(side="left")

        self._foot = foot = tk.Frame(self, bg=PANEL)
        foot.pack(side="bottom", fill="x", pady=(10, 0))
        self._state = tk.Label(foot, text="", bg=PANEL, fg=FG_DIM, font=(_UI, 10), anchor="w",
                               justify="left")
        self._state.pack(side="left", fill="x", expand=True)
        self._btn_save = _Button(foot, "💾  Save", self.save, "primary")
        self._btn_save.pack(side="right")
        _Button(foot, "↺  Revert", self.revert).pack(side="right", padx=(0, 8))

        self._nb = nb = ttk.Notebook(self)
        nb.pack(side="top", fill="both", expand=True, pady=(6, 0))
        tab_form = tk.Frame(nb, bg=PANEL)
        tab_raw = tk.Frame(nb, bg=PANEL)
        nb.add(tab_form, text="  👤  Artists  ")
        nb.add(tab_raw, text="  Raw YAML  ")
        self._tab_form, self._tab_raw = tab_form, tab_raw
        nb.bind("<<NotebookTabChanged>>", self._on_tab)

        self._build_toolbar(tab_form)
        body = tk.Frame(tab_form, bg=PANEL)
        body.pack(side="top", fill="both", expand=True, pady=(8, 0))
        self._build_list(body)
        self._build_detail(body)
        self._build_raw(tab_raw)

    def _build_toolbar(self, parent: tk.Misc) -> None:
        bar = tk.Frame(parent, bg=PANEL)
        bar.pack(side="top", fill="x", pady=(8, 0))
        _Button(bar, "＋  Add", self.add_artist, "primary").pack(side="left")
        _Button(bar, "⧉  Duplicate", self.duplicate).pack(side="left", padx=(6, 0))
        _Button(bar, "🗑  Delete", self.delete, "danger").pack(side="left", padx=(6, 0))

        box = tk.Frame(bar, bg=ENTRY_BG, highlightthickness=1, highlightbackground=BORDER)
        box.pack(side="left", padx=(18, 0))
        tk.Label(box, text="🔍", bg=ENTRY_BG, fg=FG_DIM, font=(_UI, 10)).pack(side="left", padx=(8, 0))
        tk.Entry(box, textvariable=self._q, width=22, bg=ENTRY_BG, fg=FG, insertbackground=FG,
                 relief="flat", font=(_UI, 10)).pack(side="left", padx=6, pady=5)
        self._q.trace_add("write", lambda *_: self._filters_changed())

        self._tag_btn = tk.Menubutton(bar, text="Tag ▾", bg=ENTRY_BG, fg=FG, font=FONT_BTN,
                                      activebackground=SEL_BG, activeforeground=FG, relief="flat",
                                      padx=12, pady=6, cursor="hand2", highlightthickness=0)
        self._tag_btn.pack(side="left", padx=(8, 0))
        self._tag_menu = _menu(self._tag_btn, postcommand=self._fill_tag_filter_menu)
        self._tag_btn.config(menu=self._tag_menu)

        self._show_btn = tk.Menubutton(bar, text="Show: all ▾", bg=ENTRY_BG, fg=FG, font=FONT_BTN,
                                       activebackground=SEL_BG, activeforeground=FG, relief="flat",
                                       padx=12, pady=6, cursor="hand2", highlightthickness=0)
        self._show_btn.pack(side="left", padx=(6, 0))
        sm = _menu(self._show_btn)
        for value, label in (("all", "All artists"), ("on", "Switched on"), ("off", "Switched off")):
            sm.add_radiobutton(label=label, variable=self._show, value=value,
                               command=self._filters_changed)
        self._show_btn.config(menu=sm)

    def _build_list(self, parent: tk.Misc) -> None:
        col = tk.Frame(parent, bg=PANEL, width=270)
        col.pack(side="left", fill="y")
        col.pack_propagate(False)
        under = tk.Frame(col, bg=PANEL)
        under.pack(side="bottom", fill="x", pady=(6, 0))
        _Button(under, "▲", lambda: self.move(-1)).pack(side="left")
        _Button(under, "▼", lambda: self.move(1)).pack(side="left", padx=(6, 0))
        _Button(under, "A→Z", self.sort_az).pack(side="left", padx=(6, 0))
        self._count = tk.Label(under, text="", bg=PANEL, fg=FG_DIM, font=(_UI, 9))
        self._count.pack(side="right")

        wrap = tk.Frame(col, bg=BORDER, padx=1, pady=1)
        wrap.pack(side="top", fill="both", expand=True)
        sb = ttk.Scrollbar(wrap, orient="vertical")
        self._list = tk.Listbox(wrap, bg=ENTRY_BG, fg=FG, selectbackground=SEL_BG,
                                selectforeground=ACCENT2, activestyle="none", relief="flat",
                                highlightthickness=0, exportselection=False, font=(_UI, 10))
        sb.config(command=self._list.yview)
        self._list.pack(side="left", fill="both", expand=True)

        def sb_set(lo: str, hi: str) -> None:             # the scrollbar only exists when needed
            if float(lo) <= 0.0 and float(hi) >= 1.0:
                sb.pack_forget()
            elif not sb.winfo_manager():
                sb.pack(side="right", fill="y", before=self._list)
            sb.set(lo, hi)

        self._list.config(yscrollcommand=sb_set)
        self._list.bind("<<ListboxSelect>>", self._on_pick)

    def _build_detail(self, parent: tk.Misc) -> None:
        self._detail = tk.Frame(parent, bg=PANEL)
        self._detail.pack(side="left", fill="both", expand=True, padx=(16, 0))
        self._empty = tk.Label(self._detail, text="Select an artist, or add one.", bg=PANEL,
                               fg=FG_DIM, font=(_UI, 11))
        # the form scrolls: with many links the bottom used to be cut off
        self._form_outer = tk.Frame(self._detail, bg=PANEL)
        canvas = tk.Canvas(self._form_outer, bg=PANEL, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(self._form_outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=lambda lo, hi: self._form_sb(sb, lo, hi))
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        form = self._form = tk.Frame(canvas, bg=PANEL)
        win = canvas.create_window(0, 0, window=form, anchor="nw")
        form.columnconfigure(1, weight=1)
        form.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        register_scroll_canvas(canvas)                     # the mouse wheel scrolls it
        self._form_canvas = canvas

        self._v_name, self._v_tags = tk.StringVar(), tk.StringVar()
        self._v_on = tk.BooleanVar(value=True)

        def cap(row: int, text: str) -> None:
            tk.Label(form, text=text, bg=PANEL, fg=FG_DIM, font=(_UI, 9, "bold"), anchor="nw"
                     ).grid(row=row, column=0, sticky="nw", padx=(0, 12), pady=(8, 0))

        cap(0, "NAME")
        row0 = tk.Frame(form, bg=PANEL)
        row0.grid(row=0, column=1, sticky="ew", pady=(8, 0))
        self._name_entry = self._entry(row0, self._v_name)
        self._name_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self._on_btn = tk.Label(row0, text="", font=(_UI, 10, "bold"), padx=12, pady=5,
                                cursor="hand2", width=7)
        self._on_btn.pack(side="left", padx=(8, 0))
        self._on_btn.bind("<Button-1>", lambda _e: self._toggle_on())

        cap(1, "TAGS")
        row1 = tk.Frame(form, bg=PANEL)
        row1.grid(row=1, column=1, sticky="ew", pady=(8, 0))
        self._tags_combo = _Combo(row1, self._v_tags, lambda: [], width=40)
        self._tags_combo.pack(side="left", fill="x", expand=True)
        self._tags_combo.build_menu = self._build_tags_menu            # type: ignore[method-assign]
        tk.Label(row1, text="comma-separated", bg=PANEL, fg=FG_DIM, font=(_UI, 9)
                 ).pack(side="left", padx=(8, 0))

        cap(2, "NOTES")
        self._notes = tk.Text(form, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief="flat",
                              font=(_UI, 10), height=4, wrap="word", padx=6, pady=4,
                              highlightthickness=1, highlightbackground=BORDER,
                              highlightcolor=ACCENT)
        self._notes.grid(row=2, column=1, sticky="ew", pady=(8, 0))
        self._notes.bind("<KeyRelease>", lambda _e: self._changed())
        self._notes.bind("<FocusOut>", lambda _e: self._changed())

        tk.Frame(form, bg=BORDER, height=1).grid(row=3, column=0, columnspan=2, sticky="ew",
                                                 pady=(14, 0))
        lh = tk.Frame(form, bg=PANEL)
        lh.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 4))
        tk.Label(lh, text="LINKS", bg=PANEL, fg=ACCENT2, font=(_UI, 10, "bold")).pack(side="left")
        tk.Label(lh, text="  ⬇ = the Downloader fetches this site", bg=PANEL, fg=FG_DIM,
                 font=(_UI, 9)).pack(side="left")
        _Button(lh, "＋  Link", lambda: self.add_link()).pack(side="right")

        cols = tk.Frame(form, bg=PANEL)
        cols.grid(row=5, column=0, columnspan=2, sticky="ew")
        self._links = tk.Frame(form, bg=PANEL)
        self._links.grid(row=6, column=0, columnspan=2, sticky="ew")
        self._links.columnconfigure(2, weight=1)
        for c, (text, w) in enumerate((("category", 15), ("site", 17), ("url", 0))):
            tk.Label(self._links, text=text, bg=PANEL, fg=FG_DIM, font=(_UI, 9), anchor="w"
                     ).grid(row=0, column=c, sticky="w", padx=(0, 6))

        for v in (self._v_name, self._v_tags):
            v.trace_add("write", lambda *_: self._changed())

    @staticmethod
    def _form_sb(sb: ttk.Scrollbar, lo: str, hi: str) -> None:
        """Scrollbar only when the form is taller than the window."""
        sb.set(lo, hi)
        if float(lo) <= 0.0 and float(hi) >= 1.0:
            sb.pack_forget()
        elif not sb.winfo_manager():
            sb.pack(side="right", fill="y")

    @staticmethod
    def _entry(parent: tk.Misc, var: tk.StringVar, width: int = 20) -> tk.Entry:
        return tk.Entry(parent, textvariable=var, width=width, bg=ENTRY_BG, fg=FG,
                        insertbackground=FG, relief="flat", font=(_UI, 10),
                        highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT)

    def _build_raw(self, parent: tk.Misc) -> None:
        bar = tk.Frame(parent, bg=PANEL)
        bar.pack(side="top", fill="x", pady=(8, 4))
        tk.Label(bar, text="The file as text. Saving here keeps your comments and layout.",
                 bg=PANEL, fg=FG_DIM, font=(_UI, 9)).pack(side="left")
        self._raw_state = tk.Label(bar, text="", bg=PANEL, fg=FG_DIM, font=(_UI, 9))
        self._raw_state.pack(side="right")
        wrap = tk.Frame(parent, bg=BORDER, padx=1, pady=1)
        wrap.pack(side="top", fill="both", expand=True)
        sb = ttk.Scrollbar(wrap, orient="vertical")
        self._raw = tk.Text(wrap, bg="#0a0a10", fg=FG, insertbackground=ACCENT, relief="flat",
                            font=FONT_MONO, wrap="none", undo=True, highlightthickness=0,
                            yscrollcommand=sb.set)
        sb.config(command=self._raw.yview)
        sb.pack(side="right", fill="y")
        self._raw.pack(side="left", fill="both", expand=True)
        self._raw.bind("<KeyRelease>", lambda _e: self._raw_edited())
        self._raw_dirty = False

    # ══ data ══════════════════════════════════════════════════════════════════
    def load(self) -> None:
        """(Re)read the file, dropping unsaved edits."""
        self._artists, self._broken = [], ""
        self._dirty = self._raw_dirty = False
        text = ""
        if self._path.exists():
            try:
                text = self._path.read_text(encoding="utf-8")
            except OSError as e:
                self._broken = f"Cannot read the file: {e}"
        if not self._broken and text.strip():
            try:
                data = read_yaml(self._path)
                items = data.get("artists") if isinstance(data, dict) else None
                if not isinstance(items, list):
                    raise YAMLError("The file has no `artists:` list.")
                self._artists = [copy.deepcopy(a) for a in items if isinstance(a, dict)]
            except YAMLError as e:
                self._broken = str(e).splitlines()[0]
        self._set_raw(text)
        self._tag_pool = set(self._live_tags())
        self._sel = 0 if self._artists else None
        self._refresh_list(keep=self._sel)
        self._update_state()

    def _commit(self) -> None:
        """Copy the form into the selected artist."""
        if self._sel is None or self._loading:
            return
        a = self._artists[self._sel]
        a["name"] = self._v_name.get().strip()
        a["enabled"] = bool(self._v_on.get())
        tags = parse_tags(self._v_tags.get())
        self._tag_pool.update(tags)
        a.pop("tags", None)
        if tags:
            a["tags"] = tags
        notes = self._notes.get("1.0", "end").strip()
        a.pop("notes", None)
        if notes:
            a["notes"] = notes
        media = pack_links([(r["cat"].get(), r["site"].get(), r["url"].get()) for r in self._rows])
        a.pop("media", None)
        if media:
            a["media"] = media

    def _changed(self) -> None:
        if self._loading or self._sel is None:
            return
        self._commit()
        self._dirty = True
        self._refresh_row(self._sel)
        self._update_state()

    # ══ list ══════════════════════════════════════════════════════════════════
    def _live_tags(self) -> list[str]:
        """Tags some artist has right now (what the filter can find)."""
        return sorted({str(t) for a in self._artists for t in (a.get("tags") or [])}, key=str.lower)

    def _all_tags(self) -> list[str]:
        """Tags for the picker: those in use plus every one seen since the file was loaded, so a
        tag you just unticked can be ticked again."""
        return sorted(set(self._live_tags()) | self._tag_pool, key=str.lower)

    def _label(self, a: dict) -> str:
        on = a.get("enabled", True) is not False
        return f"{'●' if on else '○'}  {a.get('name') or '(no name)'}"

    def _visible(self, a: dict) -> bool:
        q = self._q.get().strip().lower()
        if q and q not in str(a.get("name", "")).lower() and not any(
                q in str(t).lower() for t in (a.get("tags") or [])):
            return False
        tag = self._tag_filter.get()
        if tag and tag.lower() not in (str(t).lower() for t in (a.get("tags") or [])):
            return False
        on = a.get("enabled", True) is not False
        return self._show.get() == "all" or (self._show.get() == "on") == on

    def _filtering(self) -> bool:
        return bool(self._q.get().strip() or self._tag_filter.get() or self._show.get() != "all")

    def _refresh_list(self, keep: int | None = None) -> None:
        self._view = [i for i, a in enumerate(self._artists) if self._visible(a)]
        if keep is not None and keep not in self._view:
            keep = self._view[0] if self._view else None
        self._list.delete(0, "end")
        for pos, i in enumerate(self._view):
            self._list.insert("end", self._label(self._artists[i]))
            self._paint(pos, self._artists[i])
        self._count.config(text=f"{len(self._view)} / {len(self._artists)}")
        self._select(keep)

    def _paint(self, pos: int, a: dict) -> None:
        on = a.get("enabled", True) is not False
        self._list.itemconfig(pos, fg=FG if on else _OFF_FG,
                              bg=ENTRY_BG if pos % 2 == 0 else ROW_ALT)

    def _refresh_row(self, i: int) -> None:
        if i not in self._view:
            return
        pos = self._view.index(i)
        self._list.delete(pos)
        self._list.insert(pos, self._label(self._artists[i]))
        self._paint(pos, self._artists[i])
        self._list.selection_set(pos)
        self._on_btn_paint()

    def _select(self, i: int | None) -> None:
        self._sel = i
        self._list.selection_clear(0, "end")
        if i is not None and i in self._view:
            pos = self._view.index(i)
            self._list.selection_set(pos)
            self._list.see(pos)
        self._show_detail()

    def _on_pick(self, _e: tk.Event | None = None) -> None:
        sel = self._list.curselection()
        if sel and sel[0] < len(self._view) and self._view[sel[0]] != self._sel:
            self._select(self._view[sel[0]])

    def _filters_changed(self) -> None:
        tag = self._tag_filter.get()
        self._tag_btn.config(text=f"Tag: {tag} ▾" if tag else "Tag ▾", fg=ACCENT if tag else FG)
        s = self._show.get()
        self._show_btn.config(text={"all": "Show: all ▾", "on": "Show: on ▾", "off": "Show: off ▾"}[s],
                              fg=FG if s == "all" else ACCENT)
        self._refresh_list(keep=self._sel)

    def _fill_tag_filter_menu(self) -> None:
        m = self._tag_menu
        m.delete(0, "end")
        m.add_radiobutton(label="Every tag", variable=self._tag_filter, value="",
                          command=self._filters_changed)
        tags = self._live_tags()
        if tags:
            m.add_separator()
        for i, t in enumerate(tags):
            m.add_radiobutton(label=t, variable=self._tag_filter, value=t,
                              columnbreak=_fill_columns(m, len(tags), i, 20),
                              command=self._filters_changed)

    # ── list actions ──────────────────────────────────────────────────────────
    def _mark_changed(self, status: str = "") -> None:
        self._dirty = True
        self._update_state(status)

    def add_artist(self) -> None:
        self._commit()
        self._clear_filters()
        self._artists.append({"name": unique_name("New artist", self._artists), "enabled": True})
        self._refresh_list(keep=len(self._artists) - 1)
        self._mark_changed()
        self._name_entry.focus_set()
        self._name_entry.select_range(0, "end")

    def duplicate(self) -> None:
        if self._sel is None:
            return
        self._commit()
        a = copy.deepcopy(self._artists[self._sel])
        a["name"] = unique_name(f"{a.get('name', 'artist')} copy", self._artists)
        self._artists.insert(self._sel + 1, a)
        self._clear_filters()
        self._refresh_list(keep=self._sel + 1)
        self._mark_changed()

    def delete(self) -> None:
        if self._sel is None:
            return
        name = self._artists[self._sel].get("name") or "this artist"
        if not messagebox.askyesno(
                "Delete artist", f"Delete “{name}” from the list?\n\n"
                "To keep it but stop downloading it, switch it off instead.",
                parent=self.winfo_toplevel()):
            return
        i = self._sel
        del self._artists[i]
        self._sel = None
        self._refresh_list(keep=min(i, len(self._artists) - 1) if self._artists else None)
        self._mark_changed()

    def move(self, step: int) -> None:
        if self._sel is None:
            return
        if self._filtering():
            self._update_state("Clear the search and filters to change the order.", warn=True)
            return
        j = self._sel + step
        if not 0 <= j < len(self._artists):
            return
        self._commit()
        self._artists[self._sel], self._artists[j] = self._artists[j], self._artists[self._sel]
        self._refresh_list(keep=j)
        self._mark_changed()

    def sort_az(self) -> None:
        if not self._artists:
            return
        self._commit()
        cur = self._artists[self._sel] if self._sel is not None else None
        self._artists.sort(key=lambda a: str(a.get("name", "")).lower())
        self._refresh_list(keep=next((i for i, a in enumerate(self._artists) if a is cur), None))
        self._mark_changed()

    def _clear_filters(self) -> None:
        self._q.set("")
        self._tag_filter.set("")
        self._show.set("all")
        self._filters_changed()

    # ══ detail form ═══════════════════════════════════════════════════════════
    def _show_detail(self) -> None:
        self._form_outer.pack_forget()
        self._empty.pack_forget()
        if self._sel is None:
            self._empty.pack(expand=True)
            return
        self._form_outer.pack(fill="both", expand=True)
        self._form_canvas.yview_moveto(0)
        a = self._artists[self._sel]
        self._loading = True
        try:
            self._v_name.set(str(a.get("name", "")))
            self._v_on.set(a.get("enabled", True) is not False)
            self._v_tags.set(", ".join(str(t) for t in (a.get("tags") or [])))
            self._notes.delete("1.0", "end")
            self._notes.insert("1.0", str(a.get("notes") or ""))
            self._rebuild_links(flat_links(a.get("media")))
        finally:
            self._loading = False
        self._on_btn_paint()

    def _on_btn_paint(self) -> None:
        on = self._v_on.get()
        self._on_btn.config(text="● ON" if on else "○ OFF", fg="#0f0f13" if on else FG_DIM,
                            bg=COLOR_OK if on else ENTRY_BG)

    def _toggle_on(self) -> None:
        self._v_on.set(not self._v_on.get())
        self._changed()
        self._on_btn_paint()

    def _site_choices(self) -> list[tuple[str, str]]:
        dl = {s.lower() for s in self._downloadable()}
        seen = {str(s).lower() for a in self._artists for _c, s, _u in flat_links(a.get("media"))}
        names = sorted(dl | seen | set(FALLBACK_SITES))
        return [(s, f"⬇  {s}" if s in dl else f"     {s}") for s in names if s]

    def _cat_choices(self) -> list[tuple[str, str]]:
        seen = {c for a in self._artists for c, _s, _u in flat_links(a.get("media"))}
        return [(c, c) for c in KNOWN_CATS + sorted(seen - set(KNOWN_CATS))]

    def _build_tags_menu(self) -> tk.Menu:
        """Tags of every artist as check boxes: ticking one adds it to this artist."""
        m = _menu(self._tags_combo)
        have = {t.lower() for t in parse_tags(self._v_tags.get())}
        tags = self._all_tags()
        for i, t in enumerate(tags):
            var = tk.BooleanVar(value=t.lower() in have)
            m.add_checkbutton(label=t, variable=var, columnbreak=_fill_columns(m, len(tags), i, 20),
                              command=lambda t=t, v=var: self._toggle_tag(t, v.get()))
        if not tags:
            m.add_command(label="(no tags yet: type one)", state="disabled")
        return m

    def _toggle_tag(self, tag: str, on: bool) -> None:
        cur = parse_tags(self._v_tags.get())
        cur = [t for t in cur if t.lower() != tag.lower()]
        if on:
            cur.append(tag)
        self._v_tags.set(", ".join(cur))

    def _rebuild_links(self, rows: list[tuple[str, str, str]]) -> None:
        for r in self._rows:
            for w in r["widgets"]:
                w.destroy()
        self._rows = []
        for cat, site, url in rows:
            self.add_link(cat, site, url, _focus=False)

    def add_link(self, cat: str = "socials", site: str = "", url: str = "",
                 _focus: bool = True) -> None:
        if self._sel is None:
            return
        n = len(self._rows) + 1
        v_cat, v_site, v_url = tk.StringVar(value=cat), tk.StringVar(value=site), tk.StringVar(value=url)
        c_cat = _Combo(self._links, v_cat, self._cat_choices, width=11)
        c_site = _Combo(self._links, v_site, self._site_choices, width=13)
        e_url = self._entry(self._links, v_url)
        e_url.config(width=30)
        open_b = tk.Label(self._links, text="↗", bg=PANEL, fg=FG_DIM, font=(_UI, 11), padx=6,
                          cursor="hand2")
        del_b = tk.Label(self._links, text="✕", bg=PANEL, fg=FG_DIM, font=(_UI, 11), padx=6,
                         cursor="hand2")
        c_cat.grid(row=n, column=0, sticky="w", padx=(0, 6), pady=2)
        c_site.grid(row=n, column=1, sticky="w", padx=(0, 6), pady=2)
        e_url.grid(row=n, column=2, sticky="ew", padx=(0, 4), pady=2, ipady=4)
        open_b.grid(row=n, column=3, pady=2)
        del_b.grid(row=n, column=4, pady=2)
        row = {"cat": v_cat, "site": v_site, "url": v_url,
               "widgets": [c_cat, c_site, e_url, open_b, del_b]}
        self._rows.append(row)

        def paint(*_a: Any) -> None:
            site_l = v_site.get().strip().lower()
            c_site.entry.config(fg=ACCENT if site_l in {s.lower() for s in self._downloadable()} else FG)
            u = v_url.get().strip()
            e_url.config(fg=COLOR_FAIL if u and not u.lower().startswith(("http://", "https://")) else FG)

        for v in (v_cat, v_site, v_url):
            v.trace_add("write", lambda *_a: (paint(), self._changed()))
        paint()
        open_b.bind("<Button-1>", lambda _e: v_url.get().strip() and webbrowser.open(v_url.get().strip()))
        open_b.bind("<Enter>", lambda _e: open_b.config(fg=ACCENT))
        open_b.bind("<Leave>", lambda _e: open_b.config(fg=FG_DIM))
        del_b.bind("<Button-1>", lambda _e, r=row: self._remove_link(r))
        del_b.bind("<Enter>", lambda _e: del_b.config(fg=COLOR_FAIL))
        del_b.bind("<Leave>", lambda _e: del_b.config(fg=FG_DIM))
        if _focus:
            e_url.focus_set()
            self._changed()

    def _remove_link(self, row: dict) -> None:
        for w in row["widgets"]:
            w.destroy()
        self._rows.remove(row)
        for n, r in enumerate(self._rows, 1):               # close the gap
            for c, w in enumerate(r["widgets"]):
                w.grid_configure(row=n)
        self._changed()

    # ══ raw tab ═══════════════════════════════════════════════════════════════
    def _set_raw(self, text: str) -> None:
        self._raw.delete("1.0", "end")
        self._raw.insert("1.0", text)
        self._raw.edit_reset()
        self._raw_dirty = False
        self._raw_state.config(text="", fg=FG_DIM)

    def _raw_edited(self) -> None:
        self._raw_dirty = True
        self._dirty = True
        try:
            yaml.safe_load(self._raw.get("1.0", "end"))
            self._raw_state.config(text="✓ valid YAML", fg=COLOR_OK)
        except yaml.YAMLError as e:
            self._raw_state.config(text=f"✗ {str(e).splitlines()[0]}", fg=COLOR_FAIL)
        self._update_state()

    def _parse_raw(self) -> list[dict] | None:
        """The artists in the text, or None (with a message) if it cannot be used."""
        try:
            data = yaml.safe_load(self._raw.get("1.0", "end"))
        except yaml.YAMLError as e:
            self._update_state(f"The YAML is not valid: {str(e).splitlines()[0]}", warn=True)
            return None
        items = data.get("artists") if isinstance(data, dict) else None
        if not isinstance(items, list):
            self._update_state("The text needs an `artists:` list at the top.", warn=True)
            return None
        return [copy.deepcopy(a) for a in items if isinstance(a, dict)]

    def _on_tab(self, _e: tk.Event | None = None) -> None:
        to_raw = self._nb.index(self._nb.select()) == 1
        if to_raw:
            if self._dirty and not self._raw_dirty and not self._broken:
                self._commit()
                self._set_raw(self._dump_model())          # show the edits made in the form
            return
        if self._raw_dirty:                                 # leaving the raw tab with edits
            items = self._parse_raw()
            if items is None:
                self._nb.select(self._tab_raw)
                return
            self._artists, self._broken = items, ""
            self._raw_dirty = False
            self._refresh_list(keep=0 if items else None)
            self._update_state()

    def _dump_model(self) -> str:
        existing: dict = {}
        try:
            data = read_yaml(self._path) if self._path.exists() else {}
            existing = dict(data) if isinstance(data, dict) else {}
        except YAMLError:
            pass
        existing["artists"] = copy.deepcopy(self._artists)
        return yaml.dump(existing, allow_unicode=True, sort_keys=False)

    # ══ save, revert, close ═══════════════════════════════════════════════════
    def _backup(self) -> None:
        if self._backed_up or not self._path.exists():
            return
        try:
            shutil.copy2(self._path, self._path.with_name(self._path.name + ".bak"))
            self._backed_up = True
        except OSError:
            pass                                            # a failed backup must not block saving

    def save(self) -> bool:
        on_raw = self._nb.index(self._nb.select()) == 1
        if on_raw:
            items = self._parse_raw()
            if items is None:
                return False
            bad = problems(items)
            if bad:
                self._update_state(bad[0], warn=True)
                return False
            text = self._raw.get("1.0", "end")
        else:
            if self._broken:
                self._update_state(
                    f"The file could not be read ({self._broken}). Fix it in the Raw YAML tab.",
                    warn=True)
                return False
            self._commit()
            bad = problems(self._artists)
            if bad:
                self._update_state(bad[0], warn=True)
                return False
            text = self._dump_model()
        self._backup()
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(text, encoding="utf-8")
        except OSError as e:
            self._update_state(f"Could not save: {e}", warn=True)
            return False
        if on_raw:
            self._artists, self._broken = items, ""
            self._refresh_list(keep=self._sel if self._sel is not None and self._sel < len(items) else 0)
        else:
            self._set_raw(text)
        self._dirty = self._raw_dirty = False
        self._update_state(f"✓ Saved {len(self._artists)} artists.", ok=True)
        if self._on_saved:
            self._on_saved()
        return True

    def revert(self) -> None:
        if self._dirty and not messagebox.askyesno(
                "Revert", "Throw away your unsaved changes and reload the file?",
                parent=self.winfo_toplevel()):
            return
        self.load()
        self._update_state("Reloaded from the file.")

    def can_close(self) -> bool:
        """False if the user chose to stay (unsaved changes)."""
        if not self._dirty:
            return True
        ans = messagebox.askyesnocancel(
            "Unsaved changes", "Save your changes to the artist list before closing?",
            parent=self.winfo_toplevel())
        if ans is None:
            return False
        return self.save() if ans else True

    # ══ status ════════════════════════════════════════════════════════════════
    def _update_state(self, msg: str = "", ok: bool | None = None, warn: bool = False) -> None:
        if msg:
            fg = COLOR_FAIL if warn else (COLOR_OK if ok else FG_DIM)
            self._state.config(text=msg, fg=fg)
        elif self._broken:
            self._state.config(text=f"⚠ {self._broken}", fg=COLOR_FAIL)
        else:
            bad = problems(self._artists)
            if bad:
                self._state.config(text=f"⚠ {bad[0]}", fg=COLOR_FAIL)
            elif self._dirty:
                self._state.config(text="● unsaved changes  (Ctrl+S saves)", fg=COLOR_RUNNING)
            else:
                self._state.config(text=f"{len(self._artists)} artists", fg=FG_DIM)
        self._btn_save.set_enabled(not self._broken or self._nb.index(self._nb.select()) == 1)