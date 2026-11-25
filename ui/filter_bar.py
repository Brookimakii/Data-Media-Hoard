"""
ui/filter_bar.py
----------------
One row of "show only ..." menus and a "Group by" menu, shared by the Tagger and the Uploader.

    bar = FilterBar(parent, on_change, with_tags=True, group="none")
    bar.filters      -> core.media_group.Filters
    bar.group        -> key of core.media_group.GROUPS
    bar.set_sites(["twitter", "pixiv", ...])      fill the Site menu with what is loaded
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from core import media_group as mg
from ui.artists_page import _Button
from ui.theme import ACCENT, BG, ENTRY_BG, FG, FG_DIM, FONT_BTN, FONT_SUB, PANEL

_ALL_SITES = "All"


class FilterBar(tk.Frame):
    def __init__(self, parent: tk.Misc, on_change: Callable[[], None], with_tags: bool = True,
                 group: str = mg.NONE, bg: str = PANEL) -> None:
        super().__init__(parent, bg=bg)
        self._bg = bg
        self._on_change = on_change
        self._v_tags = tk.StringVar(value=dict(mg.TAG_CHOICES)[mg.ANY])
        self._v_site = tk.StringVar(value=_ALL_SITES)
        self._v_kind = tk.StringVar(value=dict(mg.KIND_CHOICES)[""])
        self._v_age = tk.StringVar(value=dict(mg.AGE_CHOICES)[0])
        self._v_group = tk.StringVar(value=dict(mg.GROUPS).get(group, dict(mg.GROUPS)[mg.NONE]))

        # right side first: Reset keeps its place, the menus take what is left
        _Button(self, "Reset", self.reset).pack(side="right", padx=(8, 0))
        self._group_menu = self._menu("Group by", self._v_group, [l for _k, l in mg.GROUPS],
                                      side="right", width=12)
        if with_tags:
            self._menu("Tags", self._v_tags, [l for _k, l in mg.TAG_CHOICES], width=11)
        self._site_menu = self._menu("Site", self._v_site, [_ALL_SITES], width=10)
        self._menu("Type", self._v_kind, [l for _k, l in mg.KIND_CHOICES], width=8)
        self._menu("Date", self._v_age, [l for _k, l in mg.AGE_CHOICES], width=12)

    def _menu(self, title: str, var: tk.StringVar, labels: list[str], side: str = "left",
              width: int = 10) -> tk.OptionMenu:
        lbl = tk.Label(self, text=title, bg=self._bg, fg=FG_DIM, font=FONT_SUB)
        m = tk.OptionMenu(self, var, *labels, command=lambda _v: self._on_change())
        m.config(bg=ENTRY_BG, fg=FG, activebackground=ACCENT, activeforeground=FG,
                 highlightthickness=0, relief="flat", font=FONT_BTN, width=width, anchor="w")
        if side == "right":
            m.pack(side="right")
            lbl.pack(side="right", padx=(8, 6))
        else:
            lbl.pack(side="left", padx=(0, 6))
            m.pack(side="left", padx=(0, 12))
        return m

    # ── values ────────────────────────────────────────────────────────────────
    @property
    def filters(self) -> mg.Filters:
        by = lambda choices, label, default: next((k for k, l in choices if l == label), default)
        site = self._v_site.get()
        return mg.Filters(tags=by(mg.TAG_CHOICES, self._v_tags.get(), mg.ANY),
                          site="" if site == _ALL_SITES else site,
                          kind=by(mg.KIND_CHOICES, self._v_kind.get(), ""),
                          age=by(mg.AGE_CHOICES, self._v_age.get(), 0))

    @property
    def group(self) -> str:
        return next((k for k, l in mg.GROUPS if l == self._v_group.get()), mg.NONE)

    def set_sites(self, sites: list[str]) -> None:
        """Refill the Site menu; a site that is no longer there goes back to "All"."""
        menu = self._site_menu["menu"]
        menu.delete(0, "end")
        for s in [_ALL_SITES, *sites]:
            menu.add_command(label=s, command=lambda v=s: (self._v_site.set(v), self._on_change()))
        if self._v_site.get() not in (_ALL_SITES, *sites):
            self._v_site.set(_ALL_SITES)

    def reset(self) -> None:
        """Clear the filters (the grouping stays: it is a way of looking, not a filter)."""
        self._v_tags.set(dict(mg.TAG_CHOICES)[mg.ANY])
        self._v_site.set(_ALL_SITES)
        self._v_kind.set(dict(mg.KIND_CHOICES)[""])
        self._v_age.set(dict(mg.AGE_CHOICES)[0])
        self._on_change()
