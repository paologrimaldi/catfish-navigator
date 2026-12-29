"""Web search through the Brave Search API, then reads the top result pages."""

from ..config import get_settings
from ..fetcher import PoliteFetcher
from ..subject import Subject
from .base import Collector, CollectedDoc
from .page_reader import read_page

BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"


def build_queries(subject: Subject) -> list[str]:
    c = subject.claims
    queries: list[str] = []
    for name in subject.names:
        q = f'"{name}"'
        queries.append(q)
        context = " ".join(x for x in (c.city, c.employer) if x)
        if context:
            queries.append(f"{q} {context}")
    for alias in subject.candidate_usernames():
        queries.append(f'"{alias}"')
    return list(dict.fromkeys(queries))[:6]


class WebSearchCollector(Collector):
    name = "web_search"

    async def collect(self, subject: Subject, fetcher: PoliteFetcher) -> list[CollectedDoc]:
        s = get_settings()
        if not s.brave_search_api_key:
            return []
        seen: dict[str, dict] = {}
        for q in build_queries(subject):
            r = await fetcher.get(
                BRAVE_URL,
                params={"q": q, "count": s.max_search_results, "safesearch": "moderate"},
                headers={"X-Subscription-Token": s.brave_search_api_key, "Accept": "application/json"},
                purpose=f"web search: {q}",
            )
            if not r.ok:
                continue
            for item in (r.json().get("web") or {}).get("results", []):
                seen.setdefault(item["url"], item)

        docs: list[CollectedDoc] = []
        for url, item in list(seen.items())[: s.max_pages_to_read]:
            page = await read_page(url, fetcher, kind="web_page", collector=self.name)
            if page:
                docs.append(page)
            else:
                # Robots-disallowed or unreadable: keep only the search snippet.
                docs.append(CollectedDoc(collector=self.name, kind="search_result", url=url,
                                         title=item.get("title"), text=item.get("description")))
        return docs
