"""Rule-based fallback used when no LLM is configured, and for structured docs."""

import re
import unicodedata

from ..collectors.base import CollectedDoc, RawClaim
from ..subject import Subject
from .base import Analysis, LLMProvider


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower()).strip()


def tokens(s: str) -> set[str]:
    return {t for t in norm(s).split() if len(t) > 1}


def name_similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def values_match(field: str, a: str, b: str) -> bool:
    if field == "location_city":
        # "Denver, CO" matches "Denver"
        return bool(tokens(a.split(",")[0]) & tokens(b.split(",")[0]))
    if field == "age_range":
        return norm(a) == norm(b)
    na, nb = norm(a), norm(b)
    return na == nb or (len(min(na, nb, key=len)) > 3 and (na in nb or nb in na))


def structured_match(subject: Subject, doc: CollectedDoc) -> tuple[float, str]:
    """How likely a structured profile is the subject, from the claims it carries."""
    score = 0.0 if doc.found_by_name else 0.3
    reasons = [] if doc.found_by_name else ["same username"]
    names = [c.value for c in doc.claims if c.field == "name"]
    if names and subject.names:
        best = max(name_similarity(n, s) for n in names for s in subject.names)
        if best >= 0.5:
            score += 0.35
            reasons.append("name matches")
        elif best == 0:
            score -= 0.2
            reasons.append("different name")
    c = subject.claims
    for field, claimed in (("location_city", c.city), ("employer", c.employer), ("school", c.school)):
        stated = [x.value for x in doc.claims if x.field == field]
        if not claimed or not stated:
            continue
        label = field.replace("_", " ")
        if any(values_match(field, v, claimed) for v in stated):
            # When only the name led here, agreement on another fact is what separates them from a namesake.
            score += 0.3 if doc.found_by_name else 0.15
            reasons.append(f"{label} matches what they told you")
        else:
            # Nobody said this profile is theirs, so a mismatch points to a namesake before it points to a lie.
            score -= 0.15
            reasons.append(f"{label} is different, so this may be a namesake")
    return max(0.05, min(0.95, score)), ", ".join(reasons).capitalize() + "."


class HeuristicProvider(LLMProvider):
    name = "none"

    async def analyze_page(self, subject: Subject, doc: CollectedDoc) -> Analysis | None:
        text = doc.text or ""
        found = [n for n in subject.names if n and norm(n) in norm(text)]
        if not found:
            return Analysis(0.1, "Subject's name does not appear on the page.")
        claims = [RawClaim("name", found[0], 0.6, found[0])]
        return Analysis(0.4, "Subject's name appears on the page (no LLM configured to judge further).", claims)
