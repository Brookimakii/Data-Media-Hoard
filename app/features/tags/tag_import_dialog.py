"""
ui/tag_import_dialog.py
-----------------------
"Import tags" for the Tagger: get an image's tags from its source post.

    Post address  [ https://danbooru.donmai.us/posts/123            ]  [Fetch]
    Danbooru: 14 tags. Click a tag to tick / untick it.
      1girl  blue_sky  solo  hatsune_miku  vocaloid  some_artist  highres
      (character, copyright, general and species are ticked; artist and meta are not;
       tags the image already has are dimmed and left out)
    [Select all] [Select none]                                   [Add 11 tags]  [Close]

The address starts as the image's own source (core.upload_data.derive_source_url); when it is
left as it is, the metadata file next to the image is read first (no network). Fetching runs in
a thread; core.tag_import does the work.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from typing import Callable

from app.features.tags import tag_import as ti
from app.core.shell.placement import center_over
from app.features.artists.artists_page import _Button, _entry
from app.core.shell.theme import (
    ACCENT, BORDER, COLOR_FAIL, COLOR_OK, ENTRY_BG, FG, FG_DIM, FONT_BTN, FONT_SUB, PANEL, SEL_BG,
)

_UI = FONT_BTN[0]
_DEFAULT_ON = ("general", "character", "copyright", "species")
_COLOR = {"general": "#b4c7d9", "artist": "#f2ac08", "copyright": "#dd00dd",
          "character": "#00aa00", "species": "#ed5d1f", "meta": "#e8e8f0"}


def open_tag_import(parent: tk.Misc, image_name: str, source_url: str, image_path,
                    have: set[str], on_add: Callable[[list[str]], None]) -> tk.Toplevel:
    """`have`: tags the image already carries (shown dimmed, never re-added)."""
    win = tk.Toplevel(parent)
    win.title("Import tags")
    win.configure(bg=PANEL)
    win.geometry("640x460")
    win.minsize(480, 320)
    win.transient(parent.winfo_toplevel())
    center_over(win, parent)

    result: ti.ImportedTags | None = None
    ticked: dict[str, bool] = {}
    inbox: queue.Queue = queue.Queue()
    state = {"url": source_url}

    tk.Label(win, text=f"Import tags for {image_name}", bg=PANEL, fg=FG,
             font=(_UI, 12, "bold"), anchor="w").pack(fill="x", padx=16, pady=(14, 4))
    row = tk.Frame(win, bg=PANEL)
    row.pack(fill="x", padx=16)
    v_url = tk.StringVar(value=source_url)
    e = _entry(row, v_url)
    e.pack(side="left", fill="x", expand=True, ipady=4)
    status = tk.Label(win, text="", bg=PANEL, fg=FG_DIM, font=FONT_SUB, anchor="w",
                      justify="left", wraplength=600)

    box = tk.Frame(win, bg=BORDER, padx=1, pady=1)
    chips = tk.Text(box, bg=ENTRY_BG, fg=FG, relief="flat", highlightthickness=0, wrap="word",
                    font=(_UI, 10), padx=6, pady=6, spacing1=3, spacing3=3, state="disabled",
                    cursor="arrow", height=8)
    chips.pack(fill="both", expand=True)
    foot = tk.Frame(win, bg=PANEL)

    def selected() -> list[str]:
        return [t for t, on in ticked.items() if on]

    def refresh_buttons() -> None:
        n = len(selected())
        add.set_enabled(n > 0)
        add.config(text=f"Add {n} tag{'s' if n != 1 else ''}")

    def paint() -> None:
        chips.config(state="normal")
        chips.delete("1.0", "end")
        if result:
            for n, (tag, cat) in enumerate(result.tags):
                name = f"t{n}"
                is_have = tag in have
                on = ticked.get(tag, False)
                mark = "✓ " if on else ("• " if is_have else "")
                chips.insert("end", f" {mark}{tag} ", (name,))
                chips.insert("end", " ")
                fg = FG_DIM if is_have else _COLOR.get(cat, FG)
                chips.tag_config(name, foreground=fg, background=SEL_BG if on else ENTRY_BG)
                if not is_have:
                    chips.tag_bind(name, "<Button-1>", lambda _e, t=tag: toggle(t))
                    chips.tag_bind(name, "<Enter>", lambda _e: chips.config(cursor="hand2"))
                    chips.tag_bind(name, "<Leave>", lambda _e: chips.config(cursor="arrow"))
        chips.config(state="disabled")
        refresh_buttons()

    def toggle(tag: str) -> None:
        ticked[tag] = not ticked.get(tag, False)
        paint()

    def pick(on_cats: tuple[str, ...] | None) -> None:
        if result:
            for tag, cat in result.tags:
                ticked[tag] = tag not in have and (on_cats is None or cat in on_cats)
        paint()

    def say(text: str, color: str = FG_DIM) -> None:
        status.config(text=text, fg=color)

    def fetch() -> None:
        url = v_url.get().strip()
        use_sidecar = url == state["url"]            # address untouched: metadata file first
        say("Fetching…")
        fetch_btn.set_enabled(False)

        def work() -> None:
            try:
                inbox.put(("ok", ti.fetch_tags(url, image_path, use_sidecar)))
            except ti.TagImportError as ex:
                inbox.put(("err", str(ex)))
            except Exception as ex:                  # noqa: BLE001 - show, never crash the UI
                inbox.put(("err", f"{type(ex).__name__}: {ex}"))

        threading.Thread(target=work, daemon=True).start()

    def poll() -> None:
        nonlocal result
        if not win.winfo_exists():
            return
        try:
            kind, payload = inbox.get_nowait()
        except queue.Empty:
            win.after(120, poll)
            return
        fetch_btn.set_enabled(True)
        if kind == "err":
            say(payload, COLOR_FAIL)
        else:
            result = payload
            ticked.clear()
            new = [t for t, _c in result.tags if t not in have]
            pick(_DEFAULT_ON)
            msg = (f"{result.source}: {len(result.tags)} tags, {len(new)} new. "
                   "Click a tag to tick or untick it. Dimmed tags are already on the image.")
            say(" ".join([msg] + result.notes), COLOR_OK if new else FG_DIM)
        win.after(120, poll)

    def do_add() -> None:
        tags = selected()
        if tags:
            on_add(tags)
            win.destroy()

    fetch_btn = _Button(row, "Fetch", fetch, "primary")
    fetch_btn.pack(side="left", padx=(8, 0))
    e.bind("<Return>", lambda _e: fetch())
    status.pack(fill="x", padx=16, pady=(8, 6))
    box.pack(fill="both", expand=True, padx=16)
    foot.pack(fill="x", padx=16, pady=12)
    _Button(foot, "Select all", lambda: pick(None)).pack(side="left")
    _Button(foot, "None", lambda: pick(())).pack(side="left", padx=(6, 0))
    _Button(foot, "Close", win.destroy).pack(side="right")
    add = _Button(foot, "Add 0 tags", do_add, "primary")
    add.pack(side="right", padx=(0, 8))
    refresh_buttons()
    win.bind("<Escape>", lambda _e: win.destroy())
    poll()
    say("Press Fetch." if source_url else "Paste the address of the post, then press Fetch.")
    if source_url:
        win.after(150, fetch)                        # known source: start straight away
    win.after(100, lambda: (win.lift(), win.focus_force(), e.focus_set()))
    return win