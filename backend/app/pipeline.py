import asyncio
import logging

from . import audit
from .collectors.base import Collector, CollectedDoc
from .collectors.mock import MockCollector
from .collectors.page_reader import SuppliedProfilesCollector
from .collectors.platform_apis import PlatformApiCollector
from .collectors.profile_presence import ProfilePresenceCollector
from .collectors.web_search import WebSearchCollector
from .config import get_settings
from .db import SessionLocal
from .fetcher import PoliteFetcher
from .llm import LLMProvider, get_provider
from .llm.heuristic import norm, structured_match
from .models import Case, Datapoint, Evidence, Source
from .scoring import ScoredSource, build_datapoints, build_verdict
from .sensitive import scrub_text
from .subject import Subject

log = logging.getLogger(__name__)

UNSTRUCTURED = {"web_page", "user_supplied_profile", "search_result"}


def default_collectors() -> list[Collector]:
    if get_settings().collector_mode == "mock":
        return [MockCollector()]
    return [SuppliedProfilesCollector(), PlatformApiCollector(), ProfilePresenceCollector(), WebSearchCollector()]


def _progress(case_id: str, step: str) -> None:
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        case.progress = [*case.progress, step]
        db.commit()


async def assess(subject: Subject, doc: CollectedDoc, llm: LLMProvider) -> tuple[float, str, list]:
    """Return (match probability, rationale, claims) for one collected document."""
    if doc.kind in UNSTRUCTURED and doc.text:
        analysis = await llm.analyze_page(subject, doc)
        claims = list(doc.claims) + (analysis.claims if analysis else [])
        if doc.match_hint is not None:
            return doc.match_hint, doc.match_rationale or "", claims
        if analysis is None:
            return 0.1, "Could not analyse this page.", claims
        return analysis.same_person, analysis.rationale, claims

    if doc.match_hint is not None:
        return doc.match_hint, doc.match_rationale or "", doc.claims

    match, why = structured_match(subject, doc)
    if doc.kind == "profile_presence" and doc.text and any(norm(n) in norm(doc.text) for n in subject.names if n):
        match, why = max(match, 0.6), "Same username, and the page shows their name."
    return match, why, doc.claims


async def run_case(case_id: str, actor: str, collectors: list[Collector] | None = None,
                   llm: LLMProvider | None = None) -> None:
    collectors = collectors if collectors is not None else default_collectors()
    llm = llm or get_provider()
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        subject = Subject.model_validate(case.inputs)
        case.status, case.progress, case.error = "running", [], None
        db.query(Datapoint).filter_by(case_id=case_id).delete()
        db.query(Source).filter_by(case_id=case_id).delete()
        db.commit()
    audit.record("run_started", actor=actor, case_id=case_id,
                 detail={"collectors": [c.name for c in collectors], "llm": llm.name})

    try:
        docs: list[CollectedDoc] = []
        async with PoliteFetcher(case_id, actor) as fetcher:
            for c in collectors:
                _progress(case_id, f"Searching: {c.name.replace('_', ' ')}")
                try:
                    found = await c.collect(subject, fetcher)
                except Exception:  # one broken collector shouldn't sink the case
                    log.exception("collector %s failed", c.name)
                    found = []
                docs.extend(found)
                audit.record("collector_done", actor=actor, case_id=case_id,
                             detail={"collector": c.name, "documents": len(found)})

        _progress(case_id, f"Analysing {len(docs)} sources")
        sem = asyncio.Semaphore(4)

        async def bounded(d: CollectedDoc):
            async with sem:
                return await assess(subject, d, llm)

        assessed = await asyncio.gather(*(bounded(d) for d in docs))

        _progress(case_id, "Scoring and building profile")
        with SessionLocal() as db:
            scored: list[ScoredSource] = []
            for doc, (match, why, claims) in zip(docs, assessed):
                row = Source(case_id=case_id, collector=doc.collector, kind=doc.kind, url=doc.url,
                             title=doc.title, reliability=doc.reliability, match_score=round(match, 3),
                             match_rationale=why, excerpt=scrub_text(doc.text[:500]) if doc.text else None)
                db.add(row)
                db.flush()
                scored.append(ScoredSource(row.id, doc.url, doc.collector, doc.kind, doc.reliability, match, claims))

            dps = build_datapoints(subject, scored)
            for dp in dps:
                row = Datapoint(case_id=case_id, field=dp.field, value=dp.value, confidence=dp.confidence,
                                rationale=dp.rationale, claim_check=dp.claim_check)
                db.add(row)
                db.flush()
                for ev in dp.evidence:
                    db.add(Evidence(datapoint_id=row.id, source_id=ev.source.id,
                                    snippet=scrub_text(ev.snippet) if ev.snippet else None, weight=round(ev.weight, 3)))

            case = db.get(Case, case_id)
            case.verdict = build_verdict(subject, scored, dps)
            case.status = "done"
            case.progress = [*case.progress, "Done"]
            db.commit()
        audit.record("run_finished", actor=actor, case_id=case_id,
                     detail={"sources": len(docs), "datapoints": len(dps)})
    except Exception as e:
        log.exception("case %s failed", case_id)
        with SessionLocal() as db:
            case = db.get(Case, case_id)
            case.status, case.error = "failed", str(e)
            db.commit()
        audit.record("run_failed", actor=actor, case_id=case_id, detail={"error": str(e)})
