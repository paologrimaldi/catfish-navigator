# Catfish Navigator

Check whether someone you're talking to online is who they say they are.

You add what you know about them (names, aliases, social handles, profile links, photos, and what
they've told you about themselves). Catfish Navigator looks them up in public sources and builds a
profile where **every datapoint has a confidence score and the sources behind it**, then compares
it with their story and flags what doesn't add up.

![Case view](docs/screenshot-case.png)

## Guardrails

These are part of the design, not settings:

- **Purpose attestation.** Every check records who ran it, why, and the attestation they agreed to.
- **Audit log.** Case creation, every outbound request (including ones refused by robots.txt),
  runs and deletions are logged. The log outlives deleted cases.
- **Public sources only.** Official public APIs, or public pages that robots.txt allows. No cookies,
  no logins, nothing behind a sign-in wall.
- **No face search of arbitrary people.** Photo checks (Milestone 2) look for where *the photo you
  were sent* already appears online. There is no face-matching search.
- **Sensitive data never enters a profile.** Only an allowlist of fields can become datapoints
  (name, alias, city, employer, job title, school, age range, website, social profile, account
  creation date, public bio). Phone numbers, emails, street addresses, family, health and finances
  are filtered out, and excerpts are scrubbed.
- **Retention.** Checks auto-delete after 30 days (configurable) and can be deleted any time.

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
accounts, and a thin footprint.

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
| `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` | Reading web pages: extracting facts and judging same-person likelihood |
| `BRAVE_SEARCH_API_KEY` | Web search on names and aliases |
| `GITHUB_TOKEN` (optional) | Higher GitHub API rate limits |

Without an LLM key, web pages only contribute a name match. Without a search key, web search is
skipped; platform lookups and profile checks still run.

## Sources (Milestone 1)

| Collector | What it does |
| --- | --- |
| `platform_apis` | Public profile APIs: GitHub, GitLab, Bluesky, Hacker News, DEV, Keybase (including Keybase's verified account proofs) |
| `profile_presence` | Checks whether a username has a public profile page on ~20 sites (`backend/app/data/sites.json`), robots.txt permitting |
| `supplied_profiles` | Reads the public profile links you gave |
| `web_search` | Brave Search on names/aliases, then reads the result pages |

Add a source by writing a `Collector` in `backend/app/collectors/` and registering it in
`pipeline.default_collectors()`.

## API

| Method | Path | |
| --- | --- | --- |
| `GET` | `/api/attestation` | Attestation text and purposes |
| `POST` | `/api/cases` | Create a check (requires `attest: true`) |
| `POST` | `/api/cases/{id}/photos` | Upload a photo |
| `POST` | `/api/cases/{id}/run` | Start or re-run |
| `GET` | `/api/cases/{id}` | Profile, sources, verdict |
| `GET` | `/api/cases/{id}/audit` | Audit trail |
| `DELETE` | `/api/cases/{id}` | Delete the check and its data |

## Roadmap

- **Milestone 2, photo checks:** reverse image search on supplied photos (TinEye / SerpAPI),
  EXIF, perceptual hashes, AI-generated face detection; "this photo appears under other names" flag.
- **Milestone 3, verdict and polish:** more official platform APIs, LLM-written verdict summary,
  PDF/JSON export, user accounts and auth.
