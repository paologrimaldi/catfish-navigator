"""Whose name is on a page where the photo appears?"""

import re
from urllib.parse import urlsplit

from ..llm.heuristic import tokens
from .report import NameRelation

# Without an LLM we only read a name from a title when the address says the page is one person's profile.
_PROFILE_PATH = re.compile(r"/(?:in|people|person|team|profile|profiles|user|users|author|model|models|staff)/[^/]+/?$")
_PROFILE_HOSTS = {"instagram.com", "facebook.com", "x.com", "twitter.com", "tiktok.com", "threads.net", "threads.com"}
_NAME = r"[^\W\d_][\w'’.-]*"
_TITLE_NAME = re.compile(rf"^\s*({_NAME}(?:\s+{_NAME}){{1,3}})\s*(?:$|[|(•·,@]|[-–—:]\s)")


def is_profile_page(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    if host in _PROFILE_HOSTS:
        return len([p for p in parts.path.split("/") if p]) == 1
    return bool(_PROFILE_PATH.search(parts.path))


def name_from_title(url: str, title: str | None) -> str | None:
    if not title or not is_profile_page(url):
        return None
    m = _TITLE_NAME.match(title)
    if not m or not all(w[0].isupper() for w in m.group(1).split()):
        return None
    return m.group(1).strip()


def compare_names(found: str, known: list[str]) -> NameRelation:
    f = tokens(found)
    comparable = [k for k in (tokens(n) for n in known) if k]
    if not f or not comparable:
        return "unclear"  # e.g. different alphabets: can't tell, so don't accuse
    if any(f <= k or k <= f or len(f & k) / len(f | k) >= 0.5 for k in comparable):
        return "same"
    return "partial" if any(f & k for k in comparable) else "other"


def resolve(found: list[str], known: list[str]) -> tuple[str | None, NameRelation]:
    """Pick the name that matters on one page. Pages naming several strangers are left unclear."""
    rel = {n: compare_names(n, known) for n in dict.fromkeys(found)}
    for wanted in ("same", "partial"):
        for n, r in rel.items():
            if r == wanted:
                return n, r
    others = [n for n, r in rel.items() if r == "other"]
    distinct = [n for i, n in enumerate(others) if not any(compare_names(n, [o]) == "same" for o in others[:i])]
    return (distinct[0], "other") if len(distinct) == 1 else (None, "unclear")
