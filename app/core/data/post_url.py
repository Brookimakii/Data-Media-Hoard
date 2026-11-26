"""
core/post_url.py
----------------
The address of the *post* an image came from, worked out from its file name (no Tk, no network).

The download record only knows the artist's page (https://x.com/name); what the booru wants as a
source is the image's own post. gallery-dl names files after the post id, so the id is read back:

    twitter      name_<tweet id>_<n>.ext                  -> https://x.com/name/status/<id>
    bluesky      <date>_<post id>_<n>.ext                 -> <profile>/post/<id>
    kemono & co  <post id>_<title>.ext                    -> <artist page>/post/<id>
    tumblr       tumblr_<blog>_<post id>_<n>.ext          -> https://<blog>.tumblr.com/post/<id>
    deviantart   deviantart_<id>_<title>.ext              -> https://www.deviantart.com/deviation/<id>
    pixiv        <id>_p<n>.ext                            -> https://www.pixiv.net/artworks/<id>

Anything else gives "" (an empty source is better than the artist's page).
"""

from __future__ import annotations

import re
from pathlib import Path

_BLUESKY = re.compile(r"_([a-z0-9]{13})_\d+\.[A-Za-z0-9]+$")
_TWITTER = re.compile(r"^(.+)_(\d{8,})_\d+\.[A-Za-z0-9]+$")
_TUMBLR = re.compile(r"^tumblr_(.+?)_(\d{6,})_\d+\.[A-Za-z0-9]+$", re.I)
_DEVIANT = re.compile(r"^deviantart_(\d+)_", re.I)
_PIXIV = re.compile(r"^(\d+)_p\d+\.[A-Za-z0-9]+$")
_LEADING_ID = re.compile(r"^(\d+)_")

_ID_BASED = {"kemono", "kemonoparty", "coomer", "pawchive"}     # <artist page>/post/<id>


def post_url(site: str, filename: str, artist_url: str = "") -> str:
    """Post address for this file, or "" when it cannot be told."""
    site = (site or "").strip().lower()
    name = Path(str(filename).replace("\\", "/")).name
    page = (artist_url or "").strip().rstrip("/")
    if site in ("twitter", "x"):
        m = _TWITTER.match(name)
        return f"https://x.com/{m.group(1)}/status/{m.group(2)}" if m else ""
    if site == "bluesky":
        m = _BLUESKY.search(name)
        return f"{page}/post/{m.group(1)}" if m and "/profile/" in page else ""
    if site in _ID_BASED:
        m = _LEADING_ID.match(name)
        return f"{page}/post/{m.group(1)}" if m and "/user/" in page else ""
    if site == "tumblr":
        m = _TUMBLR.match(name)
        return f"https://{m.group(1)}.tumblr.com/post/{m.group(2)}" if m else ""
    if site == "deviantart":
        m = _DEVIANT.match(name)
        return f"https://www.deviantart.com/deviation/{m.group(1)}" if m else ""
    if site == "pixiv":
        m = _PIXIV.match(name)
        return f"https://www.pixiv.net/artworks/{m.group(1)}" if m else ""
    return ""


def site_of(path: str | Path) -> str:
    """Site folder of a download path: …/artist/<site>/[account/]file."""
    parts = [p for p in str(path).replace("\\", "/").split("/") if p]
    known = {"twitter", "bluesky", "kemono", "kemonoparty", "coomer", "pawchive", "tumblr",
             "deviantart", "pixiv"}
    for p in reversed(parts[:-1]):
        if p.lower() in known:
            return p.lower()
    return ""
