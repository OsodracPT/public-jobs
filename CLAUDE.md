# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Job aggregator that scrapes NATO Taleo, UNjobs.org, EuroBrussels, EMSA (European Maritime Safety Agency), INTERPOL and Impactpool, stores results in SQLite, and serves them via a FastAPI web UI with search, filtering, and pagination.

## Running the App

```bash
pip install -r requirements.txt
python app.py
# Server starts on http://0.0.0.0:8000
# Scrapers run automatically on startup and weekly (Monday 06:00 UTC)
```

No tests, linter, or build step configured.

## Architecture

**Backend:** `app.py` → FastAPI server with lifespan-managed startup scraping. Registers scrapers in a `SCRAPERS` list and runs them all via `run_all_scrapers()`.

**Database:** `database.py` → SQLite with WAL mode. Single `jobs` table keyed on `url` (UNIQUE). `upsert_jobs()` does INSERT OR REPLACE. Schema migrations use `ALTER TABLE ... ADD COLUMN` wrapped in try/except for idempotency.

**Scrapers:** All scrapers subclass `BaseScraper` (in `scrapers/base.py`) which requires a `name` property and `async scrape() -> list[dict]`. Job dicts must have `title`, `url`, `source`; optional fields: `organization`, `location`, `description`, `date_posted`, `category`, `grade`, `deadline`, `salary`.

**Scraping patterns:** All scrapers are two-phase: collect stubs from listing/RSS pages (Phase 1), then fetch individual detail pages for enrichment (Phase 2) with rate-limiting delays. Small sources are scraped broadly; the high-volume UNjobs and Impactpool keep only IT titles (`scrapers/keywords.py`); relevance comes from Claude scoring in `analyzer.py` against the profile in `digest_config.py`.

**Scheduler:** `scheduler.py` → APScheduler cron trigger, calls `run_all_scrapers`.

**Frontend:** `templates/index.html` (Tailwind CSS) + `static/app.js` (vanilla JS). No build step — served directly by FastAPI's StaticFiles and Jinja2Templates.

## Adding a New Scraper

1. Create `scrapers/newscraper.py` with a class extending `BaseScraper`
2. Set `name = "source_id"` and implement `async scrape() -> list[dict]`
3. Export from `scrapers/__init__.py`
4. Add instance to `SCRAPERS` list in `app.py` (list order = duplicate priority: employer sites before aggregators)
5. Add source badge CSS class (`.badge-<name>`) and a filter pill button in `index.html`, and labels in the `SOURCES` map in `app.js`

## API Endpoints

- `GET /api/jobs?q=&source=&location=&page=&per_page=` — paginated search
- `GET /api/jobs/{id}` — single job detail
- `GET /api/stats` — source counts, last scrape times, location list
- `POST /api/scrape` — trigger manual re-scrape

## Scraper-Specific Details

**NATO** (`scrapers/nato.py`): RSS feeds configured in `NATO_RSS_FEEDS` with job field and location filters as URL params. Detail pages use Taleo's hidden `input#initialHistory` field — a `!|!` delimited string containing salary, grade, deadline, location, org, and URL-encoded HTML description (split at `!*!`).

**UNjobs** (`scrapers/unjobs.py`): Listing entries are `div.job` with `a.jtitle`, org text line, and `<time datetime>` (last update). Pages are newest-first (~150 jobs/day); the scraper walks `?page=N` until entries are older than `MAX_AGE_DAYS` (site serves at most 40 pages), keeping only titles that pass `keywords.is_it_title`. Detail pages have descriptions in `div.fp-snippet`. Uses browser-like headers to avoid bot detection.

**EuroBrussels** (`scrapers/eurobrussels.py`): `/job_search` only shows the latest jobs; each `/job_search/category/<value>` page lists all jobs in that category (values from `input[name="category[]"]`). Cards are `ul.searchList > li`; full text in `div.jobDisplay` on `/job_display/<id>`. Deadlines have no year ("25 November") and are converted to the next such date.

**EMSA** (`scrapers/emsa.py`): RSS at `recruitment.emsa.europa.eu/Vacancies/RssFeedVacancies1.aspx`; notice pages are ASP.NET with fields in `#ctl00_cphMain_VacNotice_Lab*` / `Pnl*` elements.

**INTERPOL** (`scrapers/interpol.py`): SAP SuccessFactors site `209400.jobs2web.com`. `/search/?startrow=N` gives `tr.data-row` rows (25/page); job pages have `span.jobdescription`, `itemprop=datePosted`, and a "Deadline for applications: <date>" line. Don't use the RSS: `/services/` is disallowed in robots.txt.

**Impactpool** (`scrapers/impactpool.py`): `/search?page=N&per_page=100`, newest first, empty page = end. Cards `div.job > a[href^="/jobs/"]` with `h3` title and three `div[type=bodyEmphasis]` lines (org, location, grade). Only titles matching `IT_TITLE`/`IT_KEYWORDS` (~9%) are kept; their job pages give the description (`div.main-content`) and the "Application deadline: <Month D, YYYY>" line. Public, no login.

## Relevance profile

The profile Claude scores jobs against is personal and stays out of git: `USER_PROFILE` env var, else `profile.txt` (gitignored, mode 600). `digest_config.py` holds only a placeholder template.

## Duplicates

`database.mark_duplicates()` runs after every scrape, before scoring, and recomputes `jobs.duplicate_of` from scratch. Same org acronym (text before " - ") + shorter title is a word-prefix of the longer; any leftover suffix must contain the shorter row's location or be a parenthesized grade like "(AD6)". One-to-one per source pair. Rows with `duplicate_of` set are excluded from `search_jobs`, `get_stats`, `fetch_unscored_jobs` and the digest.

## Key Conventions

- Async HTTP via `httpx.AsyncClient` with explicit User-Agent headers
- Rate limiting via `asyncio.sleep()` between scraper requests
- Database path: `jobs.db` in project root
- Design colors: ink (#0a0f1a), paper (#f4f1ec), accent (#1d4ed8)
