"""Outside services for photo checks.

Reverse image search asks "where does this exact photo appear?". TinEye only does that. Google Lens can
also return look-alikes, so we always request type=exact_matches and never its visual matches.
"""

from dataclasses import dataclass
from urllib.parse import urlsplit

from ..config import get_settings
from ..fetcher import FetchResult, PoliteFetcher
from .forensics import clean_copy

STOCK_HOSTS = (
    "shutterstock.com", "gettyimages.com", "istockphoto.com", "alamy.com", "depositphotos.com", "123rf.com",
    "dreamstime.com", "stock.adobe.com", "unsplash.com", "pexels.com", "pixabay.com", "freepik.com",
    "bigstockphoto.com", "stocksy.com",
)


class ProviderError(RuntimeError):
    """The service didn't give a usable answer, which must never be reported as "nothing found"."""


@dataclass
class Hit:
    url: str
    provider: str
    title: str | None = None
    thumbnail: str | None = None
    first_seen: str | None = None
    stock: bool = False

    @property
    def host(self) -> str:
        return (urlsplit(self.url).hostname or "").removeprefix("www.")


def is_stock_host(host: str) -> bool:
    return any(host == h or host.endswith("." + h) for h in STOCK_HOSTS)


def _json(r: FetchResult, service: str) -> dict:
    if r.status in (401, 403):
        raise ProviderError(f"{service} rejected the API key")
    if r.status in (402, 429):
        raise ProviderError(f"{service} is out of searches or rate limited")
    try:
        body = r.json()
    except ValueError:
        body = None
    if not r.ok or not isinstance(body, dict):
        raise ProviderError(f"{service} did not answer properly (status {r.status})")
    return body


class ReverseSearch:
    name = "base"

    async def search(self, photo: bytes, fetcher: PoliteFetcher) -> list[Hit]:
        raise NotImplementedError


class TinEye(ReverseSearch):
    name = "TinEye"
    MIN_SCORE = 20  # out of 100; TinEye's lowest scores are partial overlaps

    async def search(self, photo: bytes, fetcher: PoliteFetcher) -> list[Hit]:
        r = await fetcher.post_api(
            "https://api.tineye.com/rest/search/", purpose="reverse image search (TinEye)",
            headers={"x-api-key": get_settings().tineye_api_key or ""},
            data={"limit": "50", "sort": "score", "order": "desc"},
            files={"image_upload": ("image.jpg", clean_copy(photo), "image/jpeg")},
        )
        body = _json(r, self.name)
        if body.get("code") != 200:
            raise ProviderError("TinEye reported an error")
        hits = []
        for m in (body.get("results") or {}).get("matches") or []:
            if (m.get("score") or 0) < self.MIN_SCORE:
                continue
            for b in m.get("backlinks") or []:
                if b.get("backlink"):
                    hits.append(Hit(b["backlink"], self.name, first_seen=b.get("crawl_date"),
                                    stock="stock" in (m.get("tags") or [])))
        return hits


class GoogleLens(ReverseSearch):
    name = "Google Lens"
    MAX_UPLOAD = 480_000  # SerpApi accepts up to 500 KB

    async def search(self, photo: bytes, fetcher: PoliteFetcher) -> list[Hit]:
        key = get_settings().serpapi_api_key or ""
        up = _json(await fetcher.post_api(
            "https://serpapi.com/image", purpose="upload photo for reverse image search (SerpApi)",
            data={"api_key": key},
            files={"image": ("image.jpg", clean_copy(photo, max_bytes=self.MAX_UPLOAD), "image/jpeg")},
        ), self.name)
        if not up.get("image_id"):
            raise ProviderError("Google Lens did not accept the photo")
        body = _json(await fetcher.get(
            "https://serpapi.com/search.json", purpose="reverse image search (Google Lens, exact matches only)",
            params={"engine": "google_lens", "type": "exact_matches", "image_id": up["image_id"], "api_key": key},
        ), self.name)
        # SerpApi also uses "error" to say that a search had no results.
        if body.get("error") and "any results" not in body["error"]:
            raise ProviderError("Google Lens reported an error")
        return [Hit(m["link"], self.name, title=m.get("title"), thumbnail=m.get("thumbnail"))
                for m in body.get("exact_matches") or [] if m.get("link")]


class Sightengine:
    name = "Sightengine"

    async def score(self, photo: bytes, fetcher: PoliteFetcher) -> float:
        s = get_settings()
        body = _json(await fetcher.post_api(
            "https://api.sightengine.com/1.0/check.json", purpose="AI-generated image check (Sightengine)",
            data={"models": "genai", "api_user": s.sightengine_api_user or "",
                  "api_secret": s.sightengine_api_secret or ""},
            files={"media": ("image.jpg", clean_copy(photo), "image/jpeg")},
        ), self.name)
        score = (body.get("type") or {}).get("ai_generated")
        if body.get("status") != "success" or not isinstance(score, (int, float)):
            raise ProviderError("Sightengine reported an error")
        return float(score)


class MockReverseSearch(ReverseSearch):
    """Fictional results, so the photo flow can be tried with no keys."""

    name = "Mock search"

    async def search(self, photo: bytes, fetcher: PoliteFetcher) -> list[Hit]:
        return [
            Hit("https://social.example/in/marco-bellini", self.name, title="Marco Bellini - Fitness coach | Social"),
            Hit("https://agency.example/people/daniel-kovacs", self.name, title="Daniel Kovacs | Example Models"),
        ]


class MockDetector:
    name = "Mock detector"

    async def score(self, photo: bytes, fetcher: PoliteFetcher) -> float:
        return 0.03


def reverse_providers() -> list[ReverseSearch]:
    s = get_settings()
    if s.collector_mode == "mock":
        return [MockReverseSearch()]
    return [p for p, key in ((TinEye(), s.tineye_api_key), (GoogleLens(), s.serpapi_api_key)) if key]


def ai_detector():
    s = get_settings()
    if s.collector_mode == "mock":
        return MockDetector()
    return Sightengine() if s.sightengine_api_user and s.sightengine_api_secret else None
