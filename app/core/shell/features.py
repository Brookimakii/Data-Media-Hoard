"""
ui/features.py
--------------
Single source of truth for the app's navigation tree:

    Macro feature (landing screen)
        └── Sub feature (page)

To plug an existing tab back in, set its `builder` — a callable that
receives an empty tk.Frame and builds the page into it, e.g.

    from ui.downloader_tab import build_downloader
    SubFeature("downloader", "Downloader", "⬇", "…", builder=build_downloader)

A sub feature with `available=False` is shown as a dimmed "TBD" card and
cannot be opened.

To give a module a settings dialog, set `settings` — a callable that receives
an empty tk.Frame (the dialog body) and builds the settings into it. The ⚙
button at the top right of the header only appears on modules that set it.
Further dialogs go in `tools` (HeaderTool): each gets its own labelled button
in the header, left of the ⚙.
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from typing import Callable

from app.features.artists.artists_page import build_artists
from app.features.downloader.downloader_page import build_downloader_page
from app.features.downloader.downloader_settings_ui import build_artist_settings, build_downloader_settings
from app.features.duplicates.dupes_page import build_duplicates
from app.features.media_library.media_page import build_media_library
from app.features.tagger.tagger_page import build_tagger
from app.features.tagger.tagger_settings_ui import build_tagger_settings
from app.features.tags.tags_page import build_tags
from app.features.uploader.uploader_page import build_uploader_page
from app.features.uploader.uploader_settings_ui import build_uploader_settings


@dataclass(frozen=True)
class HeaderTool:
    """An extra button in the header, next to ⚙, that opens its own dialog."""
    key: str
    icon: str
    title: str
    builder: Callable[[tk.Frame], "Callable[[], bool] | None"]   # builds the dialog body; may
    #                                  return can_close() -> bool, asked before the dialog closes
    size: tuple[int, int] | None = None                 # (width, height); None = fit the content


@dataclass(frozen=True)
class SubFeature:
    key: str
    title: str
    icon: str
    desc: str
    builder: Callable[[tk.Frame], None] | None = None   # None → "not plugged in" page
    available: bool = True
    settings: Callable[[tk.Frame], None] | None = None  # None → no ⚙ button
    tools: tuple[HeaderTool, ...] = ()                  # extra header buttons (beside ⚙)


@dataclass(frozen=True)
class MacroFeature:
    key: str
    title: str
    icon: str
    desc: str
    subs: tuple[SubFeature, ...]


_TBD = "To be defined"

FEATURES: tuple[MacroFeature, ...] = (
    MacroFeature(
        "media", "Media Management", "🖼",
        "Collect, tag, clean up and publish your media.",
        (
            SubFeature("downloader", "Downloader", "⬇",
                       "Download galleries from your artist list.",
                       builder=build_downloader_page,
                       settings=build_downloader_settings,
                       tools=(HeaderTool("artist_settings", "🎨", "Artist settings",
                                         build_artist_settings, size=(1100, 760)),)),
            SubFeature("tag_media", "Tag Media", "🏷",
                       "Batch-tag downloaded media, with AI suggestions.",
                       builder=build_tagger,
                       settings=build_tagger_settings),
            SubFeature("media_library", "Media Library", "🗃",
                       "Browse your media; filter, sort, group, and flag files Do Not Upload.",
                       builder=build_media_library),
            SubFeature("duplicates", "Duplicates", "🔍",
                       "Find and resolve duplicate and near-duplicate files.",
                       builder=build_duplicates),
            SubFeature("uploader", "Uploader", "⬆",
                       "Upload your tagged media to a booru.",
                       builder=build_uploader_page,
                       settings=build_uploader_settings),
        ),
    ),
    MacroFeature(
        "fic", "Fic Management", "📖",
        "Follow, update and archive your fanfiction.",
        (
            SubFeature("fic_tracker", "Fic Tracker", "📖",
                       "Track reading status and updates of your fics."),
            SubFeature("fic_tbd", "TBD", "✦", _TBD, available=False),
        ),
    ),
    MacroFeature(
        "tags", "Tags Management", "🏷",
        "Keep your tag vocabulary clean and consistent.",
        (
            SubFeature("artists", "Artists", "🎨",
                       "Manage artist entries: names, groups, URLs and notes.",
                       builder=build_artists),
            SubFeature("tags", "Tags", "🏷",
                       "Add, edit, delete and roll back tags, with synonyms and implications.",
                       builder=build_tags),
            SubFeature("pools", "Pools", "📚",
                       "Build ordered pools of posts, such as comics and series."),
            SubFeature("sets", "Sets", "🗂",
                       "Group posts into sets."),
            SubFeature("post_relations", "Posts Relationship", "🔗",
                       "Manage parent and child links between posts."),
        ),
    ),
)


def find_macro(key: str) -> MacroFeature:
    return next(m for m in FEATURES if m.key == key)


def find_sub(macro_key: str, sub_key: str) -> SubFeature:
    return next(s for s in find_macro(macro_key).subs if s.key == sub_key)