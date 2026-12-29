"""Turns per-source claims into scored datapoints and a verdict.

confidence(datapoint) = noisy-OR over independent sources of
    reliability(source kind) x match(source is the subject) x extraction confidence
Sources on the same domain count once (their strongest weight). For fields a
person has one value of (city, employer...), competing values pull each
other's confidence down.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import urlsplit

from .collectors.base import RawClaim
from .llm.heuristic import norm, tokens, values_match
from .photos.names import compare_names
from .photos.flags import not_checked, photo_flags
from .photos.report import PhotoReport
from .sensitive import ALLOWED_FIELDS, SINGLE_VALUED, clean_value
from .subject import Subject

MIN_MATCH = 0.2  # ignore sources that are most likely about someone else


@dataclass
class ScoredSource:
    id: str
    url: str
    collector: str
    kind: str
    reliability: float
    match: float
    claims: list[RawClaim]
    supplied: bool = False  # the user gave us this exact profile as theirs


@dataclass
class EvidenceItem:
    source: ScoredSource
    snippet: str | None
    weight: float


@dataclass
class ScoredDatapoint:
    field: str
    value: str
    confidence: float = 0.0
    rationale: str = ""
    claim_check: str | None = None
    evidence: list[EvidenceItem] = field(default_factory=list)


def _domain(url: str) -> str:
    host = urlsplit(url).hostname or url
    return ".".join(host.split(".")[-2:])


def _noisy_or(weights: list[float]) -> float:
    p = 1.0
    for w in weights:
        p *= 1 - w
    return 1 - p


def _claimed_value(subject: Subject, fieldname: str) -> str | None:
    c = subject.claims
    if fieldname == "age_range" and c.age:
        lo = c.age - c.age % 5
        return f"{lo}-{lo + 5}"
    return {"location_city": c.city, "employer": c.employer, "job_title": c.job_title, "school": c.school}.get(fieldname)


def build_datapoints(subject: Subject, sources: list[ScoredSource]) -> list[ScoredDatapoint]:
    clusters: list[ScoredDatapoint] = []
    for src in sources:
        if src.match < MIN_MATCH:
            continue
        for claim in src.claims:
            value = clean_value(claim.field, claim.value)
            if value is None:
                continue
            weight = src.reliability * src.match * claim.confidence
            dp = next((d for d in clusters if d.field == claim.field and values_match(claim.field, d.value, value)), None)
            if dp is None:
                dp = ScoredDatapoint(field=claim.field, value=value)
                clusters.append(dp)
            elif len(value) > len(dp.value) and claim.field not in {"bio"}:
                dp.value = value  # keep the most specific form, e.g. "Denver, CO" over "Denver"
            dp.evidence.append(EvidenceItem(src, claim.snippet, weight))

    # Raw confidence, one vote per domain
    raw: dict[int, float] = {}
    for i, dp in enumerate(clusters):
        per_domain: dict[str, float] = {}
        for ev in dp.evidence:
            d = _domain(ev.source.url)
            per_domain[d] = max(per_domain.get(d, 0.0), ev.weight)
        raw[i] = _noisy_or(list(per_domain.values()))

    for i, dp in enumerate(clusters):
        conf = raw[i]
        rivals = [raw[j] for j, o in enumerate(clusters) if j != i and o.field == dp.field]
        if dp.field in SINGLE_VALUED and rivals:
            conf *= 1 - 0.5 * max(rivals)
        dp.confidence = round(min(conf, 0.99), 3)

        domains = sorted({_domain(e.source.url) for e in dp.evidence})
        best = max(dp.evidence, key=lambda e: e.weight)
        dp.rationale = (
            f"Found on {len(domains)} independent source{'s' if len(domains) != 1 else ''} "
            f"({', '.join(domains)}). Strongest: {best.source.kind.replace('_', ' ')} "
            f"with {round(best.source.match * 100)}% likelihood it's the same person."
        )
        if dp.field in SINGLE_VALUED and rivals:
            dp.rationale += " Other sources give a different value, which lowers confidence."

        claimed = _claimed_value(subject, dp.field)
        if claimed:
            if values_match(dp.field, dp.value, claimed):
                dp.claim_check = "corroborates"
            elif dp.field in SINGLE_VALUED and dp.confidence >= 0.3:
                dp.claim_check = "contradicts"

    clusters.sort(key=lambda d: (list(ALLOWED_FIELDS).index(d.field), -d.confidence))
    return clusters


def _parse_date(s: str) -> date | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        return None


THIN_FOOTPRINT = "Thin online footprint"


def claim_flag_title(label: str) -> str:
    return f"{label} doesn't match"


def build_verdict(subject: Subject, sources: list[ScoredSource], dps: list[ScoredDatapoint],
                  photos: list[PhotoReport] | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    flags: list[dict] = []
    matched = [s for s in sources if s.match >= 0.5]

    corroborated, contradicted, unverified = [], [], []
    for f in ("location_city", "employer", "job_title", "school", "age_range"):
        claimed = _claimed_value(subject, f)
        if not claimed:
            continue
        label = ALLOWED_FIELDS[f]
        if any(d.field == f and d.claim_check == "corroborates" and d.confidence >= 0.3 for d in dps):
            corroborated.append({"field": f, "label": label, "claimed": claimed})
        elif bad := [d for d in dps if d.field == f and d.claim_check == "contradicts"]:
            top = max(bad, key=lambda d: d.confidence)
            contradicted.append({"field": f, "label": label, "claimed": claimed, "found": top.value,
                                 "confidence": top.confidence})
            flags.append({"severity": "high", "title": claim_flag_title(label),
                          "detail": f"They told you {claimed!r}; public sources say {top.value!r} "
                                    f"({round(top.confidence * 100)}% confidence)."})
        else:
            unverified.append({"field": f, "label": label, "claimed": claimed})

    young = []
    for d in dps:
        if d.field == "account_created" and (dt := _parse_date(d.value)) and (today - dt).days < 90:
            young.extend(e.source.url for e in d.evidence if e.source.match >= 0.5)
    if young:
        flags.append({"severity": "medium", "title": "Recently created accounts",
                      "detail": f"{len(set(young))} matching account(s) are less than 90 days old.",
                      "sources": sorted(set(young))})

    if len(matched) < 2:
        # Being private isn't suspicious, so this informs the reader without lowering the score.
        flags.append({"severity": "low", "title": THIN_FOOTPRINT,
                      "detail": f"{'Only one public source' if matched else 'No public source'} clearly matches this person. "
                                "Many real people are private, so this alone says little either way."})

    for s in sources:
        # Only for profiles they claimed. A stranger using the same username elsewhere means nothing, and a
        # one-word display name is usually a nickname.
        if s.supplied:
            names = [c.value for c in s.claims if c.field == "name" and len(tokens(c.value)) >= 2]
            if names and all(compare_names(n, subject.names) == "other" for n in names):
                flags.append({"severity": "medium", "title": "Their profile shows a different name",
                              "detail": f"{s.url} is registered to {names[0]!r}.", "sources": [s.url]})

    photo, cap = photo_flags(photos or [])
    flags = photo + flags

    score = 50 + 15 * len(corroborated) - 20 * len(contradicted) + (10 if len(matched) >= 3 else 0)
    score -= sum(10 if f["severity"] == "medium" else 0 for f in flags)
    score = max(0, min(cap, score))
    warned = any(f["severity"] != "low" for f in flags)
    label = ("Consistent with their story" if score >= 70
             else "Not enough public information to tell" if not warned
             else "Mixed: check further before trusting" if score >= 40
             else "Significant red flags")
    return {
        "score": score,
        "label": label,
        "matched_sources": len(matched),
        "total_sources": len(sources),
        "corroborated": corroborated,
        "contradicted": contradicted,
        "unverified": unverified,
        "red_flags": flags,
        "not_checked_yet": not_checked(photos or []),
    }
