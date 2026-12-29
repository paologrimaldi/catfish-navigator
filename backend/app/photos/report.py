from typing import Literal

from pydantic import BaseModel, Field

Status = Literal["done", "skipped", "failed"]
# How the name on a page where the photo appears compares with the names the user gave:
#   same     it's their name
#   partial  shares a first or last name (nickname, married name, or a near-copy)
#   other    a different person's name
#   unclear  no name found, several people named, or names we can't compare
NameRelation = Literal["same", "partial", "other", "unclear"]


class PhotoMatch(BaseModel):
    """A public page where the supplied photo appears."""

    url: str
    host: str
    title: str | None = None
    provider: str
    # False when our own fingerprint comparison disagrees with the search provider.
    confirmed: bool = True
    first_seen: str | None = None
    stock: bool = False
    name: str | None = None
    relation: NameRelation = "unclear"


class Metadata(BaseModel):
    format: str
    width: int
    height: int
    phash: str
    camera: str | None = None
    software: str | None = None
    taken_at: str | None = None
    # Only whether a location is embedded. The coordinates are never read out.
    has_location: bool = False
    # Text left in the file by an image generator, e.g. "Stable Diffusion".
    generator: str | None = None


class CheckStatus(BaseModel):
    status: Status
    detail: str | None = None


class AiCheck(CheckStatus):
    score: float | None = None  # 0-1 probability the image is AI-generated


class ReverseCheck(CheckStatus):
    providers: list[str] = Field(default_factory=list)
    total_found: int = 0


class PhotoReport(BaseModel):
    filename: str
    metadata: Metadata
    ai: AiCheck
    reverse: ReverseCheck
    matches: list[PhotoMatch] = Field(default_factory=list)
