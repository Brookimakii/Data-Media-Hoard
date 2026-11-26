"""
core/downloader_settings.py
---------------------------
Settings of the Downloader, saved next to the app in `downloader_settings.json`.

    config_path     the gallery-dl / app config file (config.yaml)
    output_dir      where files go; empty = `download_dir` of the config file
    parallel        run several downloads at once
    max_parallel    how many at once
    catalogue_path  the artist list (artists.yaml)

The ⚙ dialog and the artist-settings dialog write them; the Downloader page reads them
and is told about changes through `subscribe`, so it reloads without being rebuilt.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = str(ROOT / "config.yaml")
DEFAULT_CATALOGUE = str(ROOT / "artists.yaml")
DEFAULT_OUTPUT = "./download"
MAX_PARALLEL_LIMIT = 32


@dataclass
class DownloaderSettings:
    config_path: str = DEFAULT_CONFIG
    output_dir: str = ""
    parallel: bool = False
    max_parallel: int = 4
    catalogue_path: str = DEFAULT_CATALOGUE

    def clamp(self) -> "DownloaderSettings":
        self.config_path = self.config_path.strip() or DEFAULT_CONFIG
        self.catalogue_path = self.catalogue_path.strip() or DEFAULT_CATALOGUE
        self.output_dir = self.output_dir.strip()
        self.max_parallel = max(1, min(MAX_PARALLEL_LIMIT, int(self.max_parallel)))
        self.parallel = bool(self.parallel)
        return self

    def resolve_output(self, config: dict | None) -> str:
        """The folder to download into: the setting, else the config's download_dir."""
        if self.output_dir:
            return self.output_dir
        return str((config or {}).get("download_dir") or DEFAULT_OUTPUT)


def settings_path() -> Path:
    return ROOT / "downloader_settings.json"


def load(path: Path | None = None) -> DownloaderSettings:
    path = path or settings_path()
    s = DownloaderSettings()
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            base = DownloaderSettings()
            s = DownloaderSettings(
                config_path=str(data.get("config_path", base.config_path)),
                output_dir=str(data.get("output_dir", base.output_dir)),
                parallel=bool(data.get("parallel", base.parallel)),
                max_parallel=int(data.get("max_parallel", base.max_parallel)),
                catalogue_path=str(data.get("catalogue_path", base.catalogue_path)))
    except (OSError, ValueError, TypeError) as e:
        log.warning("Could not read %s (%s), using defaults", path, e)
    return s.clamp()


def save(s: DownloaderSettings, path: Path | None = None, notify_kind: str = "settings") -> None:
    path = path or settings_path()
    s.clamp()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(asdict(s), indent=2), encoding="utf-8")
    tmp.replace(path)
    notify(notify_kind)


# ── change notification ───────────────────────────────────────────────────────
# kind: "settings" (something was saved), "catalogue" (artist list changed on disk or a
# reload was asked), "config" (the config file changed on disk).
_listeners: list[Callable[[str], None]] = []


def subscribe(fn: Callable[[str], None]) -> None:
    if fn not in _listeners:
        _listeners.append(fn)


def notify(kind: str) -> None:
    for fn in list(_listeners):
        try:
            fn(kind)
        except Exception:                         # a dead page must not break saving
            log.exception("downloader settings listener failed")


# ── keys that live in the config file ─────────────────────────────────────────

def update_config_keys(config_path: str | Path, changes: dict) -> None:
    """Write `changes` into the top-level keys of the config YAML, leaving the rest as is.

    The file is read raw (no defaults merged in) so only what the user had, plus the
    changed keys, is written back. A `.bak` copy of the previous file is kept.
    """
    from app.utils.yaml_io import read_yaml, write_yaml
    path = Path(config_path)
    data = read_yaml(path) if path.exists() else {}
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: not a YAML mapping, refusing to overwrite it")
    new = {**data, **changes}
    if new == data:
        return
    if path.exists():
        path.with_name(path.name + ".bak").write_bytes(path.read_bytes())
    write_yaml(path, new)
    notify("config")