"""Polite HTTP client used by every collector.

- Checks robots.txt before fetching any page (official APIs are listed in
  OFFICIAL_API_HOSTS and are called under their published API terms instead).
- Waits between requests to the same host.
- Never sends cookies or credentials, so nothing behind a login is reachable.
- Writes every request, allowed or refused, to the audit log.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from . import audit
from .config import get_settings

# httpx logs full request URLs at INFO, and SerpApi takes its key in the URL.
logging.getLogger("httpx").setLevel(logging.WARNING)

# Photo-check services: the only places a supplied photo is ever sent.
UPLOAD_API_HOSTS = {"api.tineye.com", "serpapi.com", "api.sightengine.com"}

# Hosts we call through their documented public APIs.
OFFICIAL_API_HOSTS = {
    "api.github.com",
    "gitlab.com",
    "public.api.bsky.app",
    "hacker-news.firebaseio.com",
    "keybase.io",
    "dev.to",
    "mastodon.social",
    "lichess.org",
    "api.chess.com",
    "api.stackexchange.com",
    "pub.orcid.org",
    "api.search.brave.com",
    *UPLOAD_API_HOSTS,
}


@dataclass
class FetchResult:
    url: str
    status: int
    text: str
    content_type: str
    allowed: bool = True
    reason: str | None = None
    content: bytes = b""

    @property
    def ok(self) -> bool:
        return self.allowed and 200 <= self.status < 300

    def json(self):
        import json

        return json.loads(self.text)


class PoliteFetcher:
    def __init__(self, case_id: str | None, actor: str = "system"):
        s = get_settings()
        self.case_id = case_id
        self.actor = actor
        self.delay = s.per_host_delay_seconds
        self.user_agent = s.user_agent
        self._client = httpx.AsyncClient(
            timeout=s.request_timeout_seconds,
            follow_redirects=True,
            headers={"User-Agent": s.user_agent, "Accept-Language": "en"},
        )
        self._robots: dict[str, RobotFileParser | None] = {}
        self._last_hit: dict[str, float] = {}
        self._host_locks: dict[str, asyncio.Lock] = {}

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.aclose()

    async def _robots_for(self, scheme: str, host: str) -> RobotFileParser | None:
        key = f"{scheme}://{host}"
        if key in self._robots:
            return self._robots[key]
        parser: RobotFileParser | None = RobotFileParser()
        try:
            r = await self._client.get(f"{key}/robots.txt")
            if r.status_code in (401, 403):
                parser.parse(["User-agent: *", "Disallow: /"])  # treat as fully disallowed
            elif r.status_code >= 400:
                parser.parse([])  # no robots.txt: allowed
            else:
                parser.parse(r.text.splitlines())
        except httpx.HTTPError:
            parser = None  # unreachable host; the real fetch will fail anyway
        self._robots[key] = parser
        return parser

    async def _throttle(self, host: str) -> None:
        lock = self._host_locks.setdefault(host, asyncio.Lock())
        async with lock:
            wait = self._last_hit.get(host, 0) + self.delay - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_hit[host] = time.monotonic()

    async def get(
        self,
        url: str,
        *,
        purpose: str,
        headers: dict[str, str] | None = None,
        params: dict | None = None,
        log_url: str | None = None,
    ) -> FetchResult:
        parts = urlsplit(url)
        host = parts.hostname or ""
        shown = log_url or url
        if parts.scheme not in ("http", "https"):
            return self._refuse(shown, purpose, "unsupported scheme")

        if host not in OFFICIAL_API_HOSTS:
            robots = await self._robots_for(parts.scheme, parts.netloc)
            if robots is not None and not robots.can_fetch(self.user_agent, url):
                return self._refuse(shown, purpose, "disallowed by robots.txt")

        await self._throttle(host)
        try:
            r = await self._client.get(url, headers=headers, params=params)
        except httpx.HTTPError as e:
            audit.record(
                "fetch",
                actor=self.actor,
                case_id=self.case_id,
                detail={"url": shown, "purpose": purpose, "error": type(e).__name__},
            )
            return FetchResult(url, 0, "", "", reason=type(e).__name__)

        audit.record(
            "fetch",
            actor=self.actor,
            case_id=self.case_id,
            detail={"url": shown, "purpose": purpose, "status": r.status_code},
        )
        return FetchResult(str(r.url), r.status_code, r.text, r.headers.get("content-type", ""),
                           content=r.content)

    async def post_api(self, url: str, *, purpose: str, data: dict[str, str], files: dict,
                       headers: dict[str, str] | None = None) -> FetchResult:
        """Send a file to one of the photo-check APIs. Works for no other host."""
        host = urlsplit(url).hostname or ""
        if host not in UPLOAD_API_HOSTS:
            return self._refuse(url, purpose, "uploads are only allowed to photo-check APIs")
        await self._throttle(host)
        detail = {"url": url, "purpose": purpose, "method": "POST"}
        try:
            r = await self._client.post(url, data=data, files=files, headers=headers,
                                        timeout=max(60.0, self._client.timeout.read or 0))
        except httpx.HTTPError as e:
            audit.record("fetch", actor=self.actor, case_id=self.case_id,
                         detail={**detail, "error": type(e).__name__})
            return FetchResult(url, 0, "", "", reason=type(e).__name__)
        audit.record("fetch", actor=self.actor, case_id=self.case_id, detail={**detail, "status": r.status_code})
        return FetchResult(url, r.status_code, r.text, r.headers.get("content-type", ""), content=r.content)

    def _refuse(self, url: str, purpose: str, reason: str) -> FetchResult:
        audit.record(
            "fetch_refused",
            actor=self.actor,
            case_id=self.case_id,
            detail={"url": url, "purpose": purpose, "reason": reason},
            allowed=False,
        )
        return FetchResult(url, 0, "", "", allowed=False, reason=reason)
