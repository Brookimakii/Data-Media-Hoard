"""
core/download_progress.py
-------------------------
What the Downloader's three progress bars show, as plain logic (no Tk).

A run is a list of jobs; a job is one URL of one site of one artist, keyed
(artist, site, url).

    all sources      jobs finished / all jobs of the run
    current artist   jobs finished / jobs of the artist being downloaded
    current site     files handled so far / files already known for that site

Each source also has one of five states (`status`): not started, started, successful,
skipped (finished fine but nothing new was downloaded: everything was already there) or
failed. A source stopped half way goes back to "not started" and is marked interrupted.

"Current" is the job that started last and is still running (with several downloads at
once, the newest); when nothing runs any more, the job that finished last.

The "known" files of a site are counted once, when its job starts (`total_of`): files
gallery-dl skips are exactly these, so the bar fills as they are skipped. A first run
of a site knows nothing yet: the bar reports `known=False` and is shown as busy.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Callable

from app.features.downloader import download_errors as derr

Key = tuple[str, str, str]            # (artist, site, url)

# the five states of a source, in display order
WAITING, RUNNING, OK, SKIPPED, FAILED = "waiting", "running", "ok", "skipped", "failed"
STATES = (WAITING, RUNNING, OK, SKIPPED, FAILED)
LABELS = {WAITING: "Not started", RUNNING: "Started", OK: "Successful",
          SKIPPED: "Skipped", FAILED: "Failed"}


@dataclass(frozen=True)
class Bar:
    label: str                        # what the bar is about ("Alice", "Alice / pixiv")
    done: int
    total: int
    known: bool = True                # False: total unknown (show as busy)

    @property
    def fraction(self) -> float:
        return min(1.0, self.done / self.total) if self.total else 0.0


class RunProgress:
    def __init__(self, total_of: Callable[[str, str], int] | None = None) -> None:
        self._total_of = total_of or (lambda artist, site: 0)
        self._version = 0
        self.clear()

    def clear(self) -> None:
        self._jobs: list[Key] = []
        self._per_artist: dict[str, int] = {}
        self._finished: dict[Key, bool] = {}          # key -> success
        self._finished_per_artist: dict[str, int] = {}
        self._running: list[Key] = []
        self._last: Key | None = None
        self._files: dict[Key, tuple[int, int]] = {}  # key -> (downloaded, skipped)
        self._known: dict[Key, int] = {}
        self._errors: dict[Key, int] = {}
        self._error_lines: dict[Key, list[str]] = {}   # what gallery-dl said (capped)
        self._interrupted: set[Key] = set()
        self._version += 1

    # ── events ────────────────────────────────────────────────────────────────
    def start(self, jobs: list[dict]) -> None:
        self.clear()
        seen: set[Key] = set()
        for j in jobs:
            key = (j["artist"], j["site"], j["url"])
            if key in seen:                             # same URL twice: count it once
                continue
            seen.add(key)
            self._jobs.append(key)
            self._per_artist[key[0]] = self._per_artist.get(key[0], 0) + 1
        self._version += 1

    def job_started(self, key: Key) -> None:
        if key in self._finished:
            return
        self._version += 1
        self._interrupted.discard(key)
        if key not in self._running:
            self._running.append(key)
            try:
                self._known[key] = max(0, int(self._total_of(key[0], key[1])))
            except Exception:
                self._known[key] = 0
        self._last = key

    def job_finished(self, key: Key, ok: bool | None) -> None:
        """ok=None: the job was cancelled, it does not count as done."""
        self._version += 1
        if key in self._running:
            self._running.remove(key)
        self._last = key if not self._running else self._running[-1]
        if ok is None:
            if key not in self._finished:
                self._interrupted.add(key)
            return
        if key in self._finished:
            return
        self._finished[key] = bool(ok)
        artist = key[0]
        self._finished_per_artist[artist] = self._finished_per_artist.get(artist, 0) + 1

    def file_count(self, key: Key, downloaded: int, skipped: int) -> None:
        self._files[key] = (downloaded, skipped)
        self._version += 1
        if key not in self._running and key not in self._finished:
            self.job_started(key)                       # a count before "started": adopt it

    def error_line(self, key: Key, line: str) -> None:
        """One [error]/[warning] line of gallery-dl for this source (the last 50 are kept)."""
        if derr.is_retry(line):                          # attempt 1/4..3/4: not a failure yet
            return
        lines = self._error_lines.setdefault(key, [])
        lines.append(line)
        if len(lines) > 50:
            del lines[0]
        self._version += 1

    def error_count(self, key: Key, errors: int) -> None:
        self._errors[key] = errors
        self._version += 1

    def end_run(self) -> None:
        """The run is over (finished or stopped): whatever still shows as started was cut off."""
        for key in self._running:
            self._interrupted.add(key)
        self._running = []
        self._version += 1

    # ── per-source state ──────────────────────────────────────────────────────
    @property
    def version(self) -> int:
        """Goes up on every change: lets a display skip redrawing when nothing happened."""
        return self._version

    def keys(self) -> list[Key]:
        return list(self._jobs)

    def status(self, key: Key) -> str:
        if key in self._finished:
            if not self._finished[key]:
                return FAILED
            return OK if self._files.get(key, (0, 0))[0] > 0 else SKIPPED
        return RUNNING if key in self._running else WAITING

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in STATES}
        for key in self._jobs:
            out[self.status(key)] += 1
        return out

    def detail(self, key: Key) -> str:
        """A short line about one source, for the panel."""
        downloaded, skipped = self._files.get(key, (0, 0))
        errors = self._errors.get(key, 0)
        state = self.status(key)
        parts: list[str] = []
        if state == WAITING:
            return "interrupted" if key in self._interrupted else ""
        if downloaded:
            parts.append(f"+{downloaded} new")
        if skipped:
            parts.append(f"~{skipped} already had")
        if state == SKIPPED and not skipped:
            parts.append("nothing new")
        lines = self._error_lines.get(key, [])
        main = derr.main(lines)
        if state == FAILED:                              # every reason, not the files
            if not lines:
                return derr.kind("other").label
            text = " · ".join(f"{n}× {why}" if n > 1 else why for why, n in derr.reasons(lines))
            return text if len(text) <= 46 else text[:45].rstrip(" ·") + "…"   # tooltip has all
        if main:                                         # warnings on a source that worked
            kind, n = main
            parts.append(derr.reason(lines) + (f" ×{n}" if n > 1 else ""))
        elif errors:
            parts.append(f"{errors} error{'s' if errors != 1 else ''}")
        return " · ".join(parts)

    def tip_extra(self, key: Key) -> str:
        """For the tooltip: the errors of this source in short, e.g. '2× Error 404 · 1× Error 429'."""
        lines = self._error_lines.get(key, [])
        if not lines:
            return ""
        return "\n" + " · ".join(f"{n}× {why}" for why, n in derr.reasons(lines))

    def summary(self) -> str:
        """Sources that never worked, by reason: '2× Error 404 · 3× Error 5** · 1× Error 429'."""
        count: Counter = Counter()
        for key in self._jobs:
            if self.status(key) == FAILED:
                count[derr.reason(self._error_lines.get(key, [])) or derr.kind("other").label] += 1
        return " · ".join(f"{n}× {why}" for why, n in count.most_common())

    # ── numbers ───────────────────────────────────────────────────────────────
    @property
    def current(self) -> Key | None:
        return self._running[-1] if self._running else self._last

    @property
    def failed(self) -> int:
        return sum(1 for ok in self._finished.values() if not ok)

    @property
    def downloaded(self) -> int:
        return sum(d for d, _s in self._files.values())

    @property
    def skipped(self) -> int:
        return sum(s for _d, s in self._files.values())

    def overall(self) -> Bar:
        return Bar("all sources", len(self._finished), len(self._jobs))

    def artist(self) -> Bar:
        cur = self.current
        if cur is None:
            return Bar("-", 0, 0)
        name = cur[0]
        return Bar(name, self._finished_per_artist.get(name, 0), self._per_artist.get(name, 0))

    def site(self) -> Bar:
        cur = self.current
        if cur is None:
            return Bar("-", 0, 0)
        downloaded, skipped = self._files.get(cur, (0, 0))
        handled = downloaded + skipped
        known = self._known.get(cur, 0)
        label = f"{cur[0]} / {cur[1]}"
        if known <= 0:
            return Bar(label, handled, handled, known=False)
        return Bar(label, handled, max(known, handled))