from bs4 import BeautifulSoup

from ..fetcher import PoliteFetcher
from ..subject import Subject
from .base import Collector, CollectedDoc

MAX_TEXT = 8000


def html_to_text(html: str) -> tuple[str | None, str]:
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else None
    meta = []
    for key in ("og:title", "og:description", "description", "profile:username"):
        tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
        if tag and tag.get("content"):
            meta.append(tag["content"].strip())
    for t in soup(["script", "style", "noscript", "nav", "footer", "header", "form", "svg"]):
        t.decompose()
    body = " ".join(soup.get_text(" ").split())
    text = "\n".join(meta + [body])
    return title, text[:MAX_TEXT]


async def read_page(url: str, fetcher: PoliteFetcher, *, kind: str, collector: str,
                    match_hint: float | None = None, rationale: str | None = None) -> CollectedDoc | None:
    r = await fetcher.get(url, purpose="read public page")
    if not r.ok or "html" not in r.content_type:
        return None
    title, text = html_to_text(r.text)
    return CollectedDoc(collector=collector, kind=kind, url=r.url, title=title, text=text,
                        match_hint=match_hint, match_rationale=rationale)


class SuppliedProfilesCollector(Collector):
    """Reads the profile URLs the user supplied (public pages only)."""

    name = "supplied_profiles"

    async def collect(self, subject: Subject, fetcher: PoliteFetcher) -> list[CollectedDoc]:
        docs = []
        for url in subject.profile_urls:
            d = await read_page(url, fetcher, kind="user_supplied_profile", collector=self.name,
                                match_hint=0.85, rationale="You supplied this profile as theirs.")
            if d:
                docs.append(d)
        return docs
