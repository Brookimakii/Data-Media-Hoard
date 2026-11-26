"""
ui/placement.py
---------------
Open a popup centred over the window that called it (not wherever the window
manager feels like, which on a multi-screen setup can be another monitor).
"""
from __future__ import annotations

import tkinter as tk


def center_over(win: tk.Toplevel, anchor: tk.Misc | None = None) -> None:
    """Centre `win` on `anchor`'s window (the dialog that opened it, else the main window).

    Works on a visible or withdrawn `win`; call it once the content is built.
    """
    try:
        win.update_idletasks()
        a = (anchor or win.master).winfo_toplevel()
        a.update_idletasks()
        w = max(win.winfo_width(), win.winfo_reqwidth())
        h = max(win.winfo_height(), win.winfo_reqheight())
        x = a.winfo_rootx() + (a.winfo_width() - w) // 2
        y = a.winfo_rooty() + (a.winfo_height() - h) // 2
        win.geometry(f"+{x}+{y}")
    except tk.TclError:
        pass
