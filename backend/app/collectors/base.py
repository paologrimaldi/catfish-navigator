from dataclasses import dataclass, field

from ..fetcher import PoliteFetcher
from ..subject import Subject

# How much we trust each kind of source before considering whether it is the
# same person. Official APIs return data the account owner entered themselves.
RELIABILITY = {
    "official_api": 0.8,
    "user_supplied_profile": 0.8,
    "web_page": 0.6,
    "search_result": 0.45,
    "profile_presence": 0.4,
}


@dataclass
class RawClaim:
    field: str
    value: str
    confidence: float = 0.9  # how sure we are the source states this
    snippet: str | None = None


@dataclass
class CollectedDoc:
    collector: str
    kind: str
    url: str
    title: str | None = None
    text: str | None = None  # unstructured text for the LLM extractor
    claims: list[RawClaim] = field(default_factory=list)  # structured claims
    # Set when we already know how likely this is the subject (e.g. the user
    # supplied this exact handle for this platform).
    match_hint: float | None = None
    match_rationale: str | None = None
    # Found by searching for the name, so nothing but the name links it to the subject yet.
    found_by_name: bool = False

    @property
    def reliability(self) -> float:
        return RELIABILITY.get(self.kind, 0.4)


class Collector:
    name: str = "base"

    async def collect(self, subject: Subject, fetcher: PoliteFetcher) -> list[CollectedDoc]:
        raise NotImplementedError
