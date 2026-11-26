"""
core/tag_sync.py
----------------
Automatic push of tag changes to the booru server, plus "fetch" (pull tags from it),
both in a background thread. Same shape as core/artist_sync.py:

    store mutation (create / edit / delete / undo / redo / import)
        └─ page calls sync.request_pending()
              └─ worker pushes every tag whose status is "pending"
                    ├─ ok      -> store.mark_pushed()  -> "synced"
                    └─ failed  -> store.mark_failed()  -> "failed" (+ message, Retry button)

A push reads the server first and only sends the differences:
    * type          set on the server's existing tag (e621ng cannot create tags: a tag
                    exists once a post uses it)
    * synonyms      tag aliases  (synonym -> this tag); removed ones are deleted
    * implications  tag implications (this tag -> implied tag); removed ones are deleted
    * wiki          the wiki page titled with the tag name
Aliases and implications can wait for approval on the server; they count as pushed.
Deleting a tag removes the aliases / implications this app pushed; the tag and its wiki
page stay on the server (the API cannot delete them).

The worker never touches Tk; the UI polls `poll()` from its own timer.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from app.features.tags.booru_client import CATEGORY_NAME, BooruClient, BooruError, norm_name
from app.features.tags.booru_settings import BooruSettings, load_settings
from app.features.tags.tag_store import TagError, TagStore, plan

log = logging.getLogger(__name__)

_GAP_S = 0.3
_SETTLE_S = 0.5        # after the first job, wait this long so a burst of jobs is sent together


@dataclass
class _Staged:
    """A tag whose changes are on the server except the relation lines still to be sent."""
    tag_id: int
    local: dict
    remote_id: int | None
    note: str = ""
    lines: list[tuple[str, str]] = field(default_factory=list)   # (script line, other tag)
    skipped: list[str] = field(default_factory=list)             # other tags missing on the server
    sent: int = 0
    shared: int = 0                                              # tags in the request
    error: str = ""


def _other_of(line: str, name: str) -> str:
    """The tag of `create alias a -> b` that is not `name`."""
    try:
        a, b = [x.strip() for x in line.split(" ", 2)[2].split("->")]
    except (IndexError, ValueError):
        return ""
    return a if b == name else b


@dataclass
class SyncResult:
    tag_id: int
    ok: bool
    message: str = ""


@dataclass
class FetchResult:
    ok: bool
    message: str = ""
    summary: dict = field(default_factory=dict)


class TagSync:
    def __init__(self, store: TagStore,
                 settings_loader: Callable[[], BooruSettings] = load_settings,
                 client_factory: Callable[[BooruSettings], BooruClient] = BooruClient,
                 gap: float = _GAP_S, settle: float = _SETTLE_S) -> None:
        self._store = store
        self._load_settings = settings_loader
        self._make_client = client_factory
        self._gap = gap
        self._settle = settle
        self._jobs: queue.Queue[int] = queue.Queue()
        self._results: queue.Queue[SyncResult] = queue.Queue()
        self._fetches: queue.Queue[FetchResult] = queue.Queue()
        self._lock = threading.Lock()
        self._queued: set[int] = set()
        self._forced: set[int] = set()          # tags to push even if they look in sync
        self._active: set[int] = set()
        self._thread: threading.Thread | None = None
        self._fetching = False
        self._progress = (0, 0)

    # ── Public API (called from the UI thread) ────────────────────────────────

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="tag-sync", daemon=True)
            self._thread.start()

    def settings(self) -> BooruSettings:
        return self._load_settings()

    def request_pending(self) -> int:
        """Queue every pending tag if auto-push is on and a login is set."""
        s = self._load_settings()
        if not (s.configured and s.auto_push):
            return 0
        return self._enqueue(self._store.pending_ids())

    def push_now(self) -> int:
        if not self._load_settings().configured:
            return 0
        return self._enqueue(self._store.pending_ids())

    def retry(self, tag_id: int) -> None:
        self._store.clear_error(tag_id)
        self._enqueue([tag_id])

    def update(self, tag_id: int) -> None:
        """Push this one tag now, even when it looks in sync (the server is read first and only
        the differences are sent) and even when auto-push is off."""
        self._store.clear_error(tag_id)
        with self._lock:
            self._forced.add(tag_id)
        self._enqueue([tag_id])

    def retry_failed(self) -> int:
        ids = self._store.failed_ids()
        for i in ids:
            self._store.clear_error(i)
        return self._enqueue(ids)

    def syncing_ids(self) -> set[int]:
        with self._lock:
            ids = set(self._queued)
            ids |= self._active
            return ids

    def poll(self) -> list[SyncResult]:
        out: list[SyncResult] = []
        while True:
            try:
                out.append(self._results.get_nowait())
            except queue.Empty:
                return out

    # fetch ---------------------------------------------------------------------

    def fetch(self, pattern: str, limit: int = 50) -> bool:
        """Start fetching tags matching `pattern` in the background.

        False when a fetch is already running or no login is set.
        """
        if not self._load_settings().configured:
            self._fetches.put(FetchResult(False, "Server login not set. Open 🔗 Personal booru (main menu)."))
            return False
        with self._lock:
            if self._fetching:
                return False
            self._fetching = True
            self._progress = (0, 0)
        threading.Thread(target=self._fetch_run, args=(pattern, limit),
                         name="tag-fetch", daemon=True).start()
        return True

    @property
    def fetching(self) -> bool:
        return self._fetching

    def fetch_progress(self) -> tuple[int, int]:
        return self._progress

    def poll_fetch(self) -> list[FetchResult]:
        out: list[FetchResult] = []
        while True:
            try:
                out.append(self._fetches.get_nowait())
            except queue.Empty:
                return out

    # ── Worker ────────────────────────────────────────────────────────────────

    def _enqueue(self, ids: list[int]) -> int:
        n = 0
        with self._lock:
            for i in ids:
                if i not in self._queued and i not in self._active:
                    self._queued.add(i)
                    self._jobs.put(i)
                    n += 1
        if n:
            self.start()
        return n

    def _run(self) -> None:
        while True:
            ids = [self._jobs.get()]
            if self._settle:
                time.sleep(self._settle)                 # let a burst of jobs arrive
            while True:                                  # everything waiting goes in ONE batch
                try:
                    ids.append(self._jobs.get_nowait())
                except queue.Empty:
                    break
            with self._lock:
                self._queued.difference_update(ids)
                self._active = set(ids)
                forced = self._forced & set(ids)
                self._forced -= forced
            try:
                results = self.push_many(ids, forced)
            except Exception as e:                       # never let the worker die
                log.exception("tag sync: unexpected error on %s", ids)
                results = []
                for tid in ids:
                    self._store.mark_failed(tid, f"Unexpected error: {e}")
                    results.append(SyncResult(tid, False, f"Unexpected error: {e}"))
            with self._lock:
                self._active = set()
            for res in results:
                self._results.put(res)
            time.sleep(self._gap)

    def push_one(self, tag_id: int, force: bool = False) -> SyncResult:
        """Push one tag (blocking). Also usable directly, e.g. in tests.
        `force`: compare with the server even if nothing changed locally."""
        return self.push_many([tag_id], {tag_id} if force else set())[0]

    def push_many(self, ids: list[int], forced=frozenset()) -> list[SyncResult]:
        """Push several tags (blocking). Everything that has to go through a bulk update
        request (synonyms and implications on servers without a direct route) is sent in ONE
        request for all of them, not one request per relation."""
        results: dict[int, SyncResult] = {}
        staged: list[_Staged] = []
        client: BooruClient | None = None
        for n, tag_id in enumerate(ids):
            pre = self._prepare(tag_id, tag_id in forced)
            if isinstance(pre, SyncResult):
                results[tag_id] = pre
                continue
            action, local, pushed = pre
            if client is None:
                client = self._make_client(self._load_settings())
            try:
                if action == "delete":
                    new_remote, note = self._delete(client, pushed)
                    st = _Staged(tag_id, local, new_remote, note)
                else:
                    new_remote, note, lines, skipped = self._push(client, local, pushed)
                    st = _Staged(tag_id, local, new_remote, note, lines, skipped)
            except BooruError as e:
                log.warning("tag sync: #%s %s failed: %s", tag_id, action, e)
                client.take_queued()                     # its half-queued lines are void
                self._store.mark_failed(tag_id, str(e))
                results[tag_id] = SyncResult(tag_id, False, str(e))
                continue
            staged.append(st)
            if n < len(ids) - 1 and self._gap:
                time.sleep(self._gap)

        if client is not None:
            self._send_bulk(client, staged)
        for st in staged:
            if st.error:
                log.warning("tag sync: #%s bulk request failed: %s", st.tag_id, st.error)
                self._store.mark_failed(st.tag_id, st.error)
                results[st.tag_id] = SyncResult(st.tag_id, False, st.error)
                continue
            note = st.note
            if st.sent:
                share = f" (one request for {st.shared} tags)" if st.shared > 1 else ""
                note = (note + " " if note else "") + (
                    f"{st.sent} change(s) sent in a bulk update request{share}: they take "
                    "effect once approved on the server.")
            if st.skipped:
                note = (note + " " if note else "") + (
                    "Not on the server yet, so not linked: " + ", ".join(sorted(set(st.skipped)))
                    + ". Use ⇧ Update on this tag once they exist there.")
            if self._store.mark_pushed(st.tag_id, st.remote_id, st.local):   # edited meanwhile
                self._enqueue([st.tag_id])
            results[st.tag_id] = SyncResult(st.tag_id, True, note or "push ok")
        return [results[i] for i in ids if i in results]

    def _prepare(self, tag_id: int, force: bool):
        """A final SyncResult (nothing to do / cannot push), or (action, local, pushed)."""
        try:
            local, _rid, pushed = self._store.sync_view(tag_id)
        except TagError as e:
            return SyncResult(tag_id, False, str(e))
        action = plan(local, pushed)
        if action == "noop" and force and not (pushed or {}).get("deleted"):
            action = "push"
        if action == "noop":
            return SyncResult(tag_id, True, "Already in sync.")
        if not self._load_settings().configured:
            msg = "Server login not set. Open 🔗 Personal booru (main menu)."
            self._store.mark_failed(tag_id, msg)
            return SyncResult(tag_id, False, msg)
        return action, local, pushed

    @staticmethod
    def _send_bulk(client: BooruClient, staged: list[_Staged]) -> None:
        """Send every staged relation line in one bulk update request. When the server
        refuses it, retry per tag so one bad line does not sink the others, and drop the lines
        whose other tag is not on the server yet (listed in the tag's note)."""
        todo = [st for st in staged if st.lines]
        if not todo:
            return
        if len(todo) > 1:
            try:
                client.post_bulk([line for st in todo for line, _o in st.lines])
                for st in todo:
                    st.sent, st.shared = len(st.lines), len(todo)
                return
            except BooruError as e:
                log.info("tag sync: the shared bulk request failed (%s); sending per tag", e)
        for st in todo:
            try:
                st.skipped += TagSync._post_lines(client, st.lines)
                st.sent = len(st.lines) - len(st.skipped)
                st.shared = 1
            except BooruError as e:
                st.error = str(e)

    @staticmethod
    def _post_lines(client: BooruClient, pairs: list[tuple[str, str]]) -> list[str]:
        """One bulk request for these lines; returns the other tags that had to be left out."""
        try:
            client.post_bulk([line for line, _o in pairs])
            return []
        except BooruError:
            missing = [o for _l, o in pairs if o and client.find_tag(o) is None]
            if not missing:
                raise
            keep = [line for line, o in pairs if o not in missing]
            client.post_bulk(keep)
            return missing

    # ── The actual server work ────────────────────────────────────────────────

    @staticmethod
    def _push(client: BooruClient, local: dict, pushed: dict | None
              ) -> tuple[int | None, str, list[tuple[str, str]], list[str]]:
        """Send what differs. Returns (remote id, note, relation lines still to send as a bulk
        update request, other tags skipped because the server refused them)."""
        name = local["name"]
        was = pushed if pushed and not pushed.get("deleted") else {}
        remote = client.find_tag(name)
        rid = int(remote["id"]) if remote else None

        # type
        if remote is not None:
            if CATEGORY_NAME.get(int(remote.get("category", 0)), "general") != local["category"]:
                client.set_tag_category(rid, local["category"])
        elif local["category"] != "general":
            raise BooruError(
                f"The server has no tag '{name}' yet (a tag appears once a post uses it), "
                f"so its type '{local['category']}' cannot be set.")

        # synonyms and implications: send the differences only
        skipped: list[str] = []          # relations the server could not take: its tag is missing

        def attempt(make, other: str) -> None:
            """Create a synonym / implication. A server that refuses because the OTHER tag does
            not exist there yet (a tag appears once a post uses it) is not a failure of this
            tag: the rest is still pushed and the relation is listed in the note."""
            try:
                make()
            except BooruError:
                if client.find_tag(other) is not None:
                    raise
                skipped.append(other)

        have_a = client.list_aliases(name)
        for syn in local["aliases"]:
            if syn not in have_a:
                attempt(lambda syn=syn: client.create_alias(syn, name), syn)
        for syn in set(was.get("aliases", [])) - set(local["aliases"]):
            if syn in have_a:
                client.delete_alias(have_a[syn])

        have_i = client.list_implications(name)
        for imp in local["implies"]:
            if imp not in have_i:
                attempt(lambda imp=imp: client.create_implication(name, imp), imp)
        for imp in set(was.get("implies", [])) - set(local["implies"]):
            if imp in have_i:
                client.delete_implication(have_i[imp])
        lines = [(line, _other_of(line, name)) for line in client.take_queued()]

        # wiki
        if local["wiki"].strip():
            page = client.find_wiki(name)
            if page is None:
                client.save_wiki(name, local["wiki"])
            elif str(page.get("body", "")).strip() != local["wiki"].strip():
                client.save_wiki(name, local["wiki"], int(page["id"]))

        # read back (relations waiting in the bulk request count as sent)
        have_a, have_i = client.list_aliases(name), client.list_implications(name)
        asked = set(client.requested) | {line for line, _o in lines}
        missing = ([f"synonym {s}" for s in local["aliases"]
                    if s not in have_a and s not in skipped
                    and f"create alias {s} -> {name}" not in asked] +
                   [f"implication {i}" for i in local["implies"]
                    if i not in have_i and i not in skipped
                    and f"create implication {name} -> {i}" not in asked])
        if missing:
            raise BooruError("The server did not keep: " + ", ".join(missing) + ".")
        return rid, "", lines, skipped

    @staticmethod
    def _delete(client: BooruClient, pushed: dict | None) -> tuple[int | None, str]:
        """Remove what this app pushed. The tag itself and its wiki stay (no API for that)."""
        was = pushed or {}
        name = was.get("name", "")
        if name:
            have_a, have_i = client.list_aliases(name), client.list_implications(name)
            for syn in was.get("aliases", []):
                if syn in have_a:
                    client.delete_alias(have_a[syn])
            for imp in was.get("implies", []):
                if imp in have_i:
                    client.delete_implication(have_i[imp])
        return None, "synonyms and implications removed (the tag itself stays on the server)"

    # ── Fetch ─────────────────────────────────────────────────────────────────

    def _fetch_run(self, pattern: str, limit: int) -> None:
        try:
            self._fetches.put(self._fetch(pattern, limit))
        except Exception as e:
            log.exception("tag fetch failed")
            self._fetches.put(FetchResult(False, f"Unexpected error: {e}"))
        finally:
            self._fetching = False

    def _fetch(self, pattern: str, limit: int) -> FetchResult:
        client = self._make_client(self._load_settings())
        pattern = pattern.strip() or "*"
        try:
            found = client.search_tags(pattern, limit)
            self._progress = (0, len(found))
            items = []
            for n, t in enumerate(found, 1):
                name = norm_name(str(t.get("name", "")))
                if not name:
                    continue
                page = client.find_wiki(name)
                items.append({
                    "name": name,
                    "category": CATEGORY_NAME.get(int(t.get("category", 0)), "general"),
                    "wiki": str(page.get("body", "")) if page else "",
                    "aliases": sorted(client.list_aliases(name)),
                    "implies": sorted(client.list_implications(name)),
                    "remote_id": int(t["id"]) if t.get("id") is not None else None,
                })
                self._progress = (n, len(found))
                time.sleep(self._gap / 3)
        except BooruError as e:
            return FetchResult(False, str(e))
        if not found:
            return FetchResult(True, f"No tag on the server matches '{pattern}'.", {})
        summary = self._store.import_remote(items)
        return FetchResult(True, self.describe(summary, len(found)), summary)

    @staticmethod
    def describe(r: dict, total: int) -> str:
        parts = [f"{r['added']} new", f"{r['updated']} updated", f"{r['same']} unchanged"]
        if r["kept"]:
            parts.append(f"{r['kept']} kept (local edits not pushed yet)")
        if r["skipped"]:
            parts.append(f"{r['skipped']} skipped")
        return f"Fetched {total} tag(s): " + ", ".join(parts) + "."