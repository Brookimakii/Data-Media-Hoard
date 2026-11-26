"""
core/uploader_settings.py
-------------------------
Settings of the Uploader that are not about the booru login (that is
core.booru_settings: server, username, API key). Saved in `uploader_settings.json`.

    scan_dir   folder to look for images to upload; empty = the download folder
               (`download_dir` of the downloader's config file)
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class UploaderSettings:
    scan_dir: str = ""

    def clamp(self) -> "UploaderSettings":
        self.scan_dir = self.scan_dir.strip()
        return self


def settings_path() -> Path:
    return ROOT / "uploader_settings.json"


def load(path: Path | None = None) -> UploaderSettings:
    path = path or settings_path()
    s = UploaderSettings()
    try:
        if path.exists():
            s.scan_dir = str(json.loads(path.read_text(encoding="utf-8")).get("scan_dir", ""))
    except (OSError, ValueError, AttributeError) as e:
        log.warning("Could not read %s (%s), using defaults", path, e)
    return s.clamp()


def save(s: UploaderSettings, path: Path | None = None) -> None:
    path = path or settings_path()
    s.clamp()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(asdict(s), indent=2), encoding="utf-8")
    tmp.replace(path)
    notify()


_listeners: list[Callable[[], None]] = []


def subscribe(fn: Callable[[], None]) -> None:
    if fn not in _listeners:
        _listeners.append(fn)


def notify() -> None:
    for fn in list(_listeners):
        try:
            fn()
        except Exception:                         # a dead page must not break saving
            log.exception("uploader settings listener failed")
