import httpx
import respx

from app.collectors.directories import NameDirectoryCollector
from app.collectors.platform_apis import chess_com, lichess, mastodon
from app.collectors.web_search import BRAVE_NEWS_URL, BRAVE_URL, WebSearchCollector, build_queries
from app.config import get_settings
from app.fetcher import PoliteFetcher
from app.llm.heuristic import structured_match
from app.subject import Claims, Subject


def fields(doc):
    return {c.field: c.value for c in doc.claims}


@respx.mock
async def test_mastodon_reads_other_servers_and_respects_opt_out():
    respx.get("https://art.example/robots.txt").mock(return_value=httpx.Response(404))
    route = respx.get("https://art.example/api/v1/accounts/lookup")
    body = {"username": "sam", "display_name": "Sam Lee", "url": "https://art.example/@sam", "note": "<p>Potter</p>",
            "created_at": "2020-02-03T00:00:00Z",
            "fields": [{"name": "Site", "value": '<a href="https://sam.example">x</a>', "verified_at": "2021-01-01"}]}
    route.mock(return_value=httpx.Response(200, json=body))
    async with PoliteFetcher(None) as f:
        d = await mastodon("sam@art.example", f)
        assert fields(d) == {"name": "Sam Lee", "alias": "sam@art.example", "bio": "Potter",
                             "account_created": "2020-02-03", "social_profile": "https://art.example/@sam",
                             "website": "https://sam.example"}
        route.mock(return_value=httpx.Response(200, json={**body, "noindex": True}))
        assert await mastodon("sam@art.example", f) is None
        assert await mastodon("sam@localhost", f) is None and await mastodon("sam@10.0.0.1", f) is None


@respx.mock
async def test_chess_profiles():
    respx.get("https://lichess.org/api/user/sam").mock(return_value=httpx.Response(200, json={
        "username": "Sam", "createdAt": 1290460176000, "profile": {"realName": "Sam Lee", "location": "Leeds"}}))
    respx.get("https://api.chess.com/pub/player/sam").mock(return_value=httpx.Response(200, json={
        "username": "sam", "name": "Sam Lee", "joined": 1178528199, "url": "https://www.chess.com/member/sam"}))
    async with PoliteFetcher(None) as f:
        assert fields(await lichess("sam", f))["account_created"] == "2010-11-22"
        assert fields(await chess_com("Sam", f))["account_created"] == "2007-05-07"


@respx.mock
async def test_name_directories_need_more_than_a_name():
    respx.get(url__startswith="https://pub.orcid.org/").mock(return_value=httpx.Response(200, json={
        "num-found": 2, "expanded-result": [
            {"orcid-id": "1", "given-names": "Sam", "family-names": "Lee", "institution-name": ["Leeds University"]},
            {"orcid-id": "2", "given-names": "Sam", "family-names": "Lee", "institution-name": ["Lima College"]}]}))
    respx.get(url__startswith="https://api.stackexchange.com/").mock(return_value=httpx.Response(200, json={"items": [
        {"display_name": "Sam Lee", "link": "https://stackoverflow.com/users/1", "location": "Oslo"},
        {"display_name": "Sam Leeson", "link": "https://stackoverflow.com/users/2"}]}))
    s = Subject(names=["Sam Lee"], claims=Claims(city="Leeds", school="Leeds University"))
    async with PoliteFetcher(None) as f:
        docs = await NameDirectoryCollector().collect(s, f)
    match = {d.url: structured_match(s, d)[0] for d in docs}
    assert set(match) == {"https://orcid.org/1", "https://orcid.org/2", "https://stackoverflow.com/users/1"}
    assert match["https://orcid.org/1"] >= 0.5  # school agrees
    assert match["https://orcid.org/2"] < 0.5  # only the name agrees
    assert match["https://stackoverflow.com/users/1"] <= 0.2  # the city differs


@respx.mock
async def test_web_search_mixes_queries_and_news_and_keeps_snippets(monkeypatch):
    monkeypatch.setattr(get_settings(), "brave_search_api_key", "k")
    respx.get(BRAVE_NEWS_URL).mock(return_value=httpx.Response(200, json={
        "results": [{"url": "https://news.example/a", "title": "A", "description": "Sam Lee opens shop"}]}))
    respx.get(BRAVE_URL).mock(return_value=httpx.Response(200, json={"web": {"results": [
        {"url": "https://www.linkedin.com/in/samlee", "title": "Sam Lee", "description": "Baker in Leeds"}]}}))
    respx.get("https://www.linkedin.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /"))
    profile = respx.get("https://www.linkedin.com/in/samlee").mock(return_value=httpx.Response(200))
    respx.get("https://news.example/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://news.example/a").mock(return_value=httpx.Response(200, html="<p>Sam Lee opens shop</p>"))
    s = Subject(names=["Sam Lee"], claims=Claims(city="Leeds"))
    async with PoliteFetcher(None) as f:
        docs = {d.url: d for d in await WebSearchCollector().collect(s, f)}
    assert docs["https://news.example/a"].kind == "web_page"
    li = docs["https://www.linkedin.com/in/samlee"]
    assert li.kind == "search_result" and li.text == "Baker in Leeds" and not profile.called


def test_queries_cover_what_they_said():
    s = Subject(names=["Sam Lee"], aliases=["slee"], claims=Claims(city="Leeds", employer="Acme", school="LU"))
    q = build_queries(s)
    assert {'"Sam Lee" Leeds', '"Sam Lee" Acme', '"Sam Lee" LU', '"slee"'} <= set(q)
    assert any("linkedin.com" in x for x in q) and any("instagram.com" in x for x in q)
