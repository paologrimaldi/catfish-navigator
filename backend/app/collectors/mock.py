"""Offline fixtures so the whole flow can be tried with no API keys.

The fixtures are built from whatever the user typed, so any input produces a
plausible-looking (but entirely fictional) result set that exercises scoring,
contradictions and red flags.
"""

from datetime import date, timedelta

from ..fetcher import PoliteFetcher
from ..subject import Subject
from .base import Collector, CollectedDoc, RawClaim


class MockCollector(Collector):
    name = "mock"

    async def collect(self, subject: Subject, fetcher: PoliteFetcher) -> list[CollectedDoc]:
        name = subject.names[0] if subject.names else "Sam Example"
        handle = (subject.candidate_usernames() or [name.lower().replace(" ", "")])[0]
        claimed_city = subject.claims.city or "Austin, TX"
        recent = (date.today() - timedelta(days=21)).isoformat()
        return [
            CollectedDoc(
                collector="github", kind="official_api", url=f"https://github.com/{handle}",
                title=f"GitHub: {handle}", match_hint=0.9, match_rationale="You supplied this handle as theirs.",
                claims=[
                    RawClaim("name", name), RawClaim("alias", handle),
                    RawClaim("location_city", "Denver, CO"),
                    RawClaim("account_created", recent),
                    RawClaim("social_profile", f"https://github.com/{handle}"),
                ],
            ),
            CollectedDoc(
                collector="bluesky", kind="official_api", url=f"https://bsky.app/profile/{handle}.bsky.social",
                title=f"Bluesky: {handle}",
                claims=[
                    RawClaim("name", name), RawClaim("alias", f"{handle}.bsky.social"),
                    RawClaim("bio", "Coffee, climbing and code. Living in Denver."),
                    RawClaim("account_created", recent),
                ],
            ),
            CollectedDoc(
                collector="web_search", kind="web_page", url="https://example.org/team",
                title="Our team | Example Clinic",
                text=f"{name} is a physiotherapist at Example Clinic in {claimed_city}. "
                     f"{name} joined in 2019 and studied at State University.",
            ),
            CollectedDoc(
                collector="profile_presence", kind="profile_presence", url=f"https://medium.com/@{handle}",
                title=f"medium: {handle}",
                claims=[RawClaim("social_profile", f"https://medium.com/@{handle}", 0.9, "public profile page")],
            ),
        ]
