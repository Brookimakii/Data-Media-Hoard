"""
ui/downloader_settings_ui.py
----------------------------
The two dialogs the Downloader puts in the header (see ui/features.py):

    ⚙  Downloader settings   only what concerns downloading: the config file, the artist
                             list file, the download folder, one-at-a-time or parallel
    🎨 Artist settings       the artist editor itself (ui/artist_editor.py)

Everything saves as soon as a field is left, and the Downloader page picks the change
up at once (core.downloader_settings notifies it); there is no Save button.
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import asdict
from pathlib import Path
from tkinter import filedialog

from app.features.downloader import downloader_settings as ds
from app.core.data.catalogue import get_downloadable_sites, load_config
from app.core.shell.theme import (
    ACCENT, BORDER, ENTRY_BG, FG, FG_DIM, FONT_BTN, FONT_SUB, PANEL,
)
from app.features.tags.booru_settings_ui import _button

_UI = FONT_BTN[0]
_YAML = [("YAML files", "*.yaml *.yml"), ("All files", "*.*")]


def _app_root(body: tk.Misc) -> tk.Misc:
    """The main window (the dialog is a Toplevel of it)."""
    dlg = body.winfo_toplevel()
    return getattr(dlg, "master", None) or dlg


def _caption(parent: tk.Misc, text: str, pady: tuple[int, int] = (0, 0)) -> None:
    tk.Label(parent, text=text, bg=PANEL, fg=FG_DIM, font=(_UI, 9), anchor="w"
             ).pack(fill="x", pady=pady)


def _note(parent: tk.Misc, text: str) -> None:
    tk.Label(parent, text=text, bg=PANEL, fg=FG_DIM, font=FONT_SUB, anchor="w",
             justify="left", wraplength=480).pack(fill="x", pady=(2, 0))


def _entry_row(parent: tk.Misc, var: tk.StringVar, commit, browse) -> tk.Frame:
    """An entry that saves when left or on Enter, with a Browse… button."""
    row = tk.Frame(parent, bg=PANEL)
    row.pack(fill="x", pady=(0, 2))
    e = tk.Entry(row, textvariable=var, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief="flat",
                 highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
                 font=(_UI, 10), width=44)
    e.pack(side="left", fill="x", expand=True, ipady=4)
    e.bind("<FocusOut>", lambda _e: commit())
    e.bind("<Return>", lambda _e: commit())
    _button(row, "Browse…", browse).pack(side="left", padx=(8, 0))
    return row


# ── ⚙ Downloader settings ─────────────────────────────────────────────────────

# folders kept in the config file: (config key, caption, default)
_FOLDERS = (("download_dir", "Download dir  (where the files go)", "./download"),
            ("archives_dir", "Archive dir  (gallery-dl's record of what was already downloaded)",
             "./archives"),
            ("log_dir", "Log dir  (one log file per download run)", "./logs"))


def _raw_config(path: str) -> dict:
    """The config file as written (no defaults merged in); {} if missing or unreadable."""
    from app.utils.yaml_io import read_yaml
    try:
        data = read_yaml(path)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _catalogue_sites(path: str) -> set[str]:
    """Every site used by the artists of the list (to offer them as choices)."""
    from app.core.data.catalogue import load_artists
    out: set[str] = set()
    try:
        for a in load_artists(path):
            for entries in (a.get("media") or {}).values():
                if isinstance(entries, dict):
                    out.update(str(k) for k in entries)
    except Exception:
        pass
    return out


def build_downloader_settings(body: tk.Frame) -> None:
    cur = ds.load()
    raw = _raw_config(cur.config_path)
    v_cfg = tk.StringVar(value=cur.config_path)
    v_cat = tk.StringVar(value=cur.catalogue_path)
    v_dirs = {k: tk.StringVar(value=str(raw.get(k) or default)) for k, _c, default in _FOLDERS}
    if cur.output_dir:                                # an older "download folder" setting
        v_dirs["download_dir"].set(cur.output_dir)
    v_par = tk.BooleanVar(value=cur.parallel)
    v_max = tk.StringVar(value=str(cur.max_parallel))
    sites_on = {str(x) for x in (raw.get("downloadable_sites") or [])}
    site_vars: dict[str, tk.BooleanVar] = {}
    sites_box: list[tk.Frame] = []
    note_var = tk.StringVar(value="")

    def write_config() -> None:
        """Save the folders and the site list into the config file (only what changed)."""
        c = ds.load()
        now = _raw_config(c.config_path)
        changes: dict = {}
        for k, _c, default in _FOLDERS:
            val = v_dirs[k].get().strip()
            if val and val != str(now.get(k) or ""):
                changes[k] = val
        picked = sorted(n for n, v in site_vars.items() if v.get())
        if site_vars and picked != sorted(str(x) for x in (now.get("downloadable_sites") or [])):
            changes["downloadable_sites"] = picked
        if not changes:
            return
        try:
            ds.update_config_keys(c.config_path, changes)
            note_var.set("✓ Saved in " + Path(c.config_path).name)
        except Exception as e:
            note_var.set(f"✗ Could not save: {e}")

    def commit() -> None:
        new = ds.load()
        new.config_path = v_cfg.get()
        new.catalogue_path = v_cat.get()
        new.output_dir = ""                           # the download dir now lives in the config
        new.parallel = v_par.get()
        try:
            new.max_parallel = int(v_max.get().strip())
        except ValueError:
            pass                                      # keep the previous number
        new.clamp()
        v_max.set(str(new.max_parallel))
        changed = asdict(new) != asdict(ds.load())
        if changed:
            ds.save(new)
        write_config()

    def browse_file(var: tk.StringVar, title: str):
        def go() -> None:
            p = filedialog.askopenfilename(parent=body.winfo_toplevel(), title=title,
                                           filetypes=_YAML)
            if p:
                var.set(p)
                commit()
        return go

    def browse_dir(var: tk.StringVar, title: str):
        def go() -> None:
            p = filedialog.askdirectory(parent=body.winfo_toplevel(), title=title)
            if p:
                var.set(p)
                commit()
        return go

    def edit_config() -> None:
        from app.features.artists.yaml_editor import open_yaml_editor
        commit()
        c = ds.load()
        open_yaml_editor(_app_root(body), c.catalogue_path, c.config_path,
                         on_saved=ds.notify, initial_tab="config", show_artists=False)

    def draw_sites() -> None:
        for w in sites_box[0].winfo_children():
            w.destroy()
        cols = 4
        for i, name in enumerate(sorted(site_vars, key=str.lower)):
            tk.Checkbutton(sites_box[0], text=name, variable=site_vars[name], command=commit,
                           bg=PANEL, fg=FG, selectcolor=ENTRY_BG, activebackground=PANEL,
                           activeforeground=FG, font=(_UI, 10), highlightthickness=0, bd=0,
                           anchor="w").grid(row=i // cols, column=i % cols, sticky="w", padx=(0, 14))

    def add_site(_e=None) -> None:
        name = v_new.get().strip().lower()
        if not name:
            return
        if name not in site_vars:
            site_vars[name] = tk.BooleanVar(value=True)
        else:
            site_vars[name].set(True)
        v_new.set("")
        draw_sites()
        commit()

    _caption(body, "Config file  (gallery-dl settings, sites to download, folders)")
    row = _entry_row(body, v_cfg, commit, browse_file(v_cfg, "Select config file"))
    _button(row, "Edit…", edit_config).pack(side="left", padx=(6, 0))

    _caption(body, "Artist list file  (the artists to download; edit it with 🎨 Artist settings)",
             pady=(14, 0))
    _entry_row(body, v_cat, commit, browse_file(v_cat, "Select artist list"))

    for key, text, _default in _FOLDERS:
        _caption(body, text, pady=(14, 0))
        _entry_row(body, v_dirs[key], commit, browse_dir(v_dirs[key], text.split("  ")[0]))
    _note(body, "These three are saved in the config file.")

    tk.Frame(body, bg=BORDER, height=1).pack(fill="x", pady=14)

    _caption(body, "Downloadable sites  (only ticked sites are downloaded)")
    names = sites_on | _catalogue_sites(cur.catalogue_path)
    for n in names:
        site_vars[n] = tk.BooleanVar(value=n in sites_on)
    holder = tk.Frame(body, bg=PANEL)
    holder.pack(fill="x", pady=(4, 0))
    sites_box.append(holder)
    draw_sites()
    add = tk.Frame(body, bg=PANEL)
    add.pack(fill="x", pady=(8, 0))
    v_new = tk.StringVar()
    e = tk.Entry(add, textvariable=v_new, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief="flat",
                 highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
                 font=(_UI, 10), width=20)
    e.pack(side="left", ipady=3)
    e.bind("<Return>", add_site)
    _button(add, "Add site", add_site).pack(side="left", padx=(8, 0))
    tk.Label(add, text="a site name as written in the artist list, e.g. pixiv", bg=PANEL,
             fg=FG_DIM, font=FONT_SUB).pack(side="left", padx=(10, 0))

    tk.Frame(body, bg=BORDER, height=1).pack(fill="x", pady=14)

    _caption(body, "How downloads run")
    mode = tk.Frame(body, bg=PANEL)
    mode.pack(fill="x", pady=(2, 0))
    spin_holder: list[tk.Spinbox] = []

    def mode_changed() -> None:
        if spin_holder:
            spin_holder[0].config(state="normal" if v_par.get() else "disabled")
        commit()

    for text, value in (("One at a time", False), ("Several at once", True)):
        tk.Radiobutton(mode, text=text, variable=v_par, value=value, command=mode_changed,
                       bg=PANEL, fg=FG, selectcolor=ENTRY_BG, activebackground=PANEL,
                       activeforeground=FG, font=(_UI, 10, "bold"), highlightthickness=0, bd=0
                       ).pack(side="left", padx=(0, 18))
    tk.Label(mode, text="At most", bg=PANEL, fg=FG_DIM, font=(_UI, 9)).pack(side="left")
    spin = tk.Spinbox(mode, from_=1, to=ds.MAX_PARALLEL_LIMIT, width=4, textvariable=v_max,
                      bg=ENTRY_BG, fg=FG, insertbackground=FG, relief="flat",
                      highlightthickness=0, disabledbackground=ENTRY_BG,
                      disabledforeground=FG_DIM, command=commit,
                      state="normal" if cur.parallel else "disabled")
    spin.pack(side="left", padx=6)
    spin.bind("<FocusOut>", lambda _e: commit())
    spin.bind("<Return>", lambda _e: commit())
    spin_holder.append(spin)
    tk.Label(mode, text="at the same time", bg=PANEL, fg=FG_DIM, font=(_UI, 9)).pack(side="left")
    _note(body, "Several at once is faster, but some sites limit how many requests you can make.")

    tk.Label(body, textvariable=note_var, bg=PANEL, fg=FG_DIM, font=FONT_SUB, anchor="w"
             ).pack(fill="x", pady=(10, 0))

    body.bind("<Destroy>", lambda e: commit() if e.widget is body else None, add="+")


# ── 🎨 Artist settings ────────────────────────────────────────────────────────

def build_artist_settings(body: tk.Frame):
    """The artist editor. Returns its can_close() so the dialog asks about unsaved changes."""
    from app.features.artists.artist_editor import ArtistEditorPanel

    def downloadable() -> set[str]:
        try:
            return set(get_downloadable_sites(load_config(ds.load().config_path)))
        except Exception:                             # no/invalid config: just no ⬇ marks
            return set()

    panel = ArtistEditorPanel(body, ds.load().catalogue_path, downloadable=downloadable,
                              on_saved=lambda: ds.notify("catalogue"))
    panel.pack(fill="both", expand=True)
    return panel.can_close