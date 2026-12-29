import json

import httpx
import respx
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.fetcher import PoliteFetcher
from app.llm.heuristic import HeuristicProvider
from app.models import AuditEvent
from app.photos.checks import check_photo
from app.photos.flags import not_checked, photo_flags
from app.photos.names import compare_names, name_from_title, resolve
from app.photos.providers import GoogleLens, Hit, ReverseSearch, Sightengine, TinEye
from app.photos.report import AiCheck, Metadata, PhotoMatch, PhotoReport, ReverseCheck
from app.subject import Subject

from .images import jpeg

SAM = Subject(names=["Sam Lee"])


async def check(providers, detector=None, case_id=None):
    async with PoliteFetcher(case_id) as f:
        return await check_photo("p.jpg", jpeg(), SAM, f, HeuristicProvider(), providers=providers, detector=detector)


def set_keys(monkeypatch, **keys):
    for k, v in keys.items():
        monkeypatch.setattr(get_settings(), k, v)


@respx.mock
async def test_tineye_drops_weak_matches_and_reads_dates(monkeypatch):
    set_keys(monkeypatch, tineye_api_key="k-tin")
    route = respx.post("https://api.tineye.com/rest/search/").mock(return_value=httpx.Response(200, json={
        "code": 200, "results": {"matches": [
            {"score": 91.2, "tags": ["stock"], "backlinks": [
                {"url": "https://i.example/1.jpg", "backlink": "https://shop.example/1", "crawl_date": "2019-03-01"}]},
            {"score": 8, "backlinks": [{"backlink": "https://weak.example/2"}]},
        ]}}))
    async with PoliteFetcher(None) as f:
        hits = await TinEye().search(jpeg(), f)
    assert [(h.url, h.stock, h.first_seen) for h in hits] == [("https://shop.example/1", True, "2019-03-01")]
    assert route.calls[0].request.headers["x-api-key"] == "k-tin"


@respx.mock
async def test_google_lens_asks_only_for_exact_matches_and_keeps_the_key_out_of_the_log(monkeypatch):
    set_keys(monkeypatch, serpapi_api_key="k-serp")
    respx.post("https://serpapi.com/image").mock(return_value=httpx.Response(200, json={"image_id": "img1"}))
    search = respx.get("https://serpapi.com/search.json").mock(return_value=httpx.Response(200, json={
        "exact_matches": [{"link": "https://a.example/x", "title": "X"}],
        "visual_matches": [{"link": "https://lookalike.example/y"}]}))
    async with PoliteFetcher("case-lens") as f:
        hits = await GoogleLens().search(jpeg(), f)
    assert [h.url for h in hits] == ["https://a.example/x"]
    assert search.calls[0].request.url.params["type"] == "exact_matches"
    with SessionLocal() as db:
        log = [e.detail for e in db.scalars(select(AuditEvent).where(AuditEvent.case_id == "case-lens"))]
    assert len(log) == 2 and "k-serp" not in json.dumps(log)


async def test_photos_can_only_be_uploaded_to_photo_services():
    async with PoliteFetcher(None) as f:
        r = await f.post_api("https://elsewhere.example/upload", purpose="t", data={}, files={})
    assert not r.allowed


@respx.mock
async def test_a_failed_search_is_reported_as_failed_not_as_nothing_found(monkeypatch):
    set_keys(monkeypatch, tineye_api_key="k", sightengine_api_user="u", sightengine_api_secret="s")
    respx.post("https://api.tineye.com/rest/search/").mock(return_value=httpx.Response(401, json={"code": 401}))
    respx.post("https://api.sightengine.com/1.0/check.json").mock(return_value=httpx.Response(429, json={}))
    r = (await check([TinEye()], Sightengine())).report
    assert r.reverse.status == "failed" and r.ai.status == "failed" and r.ai.score is None
    notes = " ".join(not_checked([r]))
    assert "rejected the API key" in notes and "rate limited" in notes


class Fixed(ReverseSearch):
    name = "fixed"

    def __init__(self, *hits):
        self.hits = list(hits)

    async def search(self, photo, fetcher):
        return self.hits


@respx.mock
async def test_result_with_a_different_picture_is_not_held_against_anyone():
    respx.get(url__regex=r".*/robots\.txt").mock(return_value=httpx.Response(404))
    respx.get("https://t.example/same.jpg").mock(return_value=httpx.Response(200, content=jpeg("a", size=120)))
    respx.get("https://t.example/diff.jpg").mock(return_value=httpx.Response(200, content=jpeg("b", size=120)))
    respx.get(url__regex=r"https://(one|two)\.example/.*").mock(return_value=httpx.Response(404))
    r = (await check([Fixed(
        Hit("https://one.example/in/jo-ray", "x", title="Jo Ray | Coach", thumbnail="https://t.example/same.jpg"),
        Hit("https://two.example/in/al-fox", "x", title="Al Fox | Actor", thumbnail="https://t.example/diff.jpg"),
    )])).report
    assert [(m.name, m.confirmed) for m in r.matches] == [("Jo Ray", True), (None, False)]
    flags, cap = photo_flags([r])
    assert [f["title"] for f in flags] == ["This photo appears under 1 other name"] and cap < 40


@respx.mock
async def test_only_same_name_pages_feed_the_profile():
    respx.get(url__regex=r".*/robots\.txt").mock(return_value=httpx.Response(404))
    page = lambda t: httpx.Response(200, html=f"<title>{t}</title><p>{t}</p>")  # noqa: E731
    respx.get("https://a.example/in/sam-lee").mock(return_value=page("Sam Lee | A"))
    respx.get("https://b.example/in/jo-ray").mock(return_value=page("Jo Ray | B"))
    res = await check([Fixed(Hit("https://a.example/in/sam-lee", "x"), Hit("https://b.example/in/jo-ray", "x"))])
    assert [d.url for d, *_ in res.docs] == ["https://a.example/in/sam-lee"]


def test_name_comparison():
    assert compare_names("Samuel K. Lee", ["Sam Lee"]) == "partial"
    assert compare_names("LEE, Sam", ["Sam Lee"]) == "same"
    assert compare_names("José García", ["Jose Garcia"]) == "same"
    assert compare_names("Jo Ray", ["Sam Lee"]) == "other"
    assert compare_names("Иван Петров", ["Ivan Petrov"]) == "unclear"
    assert resolve(["Jo Ray", "Al Fox"], ["Sam Lee"]) == (None, "unclear")
    assert resolve(["Jo Ray", "Jo Ray Smith"], ["Sam Lee"]) == ("Jo Ray", "other")


def test_names_come_only_from_profile_page_titles():
    assert name_from_title("https://x.example/in/jo-ray", "Jo Ray - Coach | Site") == "Jo Ray"
    assert name_from_title("https://x.example/blog/123", "Summer Hiking | Blog") is None
    assert name_from_title("https://instagram.com/joray", "Jo Ray (@joray) • Instagram") == "Jo Ray"


def report(ai=None, matches=()):
    return PhotoReport(filename="p.jpg", metadata=Metadata(format="JPEG", width=1, height=1, phash="0" * 16),
                       ai=AiCheck(status="done", score=ai), reverse=ReverseCheck(status="done"), matches=list(matches))


def other(url, name):
    return PhotoMatch(url=url, host=url.split("/")[2], provider="x", name=name, relation="other")


def test_one_passing_mention_is_a_softer_flag():
    flags, cap = photo_flags([report(matches=[other("https://a.example/news/1", "Jo Ray")])])
    assert flags[0]["severity"] == "medium" and cap == 100


def test_detector_alone_cannot_condemn():
    flags, cap = photo_flags([report(ai=0.99)])
    assert flags[0]["severity"] == "high" and cap >= 40
    assert photo_flags([report(ai=0.6)])[0][0]["severity"] == "low"
    assert photo_flags([report(ai=0.1)]) == ([], 100)
