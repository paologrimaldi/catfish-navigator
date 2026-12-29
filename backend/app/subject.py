from pydantic import BaseModel, Field


class Handle(BaseModel):
    platform: str | None = None  # e.g. "github", "instagram"; None = unknown
    handle: str


class Claims(BaseModel):
    """What the person has told the user about themselves."""

    city: str | None = None
    employer: str | None = None
    job_title: str | None = None
    school: str | None = None
    age: int | None = None
    other: str | None = None


class Subject(BaseModel):
    names: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    handles: list[Handle] = Field(default_factory=list)
    profile_urls: list[str] = Field(default_factory=list)
    claims: Claims = Field(default_factory=Claims)

    def candidate_usernames(self) -> list[str]:
        seen: dict[str, None] = {}
        for h in self.handles:
            seen[h.handle.lstrip("@").strip()] = None
        for a in self.aliases:
            a = a.lstrip("@").strip()
            if a and " " not in a:
                seen[a] = None
        return [u for u in seen if u]
