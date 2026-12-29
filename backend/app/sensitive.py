"""Keeps sensitive categories out of profiles.

Two layers:
1. Only an allowlist of fields can ever become a datapoint.
2. Values in allowed fields are scrubbed for things that should never be stored:
   phone numbers, street addresses, email addresses, and mentions of family,
   health or finances.
"""

import re

ALLOWED_FIELDS: dict[str, str] = {
    "name": "Name",
    "alias": "Alias / username",
    "location_city": "City / region",
    "employer": "Employer",
    "job_title": "Job title",
    "school": "School",
    "age_range": "Age range",
    "website": "Website",
    "social_profile": "Social profile",
    "account_created": "Account created",
    "bio": "Public bio",
    "photo_reuse": "Photo appears elsewhere",
}

# Fields that hold one true value for a person; conflicting values are contradictions.
SINGLE_VALUED = {"location_city", "employer", "age_range", "school", "job_title"}

_PHONE_CANDIDATE = re.compile(r"[+(]?\d[\d\s().-]{5,}\d")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+Z?)?$")


def _is_phone(chunk: str) -> bool:
    chunk = chunk.strip()
    if _ISO_DATE.match(chunk):
        return False
    return sum(ch.isdigit() for ch in chunk) >= 7


def _has_phone(text: str) -> bool:
    return any(_is_phone(m.group()) for m in _PHONE_CANDIDATE.finditer(text))
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_STREET = re.compile(
    r"\b\d{1,6}\s+(?:[A-Z][\w'.-]*\s){0,4}"
    r"(?:street|st|avenue|ave|road|rd|boulevard|blvd|lane|ln|drive|dr|court|ct|way|place|pl|terrace|"
    r"calle|via|rue|strasse|straße)\b\.?",
    re.IGNORECASE,
)
_POSTCODE_US = re.compile(r"\b\d{5}(?:-\d{4})\b")
_SENSITIVE_WORDS = re.compile(
    r"\b(?:wife|husband|spouse|son|daughters?|mother|father|mom|dad|sisters?|brother|children|kids|"
    r"diagnos\w*|illness|disease|cancer|pregnan\w*|disabilit\w*|therapy|medication|hospital\w*|"
    r"salary|income|net worth|bank|debt|mortgage|bankrupt\w*|credit score|"
    r"home address|lives at|resides at)\b",
    re.IGNORECASE,
)


def scrub_text(text: str) -> str:
    """Redact contact details and street addresses from free text (excerpts, bios)."""
    text = _EMAIL.sub("[email removed]", text)
    text = _STREET.sub("[address removed]", text)
    text = _POSTCODE_US.sub("[removed]", text)
    text = _PHONE_CANDIDATE.sub(lambda m: "[phone removed]" if _is_phone(m.group()) else m.group(), text)
    return text


def sensitive_words(text: str) -> list[str]:
    return _SENSITIVE_WORDS.findall(text)


def clean_text(text: str) -> str:
    """Scrub free text and drop the sentences that mention family, health or finances."""
    sentences = re.split(r"(?<=[.!?])\s+", scrub_text(text))
    return " ".join(s for s in sentences if not _SENSITIVE_WORDS.search(s)).strip()


def is_allowed(field: str, value: str) -> bool:
    """Whether a (field, value) pair may become a datapoint at all."""
    if field not in ALLOWED_FIELDS:
        return False
    if not value or not value.strip():
        return False
    if field == "bio":
        return True  # free text: scrubbed sentence by sentence in clean_value
    if field == "account_created":
        return bool(_ISO_DATE.match(value.strip()))
    if field in {"website", "social_profile"}:
        # URLs are fine, but not mailto:/tel: links.
        return not value.lower().startswith(("mailto:", "tel:"))
    if _has_phone(value) or _EMAIL.search(value) or _STREET.search(value):
        return False
    if _SENSITIVE_WORDS.search(value):
        return False
    return True


def clean_value(field: str, value: str) -> str | None:
    value = value.strip()
    if not is_allowed(field, value):
        return None
    if field == "bio":
        return clean_text(value) or None
    return value
