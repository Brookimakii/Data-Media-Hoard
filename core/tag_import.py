"""
core/tag_import.py
------------------
Get the tags of an image from where it came from (no Tk).

    fetch_tags(url, image_path)  ->  ImportedTags

Order of work:
  1. the gallery-dl metadata file next to the image (name.json), when `use_sidecar` is set:
     no network. It holds the post's tags for most sites (pixiv, boorus, twitter hashtags...).
  2. the site itself, from the post URL:
       Danbooru / e621 family   <post url>.json                      (artist, character,
                                                                      copyright, species, meta)
       Gelbooru-style boorus    index.php?page=dapi&s=post&json=1    (gelbooru, safebooru,
                                &id=...                               rule34.xxx, tbib ...)
       Pixiv                    /ajax/illust/<id>                    (English translations
                                                                      are preferred)
     Twitter and Bluesky have no tag API: their hashtags come from the metadata file.

Tags come back in booru style (lower case, underscores) with a category each: general,
artist, character, copyright, species, meta. The network call is injected (`get`) so the
parsers are tested on saved answers.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

log = logging.getLogger(__name__)

CATEGORIES = ("general", "character", "copyright", "species", "artist", "meta")
DANBOORU_HOSTS = ("danbooru", "donmai", "e621", "e926", "e6ai")
GELBOORU_HOSTS = ("gelbooru.com", "safebooru.org", "rule34.xxx", "xbooru.com", "tbib.org",
                  "hypnohub.net", "realbooru.com", "allthefallen")
_UA = "Mozilla/5.0 (compatible; BooruManager/1.0)"


class TagImportError(Exception):
    """Something the person can act on: the message is meant to be shown."""


@dataclass
class ImportedTags:
    source: str                                       # "Danbooru", "Pixiv", "metadata file"
    url: str = ""
    tags: list[tuple[str, str]] = field(default_factory=list)   # (tag, category)
    notes: list[str] = field(default_factory=list)

    def names(self, categories: tuple[str, ...] | None = None) -> list[str]:
        return [t for t, c in self.tags if categories is None or c in categories]


# ── cleaning ──────────────────────────────────────────────────────────────────

def normalize(tag: str) -> str:
    """'#Blue Sky' -> 'blue_sky'."""
    t = re.sub(r"\s+", "_", str(tag).strip().lstrip("#＃").strip().lower())
    return t.strip("_,")


def _collect(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Normalise, drop empties and repeats (the first category wins)."""
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for tag, cat in pairs:
        n = normalize(tag)
        if n and n not in seen:
            seen.add(n)
            out.append((n, cat if cat in CATEGORIES else "general"))
    out.sort(key=lambda tc: CATEGORIES.index(tc[1]))      # stable: general first, meta last
    return out


def _split(value: Any) -> list[str]:
    """A tag field as a list: a list of names / dicts, or one string."""
    if isinstance(value, str):
        return value.split(",") if "," in value else value.split()
    out: list[str] = []
    if isinstance(value, list):
        for v in value:
            if isinstance(v, str):
                out.append(v)
            elif isinstance(v, dict):
                name = v.get("name") or v.get("tag") or v.get("text")
                if isinstance(name, str):
                    out.append(name)
    return out


# ── parsers (one per answer shape) ────────────────────────────────────────────

def parse_danbooru(data: Any) -> list[tuple[str, str]]:
    """Danbooru: tag_string_<category>.  e621: {"post": {"tags": {<category>: [..]}}} or a post
    whose "tags" is one flat list of names (then everything is general)."""
    if isinstance(data, dict) and isinstance(data.get("post"), dict):
        data = data["post"]
    if not isinstance(data, dict):
        return []
    out: list[tuple[str, str]] = []
    tags = data.get("tags")
    if isinstance(tags, dict):                            # e621, tags by category
        for cat, names in tags.items():
            cat = "general" if cat in ("lore", "invalid") else cat
            out += [(n, cat) for n in _split(names)]
    elif isinstance(tags, list):                          # a plain list of names: no categories
        out += [(n, "general") for n in _split(tags)]
    for cat in CATEGORIES:                                # danbooru
        out += [(n, cat) for n in _split(data.get(f"tag_string_{cat}", ""))]
    if not out and isinstance(data.get("tag_string"), str):
        out = [(n, "general") for n in data["tag_string"].split()]
    return _collect(out)


def parse_gelbooru(data: Any) -> list[tuple[str, str]]:
    """{"post": [{"tags": "a b c"}]} or a bare list/dict of posts. No categories are given."""
    posts = data.get("post", data) if isinstance(data, dict) else data
    if isinstance(posts, dict):
        posts = [posts]
    if not isinstance(posts, list) or not posts or not isinstance(posts[0], dict):
        return []
    return _collect([(n, "general") for n in _split(posts[0].get("tags", ""))])


def parse_pixiv(data: Any) -> list[tuple[str, str]]:
    """/ajax/illust/<id>: body.tags.tags[{tag, translation: {en}}]. English when there is one."""
    try:
        items = data["body"]["tags"]["tags"]
    except (KeyError, TypeError):
        return []
    out: list[tuple[str, str]] = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        en = (it.get("translation") or {}).get("en") if isinstance(it.get("translation"), dict) \
            else None
        name = en or it.get("tag")
        if isinstance(name, str):
            out.append((name, "general"))
    return _collect(out)


_HASHTAG = re.compile(r"(?<![\w&])[#＃]([^\s#＃.,;:!?'\"()\[\]{}<>]{1,60})")


def parse_metadata(meta: Any) -> list[tuple[str, str]]:
    """The gallery-dl metadata file. Handles the shapes above plus `tags`, `hashtags` and, as a
    last resort, #hashtags written in the post text (Twitter, Bluesky)."""
    if not isinstance(meta, dict):
        return []
    found = parse_danbooru(meta)
    if found:
        return found
    out: list[tuple[str, str]] = []
    for key in ("tags", "hashtags", "tag_list", "labels"):
        out += [(n, "general") for n in _split(meta.get(key))]
    if not out:
        for key in ("content", "full_text", "text", "description", "caption"):
            val = meta.get(key)
            if isinstance(val, str):
                out += [(m, "general") for m in _HASHTAG.findall(val)]
    return _collect(out)


# ── where to ask ──────────────────────────────────────────────────────────────

def api_request(url: str) -> tuple[str, str, dict[str, str]] | None:
    """(site label, API url, headers) for a post URL we know how to ask, else None."""
    p = urlparse(url)
    host = p.netloc.lower().removeprefix("www.")
    if any(h in host for h in DANBOORU_HOSTS):
        m = re.search(r"/posts?/(\d+)", p.path)
        if m:
            label = "e621" if "e621" in host or "e926" in host or "e6ai" in host else "Danbooru"
            return label, f"{p.scheme or 'https'}://{p.netloc}/posts/{m.group(1)}.json", {}
    if any(h in host for h in GELBOORU_HOSTS):
        pid = (parse_qs(p.query).get("id") or [""])[0]
        if pid.isdigit():
            return (host, f"{p.scheme or 'https'}://{p.netloc}/index.php?page=dapi&s=post"
                          f"&q=index&json=1&id={pid}", {})
    if "pixiv.net" in host:
        m = re.search(r"artworks/(\d+)", p.path) or re.search(r"illust_id=(\d+)", p.query)
        if m:
            return ("Pixiv", f"https://www.pixiv.net/ajax/illust/{m.group(1)}",
                    {"Referer": "https://www.pixiv.net/"})
    return None


def _parser_for(site: str) -> Callable[[Any], list[tuple[str, str]]]:
    if site in ("Danbooru", "e621"):
        return parse_danbooru
    if site == "Pixiv":
        return parse_pixiv
    return parse_gelbooru


Getter = Callable[[str, dict[str, str]], Any]


def _http_get(url: str, headers: dict[str, str]) -> Any:
    import requests
    try:
        r = requests.get(url, headers={"User-Agent": _UA, **headers}, timeout=12)
    except requests.RequestException as e:
        raise TagImportError(f"Could not reach the site: {e.__class__.__name__}") from e
    if r.status_code in (401, 403):
        raise TagImportError(f"The site refused the request ({r.status_code}): it may need a "
                             "login or API key, or it blocks scripts.")
    if r.status_code == 404:
        raise TagImportError("Post not found (404): deleted, or the URL is not a post page.")
    if r.status_code == 429:
        raise TagImportError("Too many requests (429): wait a little and try again.")
    if not r.ok:
        raise TagImportError(f"The site answered with an error ({r.status_code}).")
    try:
        return r.json()
    except ValueError as e:
        raise TagImportError("The site did not answer with tag data.") from e


def from_sidecar(image_path: Path | str) -> ImportedTags | None:
    """Tags in the gallery-dl metadata file next to the image, or None."""
    meta = Path(image_path).with_suffix(".json")
    try:
        data = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tags = parse_metadata(data)
    return ImportedTags("metadata file", tags=tags) if tags else None


def fetch_tags(url: str, image_path: Path | str | None = None, use_sidecar: bool = True,
               get: Getter = _http_get) -> ImportedTags:
    """Tags for the post at `url` (see the top of this file). Raises TagImportError."""
    url = (url or "").strip()
    if use_sidecar and image_path is not None:
        side = from_sidecar(image_path)
        if side:
            side.url = url
            return side
    if not url.startswith("http"):
        raise TagImportError("Paste the address of the post (https://…).")
    req = api_request(url)
    if req is None:
        host = urlparse(url).netloc or url
        raise TagImportError(f"No tag source for {host}. Supported: Danbooru and e621, "
                             "Gelbooru-style boorus and Pixiv. For Twitter or Bluesky the "
                             "hashtags are read from the image's metadata file when it exists.")
    site, api, headers = req
    log.info("tag import: %s -> %s", url, api)
    tags = _parser_for(site)(get(api, headers))
    if not tags:
        raise TagImportError(f"{site} answered, but the post has no tags.")
    note = ["This site gives no tag categories: everything is shown as general."] \
        if _parser_for(site) is parse_gelbooru else []
    return ImportedTags(site, url, tags, note)