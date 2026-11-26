"""
ui/theme.py
-----------
All visual constants: colours, fonts, spacing, emoji indicators.
Nothing else lives here — import from this module wherever a colour
or font is needed to keep the whole UI visually consistent.
"""

from __future__ import annotations

from pathlib import Path

from app.core.data.catalogue import load_config

# ── Colour palette ─────────────────────────────────────────────────────────────
BG       = "#0f0f13"
PANEL    = "#16161d"
ACCENT   = "#7c6af7"
ACCENT2  = "#c084fc"
FG       = "#e8e8f0"
FG_DIM   = "#6b6b80"
BORDER   = "#2a2a38"
ENTRY_BG = "#1e1e2a"
BTN_BG   = "#7c6af7"
BTN_FG   = "#ffffff"
BTN_HOV  = "#9580ff"
SEL_BG   = "#2a2040"

# Semantic colours used in status indicators
COLOR_PENDING = FG_DIM
COLOR_RUNNING = "#f5a623"
COLOR_OK      = "#7ec87e"
COLOR_FAIL    = "#e06c6c"

# Subtle row alternation inside scrollable lists
ROW_ALT = "#181826"

# ── Fonts ──────────────────────────────────────────────────────────────────────
def _read_font_family_config() -> dict[str, str]:
    defaults = {
        "ui_family": "Segoe UI",
        "mono_family": "Consolas",
        "emoji_family": "Segoe UI Emoji",
        "serif_family": "Georgia",
    }
    cfg_path = Path(__file__).parent.parent / "config.yaml"
    try:
        cfg = load_config(cfg_path)
        ui_cfg = cfg.get("ui", {}) if isinstance(cfg, dict) else {}
        font_cfg = ui_cfg.get("fonts", {}) if isinstance(ui_cfg, dict) else {}
        if not isinstance(font_cfg, dict):
            return defaults
        return {
            "ui_family": str(font_cfg.get("ui_family") or defaults["ui_family"]),
            "mono_family": str(font_cfg.get("mono_family") or defaults["mono_family"]),
            "emoji_family": str(font_cfg.get("emoji_family") or defaults["emoji_family"]),
            "serif_family": str(font_cfg.get("serif_family") or defaults["serif_family"]),
        }
    except Exception:
        return defaults


_FONTS = _read_font_family_config()

FONT_HEAD  = (_FONTS["serif_family"], 22, "bold")
FONT_SUB   = (_FONTS["serif_family"], 11, "italic")
FONT_BODY  = (_FONTS["mono_family"], 10)
FONT_MONO  = (_FONTS["mono_family"],  9)
FONT_BTN   = (_FONTS["ui_family"],   10, "bold")
FONT_TAGS  = (_FONTS["mono_family"],  8)
FONT_BOLD  = (_FONTS["mono_family"], 10, "bold")
FONT_STRI  = (_FONTS["mono_family"], 10, "overstrike")
FONT_EMOJI = (_FONTS["emoji_family"], 10)

# ── Status circle emoji ────────────────────────────────────────────────────────
CIRCLE_GRAY   = "\U00002B55"   # ⭕  pending / not started
CIRCLE_ORANGE = "\U0001F7E0"   # 🟠  in progress
CIRCLE_GREEN  = "\U0001F7E2"   # 🟢  success
CIRCLE_RED    = "\U0001F534"   # 🔴  failure

STATUS_CIRCLES = {
    "pending": (CIRCLE_GRAY,   COLOR_PENDING),
    "running": (CIRCLE_ORANGE, COLOR_RUNNING),
    "ok":      (CIRCLE_GREEN,  COLOR_OK),
    "fail":    (CIRCLE_RED,    COLOR_FAIL),
}

# ── Misc layout constants ──────────────────────────────────────────────────────
PAD_OUTER = 30   # horizontal padding for top-level sections
COLS      = 3    # columns in the artist checklist grid

# Sliders: Tk paints the knob with the widget's own background, so on a dark panel it vanished
# into the track. Accent knob, lighter track, bigger handle.
TROUGH = "#34344a"


def style_scale(scale, length: int | None = None) -> None:
    """Make a tk.Scale easy to see and to grab (call right after creating it)."""
    opts = dict(bg=ACCENT, activebackground=ACCENT2, troughcolor=TROUGH, relief="flat", bd=0,
                highlightthickness=0, sliderrelief="flat", width=14, sliderlength=26)
    if length:
        opts["length"] = length
    scale.config(**opts)


def install_dropdown_theme(root) -> None:
    """Dark, flat drop-down lists (OptionMenu popups, menus, ttk combobox lists) instead of the
    bare white system ones. Call once right after creating the root window, BEFORE any widget:
    the option database is read when a widget is created."""
    ui = FONT_BTN[0]
    for opt, value in (
        ("*Menu.background", ENTRY_BG), ("*Menu.foreground", FG),
        ("*Menu.activeBackground", ACCENT), ("*Menu.activeForeground", BTN_FG),
        ("*Menu.selectColor", ACCENT2), ("*Menu.borderWidth", 1), ("*Menu.activeBorderWidth", 0),
        ("*Menu.relief", "solid"), ("*Menu.font", (ui, 10)),
        ("*TCombobox*Listbox.background", ENTRY_BG), ("*TCombobox*Listbox.foreground", FG),
        ("*TCombobox*Listbox.selectBackground", ACCENT),
        ("*TCombobox*Listbox.selectForeground", BTN_FG), ("*TCombobox*Listbox.font", (ui, 10)),
    ):
        root.option_add(opt, value)


def color_menu_entries(menu, colors: dict[str, str]) -> None:
    """Give drop-down entries their own text colour: `colors` maps an entry label (or the label's
    first word) to a colour, e.g. the tag types."""
    for i in range(menu.index("end") + 1 if menu.index("end") is not None else 0):
        try:
            label = menu.entrycget(i, "label")
        except Exception:                                # noqa: BLE001  (separator)
            continue
        color = colors.get(label) or colors.get(label.split()[0] if label.split() else "")
        if color:
            menu.entryconfigure(i, foreground=color, activeforeground=color,
                                activebackground=SEL_BG)