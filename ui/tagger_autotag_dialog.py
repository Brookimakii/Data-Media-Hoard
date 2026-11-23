"""
ui/tagger_autotag_dialog.py
---------------------------
"Auto-tag" for the Tagger: run the AI on many images and tag each one by itself.

    Images       (•) the 12 selected      ( ) all 340 shown
    [x] only images that have no tags yet            (87 of them)
    Confidence ≥ [=====o====] 50 %
    [x] only tags that are on the Tags page
    Nothing is asked per image; it is one step in Undo.        [Start]  [Cancel]

The dialog only collects the choices (`AutoTagPlan`); the page does the work.
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from typing import Callable

from ui.artists_page import _Button
from ui.theme import FG, FG_DIM, FONT_BTN, FONT_SUB, PANEL, style_scale

_UI = FONT_BTN[0]


@dataclass(frozen=True)
class AutoTagPlan:
    scope: str              # "selected" | "shown"
    only_untagged: bool
    threshold: float        # 0..1
    only_known: bool


def open_autotag(parent: tk.Misc, n_selected: int, n_shown: int, n_untagged: dict[str, int],
                 threshold: float, only_known: bool, model: str,
                 on_start: Callable[[AutoTagPlan], None]) -> tk.Toplevel:
    """`n_untagged`: {"selected": how many selected images have no tags, "shown": ... of those shown}."""
    win = tk.Toplevel(parent)
    win.title("Auto-tag")
    win.configure(bg=PANEL)
    win.resizable(False, False)
    win.transient(parent.winfo_toplevel())

    tk.Label(win, text="Auto-tag images", bg=PANEL, fg=FG, font=(_UI, 12, "bold"),
             anchor="w").pack(fill="x", padx=18, pady=(14, 2))
    tk.Label(win, text=f"Runs {model} on each image and adds the tags it is sure about.\n"
                       "Each image gets its own tags. One step in Undo.",
             bg=PANEL, fg=FG_DIM, font=FONT_SUB, justify="left", anchor="w"
             ).pack(fill="x", padx=18, pady=(0, 10))

    v_scope = tk.StringVar(value="selected" if n_selected > 1 else "shown")
    for value, text, n in (("selected", "The selected image" if n_selected == 1
                            else f"The {n_selected} selected images", n_selected),
                           ("shown", f"All {n_shown} image{'s' if n_shown != 1 else ''} shown", n_shown)):
        rb = tk.Radiobutton(win, text=text, value=value, variable=v_scope, bg=PANEL, fg=FG,
                            selectcolor=PANEL, activebackground=PANEL, activeforeground=FG,
                            font=(_UI, 10), anchor="w", highlightthickness=0,
                            state="normal" if n else "disabled")
        rb.pack(fill="x", padx=18)

    v_new = tk.BooleanVar(value=False)
    cb_new = tk.Checkbutton(win, variable=v_new, bg=PANEL, fg=FG, selectcolor=PANEL,
                            activebackground=PANEL, activeforeground=FG, font=(_UI, 10),
                            anchor="w", highlightthickness=0)
    cb_new.pack(fill="x", padx=18, pady=(8, 0))

    thr = tk.Frame(win, bg=PANEL)
    thr.pack(fill="x", padx=18, pady=(8, 0))
    tk.Label(thr, text="Confidence ≥", bg=PANEL, fg=FG, font=(_UI, 10)).pack(side="left")
    v_thr = tk.DoubleVar(value=round(threshold * 100))
    sc = tk.Scale(thr, from_=20, to=95, orient="horizontal", variable=v_thr, showvalue=True,
                  fg=FG)
    style_scale(sc, length=200)
    sc.pack(side="left", padx=10)
    tk.Label(thr, text="%", bg=PANEL, fg=FG_DIM, font=(_UI, 10)).pack(side="left")

    v_known = tk.BooleanVar(value=only_known)
    tk.Checkbutton(win, text="Only tags that are on the Tags page", variable=v_known, bg=PANEL,
                   fg=FG, selectcolor=PANEL, activebackground=PANEL, activeforeground=FG,
                   font=(_UI, 10), anchor="w", highlightthickness=0
                   ).pack(fill="x", padx=18, pady=(6, 0))
    tk.Label(win, text="Lower confidence = more tags, more mistakes. Unknown tags would be "
                       "created as new free-text tags.", bg=PANEL, fg=FG_DIM, font=FONT_SUB,
             justify="left", anchor="w", wraplength=380).pack(fill="x", padx=18, pady=(2, 10))

    def refresh_new(*_a) -> None:
        cb_new.config(text=f"Only images that have no tags yet "
                           f"({n_untagged.get(v_scope.get(), 0)} of them)")

    v_scope.trace_add("write", refresh_new)
    refresh_new()

    foot = tk.Frame(win, bg=PANEL)
    foot.pack(fill="x", padx=18, pady=(0, 14))

    def start() -> None:
        plan = AutoTagPlan(v_scope.get(), bool(v_new.get()), float(v_thr.get()) / 100.0,
                           bool(v_known.get()))
        win.destroy()
        on_start(plan)

    _Button(foot, "⚡  Start", start, "primary").pack(side="right")
    _Button(foot, "Cancel", win.destroy).pack(side="right", padx=(0, 8))
    win.bind("<Escape>", lambda _e: win.destroy())
    win.update_idletasks()
    x = parent.winfo_rootx() + (parent.winfo_width() - win.winfo_width()) // 2
    y = parent.winfo_rooty() + max(40, (parent.winfo_height() - win.winfo_height()) // 3)
    win.geometry(f"+{max(0, x)}+{max(0, y)}")
    win.grab_set()
    return win
