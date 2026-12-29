"""Web and news search through the Brave Search API, then reads the result pages."""

import asyncio
from itertools import zip_longest

from ..config import get_settings
from ..fetcher import PoliteFetcher
from ..subject import Subject
from .base import Collector, CollectedDoc
from .page_reader import read_page

BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
BRAVE_NEWS_URL = "https://api.search.brave.com/res/v1/news/search"
MAX_QUERIES = 12

# Sites that describe people. Pages behind a login or robots.txt aren't opened: we keep only the search snippet.
PROFESSIONAL = "(site:linkedin.com/in OR site:xing.com OR site:crunchbase.com OR site:theorg.com)"
SOCIAL = "(site:instagram.com OR site:facebook.com OR site:x.com OR site:tiktok.com OR site:youtube.com)"


def build_queries(subject: Subject) -> list[str]:
    c = subject.claims
    queries: list[str] = []
    for name in subject.names:
        q = f'"{name}"'
        queries.append(q)
        # What they said about themselves is the best way to tell them from namesakes.
        queries += [f"{q} {x}" for x in (c.employer, c.city, c.school, c.job_title) if x]
        queries += [f"{q} {PROFESSIONAL}", f"{q} {SOCIAL}"]
    for alias in subject.candidate_usernames():
        queries.append(f'"{alias}"')
    return list(dict.fromkeys(queries))[:MAX_QUERIES]


def build_news_queries(subject: Subject) -> list[str]:
    c = subject.claims
    context = c.employer or c.city or c.school
    return [f'"{n}" {context}' if context else f'"{n}"' for n in subject.names][:3]


class WebSearchCollector(Collector):
    name = "web_search"

    async def collect(self, subject: Subject, fetcher: PoliteFetcher) -> list[CollectedDoc]:
        s = get_settings()
        if not s.brave_search_api_key:
            return []
        per_query: list[list[dict]] = []
        searches = [("web", BRAVE_URL, q) for q in build_queries(subject)]
        searches += [("news", BRAVE_NEWS_URL, q) for q in build_news_queries(subject)]
        for what, endpoint, q in searches:
            r = await fetcher.get(
                endpoint,
                params={"q": q, "count": s.max_search_results, "safesearch": "moderate"},
                headers={"X-Subscription-Token": s.brave_search_api_key, "Accept": "application/json"},
                purpose=f"{what} search: {q}",
            )
            if not r.ok:
                continue
            body = r.json()
            per_query.append((body.get("results") if what == "news" else (body.get("web") or {}).get("results")) or [])
        # Take the best result of every search before the second best of any, so one query can't fill the list.
        seen: dict[str, dict] = {}
        for rank in zip_longest(*per_query):
            for item in rank:
                if item and item.get("url"):
                    seen.setdefault(item["url"], item)

        docs: list[CollectedDoc] = []
        chosen = list(seen.items())[: s.max_pages_to_read]
        sem = asyncio.Semaphore(6)

        async def read(url: str) -> CollectedDoc | None:
            async with sem:
                return await read_page(url, fetcher, kind="web_page", collector=self.name)

        pages = await asyncio.gather(*(read(url) for url, _ in chosen), return_exceptions=True)
        for (url, item), page in zip(chosen, pages):
            if isinstance(page, CollectedDoc):
                docs.append(page)
            else:
                # Robots-disallowed or unreadable: keep only the search snippet.
                docs.append(CollectedDoc(collector=self.name, kind="search_result", url=url,
                                         title=item.get("title"), text=item.get("description")))
        return docs
