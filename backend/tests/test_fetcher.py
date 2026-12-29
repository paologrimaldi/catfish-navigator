import httpx
import respx
from sqlalchemy import select

from app.db import SessionLocal
from app.fetcher import PoliteFetcher
from app.models import AuditEvent


@respx.mock
async def test_robots_disallow_is_refused_and_audited():
    respx.get("https://blocked.example/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private"))
    page = respx.get("https://blocked.example/private/profile").mock(return_value=httpx.Response(200, text="hi"))
    ok = respx.get("https://blocked.example/public").mock(return_value=httpx.Response(200, text="hello"))

    async with PoliteFetcher("case-robots") as f:
        r1 = await f.get("https://blocked.example/private/profile", purpose="test")
        r2 = await f.get("https://blocked.example/public", purpose="test")

    assert not r1.allowed and r1.reason == "disallowed by robots.txt"
    assert not page.called
    assert r2.ok and ok.called
    with SessionLocal() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.case_id == "case-robots")).all()
    assert [(e.action, e.allowed) for e in events] == [("fetch_refused", False), ("fetch", True)]


@respx.mock
async def test_official_api_hosts_skip_robots():
    route = respx.get("https://api.github.com/users/someone").mock(
        return_value=httpx.Response(200, json={"login": "someone"}))
    async with PoliteFetcher(None) as f:
        r = await f.get("https://api.github.com/users/someone", purpose="test")
    assert r.ok and route.called
