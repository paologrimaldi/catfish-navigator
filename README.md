# Catfish Navigator

Check whether someone you're talking to online is who they say they are.

You add what you know about them (names, aliases, social handles, profile links, photos, and what
they've told you about themselves). Catfish Navigator looks them up in public sources and builds a
profile where **every datapoint has a confidence score and the sources behind it**, then compares
it with their story and flags what doesn't add up.

![Case view](docs/screenshot-case.png)

## Limits

- **Public sources only.** Official public APIs, or public pages that robots.txt allows. No cookies,
  no logins, nothing behind a sign-in wall.
- **No face search.** Photo checks look for where *the photo you were sent* already appears online.
  Nothing compares faces.
- **Some data never enters a profile.** Phone numbers, emails, street addresses, family, health and
  finances are filtered out, and excerpts are scrubbed.
- **One purpose field** at intake, and an audit log kept in the background
  (`GET /api/cases/{id}/audit`), which outlives deleted checks.
- **Retention.** Checks auto-delete after 30 days (configurable, swept hourly) and can be deleted any time.

The same limits apply to the written summary and to exports.

## Written verdict

Each finished check opens with a short summary: what doesn't fit, what does, and what couldn't be checked, with links
to the sources. It always ends with how sure the result is and why it isn't proof.

With an LLM key, the LLM words the summary from the scored findings only. Its draft is thrown away, and a version put
together by fixed rules is used, if it cites a source that isn't there, adds a number, leaves out the sources of a
serious finding, accuses anyone, or touches an excluded topic. Those checks catch common problems, not every possible
misreading, so the findings are always listed below it. Without a key, the rules' version is what you get.

## Exports

**PDF** to read or share, **JSON** for other tools. Both number every source and carry the caveat. PDFs draw Latin,
Greek, Cyrillic and Arabic text out of the box; Chinese, Japanese and Korean need the `fonts-wqy-zenhei` system
package, which the Docker image includes.

## Accounts

Sign up with an email and a password. Each account sees only its own checks. Emails aren't verified, because the app
sends no mail.

- **Upgrading:** the first account created takes over the checks made before accounts existed, so sign up straight
  after upgrading.
- **Forgotten password:** `python -m app.reset_password you@example.com` in `backend`. It also signs out every device.
- **On a public server:** set `COOKIE_SECURE=true` (needs https), and `ALLOW_SIGNUPS=false` once your people are in,
  since every check can use your paid keys.

## Photo checks

For each photo you add:

| Check | How | Needs |
| --- | --- | --- |
| Where the photo appears | TinEye, and Google Lens limited to exact matches. The pages are read to see whose name is on them | `TINEYE_API_KEY` or `SERPAPI_API_KEY` |
| AI-generated? | Sightengine's detector | `SIGHTENGINE_API_USER` and `_SECRET` |
| File details | Camera, date, editing software, markers left by image generators, whether a location is embedded (the coordinates are never read) | nothing, runs locally |
| Fingerprint | A perceptual hash that double-checks search results against your photo | nothing, runs locally |

- A photo found under a different person's name, on a stock site, or carrying a generator marker caps
  the score at 35. A detector's opinion alone caps it at 55, because detectors make mistakes.
- Pages showing the photo under **another** name never add facts to the profile. They are about
  someone else, often the person whose photo was taken.
- Photos are sent only to the services you set keys for, re-encoded with all metadata removed.
- A check that was skipped or failed is listed as such, never reported as "nothing found".

A good result means the story is consistent. It doesn't prove that the person you're talking to is
that person: someone can copy a real person's name *and* photo. A live video call settles that.

## How confidence works

Each source gets:

- a **reliability** by kind (official API 0.8, a profile you supplied 0.8, web page 0.6, search
  snippet 0.45, bare "profile exists" page 0.4), and
- a **match score**: how likely it is about the same person, not a namesake. A handle you supplied
  for that platform starts at 0.9; otherwise it comes from name/city/employer agreement, or from the
  LLM's judgement for web pages.

A datapoint's confidence is a noisy-OR over independent sources of
`reliability × match × extraction confidence`, counting each domain once. For one-value fields
(city, employer, school, job title, age range) competing values pull each other down. Sources under
20% match are ignored.

The verdict (0–100) rises with claims that check out and falls with contradictions, very new
accounts and photo problems. Finding little about someone doesn't lower the score: the verdict then
says there isn't enough public information to tell.

## Accuracy on people with a small footprint

`backend/evals/cases.json` holds 12 fictional people with few public traces and a known right answer:
8 honest (private people, namesakes, shared usernames, a changed surname) and 4 fakes (stolen photo,
stock photo, generated photo, false story). Each goes through the real pipeline, offline.

```bash
cd backend
python -m evals.run          # rules only, free
python -m evals.run --llm    # with the LLM set in .env
python -m evals.run --summaries   # also print each written summary
```

With rules only: 12 of 12 verdicts right, 0 of 8 honest people accused, 4 of 4 fakes caught, 14 of 18
true facts found, 0 of 14 facts about someone else let in. The scoring was corrected using these same
cases, so read this as a regression check and not as real-world accuracy. The tests run it too.

## Run it

### Quick start, no keys (mock data)

```bash
cp .env.example .env          # COLLECTOR_MODE=mock
docker compose up --build
# open http://localhost:3000
```

### Without Docker

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
COLLECTOR_MODE=mock uvicorn app.main:app --reload      # SQLite by default

cd ../frontend
npm install
npm run dev                                            # proxies /api to :8000
```

### Live mode

Set `COLLECTOR_MODE=live` and add keys to `.env`:

| Key | What it enables |
| --- | --- |
| `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` | Reading web pages: extracting facts and judging same-person likelihood, and wording the summary |
| `BRAVE_SEARCH_API_KEY` | Web search on names and aliases |
| `TINEYE_API_KEY` and/or `SERPAPI_API_KEY` | Reverse image search on supplied photos |
| `SIGHTENGINE_API_USER`, `SIGHTENGINE_API_SECRET` | AI-generated photo check |
| `GITHUB_TOKEN` (optional) | Higher GitHub API rate limits |

Without an LLM key, web pages only contribute a name match. Without a search key, web search is
skipped; platform lookups and profile checks still run.

## Sources

| Collector | What it does |
| --- | --- |
| `platform_apis` | Public profile APIs: GitHub, GitLab, Bluesky, Hacker News, DEV, Keybase (with its verified account proofs), Mastodon (any server, as `user@server`), Lichess, Chess.com |
| `profile_presence` | Checks whether a username has a public profile page on ~20 sites (`backend/app/data/sites.json`), robots.txt permitting |
| `supplied_profiles` | Reads the public profile links you gave |
| `name_directories` | Looks up the full name in ORCID (researchers) and Stack Overflow. A name alone scores low until the city, employer or school agrees |
| `web_search` | Brave web and news search on names and aliases combined with what they told you, plus professional and social sites. Reads up to 25 result pages; where a site doesn't allow that (LinkedIn, for example), only the search snippet is used |

Add a source by writing a `Collector` in `backend/app/collectors/` and registering it in
`pipeline.default_collectors()`.

## API

| Method | Path | |
| --- | --- | --- |
| `POST` | `/api/auth/signup`, `/login`, `/logout` | Account and session cookie. Everything under `/api/cases` needs it |
| `GET` | `/api/auth/me` | Who is signed in |
| `GET` | `/api/attestation` | Attestation text and purposes |
| `POST` | `/api/cases` | Create a check (needs `attest: true`; `purpose_note` is optional) |
| `POST` | `/api/cases/{id}/photos` | Upload a photo |
| `GET` | `/api/cases/{id}/photos/{photo_id}/preview` | Small copy of a photo |
| `POST` | `/api/cases/{id}/run` | Start or re-run |
| `GET` | `/api/cases/{id}` | Profile, sources, verdict |
| `GET` | `/api/cases/{id}/export.pdf`, `/export.json` | Download the report |
| `GET` | `/api/cases/{id}/audit` | Audit trail |
| `DELETE` | `/api/cases/{id}` | Delete the check and its data |

## Not built yet

- Reddit and YouTube profile lookups through their official APIs (both need keys).
