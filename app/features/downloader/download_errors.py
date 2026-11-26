"""
core/download_errors.py
-----------------------
Tell what kind of problem a gallery-dl error or warning line is about (no Tk).

gallery-dl prints lines like

    [pixiv][error] AuthenticationError: 'Invalid credentials'
    [twitter][warning] 429 Too Many Requests
    [danbooru][error] NotFoundError: user 'abc' does not exist

`classify(line)` looks at the wording (exception names and HTTP status codes) and returns
one ErrorKind: a stable key, a short label for the panels and a hint on what to do.
The first matching rule wins, so the specific ones (Cloudflare, rate limit) come first.
Anything not recognised is "Other"; the original line is always kept next to it.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class ErrorKind:
    key: str
    label: str            # short: fits in a table row
    hint: str             # what to try


_KINDS = {
    k.key: k for k in (
        ErrorKind("cloudflare", "Blocked (Cloudflare)",
                  "The site wants a browser check: export fresh cookies (cookies.txt) from a "
                  "logged-in browser."),
        ErrorKind("rate_limit", "Rate limited",
                  "Too many requests: wait, or download fewer sites at once (⚙ How downloads run)."),
        ErrorKind("auth", "Login needed",
                  "Missing or wrong login: check the credentials / cookies for this site in the "
                  "gallery-dl config."),
        ErrorKind("denied", "Access denied",
                  "Private, protected or age-restricted content, or the account may not see it: "
                  "log in with an account that can."),
        ErrorKind("not_found", "Not found",
                  "The artist page does not exist (any more): renamed, suspended or deleted. "
                  "Check the URL in 🎨 Artist settings."),
        ErrorKind("server", "Server error",
                  "The site itself is failing (5xx): usually temporary, try again later."),
        ErrorKind("network", "Network problem",
                  "Connection failed or timed out: check your connection, VPN or proxy."),
        ErrorKind("no_extractor", "Unsupported URL",
                  "gallery-dl does not know this kind of URL: check it in 🎨 Artist settings."),
        ErrorKind("system", "Disk / system",
                  "A file or permission problem on this computer: check the download folder "
                  "and free space."),
        ErrorKind("missing_tool", "gallery-dl missing",
                  "gallery-dl is not installed or not on PATH."),
        ErrorKind("other", "Other error", "See the log for the full message."),
    )
}

# (kind key, regex), tried in order on the lower-cased line
_RULES: tuple[tuple[str, str], ...] = (
    ("missing_tool", r"gallery-dl not found"),
    ("cloudflare", r"cloudflare|captcha|just a moment|anti-?bot|challenge"),
    ("rate_limit", r"\b429\b|too many requests|rate.?limit|slow down"),
    ("auth", r"authenticationerror|\b401\b|unauthori[sz]ed|invalid credentials|"
             r"log(?:ged)?[ -]?in|login|cookies?|password|api key|token"),
    ("denied", r"authorizationerror|\b403\b|forbidden|private|protected|not authori[sz]ed|"
               r"permission denied by|age.?restrict|members? only|subscribers? only|paywall"),
    ("not_found", r"notfounderror|\b404\b|\b410\b|not found|does not exist|doesn't exist|"
                  r"suspended|deactivated|no such user|has been deleted|unavailable user"),
    ("server", r"\b5\d\d\b|bad gateway|service unavailable|gateway time-?out|internal server"),
    ("network", r"connectionerror|connection (?:reset|refused|aborted|error)|timed? ?out|timeout|"
               r"name resolution|nameresolution|getaddrinfo|ssl|proxyerror|max retries|"
               r"remote end closed|network is unreachable"),
    ("no_extractor", r"noextractorerror|unsupported url|no suitable extractor"),
    ("system", r"permissionerror|no space left|disk full|oserror|read-only file system|"
               r"filenotfounderror|path too long"),
)
_COMPILED = tuple((k, re.compile(rx)) for k, rx in _RULES)


def classify(line: str) -> ErrorKind:
    """The kind of problem a gallery-dl line reports."""
    text = (line or "").lower()
    # leave out the "[extractor][error]" prefix: site names like "e621" must not look like codes
    text = re.sub(r"^\s*(?:\[[^\]]*\])+\s*", "", text)
    for key, rx in _COMPILED:
        if rx.search(text):
            return _KINDS[key]
    return _KINDS["other"]


def kind(key: str) -> ErrorKind:
    return _KINDS.get(key, _KINDS["other"])


def is_error(line: str) -> bool:
    """[site][error] (as opposed to a [site][warning])."""
    return bool(re.match(r"^\s*(?:\[[^\]]*\])+?\[error\]", line or ""))


_ATTEMPT = re.compile(r"\(\s*(\d+)\s*/\s*(\d+)\s*\)")


def is_retry(line: str) -> bool:
    """A warning that says "(X/Y)" is an attempt, not a failure, until X reaches Y:
    '[downloader.http][warning] 503 Service Unavailable ... (1/4)' is still being retried."""
    hits = _ATTEMPT.findall(line or "")
    if not hits:
        return False
    x, y = hits[-1]
    return int(x) < int(y)


def tally(lines: list[str]) -> Counter:
    """Kind key -> how many lines. Errors weigh more than warnings in `main`."""
    c: Counter = Counter()
    for ln in lines:
        c[classify(ln).key] += 1
    return c


_URL = re.compile(r"https?://\S+")
_CODE = re.compile(r"\b([1-5]\d\d)\b")


def http_code(line: str) -> int | None:
    """The HTTP status in a line ('404 Not Found', "HttpError: '429 ...'"), else None."""
    text = re.sub(r"^\s*(?:\[[^\]]*\])+\s*", "", _URL.sub(" ", line or ""))
    m = _CODE.search(text)
    return int(m.group(1)) if m else None


_EXC = re.compile(r"\b([A-Z][A-Za-z]*(?:Error|Exception|Extraction|Exit))\b")


_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`|\([^)]*\)|\[[^\]]*\]")
_FILEISH = re.compile(r"[/\\]|\.[A-Za-z0-9]{1,5}\b|\d{3,}|[A-Za-z]:|[0-9a-f]{8,}", re.I)


def _gist(line: str) -> str:
    """A few words on what an unrecognised line is about, without URLs, file names or ids.

    The exception name when there is one ("StopExtraction" -> "Stop extraction"), else the
    first plain words of the message: quoted parts, URLs, paths, file names and numbers
    are dropped.
    """
    text = re.sub(r"^\s*(?:\[[^\]]*\])+\s*", "", _URL.sub(" ", line or "")).strip()
    text = _QUOTED.sub(" ", text)
    m = _EXC.search(text)
    if m:
        name = re.sub(r"(?:Error|Exception)$", "", m.group(1)) or m.group(1)
        words = re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]+|[a-z0-9]+", name)
        return " ".join(w if (i == 0 or w.isupper()) else w.lower()
                        for i, w in enumerate(words)) or "Error"
    words = [w for w in re.split(r"[\s:;,]+", text)
             if w and not _FILEISH.search(w) and re.search(r"[A-Za-z]", w)]
    out = " ".join(words[:4]).strip(" .-")
    if not out:
        return "Error"
    return out if len(out) <= 32 else out[:31].rstrip() + "…"


def reason_of(line: str) -> str:
    """Short reason for one line: "Error 404", "Error 5**" (any 5xx), a known kind's label,
    else a few words taken from the message itself."""
    code = http_code(line)
    if code is not None and (code >= 400 or classify(line).key == "other"):
        return "Error 5**" if code >= 500 else f"Error {code}"
    k = classify(line)
    return _gist(line) if k.key == "other" else k.label


def reasons(lines: list[str]) -> list[tuple[str, int]]:
    """Every reason in these lines with how many times, most frequent first."""
    return Counter(reason_of(ln) for ln in lines).most_common()


def reason(lines: list[str]) -> str:
    """The main reason of a source (real errors before warnings, then the most frequent)."""
    if not lines:
        return ""
    pool = [ln for ln in lines if is_error(ln)] or lines
    return reasons(pool)[0][0]


def main(lines: list[str]) -> tuple[ErrorKind, int] | None:
    """The kind that best explains these lines, and how many lines have it.

    Real errors win over warnings; among equals the most frequent one.
    """
    if not lines:
        return None
    errs = [ln for ln in lines if is_error(ln)]
    pool = errs or lines
    key, n = tally(pool).most_common(1)[0]
    return _KINDS[key], n