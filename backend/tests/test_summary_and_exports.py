import io
import json

import pytest
from pypdf import PdfReader

from app import exports
from app.db import SessionLocal
from app.llm.base import SummaryDraft, SummaryParagraph
from app.llm.heuristic import HeuristicProvider
from app.models import Source
from app.summary import OPENING, write_summary
from evals.run import run_all

from .test_api import _payload

VERDICT = {
    "score": 45, "label": "Mixed: check further before trusting", "matched_sources": 2, "total_sources": 3,
    "corroborated": [], "unverified": [{"field": "school", "label": "School", "claimed": "Hill College"}],
    "contradicted": [], "not_checked_yet": [],
    "red_flags": [{"severity": "high", "title": "This is a stock photo", "detail": "Listed on stock.example.",
                   "sources": ["https://stock.example/1"]}],
}


class Writer(HeuristicProvider):
    name = "stub"

    def __init__(self, text=None, sources=(1,)):
        self.draft = SummaryDraft(paragraphs=[SummaryParagraph(text=text, sources=list(sources))]) if text else None

    async def write_summary(self, findings):
        self.findings = findings
        return self.draft


async def summarize(llm):
    return await write_summary(VERDICT, [], llm, {"https://stock.example/1": "Smiling man, call 555 123 4567"})


async def test_a_faithful_draft_is_used_and_keeps_the_caveat():
    s = await summarize(Writer("Your photo is listed on stock.example. We found nothing on Hill College."))
    assert s["written_by"] == "stub"
    assert s["paragraphs"][0]["refs"] == [1]
    assert "not proof either way" in s["caveat"] and "3 public sources and 2 clearly match" in s["caveat"]
    assert "555" not in s["references"][0]["title"]


@pytest.mark.parametrize("text,sources", [
    ("This person is a scammer using a stock photo.", [1]),
    ("The photo is definitely stolen.", [1]),
    ("The photo is on stock.example.", [7]),
    ("There is a 97% chance the photo is a stock photo.", [1]),
    ("There is not much to say.", []),
    ("The photo is on stock.example, and his wife is mentioned.", [1]),
])
async def test_unfaithful_drafts_are_replaced(text, sources):
    s = await summarize(Writer(text, sources))
    assert s["written_by"] == "rules"
    assert any("stock photo" in p["text"] and p["refs"] == [1] for p in s["paragraphs"])


async def test_a_crashing_writer_does_not_sink_the_check():
    class Broken(Writer):
        async def write_summary(self, findings):
            raise ValueError("bad JSON")

    assert (await summarize(Broken()))["written_by"] == "rules"


async def test_every_fictional_case_gets_a_careful_summary():
    for o in await run_all(HeuristicProvider()):
        s = o.summary
        assert s["paragraphs"][0]["text"] == OPENING[o.label], o.id
        assert "not proof either way" in s["caveat"], o.id
        body = " ".join(p["text"] for p in s["paragraphs"])
        assert not any(w in body.lower() for w in ("scam", "liar", "fraud", "is a fake")), o.id
        known = {r["n"] for r in s["references"]}
        assert all(set(p["refs"]) <= known for p in s["paragraphs"]), o.id
        for flag in o.flags:  # everything that lowered the score is explained, with a source when it has one
            assert flag in body or flag.removesuffix(" doesn't match") in body, (o.id, flag)


def done_case(client, **over):
    cid = client.post("/api/cases", json=_payload(**over)).json()["id"]
    client.post(f"/api/cases/{cid}/run")
    return cid


def pdf_text(data: bytes) -> str:
    return " ".join(" ".join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages).split())


def test_exports(client):
    cid = done_case(client)
    r = client.get(f"/api/cases/{cid}/export.json")
    assert r.headers["content-disposition"] == 'attachment; filename="catfish-check-alex-from-the-app.json"'
    report = r.json()
    numbers = [s["n"] for s in report["sources"]]
    assert numbers == list(range(1, len(numbers) + 1)), "each source has one number"
    assert all(e["source"] in numbers for d in report["profile"] for e in d["evidence"])
    assert report["profile"] and all(d["evidence"] for d in report["profile"])

    pdf = client.get(f"/api/cases/{cid}/export.pdf")
    assert pdf.headers["content-type"] == "application/pdf"
    text = pdf_text(pdf.content)
    assert "It is not proof either way" in text
    assert report["verdict"]["label"] in text
    assert all(s["url"] in text.replace(" ", "") for s in report["sources"])
    assert [e["action"] for e in client.get(f"/api/cases/{cid}/audit").json()].count("case_exported") == 2


def test_exports_leave_out_the_excluded_topics(client):
    cid = done_case(client, subject_label="Alex +1 555 123 4567", subject={
        "names": ["Alex Rivera"], "claims": {"other": "Climbs. Has two daughters. Lives at 12 Oak Street."}})
    with SessionLocal() as db:
        src = db.query(Source).filter_by(case_id=cid).first()
        src.title = "Alex, 555-987-6543"
        src.excerpt = "Alex climbs. Alex's wife was diagnosed with cancer. Find Alex at 12 Oak Street."
        src.match_rationale = "Same name. The page mentions a mortgage."
        db.commit()
    raw = client.get(f"/api/cases/{cid}/export.json").text
    text = pdf_text(client.get(f"/api/cases/{cid}/export.pdf").content)
    assert "Alex climbs." in raw and "Climbs." in text
    for hidden in ("555", "daughters", "Oak", "wife", "cancer", "mortgage"):
        assert hidden not in raw and hidden not in text, hidden


def test_export_needs_a_finished_check(client):
    cid = client.post("/api/cases", json=_payload()).json()["id"]
    assert client.get(f"/api/cases/{cid}/export.pdf").status_code == 409
    assert client.get(f"/api/cases/{cid}/export.docx").status_code == 422


def test_checks_from_before_summaries_still_export(client):
    from app.models import Case

    cid = done_case(client)
    with SessionLocal() as db:
        case = db.get(Case, cid)
        case.verdict = {k: v for k, v in case.verdict.items() if k != "summary"}
        db.commit()
    assert client.get(f"/api/cases/{cid}/export.json").json()["verdict"]["summary"] is None
    assert "not proof" in pdf_text(client.get(f"/api/cases/{cid}/export.pdf").content)


def test_names_in_other_scripts(client, monkeypatch):
    cid = done_case(client, subject_label="Мария / Ελένη / مريم",
                    subject={"names": ["Мария Иванова", "Ελένη"], "claims": {"city": "Łódź"}})
    text = pdf_text(client.get(f"/api/cases/{cid}/export.pdf").content)
    assert "Мария Иванова" in text and "Łódź" in text and "□" not in text

    monkeypatch.setattr(exports, "CJK_FONTS", [])
    exports._covered.cache_clear()
    cid = done_case(client, subject={"names": ["王芳"]})
    text = pdf_text(client.get(f"/api/cases/{cid}/export.pdf").content)
    exports._covered.cache_clear()
    assert "aren't in the fonts installed here" in text
    assert json.loads(client.get(f"/api/cases/{cid}/export.json").content)["given"]["names"] == ["王芳"]
