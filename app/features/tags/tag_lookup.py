"""Read one tag's data (type, synonyms, implications, wiki) from a booru, read-only.

Used by the tag form's "Fetch from a booru" button. Nothing is written to the
server and nothing is stored: the caller decides what to copy into the form.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from app.features.tags.booru_client import CATEGORY_NAME, BooruClient, BooruError, norm_name
from app.features.tags.booru_settings import BooruSettings

# label -> server url ("" = the server of the user's own settings)
SOURCES: dict[str, str] = {
    "e621": "https://e621.net",
    "Danbooru": "https://danbooru.donmai.us",
    "Personal booru": "",
}


@dataclass
class TagInfo:
    name: str
    found: bool = False
    category: str = "general"
    aliases: list[str] = field(default_factory=list)
    implies: list[str] = field(default_factory=list)
    wiki: str = ""
    error: str = ""


def settings_for(label: str, mine: BooruSettings, custom: str = "") -> BooruSettings:
    """Settings used to read from `label` (public reads need no login)."""
    if label == "Personal booru":
        return mine
    url = custom.strip() if label == "Other…" else SOURCES.get(label, "")
    return BooruSettings(server=url, username="", api_key="", auto_push=False)


def lookup(name: str, settings: BooruSettings,
           factory: Callable[[BooruSettings], BooruClient] = BooruClient) -> TagInfo:
    name = norm_name(name)
    info = TagInfo(name)
    if not name:
        info.error = "Type a tag name first."
        return info
    if not settings.server.strip():
        info.error = "No server address."
        return info
    try:
        client = factory(settings)
        tag = client.find_tag(name)
        if tag is None:
            return info
        info.found = True
        info.category = CATEGORY_NAME.get(int(tag.get("category", 0)), "general")
        info.aliases = sorted(client.list_aliases(name))
        info.implies = sorted(client.list_implications(name))
        page = client.find_wiki(name)
        info.wiki = str(page.get("body", "")) if page else ""
    except BooruError as e:
        info.error = str(e)
    except Exception as e:                       # network, bad URL…
        info.error = f"{type(e).__name__}: {e}"
    return info