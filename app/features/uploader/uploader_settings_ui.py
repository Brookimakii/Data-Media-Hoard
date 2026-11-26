"""
ui/uploader_settings_ui.py
--------------------------
The ⚙ dialog of the Uploader (see ui/features.py): only what concerns uploading.

    Booru server   URL, username and API key (shared with the Tags and Artists modules,
                   saved in booru_settings.json) and a Test connection button

Everything saves as soon as a field is left; there is no Save button.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk

from app.features.tags.booru_client import BooruClient, BooruError
from app.features.tags.booru_settings import BooruSettings, load_settings, save_settings, settings_path
from app.features.tags.booru_settings_ui import _button
from app.core.shell.theme import (
    ACCENT, BORDER, COLOR_FAIL, COLOR_OK, ENTRY_BG, FG, FG_DIM, FONT_BTN, FONT_SUB, PANEL,
)

_UI = FONT_BTN[0]


def _caption(parent: tk.Misc, text: str, pady: tuple[int, int] = (0, 0)) -> None:
    tk.Label(parent, text=text, bg=PANEL, fg=FG_DIM, font=(_UI, 9), anchor="w"
             ).pack(fill="x", pady=pady)


def _entry(parent: tk.Misc, var: tk.StringVar, commit, show: str = "") -> tk.Entry:
    e = tk.Entry(parent, textvariable=var, show=show, bg=ENTRY_BG, fg=FG, insertbackground=FG,
                 relief="flat", highlightthickness=1, highlightbackground=BORDER,
                 highlightcolor=ACCENT, font=(_UI, 10), width=44)
    e.bind("<FocusOut>", lambda _e: commit())
    e.bind("<Return>", lambda _e: commit())
    return e


def build_uploader_settings(body: tk.Frame) -> None:
    booru = load_settings()
    v_server = tk.StringVar(value=booru.server)
    v_user = tk.StringVar(value=booru.username)
    v_key = tk.StringVar(value=booru.api_key)
    say_var = tk.StringVar(value="")
    say_lbl = tk.Label(body, textvariable=say_var, bg=PANEL, fg=COLOR_OK, font=FONT_SUB,
                       anchor="w", justify="left", wraplength=460)

    def say(text: str, ok: bool = True) -> None:
        say_var.set(text)
        say_lbl.config(fg=COLOR_OK if ok else COLOR_FAIL)

    def current() -> BooruSettings:
        old = load_settings()
        return BooruSettings(v_server.get().strip().rstrip("/") or old.server,
                             v_user.get().strip(), v_key.get().strip(), old.auto_push)

    def commit() -> None:
        new = current()
        old = load_settings()
        if (new.server, new.username, new.api_key) != (old.server, old.username, old.api_key):
            try:
                save_settings(new)
                say("✓ Saved.")
            except OSError as e:
                say(f"Could not save: {e}", ok=False)

    # ── server ──
    _caption(body, "Booru server URL")
    _entry(body, v_server, commit).pack(fill="x", pady=(0, 10), ipady=4)
    _caption(body, "Username")
    _entry(body, v_user, commit).pack(fill="x", pady=(0, 10), ipady=4)
    _caption(body, "API key")
    _entry(body, v_key, commit, show="•").pack(fill="x", pady=(0, 10), ipady=4)

    results: queue.Queue[tuple[bool, str]] = queue.Queue()

    def poll() -> None:
        try:
            ok, text = results.get_nowait()
        except queue.Empty:
            if body.winfo_exists():
                body.after(150, poll)
            return
        if body.winfo_exists():
            say(text, ok)

    def test() -> None:
        commit()
        s = current()
        if not s.configured:
            say("Fill in the server, username and API key first.", ok=False)
            return
        say("Testing…")

        def work() -> None:                       # network call off the UI thread
            try:
                me = BooruClient(s, timeout=8).whoami()
                results.put((True, f"Connected as {me.get('name', s.username)} "
                                   f"({me.get('level_string', 'unknown level')})."))
            except BooruError as e:
                results.put((False, str(e)))
            except Exception as e:                # noqa: BLE001 - show anything unexpected
                results.put((False, f"{type(e).__name__}: {e}"))

        threading.Thread(target=work, daemon=True).start()
        poll()

    row = tk.Frame(body, bg=PANEL)
    row.pack(fill="x")
    _button(row, "Test connection", test).pack(side="left")
    tk.Label(row, text=f"login stored in {settings_path().name}", bg=PANEL, fg=FG_DIM,
             font=(_UI, 8)).pack(side="left", padx=10)

    # (the folder to scan lives on the Uploader page itself)
    say_lbl.pack(fill="x", pady=(14, 0))
    body.bind("<Destroy>", lambda e: commit() if e.widget is body else None, add="+")