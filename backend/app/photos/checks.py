import asyncio
import logging
from dataclasses import dataclass, field

from ..collectors.base import CollectedDoc
from ..collectors.page_reader import read_page
from ..config import get_settings
from ..fetcher import PoliteFetcher
from ..llm import LLMProvider, analyze
from ..scoring import MIN_MATCH
from ..sensitive import clean_value
from ..subject import Subject
from . import forensics
from .names import name_from_title, resolve
from .providers import Hit, ProviderError, ReverseSearch, ai_detector, is_stock_host, reverse_providers
from .report import AiCheck, PhotoMatch, PhotoReport, ReverseCheck

log = logging.getLogger(__name__)

# Of 64 bits. Unrelated photos differ by about 32; copies of the same photo by a handful.
DIFFERENT_PHOTO = 22
SAME_NAME_MATCH = 0.9


@dataclass
class PhotoResult:
    report: PhotoReport
    # Pages showing the photo under the person's own name. Only these can add to the profile: a page showing
    # it under another name is about someone else, quite possibly the person whose photo was stolen.
    docs: list[tuple[CollectedDoc, str, list]] = field(default_factory=list)


async def _ai_check(photo: bytes, detector, fetcher: PoliteFetcher) -> AiCheck:
    if detector is None:
        return AiCheck(status="skipped", detail="No AI-image detection key is set.")
    try:
        return AiCheck(status="done", score=round(await detector.score(photo, fetcher), 3))
    except Exception as e:
        log.warning("AI image check failed: %s", type(e).__name__)
        return AiCheck(status="failed", detail=str(e) if isinstance(e, ProviderError) else "The service failed.")


async def _reverse(photo: bytes, providers: list[ReverseSearch],
                   fetcher: PoliteFetcher) -> tuple[ReverseCheck, list[Hit]]:
    if not providers:
        return ReverseCheck(status="skipped", detail="No reverse image search key is set."), []
    results = await asyncio.gather(*(p.search(photo, fetcher) for p in providers), return_exceptions=True)
    hits: dict[str, Hit] = {}
    ok, errors = [], []
    for p, res in zip(providers, results):
        if isinstance(res, BaseException):
            log.warning("%s failed: %s", p.name, type(res).__name__)
            errors.append(str(res) if isinstance(res, ProviderError) else f"{p.name} failed.")
            continue
        ok.append(p.name)
        for h in res:
            if h.url.startswith(("http://", "https://")):
                hits.setdefault(h.url, h)
    return ReverseCheck(status="done" if ok else "failed", detail="; ".join(errors) or None, providers=ok,
                        total_found=len(hits)), list(hits.values())


def _pick(hits: list[Hit], limit: int) -> list[Hit]:
    """Prefer variety: one page per site first, then the rest."""
    seen: set[str] = set()
    first, rest = [], []
    for h in hits:
        (rest if h.host in seen else first).append(h)
        seen.add(h.host)
    return (first + rest)[:limit]


async def _is_same_photo(h: Hit, own_hash: str, fetcher: PoliteFetcher) -> bool:
    """Double-check a result against our own fingerprint when the service gives us a preview to compare."""
    if not h.thumbnail or not h.thumbnail.startswith("https://"):
        return True
    r = await fetcher.get(h.thumbnail, purpose="compare search result with supplied photo")
    if not r.ok:
        return True
    try:
        return forensics.hash_distance(own_hash, forensics.phash(forensics.open_image(r.content))) < DIFFERENT_PHOTO
    except forensics.BadImage:
        return True


async def _read_match(h: Hit, own_hash: str, subject: Subject, fetcher: PoliteFetcher,
                      llm: LLMProvider) -> tuple[PhotoMatch, tuple | None]:
    m = PhotoMatch(url=h.url, host=h.host, title=h.title, provider=h.provider, first_seen=h.first_seen,
                   stock=h.stock or is_stock_host(h.host), confirmed=await _is_same_photo(h, own_hash, fetcher))
    if m.stock or not m.confirmed:
        return m, None

    page = await read_page(h.url, fetcher, kind="web_page", collector="photo_match")
    claims = []
    if page:
        m.title = m.title or page.title
        claims = (await analyze(llm, subject, page)).claims
    names = [n for c in claims if c.field == "name" and (n := clean_value("name", c.value))]
    if not names and (guess := name_from_title(h.url, m.title)):
        names = [guess]
    m.name, m.relation = resolve(names, subject.names)
    if page and m.relation == "same":
        return m, (page, "Shows the photo you supplied, under the same name.", claims)
    return m, None


async def check_photo(filename: str, photo: bytes, subject: Subject, fetcher: PoliteFetcher, llm: LLMProvider,
                      providers: list[ReverseSearch] | None = None, detector=...) -> PhotoResult:
    providers = reverse_providers() if providers is None else providers
    detector = ai_detector() if detector is ... else detector
    meta = await asyncio.to_thread(forensics.read_metadata, photo)
    ai, (reverse, hits) = await asyncio.gather(_ai_check(photo, detector, fetcher),
                                               _reverse(photo, providers, fetcher))
    read = await asyncio.gather(
        *(_read_match(h, meta.phash, subject, fetcher, llm) for h in _pick(hits, get_settings().max_photo_pages)),
        return_exceptions=True)
    matches, docs = [], []
    for r in read:
        if isinstance(r, BaseException):
            log.warning("reading a photo match failed: %s", type(r).__name__)
            continue
        matches.append(r[0])
        if r[1]:
            docs.append(r[1])
    report = PhotoReport(filename=filename, metadata=meta, ai=ai, reverse=reverse, matches=matches)
    return PhotoResult(report, docs)


def merge_docs(assessed: list[tuple[CollectedDoc, float, str, list]],
               results: list[PhotoResult]) -> list[tuple[CollectedDoc, float, str, list]]:
    """Add same-name photo pages to the sources, strengthening pages another collector already found."""
    by_url = {d.url: i for i, (d, *_) in enumerate(assessed)}
    out = list(assessed)
    for r in results:
        for doc, why, claims in r.docs:
            if doc.url in by_url:
                i = by_url[doc.url]
                d, match, old_why, old_claims = out[i]
                if match < SAME_NAME_MATCH:
                    out[i] = (d, SAME_NAME_MATCH, why, old_claims if match >= MIN_MATCH else claims)
            else:
                by_url[doc.url] = len(out)
                out.append((doc, SAME_NAME_MATCH, why, claims))
    return out
