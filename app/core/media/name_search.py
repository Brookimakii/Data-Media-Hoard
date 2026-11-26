"""
core/name_search.py
-------------------
Find images by their file name (no Tk). Used by the duplicate finder's search box and, with
a `name:` prefix, by the Tagger's search.

    miku              the file name contains "miku" (any case)
    miku 2024         ... and also "2024"            (all the words must match)
    -sketch           ... and does not contain "sketch"
    mik*_01           * stands for any characters, ? for one
    pixiv/miku        a word with a / or \\ is looked for in the whole path (artist, site...)
    "two words"       quotes keep a phrase together

Wildcards use fnmatch rules; without a wildcard a word matches anywhere in the name.
"""

from __future__ import annotations

import fnmatch
import os
import re


_TOKEN = re.compile(r'(-?)"([^"]*)"?|(\S+)')


def parse(text: str) -> tuple[list[str], list[str]]:
    """'miku -sketch "a b"' -> (['miku', 'a b'], ['sketch']); lower-cased.

    Only double quotes are special: a backslash is just a character (Windows paths)."""
    inc: list[str] = []
    exc: list[str] = []
    for neg, quoted, bare in _TOKEN.findall(text or ""):
        word = (quoted if quoted or not bare else bare).strip().lower()
        negative = bool(neg)
        if bare and bare.startswith("-") and len(bare) > 1:
            negative, word = True, bare[1:].strip().lower()
        if word:
            (exc if negative else inc).append(word)
    return inc, exc


def _hit(word: str, name: str, path: str) -> bool:
    target = path if ("/" in word or "\\" in word) else name
    word = word.replace("\\", "/")
    target = target.replace("\\", "/")
    if any(c in word for c in "*?["):
        return fnmatch.fnmatchcase(target, f"*{word}*" if not word.startswith("*") and
                                   not word.endswith("*") else word)
    return word in target


def matches(path: str, inc: list[str], exc: list[str]) -> bool:
    """Does this file match? `path` may be a full path or just a name."""
    full = str(path).lower()
    name = os.path.basename(full.replace("\\", "/"))
    return all(_hit(w, name, full) for w in inc) and not any(_hit(w, name, full) for w in exc)


def split_tagger_query(text: str) -> tuple[str, str]:
    """The Tagger's one search box: ('dog -cat name:miku -name:sketch') ->
    ('dog -cat', 'miku -sketch'): tag part and name part."""
    tags: list[str] = []
    names: list[str] = []
    for tok in text.split():
        low = tok.lower()
        if low.startswith("name:") and len(tok) > 5:
            names.append(tok[5:])
        elif low.startswith("-name:") and len(tok) > 6:
            names.append("-" + tok[6:])
        else:
            tags.append(tok)
    return " ".join(tags), " ".join(names)
