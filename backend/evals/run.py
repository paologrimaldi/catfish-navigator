"""Measure accuracy on fictional low-footprint people with known answers.

    python -m evals.run              # rules only, offline, free
    python -m evals.run --llm        # also uses the LLM set in .env (sends only the fictional text)

Each case goes through the real pipeline; only the outside world is replaced by the pages in cases.json.
"""

import argparse
import asyncio
import io
import json
import os
import random
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

if __name__ == "__main__":  # keep eval data out of the real database
    _tmp = tempfile.mkdtemp()
    os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/eval.db"

from PIL import Image  # noqa: E402

from app.collectors.base import CollectedDoc, Collector, RawClaim  # noqa: E402
from app.db import SessionLocal, init_db  # noqa: E402
from app.fetcher import FetchResult, PoliteFetcher  # noqa: E402
from app.llm import LLMProvider, get_provider  # noqa: E402
from app.llm.heuristic import HeuristicProvider, values_match  # noqa: E402
from app.models import Case, Photo  # noqa: E402
from app.photos.providers import Hit, ReverseSearch  # noqa: E402
from app.pipeline import run_case  # noqa: E402

CASES = json.loads((Path(__file__).parent / "cases.json").read_text())["cases"]
SHOWN = 0.3  # confidence from which we count a datapoint as something the app asserts


class FixtureCollector(Collector):
    name = "fixtures"

    def __init__(self, pages: list[dict]):
        self.pages = pages

    async def collect(self, subject, fetcher):
        docs = []
        for p in self.pages:
            claims = []
            for f, v in p.get("claims", {}).items():
                if v.startswith("@"):  # "@21" means 21 days ago
                    v = (date.today() - timedelta(days=int(v[1:]))).isoformat()
                claims.append(RawClaim(f, v))
            docs.append(CollectedDoc(
                collector=self.name, kind=p["kind"], url=p["url"], title=p.get("title"), text=p.get("text"),
                claims=claims, match_hint=0.9 if p.get("supplied") else None,
                match_rationale="You supplied this handle as theirs." if p.get("supplied") else None))
        return docs


class FixtureReverse(ReverseSearch):
    name = "fixtures"

    def __init__(self, pages: list[dict]):
        self.pages = pages

    async def search(self, photo, fetcher):
        return [Hit(p["url"], self.name, title=p.get("title"), stock=p.get("stock", False)) for p in self.pages]


class FixtureDetector:
    def __init__(self, score: float):
        self.value = score

    async def score(self, photo, fetcher):
        return self.value


def offline_fetcher(pages: list[dict]) -> type[PoliteFetcher]:
    html = {p["url"]: f"<title>{p.get('title', '')}</title><p>{p['text']}</p>" for p in pages if p.get("text")}

    class OfflineFetcher(PoliteFetcher):
        async def get(self, url, **kw):
            return FetchResult(url, 200 if url in html else 404, html.get(url, ""), "text/html")

        async def post_api(self, url, **kw):
            raise AssertionError("evals must not send anything out")

    return OfflineFetcher


def make_photo(seed: str) -> bytes:
    """An abstract pattern. The checks never look at what a photo shows, so no face is needed."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (8, 8))
    img.putdata([tuple(rnd.randrange(256) for _ in range(3)) for _ in range(64)])
    buf = io.BytesIO()
    img.resize((400, 400), Image.Resampling.BICUBIC).save(buf, "JPEG")
    return buf.getvalue()


@dataclass
class Outcome:
    id: str
    honest: bool
    label: str
    score: int
    verdict_ok: bool
    accused: bool
    found: list[str] = field(default_factory=list)
    missed: list[str] = field(default_factory=list)
    false_matches: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    summary: dict = field(default_factory=dict)


async def run_one(spec: dict, llm: LLMProvider, workdir: str) -> Outcome:
    has_photo = "photo_pages" in spec
    with SessionLocal() as db:
        now = datetime.now(timezone.utc)
        case = Case(subject_label=spec["id"], inputs=spec["subject"], purpose="other", purpose_note="eval",
                    attested_by="eval", attestation_text="fictional test case", expires_at=now + timedelta(days=1))
        db.add(case)
        db.flush()
        if has_photo:
            path = Path(workdir) / f"{spec['id']}.jpg"
            path.write_bytes(make_photo(spec["id"]))
            db.add(Photo(case_id=case.id, filename="photo.jpg", path=str(path), sha256=spec["id"]))
        db.commit()
        cid = case.id

    photo_pages = spec.get("photo_pages", [])
    await run_case(cid, "eval", collectors=[FixtureCollector(spec["pages"])], llm=llm,
                   fetcher_class=offline_fetcher(photo_pages),
                   photo_services={"providers": [FixtureReverse(photo_pages)],
                                   "detector": FixtureDetector(spec.get("ai_score", 0.02))})

    with SessionLocal() as db:
        case = db.get(Case, cid)
        if case.status != "done":
            raise RuntimeError(f"{spec['id']} failed: {case.error}")
        shown = [(d.field, d.value) for d in case.datapoints if d.confidence >= SHOWN]
        v = case.verdict

    def has(f, value):
        return any(sf == f and values_match(f, sv, value) for sf, sv in shown)

    return Outcome(
        id=spec["id"], honest=spec["honest"], label=v["label"], score=v["score"],
        verdict_ok=v["label"] in spec["verdict"],
        accused=v["label"] in ("Significant red flags", "Mixed: check further before trusting"),
        found=[f for f, x in spec["truth"].items() if has(f, x)],
        missed=[f for f, x in spec["truth"].items() if not has(f, x)],
        false_matches=[f"{f}={x}" for f, x in spec["wrong"].items() if has(f, x)],
        flags=[f["title"] for f in v["red_flags"] if f["severity"] != "low"],
        summary=v["summary"],
    )


async def run_all(llm: LLMProvider) -> list[Outcome]:
    init_db()
    with tempfile.TemporaryDirectory() as d:
        return list(await asyncio.gather(*(run_one(c, llm, d) for c in CASES)))


def summarize(outcomes: list[Outcome]) -> dict:
    found = sum(len(o.found) for o in outcomes)
    truth = found + sum(len(o.missed) for o in outcomes)
    traps = sum(len(c["wrong"]) for c in CASES)
    honest = [o for o in outcomes if o.honest]
    fakes = [o for o in outcomes if not o.honest]
    return {
        "verdicts_right": (sum(o.verdict_ok for o in outcomes), len(outcomes)),
        "honest_wrongly_accused": (sum(o.accused for o in honest), len(honest)),
        "fakes_caught": (sum(o.accused for o in fakes), len(fakes)),
        "true_facts_found": (found, truth),
        "false_matches": (sum(len(o.false_matches) for o in outcomes), traps),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true", help="use the LLM configured in .env")
    ap.add_argument("--summaries", action="store_true", help="also print each written summary")
    args = ap.parse_args()
    llm = get_provider() if args.llm else HeuristicProvider()
    if args.llm and isinstance(llm, HeuristicProvider):
        print("No LLM key is configured.", file=sys.stderr)
        return 2
    outcomes = asyncio.run(run_all(llm))
    if llm.failures:
        print(f"The LLM failed on {llm.failures} pages, so these would not be LLM results. See the log above.",
              file=sys.stderr)
        return 1
    print(f"LLM: {llm.name}\n")
    for o in outcomes:
        print(f"{'ok  ' if o.verdict_ok else 'MISS'} {o.id:32} {o.score:>3}  {o.label}")
        for k, v in (("missed facts", o.missed), ("FALSE MATCH", o.false_matches),
                     ("flags", o.flags)):
            if v:
                print(f"       {k}: {', '.join(v)}")
        if args.summaries:
            print(f"       summary by {o.summary['written_by']}:")
            for p in o.summary["paragraphs"]:
                print(f"         {p['text']} {''.join(f'[{n}]' for n in p['refs'])}")
            print(f"         {o.summary['caveat']}")
    print()
    for k, (n, total) in summarize(outcomes).items():
        print(f"{k.replace('_', ' '):24} {n}/{total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
