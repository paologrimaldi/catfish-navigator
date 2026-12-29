"""Public directories searched by full name: ORCID (researchers) and Stack Overflow.

A name is all that links these results to the subject, so they start with a low match and only climb when the
city, employer or school agrees too.
"""

import re

from ..fetcher import PoliteFetcher
from ..llm.heuristic import name_similarity, values_match
from ..subject import Subject
from .base import Collector, CollectedDoc, RawClaim
from .platform_apis import _claims, _day

MAX_PER_NAME = 5
# With more namesakes than this, a name-only hit says nothing useful.
TOO_COMMON = 50


async def orcid(name: str, subject: Subject, f: PoliteFetcher) -> list[CollectedDoc]:
    words = [re.sub(r"[^\w'’-]", "", w) for w in name.split()]
    words = [w for w in words if w]
    if len(words) < 2:
        return []
    r = await f.get("https://pub.orcid.org/v3.0/expanded-search/", purpose="researcher directory (ORCID)",
                    headers={"Accept": "application/json"},
                    params={"q": f'given-names:"{words[0]}" AND family-name:"{words[-1]}"', "rows": MAX_PER_NAME})
    if not r.ok:
        return []
    d = r.json()
    if (d.get("num-found") or 0) > TOO_COMMON:
        return []
    docs = []
    for p in d.get("expanded-result") or []:
        full = p.get("credit-name") or f"{p.get('given-names') or ''} {p.get('family-names') or ''}".strip()
        places = p.get("institution-name") or []
        url = f"https://orcid.org/{p['orcid-id']}"
        claims = _claims([("name", full), ("social_profile", url)])
        # ORCID lists workplaces and schools together, so only name the kind when it fits what they said.
        for field, said in (("employer", subject.claims.employer), ("school", subject.claims.school)):
            if said and (hit := next((x for x in places if values_match(field, x, said)), None)):
                claims.append(RawClaim(field, hit, 0.8, "listed affiliation"))
        if places:
            claims.append(RawClaim("bio", f"Researcher affiliated with {', '.join(places[:4])}.", 0.8))
        docs.append(CollectedDoc(collector="orcid", kind="official_api", url=url, title=f"ORCID: {full}",
                                 claims=claims, found_by_name=True))
    return docs


async def stack_overflow(name: str, subject: Subject, f: PoliteFetcher) -> list[CollectedDoc]:
    r = await f.get("https://api.stackexchange.com/2.3/users", purpose="Stack Overflow profiles",
                    params={"inname": name, "site": "stackoverflow", "pagesize": MAX_PER_NAME})
    if not r.ok:
        return []
    docs = []
    for u in r.json().get("items") or []:
        shown = u.get("display_name") or ""
        if name_similarity(shown, name) < 1 or not u.get("link"):
            continue
        docs.append(CollectedDoc(
            collector="stackoverflow", kind="official_api", url=u["link"], title=f"Stack Overflow: {shown}",
            claims=_claims([("name", shown), ("location_city", u.get("location")), ("website", u.get("website_url")),
                            ("account_created", _day(u.get("creation_date"))), ("social_profile", u["link"])]),
            found_by_name=True))
    return docs


class NameDirectoryCollector(Collector):
    name = "name_directories"

    async def collect(self, subject: Subject, fetcher: PoliteFetcher) -> list[CollectedDoc]:
        docs: dict[str, CollectedDoc] = {}
        for name in [n for n in subject.names if len(n.split()) >= 2][:3]:
            for search in (orcid, stack_overflow):
                try:
                    found = await search(name, subject, fetcher)
                except (ValueError, KeyError):  # unexpected answer from one directory
                    continue
                for d in found:
                    docs.setdefault(d.url, d)
        return list(docs.values())
