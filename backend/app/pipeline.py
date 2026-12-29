import asyncio
import logging
from pathlib import Path

from . import audit
from .collectors.base import Collector, CollectedDoc
from .collectors.directories import NameDirectoryCollector
from .collectors.mock import MockCollector
from .collectors.page_reader import SuppliedProfilesCollector
from .collectors.platform_apis import PlatformApiCollector
from .collectors.profile_presence import ProfilePresenceCollector
from .collectors.web_search import WebSearchCollector
from .config import get_settings
from .db import SessionLocal
from .fetcher import PoliteFetcher
from .llm import LLMProvider, analyze, get_provider
from .llm.heuristic import norm, structured_match
from .models import Case, Datapoint, Evidence, Photo, PhotoCheck, Source
from .photos.checks import PhotoResult, check_photo, merge_docs
from .scoring import ScoredSource, build_datapoints, build_verdict
from .sensitive import scrub_text
from .subject import Subject
from .summary import write_summary

log = logging.getLogger(__name__)

UNSTRUCTURED = {"web_page", "user_supplied_profile", "search_result"}


def default_collectors() -> list[Collector]:
    if get_settings().collector_mode == "mock":
        return [MockCollector()]
    return [SuppliedProfilesCollector(), PlatformApiCollector(), ProfilePresenceCollector(),
            NameDirectoryCollector(), WebSearchCollector()]


def _progress(case_id: str, step: str) -> None:
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        case.progress = [*case.progress, step]
        db.commit()


async def assess(subject: Subject, doc: CollectedDoc, llm: LLMProvider) -> tuple[float, str, list]:
    """Return (match probability, rationale, claims) for one collected document."""
    if doc.kind in UNSTRUCTURED and doc.text:
        analysis = await analyze(llm, subject, doc)
        claims = list(doc.claims) + analysis.claims
        if doc.match_hint is not None:
            return doc.match_hint, doc.match_rationale or "", claims
        return analysis.same_person, analysis.rationale, claims

    if doc.match_hint is not None:
        return doc.match_hint, doc.match_rationale or "", doc.claims

    match, why = structured_match(subject, doc)
    if doc.kind == "profile_presence" and doc.text and any(norm(n) in norm(doc.text) for n in subject.names if n):
        match, why = max(match, 0.6), "Same username, and the page shows their name."
    return match, why, doc.claims


async def check_photos(case_id: str, actor: str, subject: Subject, fetcher: PoliteFetcher,
                       llm: LLMProvider, **photo_services) -> tuple[list[PhotoResult], list[str]]:
    """Run the photo checks. Returns the results and a note for each photo that couldn't be checked."""
    with SessionLocal() as db:
        photos = [(p.id, p.filename, p.path) for p in db.query(Photo).filter_by(case_id=case_id)]
        db.query(PhotoCheck).filter(PhotoCheck.photo_id.in_([p[0] for p in photos])).delete()
        db.commit()
    results, problems = [], []
    for i, (photo_id, filename, path) in enumerate(photos, 1):
        _progress(case_id, f"Checking photo {i} of {len(photos)}")
        try:
            res = await check_photo(filename, await asyncio.to_thread(Path(path).read_bytes), subject, fetcher, llm,
                                    **photo_services)
        except Exception as e:  # one bad file shouldn't sink the case
            log.exception("photo check failed")
            problems.append(f"{filename} couldn't be checked.")
            audit.record("photo_check_failed", actor=actor, case_id=case_id, detail={"error": type(e).__name__})
            continue
        with SessionLocal() as db:
            db.add(PhotoCheck(photo_id=photo_id, report=res.report.model_dump()))
            db.commit()
        audit.record("photo_checked", actor=actor, case_id=case_id, detail={
            "reverse_search": res.report.reverse.status, "ai_check": res.report.ai.status,
            "matches": len(res.report.matches)})
        results.append(res)
    return results, problems


async def run_case(case_id: str, actor: str, collectors: list[Collector] | None = None,
                   llm: LLMProvider | None = None, fetcher_class: type[PoliteFetcher] = PoliteFetcher,
                   photo_services: dict | None = None) -> None:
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
        async with fetcher_class(case_id, actor) as fetcher:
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
            photos, photo_problems = await check_photos(case_id, actor, subject, fetcher, llm,
                                                        **(photo_services or {}))

        _progress(case_id, f"Analysing {len(docs)} sources")
        sem = asyncio.Semaphore(4)

        async def bounded(d: CollectedDoc):
            async with sem:
                return await assess(subject, d, llm)

        judged = await asyncio.gather(*(bounded(d) for d in docs))
        assessed = merge_docs([(d, *j) for d, j in zip(docs, judged)], photos)

        _progress(case_id, "Scoring and building profile")
        with SessionLocal() as db:
            scored: list[ScoredSource] = []
            for doc, match, why, claims in assessed:
                row = Source(case_id=case_id, collector=doc.collector, kind=doc.kind, url=doc.url,
                             title=doc.title, reliability=doc.reliability, match_score=round(match, 3),
                             match_rationale=why, excerpt=scrub_text(doc.text[:500]) if doc.text else None)
                db.add(row)
                db.flush()
                scored.append(ScoredSource(row.id, doc.url, doc.collector, doc.kind, doc.reliability, match, claims,
                                           supplied=doc.match_hint is not None))

            dps = build_datapoints(subject, scored)
            for dp in dps:
                row = Datapoint(case_id=case_id, field=dp.field, value=dp.value, confidence=dp.confidence,
                                rationale=dp.rationale, claim_check=dp.claim_check)
                db.add(row)
                db.flush()
                for ev in dp.evidence:
                    db.add(Evidence(datapoint_id=row.id, source_id=ev.source.id,
                                    snippet=scrub_text(ev.snippet) if ev.snippet else None, weight=round(ev.weight, 3)))

            db.commit()

        verdict = build_verdict(subject, scored, dps, [p.report for p in photos])
        verdict["not_checked_yet"].extend(photo_problems)
        if llm.failures:
            verdict["not_checked_yet"].append(
                f"The {llm.name} service didn't answer for {llm.failures} page(s), so only simple name matching "
                "was used there.")
        _progress(case_id, "Writing the summary")
        titles = {m.url: m.title for p in photos for m in p.report.matches} | {d.url: d.title for d, *_ in assessed}
        verdict["summary"] = await write_summary(verdict, dps, llm, titles)

        with SessionLocal() as db:
            case = db.get(Case, case_id)
            case.verdict = verdict
            case.status = "done"
            case.progress = [*case.progress, "Done"]
            db.commit()
        audit.record("run_finished", actor=actor, case_id=case_id,
                     detail={"sources": len(assessed), "datapoints": len(dps)})
    except Exception as e:
        log.exception("case %s failed", case_id)
        with SessionLocal() as db:
            case = db.get(Case, case_id)
            case.status, case.error = "failed", str(e)
            db.commit()
        audit.record("run_failed", actor=actor, case_id=case_id, detail={"error": str(e)})
