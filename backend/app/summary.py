"""The written verdict.

`build_facts` turns the scored result into plain sentences with their sources. Those sentences are the only
material for the summary: the rules below join them up, and an LLM (when one is set) may only reword them.
An LLM draft that cites unknown sources, adds numbers, drops a serious finding, accuses anyone or brings in
excluded topics is thrown away and the rules' version is used. The caveat is never left to the LLM.
"""

import logging
import re
from dataclasses import dataclass, field

from .llm.base import LLMProvider, SummaryDraft
from .scoring import THIN_FOOTPRINT, ScoredDatapoint, claim_flag_title
from .sensitive import ALLOWED_FIELDS, scrub_text, sensitive_words

log = logging.getLogger(__name__)

MAX_REFS = 3  # sources cited per finding
CONTEXT_FIELDS = ("location_city", "employer", "job_title", "school")

OPENING = {
    "Consistent with their story": "What we found in public sources fits what they told you.",
    "Not enough public information to tell": "There isn't enough public information to tell whether this person is "
                                             "who they say they are. That is common, and not a warning sign in itself.",
    "Mixed: check further before trusting": "Some of what we found raises questions, so check further before you "
                                            "rely on their story.",
    "Significant red flags": "What we found doesn't fit what you were told. Check the points below before you "
                             "trust this person. There may still be an innocent explanation.",
}

_ACCUSING = re.compile(
    r"\b(?:scam\w*|fraud\w*|liar|lying|lied|lies|catfish\w*|impost[eo]r|impersonat\w*|criminal\w*|fake\w*|"
    r"definitely|certainly|undoubtedly|proves?|proven|guaranteed?)\b", re.IGNORECASE)
_NUMBER = re.compile(r"\d+")


@dataclass
class Fact:
    kind: str  # agrees | conflicts | flag | context | unverified
    text: str
    urls: list[str] = field(default_factory=list)
    serious: bool = False


def _urls(dps: list[ScoredDatapoint]) -> list[str]:
    evidence = sorted((e for d in dps for e in d.evidence), key=lambda e: -e.weight)
    return list(dict.fromkeys(e.source.url for e in evidence))[:MAX_REFS]


def build_facts(verdict: dict, dps: list[ScoredDatapoint]) -> list[Fact]:
    facts: list[Fact] = []

    def matching(f: str, check: str) -> list[ScoredDatapoint]:
        return [d for d in dps if d.field == f and d.claim_check == check]

    skip = {THIN_FOOTPRINT}  # the opening and the caveat already say how much there was to go on
    for r in verdict["contradicted"]:
        skip.add(claim_flag_title(r["label"]))
        found = [d for d in matching(r["field"], "contradicts") if d.value == r["found"]]
        facts.append(Fact("conflicts", f"{r['label']}: they told you “{r['claimed']}”, but public sources say "
                                       f"“{r['found']}” ({round(r['confidence'] * 100)}% confidence).",
                          _urls(found), serious=True))
    for f in verdict["red_flags"]:
        if f["title"] not in skip:
            facts.append(Fact("flag", f"{f['title']}. {f['detail']}", f.get("sources", [])[:MAX_REFS],
                              serious=f["severity"] == "high"))
    for r in verdict["corroborated"]:
        facts.append(Fact("agrees", f"{r['label']}: “{r['claimed']}” matches public sources.",
                          _urls(matching(r["field"], "corroborates"))))
    claimed = {r["field"] for k in ("corroborated", "contradicted", "unverified") for r in verdict[k]}
    for f in CONTEXT_FIELDS:
        best = max((d for d in dps if d.field == f), key=lambda d: d.confidence, default=None)
        if f not in claimed and best and best.confidence >= 0.5:
            facts.append(Fact("context", f"{ALLOWED_FIELDS[f]}: public sources say “{best.value}” "
                                         f"({round(best.confidence * 100)}% confidence). They hadn't told you this.",
                              _urls([best])))
    if verdict["unverified"]:
        rows = ", ".join(f"{r['label'].lower()} (“{r['claimed']}”)" for r in verdict["unverified"])
        facts.append(Fact("unverified", f"We found nothing either way on: {rows}."))
    return facts


def caveat(verdict: dict) -> str:
    n, m = verdict["total_sources"], verdict["matched_sources"]
    basis = ("We found no public profiles or pages for their name or usernames. " if n == 0 else
             f"This is an estimate. We found {n} public source{'s' if n != 1 else ''} and "
             f"{m or 'none'} clearly match{'es' if m == 1 else ''} this person. ")
    return (basis + "It is not proof either way. Sources can be wrong, out of date or about someone with the same name, "
            "so give the person a chance to explain before acting on it. A good result can't rule out someone "
            "borrowing a real person's name and photos. A live video call is the best next check.")


def _paragraphs_by_rules(verdict: dict, facts: list[Fact], number: dict[str, int]) -> list[dict]:
    out = [{"text": OPENING[verdict["label"]], "refs": []}]
    for kinds in (("conflicts", "flag"), ("agrees", "context"), ("unverified",)):
        out.extend({"text": f.text, "refs": sorted(number[u] for u in f.urls)} for f in facts if f.kind in kinds)
    return out


def _brief(verdict: dict, facts: list[Fact], number: dict[str, int]) -> str:
    lines = [f"Overall result: {verdict['label']} ({verdict['score']} out of 100)", f"Meaning: {OPENING[verdict['label']]}",
             "Findings:"]
    for f in facts:
        refs = ", ".join(str(number[u]) for u in f.urls) or "none"
        lines.append(f"- [{f.kind}{', serious' if f.serious else ''}] {f.text} (source numbers: {refs})")
    return "\n".join(lines)


def problem_with(draft: SummaryDraft, facts: list[Fact], brief: str, number: dict[str, int]) -> str | None:
    """Why a draft can't be used, or None when it can."""
    text = " ".join(p.text for p in draft.paragraphs)
    if not text.strip() or len(text) > 2500:
        return "length"
    cited = {n for p in draft.paragraphs for n in p.sources}
    if not cited <= set(number.values()):
        return "unknown source"
    for f in facts:
        if f.serious and f.urls and not cited & {number[u] for u in f.urls}:
            return "serious finding left out"
    if not set(_NUMBER.findall(text)) <= set(_NUMBER.findall(brief)):
        return "number not in the findings"
    # A word is fine when the findings themselves contain it, such as an employer's name.
    known = brief.lower()
    if any(w.lower() not in known for w in _ACCUSING.findall(text)):
        return "accusing or overconfident wording"
    if any(w.lower() not in known for w in sensitive_words(text)) or scrub_text(text) != text:
        return "excluded topic"
    return None


async def write_summary(verdict: dict, dps: list[ScoredDatapoint], llm: LLMProvider,
                        titles: dict[str, str | None]) -> dict:
    facts = build_facts(verdict, dps)
    number: dict[str, int] = {}
    for f in facts:
        for u in f.urls:
            number.setdefault(u, len(number) + 1)

    paragraphs, written_by = _paragraphs_by_rules(verdict, facts, number), "rules"
    brief = _brief(verdict, facts, number)
    draft = None
    if facts:
        try:
            draft = await llm.write_summary(brief)
        except Exception:  # an unusable answer must not cost the user the whole check
            log.exception("summary from %s failed", llm.name)
    if draft:
        if problem := problem_with(draft, facts, brief, number):
            log.warning("summary draft from %s not used: %s", llm.name, problem)
        else:
            paragraphs = [{"text": p.text.strip(), "refs": sorted(set(p.sources))}
                          for p in draft.paragraphs if p.text.strip()]
            written_by = llm.name
    return {
        "written_by": written_by,
        "paragraphs": paragraphs,
        "caveat": caveat(verdict),
        "references": [{"n": n, "url": u, "title": scrub_text(titles.get(u) or "") or None} for u, n in number.items()],
    }
