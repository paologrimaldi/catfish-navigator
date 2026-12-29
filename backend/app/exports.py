"""One report, two formats. Exports follow the same limits as the profile: free text is cleaned again here, because
excerpts and page titles come from pages that may mention phone numbers, addresses, family, health or money."""

import json
import re
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos
from fontTools.ttLib import TTCollection, TTFont

from .llm.heuristic import norm
from .schemas import PURPOSE_LABELS, CaseOut
from .sensitive import clean_text, scrub_text

FONTS = Path(__file__).parent / "data" / "fonts"
# Chinese, Japanese and Korean fonts are too big to bundle, so use one from the system when there is one.
CJK_FONTS = [Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc")]

ABOUT = ("Built from public sources to help one person judge whether someone they are in contact with is who they say "
         "they are. Findings are estimates with a confidence score, not proof, and may be about someone with the same "
         "name.")

INK, MUTED, LINE = (27, 29, 34), (106, 111, 120), (222, 220, 213)
TONES = {"good": (31, 122, 77), "warn": (154, 98, 0), "bad": (179, 38, 30)}


def filename(label: str, ext: str) -> str:
    slug = re.sub(r"\s+", "-", norm(scrub_text(label)))[:60].strip("-")
    return f"catfish-check-{slug or 'report'}.{ext}"


def _clean(text: str | None) -> str | None:
    return (clean_text(text) or None) if text else None


def build_report(case: CaseOut) -> dict:
    v = case.verdict or {}
    summary = v.get("summary")
    # Number every source once: those the summary cites first, then the rest by how well they match.
    numbers: dict[str, int] = {}
    titles = {}
    for r in (summary or {}).get("references", []):
        numbers[r["url"]] = r["n"]
        titles[r["url"]] = r["title"]
    urls = [s.url for s in case.sources] + [u for f in v.get("red_flags", []) for u in f.get("sources", [])]
    urls += [m.url for p in case.photos if p.report for m in p.report.matches]
    for u in urls:
        numbers.setdefault(u, len(numbers) + 1)
    by_url = {s.url: s for s in case.sources}
    titles |= {m.url: _clean(m.title) for p in case.photos if p.report for m in p.report.matches if m.title}

    def source(url: str, n: int) -> dict:
        s = by_url.get(url)
        if not s:  # a page showing the photo, listed as evidence but not used for facts
            return {"n": n, "url": url, "title": titles.get(url), "kind": "photo_match"}
        return {"n": n, "url": url, "title": _clean(s.title), "kind": s.kind, "same_person": s.match_score,
                "why": _clean(s.match_rationale), "reliability": s.reliability, "excerpt": _clean(s.excerpt)}

    claims = case.subject.claims.model_dump(exclude_none=True)
    if "other" in claims:
        claims["other"] = _clean(claims["other"])
    return {
        "format": "catfish-navigator-report",
        "format_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "about": ABOUT,
        "check": {
            "id": case.id, "label": scrub_text(case.subject_label), "created_at": case.created_at.isoformat(),
            "purpose": PURPOSE_LABELS.get(case.purpose, case.purpose),
        },
        "given": {
            "names": case.subject.names, "aliases": case.subject.aliases,
            "handles": [h.model_dump() | {"handle": scrub_text(h.handle)} for h in case.subject.handles],
            "profile_urls": case.subject.profile_urls,
            "told_you": {k: x for k, x in claims.items() if x},
        },
        "verdict": {
            "score": v["score"], "label": v["label"],
            "summary": summary and {"written_by": summary["written_by"], "paragraphs": summary["paragraphs"]},
            "caveat": summary["caveat"] if summary else ABOUT,
            "matched_sources": v["matched_sources"], "total_sources": v["total_sources"],
            "corroborated": v["corroborated"], "contradicted": v["contradicted"], "unverified": v["unverified"],
            "red_flags": [{"severity": f["severity"], "title": f["title"], "detail": f["detail"],
                           "sources": [numbers[u] for u in f.get("sources", [])]} for f in v["red_flags"]],
            "not_checked": v["not_checked_yet"],
        },
        "profile": [
            {"field": d.field, "label": d.label, "value": d.value, "confidence": d.confidence,
             "compared_with_their_story": d.claim_check, "rationale": d.rationale,
             "evidence": [{"source": numbers[e.url], "weight": e.weight, "snippet": _clean(e.snippet)}
                          for e in d.evidence]}
            for d in case.datapoints
        ],
        "photos": [
            {"filename": p.filename, "report": p.report and p.report.model_dump(exclude={"filename", "matches"}) | {
                "matches": [m.model_dump(exclude={"url", "title"}) | {"source": numbers[m.url]}
                            for m in p.report.matches]}}
            for p in case.photos
        ],
        "sources": [source(u, n) for u, n in sorted(numbers.items(), key=lambda x: x[1])],
    }


def to_json(report: dict) -> bytes:
    return json.dumps(report, ensure_ascii=False, indent=2).encode()


@lru_cache
def _covered() -> frozenset[int]:
    points = set(TTFont(FONTS / "DejaVuSans.ttf").getBestCmap())
    for path in CJK_FONTS:
        if path.exists():
            points |= set(TTCollection(path).fonts[0].getBestCmap())
    return frozenset(points)


class _Pdf(FPDF):
    def __init__(self, label: str):
        super().__init__(format="A4")
        self.missing = False
        self.set_margins(18, 16, 18)
        self.set_auto_page_break(True, 18)
        self.add_font("body", "", FONTS / "DejaVuSans.ttf")
        self.add_font("body", "B", FONTS / "DejaVuSans-Bold.ttf")
        fallbacks = []
        for i, path in enumerate(CJK_FONTS):
            if path.exists():
                self.add_font(f"cjk{i}", "", path, collection_font_number=0)
                fallbacks.append(f"cjk{i}")
        if fallbacks:
            self.set_fallback_fonts(fallbacks, exact_match=False)
        self.set_text_shaping(True)  # joins Arabic letters and orders right-to-left text
        self.set_title(self.fit(f"Identity check: {label}"))
        self.set_creator("Catfish Navigator")
        self.add_page()

    def footer(self):
        self.set_y(-13)
        self.set_font("body", "", 7.5)
        self.set_text_color(*MUTED)
        self.cell(0, 5, f"Catfish Navigator · estimates from public sources, not proof · page {self.page_no()}",
                  align="C")

    def fit(self, text: str) -> str:
        """Swap characters no font here can draw, and remember that it happened."""
        out = "".join(c if c.isspace() or ord(c) in _covered() else "□" for c in text)
        self.missing |= out != text
        return out

    def text_block(self, text: str, size: float = 9.5, style: str = "", color=INK, gap: float = 1.5,
                   link: str = "") -> None:
        self.set_font("body", style, size)
        self.set_text_color(*color)
        self.multi_cell(0, size * 0.53, self.fit(text), align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT,
                        link=link if link.startswith(("https://", "http://")) else "")
        self.ln(gap)

    def heading(self, text: str) -> None:
        if self.will_page_break(22):  # keep a heading with what follows it
            self.add_page()
        self.ln(3)
        self.set_draw_color(*LINE)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(3)
        self.text_block(text, 12, "B")


def _refs(ns: list[int]) -> str:
    return " " + "".join(f"[{n}]" for n in ns) if ns else ""


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


CLAIM_LABELS = {"city": "City", "employer": "Employer", "job_title": "Job title", "school": "School", "age": "Age",
                "other": "Other"}
KINDS = {"official_api": "Official API", "user_supplied_profile": "Profile you gave", "web_page": "Web page",
         "search_result": "Search snippet", "profile_presence": "Public profile page",
         "photo_match": "Page where the photo appears"}


def to_pdf(report: dict) -> bytes:
    check, given, v = report["check"], report["given"], report["verdict"]
    pdf = _Pdf(check["label"])
    tone = "good" if v["score"] >= 70 else "warn" if v["score"] >= 40 else "bad"

    pdf.text_block(f"Identity check: {check['label']}", 17, "B", gap=1)
    pdf.text_block(f"Checked {check['created_at'][:10]} · exported {report['generated_at'][:10]} · "
                   f"purpose: {check['purpose']}", 8.5, color=MUTED, gap=4)

    pdf.text_block(f"{v['score']}/100 · {v['label']}", 14, "B", TONES[tone], gap=2)
    for p in (v["summary"] or {}).get("paragraphs", []):
        pdf.text_block(p["text"] + _refs(p["refs"]), 10)
    pdf.set_fill_color(243, 241, 235)
    pdf.set_font("body", "", 9)
    pdf.set_text_color(*INK)
    pdf.multi_cell(0, 4.9, pdf.fit("How sure is this? " + v["caveat"]), fill=True, padding=3, align="L",
                   new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    if v["summary"]:
        by = v["summary"]["written_by"]
        pdf.ln(1.5)
        pdf.text_block("Summary put together by fixed rules from the findings below." if by == "rules" else
                       f"Summary worded by AI ({by}) from the findings below.", 8, color=MUTED)

    pdf.heading("What you were told")
    rows = [("Names", ", ".join(given["names"])), ("Aliases", ", ".join(given["aliases"])),
            ("Handles", ", ".join(f"{h['handle']} ({h['platform']})" if h["platform"] else h["handle"]
                                  for h in given["handles"])),
            ("Profile links", ", ".join(given["profile_urls"]))]
    rows += [(CLAIM_LABELS[k], str(x)) for k, x in given["told_you"].items()]
    for label, value in rows:
        if value:
            pdf.text_block(f"{label}: {value}", gap=0.8)

    if v["red_flags"]:
        pdf.heading("What stood out")
        for f in v["red_flags"]:
            color = {"high": TONES["bad"], "medium": TONES["warn"]}.get(f["severity"], INK)
            pdf.text_block(f["title"], 10, "B", color, gap=0.3)
            pdf.text_block(f["detail"] + _refs(f["sources"]), gap=2.2)

    pdf.heading("What public sources say")
    if not report["profile"]:
        pdf.text_block("Nothing found that matches this person.", color=MUTED)
    for d in report["profile"]:
        note = {"corroborates": " · matches what they said",
                "contradicts": " · differs from what they said"}.get(d["compared_with_their_story"], "")
        refs = sorted({e["source"] for e in d["evidence"]})
        pdf.text_block(f"{d['label']}: {d['value']}{_refs(refs)}", gap=0.3)
        pdf.text_block(f"{_pct(d['confidence'])} confidence{note}", 8, color=MUTED, gap=1.8)

    if report["photos"]:
        pdf.heading("Photos")
        for p in report["photos"]:
            pdf.text_block(p["filename"], 10, "B", gap=0.3)
            r = p["report"]
            if not r:
                pdf.text_block("Not checked.", color=MUTED)
                continue
            rev, ai, meta = r["reverse"], r["ai"], r["metadata"]
            found = (rev["detail"] or rev["status"]) if rev["status"] != "done" else (
                f"{rev['total_found']} page(s) found" if rev["total_found"] else "no copies found")
            made = (f"yes, marked by {meta['generator']}" if meta["generator"] else ai["detail"] or ai["status"]
                    if ai["score"] is None else f"the detector gives a {_pct(ai['score'])} chance")
            pdf.text_block(f"Appears online: {found}\nAI-generated: {made}", gap=1)
            for m in r["matches"]:
                bits = [m["host"], f"named {m['name']}" if m["name"] else "no single name found",
                        "stock photo" if m["stock"] else "", "" if m["confirmed"] else "may be a different photo"]
                pdf.text_block("- " + ", ".join(b for b in bits if b) + _refs([m["source"]]), 9, gap=0.5)
            pdf.ln(1.5)

    if v["not_checked"]:
        pdf.heading("What wasn't checked")
        for n in v["not_checked"]:
            pdf.text_block(n, 9, color=MUTED)

    pdf.heading("Sources")
    if not report["sources"]:
        pdf.text_block("None.", color=MUTED)
    for s in report["sources"]:
        pdf.text_block(f"[{s['n']}] {s['title'] or s['url']}", 9, gap=0.2)
        pdf.text_block(s["url"], 7.5, color=(15, 110, 106), gap=0.2, link=s["url"])
        same = f" · {_pct(s['same_person'])} likely the same person" if "same_person" in s else ""
        pdf.text_block(KINDS.get(s["kind"], s["kind"]) + same, 7.5, color=MUTED, gap=1.8)

    pdf.ln(2)
    pdf.text_block(report["about"], 8, color=MUTED)
    if pdf.missing:
        pdf.text_block("Characters shown as □ aren't in the fonts installed here. The JSON export has them.", 8,
                       color=MUTED)
    return bytes(pdf.output())
