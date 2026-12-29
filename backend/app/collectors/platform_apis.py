"""Public profile lookups through each platform's documented public API.

Only endpoints that need no login and whose terms allow programmatic access.
"""

import asyncio
from collections.abc import Awaitable, Callable

from ..fetcher import PoliteFetcher
from ..subject import Subject
from .base import Collector, CollectedDoc, RawClaim

Lookup = Callable[[str, PoliteFetcher], Awaitable[CollectedDoc | None]]


def _claims(pairs: list[tuple[str, str | None]]) -> list[RawClaim]:
    return [RawClaim(f, str(v)) for f, v in pairs if v not in (None, "")]


async def github(username: str, f: PoliteFetcher) -> CollectedDoc | None:
    from ..config import get_settings

    headers = {"Accept": "application/vnd.github+json"}
    if token := get_settings().github_token:
        headers["Authorization"] = f"Bearer {token}"
    r = await f.get(f"https://api.github.com/users/{username}", purpose="github profile", headers=headers)
    if not r.ok:
        return None
    d = r.json()
    return CollectedDoc(
        collector="github", kind="official_api", url=d.get("html_url") or f"https://github.com/{username}",
        title=f"GitHub: {username}",
        claims=_claims([
            ("name", d.get("name")), ("alias", d.get("login")), ("location_city", d.get("location")),
            ("employer", (d.get("company") or "").lstrip("@") or None), ("website", d.get("blog")),
            ("bio", d.get("bio")), ("account_created", (d.get("created_at") or "")[:10] or None),
            ("social_profile", d.get("html_url")),
        ]),
    )


async def gitlab(username: str, f: PoliteFetcher) -> CollectedDoc | None:
    r = await f.get("https://gitlab.com/api/v4/users", params={"username": username}, purpose="gitlab profile")
    if not r.ok:
        return None
    users = r.json()
    if not users:
        return None
    d = users[0]
    return CollectedDoc(
        collector="gitlab", kind="official_api", url=d.get("web_url", ""), title=f"GitLab: {username}",
        claims=_claims([("name", d.get("name")), ("alias", d.get("username")), ("social_profile", d.get("web_url"))]),
    )


async def bluesky(username: str, f: PoliteFetcher) -> CollectedDoc | None:
    actor = username if "." in username else f"{username}.bsky.social"
    r = await f.get("https://public.api.bsky.app/xrpc/app.bsky.actor.getProfile", params={"actor": actor},
                    purpose="bluesky profile")
    if not r.ok:
        return None
    d = r.json()
    url = f"https://bsky.app/profile/{d.get('handle', actor)}"
    return CollectedDoc(
        collector="bluesky", kind="official_api", url=url, title=f"Bluesky: {actor}",
        claims=_claims([
            ("name", d.get("displayName")), ("alias", d.get("handle")), ("bio", d.get("description")),
            ("account_created", (d.get("createdAt") or "")[:10] or None), ("social_profile", url),
        ]),
    )


async def hackernews(username: str, f: PoliteFetcher) -> CollectedDoc | None:
    r = await f.get(f"https://hacker-news.firebaseio.com/v0/user/{username}.json", purpose="hacker news profile")
    if not r.ok or r.text.strip() == "null":
        return None
    d = r.json()
    from datetime import datetime, timezone

    created = datetime.fromtimestamp(d["created"], tz=timezone.utc).date().isoformat() if d.get("created") else None
    url = f"https://news.ycombinator.com/user?id={username}"
    return CollectedDoc(
        collector="hackernews", kind="official_api", url=url, title=f"Hacker News: {username}",
        text=d.get("about"),
        claims=_claims([("alias", d.get("id")), ("account_created", created), ("social_profile", url)]),
    )


async def devto(username: str, f: PoliteFetcher) -> CollectedDoc | None:
    r = await f.get("https://dev.to/api/users/by_username", params={"url": username}, purpose="dev.to profile")
    if not r.ok:
        return None
    d = r.json()
    url = f"https://dev.to/{d.get('username', username)}"
    joined = None
    if d.get("joined_at"):
        from datetime import datetime

        try:
            joined = datetime.strptime(d["joined_at"], "%b %d, %Y").date().isoformat()
        except ValueError:
            joined = None
    return CollectedDoc(
        collector="devto", kind="official_api", url=url, title=f"DEV: {username}",
        claims=_claims([
            ("name", d.get("name")), ("alias", d.get("username")), ("location_city", d.get("location")),
            ("website", d.get("website_url")), ("bio", d.get("summary")),
            ("account_created", joined), ("social_profile", url),
        ]),
    )


async def keybase(username: str, f: PoliteFetcher) -> CollectedDoc | None:
    r = await f.get("https://keybase.io/_/api/1.0/user/lookup.json", params={"usernames": username},
                    purpose="keybase profile")
    if not r.ok:
        return None
    them = (r.json().get("them") or [None])[0]
    if not them:
        return None
    prof = them.get("profile") or {}
    url = f"https://keybase.io/{username}"
    claims = _claims([
        ("name", prof.get("full_name")), ("alias", username), ("location_city", prof.get("location")),
        ("bio", prof.get("bio")), ("social_profile", url),
    ])
    # Keybase proofs are cryptographic links the owner made to other accounts.
    for p in (them.get("proofs_summary") or {}).get("all", []):
        if p.get("service_url"):
            claims.append(RawClaim("social_profile", p["service_url"], 0.95, "verified Keybase proof"))
    return CollectedDoc(collector="keybase", kind="official_api", url=url, title=f"Keybase: {username}", claims=claims)


LOOKUPS: dict[str, Lookup] = {
    "github": github,
    "gitlab": gitlab,
    "bluesky": bluesky,
    "hackernews": hackernews,
    "devto": devto,
    "keybase": keybase,
}


class PlatformApiCollector(Collector):
    name = "platform_apis"

    async def collect(self, subject: Subject, fetcher: PoliteFetcher) -> list[CollectedDoc]:
        declared = {(h.platform or "").lower(): h.handle.lstrip("@") for h in subject.handles if h.platform}
        jobs: list[tuple[str, str, Awaitable[CollectedDoc | None]]] = []
        for username in subject.candidate_usernames():
            for platform, fn in LOOKUPS.items():
                jobs.append((platform, username, fn(username, fetcher)))
        results = await asyncio.gather(*(j[2] for j in jobs), return_exceptions=True)
        docs: list[CollectedDoc] = []
        for (platform, username, _), res in zip(jobs, results):
            if isinstance(res, Exception) or res is None:
                continue
            if declared.get(platform, "").lower() == username.lower():
                res.match_hint = 0.9
                res.match_rationale = f"You supplied this {platform} handle as theirs."
            docs.append(res)
        return docs
