"""Checks whether a username has a public profile page on common sites.

This only records that a public page exists (robots.txt permitting). It does
not log in, and sites that wall profiles behind a login are not listed.
"""

import asyncio
import json
from importlib import resources

from ..fetcher import PoliteFetcher
from ..subject import Subject
from .base import Collector, CollectedDoc, RawClaim
from .page_reader import html_to_text


def load_sites() -> list[dict]:
    return json.loads(resources.files("app.data").joinpath("sites.json").read_text())


class ProfilePresenceCollector(Collector):
    name = "profile_presence"

    def __init__(self, sites: list[dict] | None = None):
        self.sites = sites if sites is not None else load_sites()

    async def _check(self, site: dict, username: str, fetcher: PoliteFetcher) -> CollectedDoc | None:
        url = site["url"].format(u=username)
        r = await fetcher.get(url, purpose=f"profile presence on {site['site']}")
        if not r.ok:
            return None
        if site.get("absent_text") and site["absent_text"] in r.text:
            return None
        if site.get("present_text") and site["present_text"] not in r.text:
            return None
        title, text = html_to_text(r.text)
        return CollectedDoc(
            collector=self.name,
            kind="profile_presence",
            url=url,
            title=title or f"{site['site']}: {username}",
            text=text[:4000] if text else None,
            claims=[RawClaim("social_profile", url, 0.9, f"public profile page on {site['site']}")],
        )

    async def collect(self, subject: Subject, fetcher: PoliteFetcher) -> list[CollectedDoc]:
        tasks = [self._check(s, u, fetcher) for u in subject.candidate_usernames() for s in self.sites]
        out = await asyncio.gather(*tasks, return_exceptions=True)
        return [d for d in out if isinstance(d, CollectedDoc)]
