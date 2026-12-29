import httpx
import respx

from app.collectors.platform_apis import PlatformApiCollector
from app.fetcher import PoliteFetcher
from app.subject import Handle, Subject


@respx.mock
async def test_github_profile_becomes_claims_with_declared_handle_hint():
    respx.get("https://api.github.com/users/samlee").mock(return_value=httpx.Response(200, json={
        "login": "samlee", "name": "Sam Lee", "location": "Denver, CO", "company": "@acme",
        "html_url": "https://github.com/samlee", "created_at": "2015-01-02T00:00:00Z",
    }))
    respx.route().mock(return_value=httpx.Response(404))  # every other platform: not found

    subject = Subject(names=["Sam Lee"], handles=[Handle(platform="github", handle="@samlee")])
    async with PoliteFetcher(None) as f:
        docs = await PlatformApiCollector().collect(subject, f)

    assert len(docs) == 1
    d = docs[0]
    assert d.match_hint == 0.9
    fields = {c.field: c.value for c in d.claims}
    assert fields["employer"] == "acme"
    assert fields["account_created"] == "2015-01-02"
