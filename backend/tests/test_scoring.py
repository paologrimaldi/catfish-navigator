from datetime import date

from app.collectors.base import RawClaim
from app.scoring import ScoredSource, build_datapoints, build_verdict
from app.subject import Claims, Subject


def src(i, url, match, claims, kind="official_api", rel=0.8):
    return ScoredSource(str(i), url, "t", kind, rel, match, claims)


def test_independent_sources_raise_confidence_and_same_domain_counts_once():
    s = Subject(names=["Sam Lee"])
    one = build_datapoints(s, [src(1, "https://github.com/a", 0.9, [RawClaim("employer", "Acme")])])
    two = build_datapoints(s, [
        src(1, "https://github.com/a", 0.9, [RawClaim("employer", "Acme")]),
        src(2, "https://gitlab.com/a", 0.9, [RawClaim("employer", "Acme Inc")]),
    ])
    same_domain = build_datapoints(s, [
        src(1, "https://github.com/a", 0.9, [RawClaim("employer", "Acme")]),
        src(2, "https://github.com/b", 0.9, [RawClaim("employer", "Acme")]),
    ])
    assert two[0].confidence > one[0].confidence
    assert same_domain[0].confidence == one[0].confidence


def test_low_match_sources_are_ignored():
    s = Subject(names=["Sam Lee"])
    assert build_datapoints(s, [src(1, "https://x.com/a", 0.1, [RawClaim("employer", "Acme")])]) == []


def test_contradiction_and_young_account_flags():
    s = Subject(names=["Sam Lee"], claims=Claims(city="Austin, TX", employer="Acme"))
    sources = [
        src(1, "https://github.com/sam", 0.9, [RawClaim("location_city", "Denver, CO"),
                                               RawClaim("account_created", "2026-12-01")]),
        src(2, "https://acme.com/team", 0.7, [RawClaim("employer", "Acme")], kind="web_page", rel=0.6),
    ]
    dps = build_datapoints(s, sources)
    city = next(d for d in dps if d.field == "location_city")
    assert city.claim_check == "contradicts"
    v = build_verdict(s, sources, dps, today=date(2026, 12, 17))
    assert [c["field"] for c in v["contradicted"]] == ["location_city"]
    assert [c["field"] for c in v["corroborated"]] == ["employer"]
    titles = {f["title"] for f in v["red_flags"]}
    assert "Recently created accounts" in titles
    assert 0 <= v["score"] <= 100


def test_sensitive_claims_never_become_datapoints():
    s = Subject(names=["Sam Lee"])
    dps = build_datapoints(s, [src(1, "https://a.com", 0.9, [
        RawClaim("phone", "555-123-4567"), RawClaim("location_city", "12 Oak Street"),
        RawClaim("name", "Sam Lee"),
    ])])
    assert [(d.field, d.value) for d in dps] == [("name", "Sam Lee")]
