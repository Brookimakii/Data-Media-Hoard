"""
ui/tagger_autotag_dialog.py
---------------------------
"Analyse many images" for the Tagger: run the AI over a lot of images in one go.

    Images       (•) the 12 selected      ( ) all 340 shown
    [ ] only images that have no tags yet            (87 of them)
    [x] skip images already analysed                 (40 of them)
    Nothing is tagged. The results are remembered; suggestions appear in the panel.
                                                              [Start]  [Cancel]

The dialog only collects the choices (`AutoTagPlan`); the page does the work.
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from typing import Callable

from app.core.shell.placement import center_over
from app.features.artists.artists_page import _Button
from app.core.shell.theme import FG, FG_DIM, FONT_BTN, FONT_SUB, PANEL

_UI = FONT_BTN[0]


@dataclass(frozen=True)
class AutoTagPlan:
    scope: str              # "selected" | "shown"
    only_untagged: bool
    skip_done: bool = True     # leave images that already have scores alone


def open_autotag(parent: tk.Misc, n_selected: int, n_shown: int, n_untagged: dict[str, int],
                 model: str, on_start: Callable[[AutoTagPlan], None],
                 n_done: dict[str, int] | None = None) -> tk.Toplevel:
    """`n_untagged` / `n_done`: {"selected": ..., "shown": ...} images with no tags / already analysed."""
    n_done = n_done or {}
    win = tk.Toplevel(parent)
    win.title("Analyse many images")
    win.configure(bg=PANEL)
    win.resizable(False, False)
    win.transient(parent.winfo_toplevel())

    tk.Label(win, text="Analyse many images", bg=PANEL, fg=FG, font=(_UI, 12, "bold"),
             anchor="w").pack(fill="x", padx=18, pady=(14, 2))
    tk.Label(win, text=f"Runs {model} on each image and remembers what it sees.\n"
                       "Nothing is tagged: select images afterwards to review the suggestions.",
             bg=PANEL, fg=FG_DIM, font=FONT_SUB, justify="left", anchor="w"
             ).pack(fill="x", padx=18, pady=(0, 10))

    v_scope = tk.StringVar(value="selected" if n_selected > 1 else "shown")
    for value, text, n in (("selected", "The selected image" if n_selected == 1
                            else f"The {n_selected} selected images", n_selected),
                           ("shown", f"All {n_shown} image{'s' if n_shown != 1 else ''} shown",
                            n_shown)):
        tk.Radiobutton(win, text=text, value=value, variable=v_scope, bg=PANEL, fg=FG,
                       selectcolor=PANEL, activebackground=PANEL, activeforeground=FG,
                       font=(_UI, 10), anchor="w", highlightthickness=0,
                       state="normal" if n else "disabled").pack(fill="x", padx=18)

    v_new = tk.BooleanVar(value=False)
    cb_new = tk.Checkbutton(win, variable=v_new, bg=PANEL, fg=FG, selectcolor=PANEL,
                            activebackground=PANEL, activeforeground=FG, font=(_UI, 10),
                            anchor="w", highlightthickness=0)
    cb_new.pack(fill="x", padx=18, pady=(8, 0))
    v_skip = tk.BooleanVar(value=True)
    cb_skip = tk.Checkbutton(win, variable=v_skip, bg=PANEL, fg=FG, selectcolor=PANEL,
                             activebackground=PANEL, activeforeground=FG, font=(_UI, 10),
                             anchor="w", highlightthickness=0)
    cb_skip.pack(fill="x", padx=18, pady=(4, 0))
    tk.Label(win, text="Untick it to analyse them again (after changing the model, say).",
             bg=PANEL, fg=FG_DIM, font=FONT_SUB, justify="left", anchor="w"
             ).pack(fill="x", padx=18, pady=(4, 10))

    def refresh_new(*_a) -> None:
        cb_new.config(text=f"Only images that have no tags yet "
                           f"({n_untagged.get(v_scope.get(), 0)} of them)")
        cb_skip.config(text=f"Skip images already analysed "
                            f"({n_done.get(v_scope.get(), 0)} of them)")

    v_scope.trace_add("write", refresh_new)
    refresh_new()

    foot = tk.Frame(win, bg=PANEL)
    foot.pack(fill="x", padx=18, pady=(0, 14))

    def start() -> None:
        plan = AutoTagPlan(v_scope.get(), bool(v_new.get()), bool(v_skip.get()))
        win.destroy()
        on_start(plan)

    _Button(foot, "✨  Start", start, "primary").pack(side="right")
    _Button(foot, "Cancel", win.destroy).pack(side="right", padx=(0, 8))
    win.bind("<Escape>", lambda _e: win.destroy())
    center_over(win, parent)
    win.grab_set()
    return win