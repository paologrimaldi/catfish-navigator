"""Turns photo reports into red flags and a ceiling on the overall score."""

from .names import compare_names, is_profile_page
from .report import PhotoMatch, PhotoReport

AI_LIKELY = 0.85
AI_POSSIBLE = 0.5
STOLEN_CAP = 35  # a stock, generated or borrowed photo outweighs anything else that checks out
DETECTOR_CAP = 55  # detectors make mistakes, so on their own they can't condemn anyone


def _distinct_names(matches: list[PhotoMatch]) -> list[str]:
    out: list[str] = []
    for m in matches:
        if m.name and not any(compare_names(m.name, [o]) == "same" for o in out):
            out.append(m.name)
    return out


def photo_flags(reports: list[PhotoReport]) -> tuple[list[dict], int]:
    """Return (flags, score ceiling)."""
    flags: list[dict] = []
    cap = 100

    everything = [m for r in reports for m in r.matches if m.confirmed]
    others = [m for m in everything if m.relation == "other"]
    if others:
        names = _distinct_names(others)
        hosts = {m.host for m in others}
        # One passing mention could be a photographer or a mislabelled page.
        strong = len(hosts) >= 2 or any(is_profile_page(m.url) for m in others)
        shown = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
        flags.append({
            "severity": "high" if strong else "medium",
            "title": f"This photo appears under {len(names)} other name{'s' if len(names) != 1 else ''}",
            "detail": f"Found on {len(hosts)} site{'s' if len(hosts) != 1 else ''} as {shown}. "
                      "The people named may be the ones whose photo was taken.",
            "sources": sorted({m.url for m in others}),
        })
        if strong:
            cap = min(cap, STOLEN_CAP)

    if stock := [m for m in everything if m.stock]:
        flags.append({"severity": "high", "title": "This is a stock photo",
                      "detail": f"Listed on {', '.join(sorted({m.host for m in stock}))}.",
                      "sources": sorted({m.url for m in stock})})
        cap = min(cap, STOLEN_CAP)

    if partial := [m for m in everything if m.relation == "partial"]:
        flags.append({"severity": "low", "title": "Photo appears under a similar name",
                      "detail": f"Found as {', '.join(_distinct_names(partial))}. This can be a nickname or a "
                                "changed surname, so ask them about it.",
                      "sources": sorted({m.url for m in partial})})

    for r in reports:
        if r.metadata.generator:
            flags.append({"severity": "high", "title": "Photo was made by an image generator",
                          "detail": f"{r.filename} carries a marker from {r.metadata.generator}."})
            cap = min(cap, STOLEN_CAP)
        elif r.ai.score is not None and r.ai.score >= AI_LIKELY:
            flags.append({"severity": "high", "title": "Photo is probably AI-generated",
                          "detail": f"The detector gave {r.filename} a {round(r.ai.score * 100)}% chance. "
                                    "Detectors can be wrong, so ask for a live video call."})
            cap = min(cap, DETECTOR_CAP)
        elif r.ai.score is not None and r.ai.score >= AI_POSSIBLE:
            flags.append({"severity": "low", "title": "Photo might be AI-generated",
                          "detail": f"The detector was unsure about {r.filename} ({round(r.ai.score * 100)}%)."})
    return flags, cap


def not_checked(reports: list[PhotoReport]) -> list[str]:
    if not reports:
        return ["No photo was supplied, so photo reuse and AI-generated photo checks didn't run."]
    out = []
    for label, checks in (("Reverse image search", [r.reverse for r in reports]),
                          ("AI-generated photo check", [r.ai for r in reports])):
        for c in checks:
            # A partly failed search still ran, but the gap is worth knowing about.
            if c.status != "done":
                out.append(f"{label} {'was skipped' if c.status == 'skipped' else 'failed'}: {c.detail}")
            elif c.detail:
                out.append(f"{label} was incomplete: {c.detail}")
    return list(dict.fromkeys(out))
