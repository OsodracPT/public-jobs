# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Job aggregator that scrapes NATO Taleo, UNjobs.org, and Jobs-IO.de (German Federal Foreign Office international job portal), stores results in SQLite, and serves them via a FastAPI web UI with search, filtering, and pagination.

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

**Scraping patterns:** NATO and UNjobs use two-phase scraping: collect stubs from listing/RSS pages (Phase 1), then fetch individual detail pages for enrichment (Phase 2) with rate-limiting delays. JobsIO uses keyword-based POST searches and parses results in a single phase.

**Scheduler:** `scheduler.py` → APScheduler cron trigger, calls `run_all_scrapers`.

**Frontend:** `templates/index.html` (Tailwind CSS) + `static/app.js` (vanilla JS). No build step — served directly by FastAPI's StaticFiles and Jinja2Templates.

## Adding a New Scraper

1. Create `scrapers/newscraper.py` with a class extending `BaseScraper`
2. Set `name = "source_id"` and implement `async scrape() -> list[dict]`
3. Export from `scrapers/__init__.py`
4. Add instance to `SCRAPERS` list in `app.py`
5. Add source badge CSS class (`.badge-<name>`) in `index.html`, badge rendering in `app.js` (`renderJobCard`, `renderJobDetail`, `renderStats`), source name in `sourceNames` map, and a filter pill button in `index.html`

## API Endpoints

- `GET /api/jobs?q=&source=&location=&page=&per_page=` — paginated search
- `GET /api/jobs/{id}` — single job detail
- `GET /api/stats` — source counts, last scrape times, location list
- `POST /api/scrape` — trigger manual re-scrape

## Scraper-Specific Details

**NATO** (`scrapers/nato.py`): RSS feeds configured in `NATO_RSS_FEEDS` with job field and location filters as URL params. Detail pages use Taleo's hidden `input#initialHistory` field — a `!|!` delimited string containing salary, grade, deadline, location, org, and URL-encoded HTML description (split at `!*!`).

**UNjobs** (`scrapers/unjobs.py`): Listing pages use `<a class="jtitle" href="https://unjobs.org/vacancies/...">` links. Detail pages have descriptions in `div.fp-snippet`. Uses browser-like headers to avoid bot detection.

**JobsIO** (`scrapers/jobsio.py`): POSTs to `https://jobs-io.de/joboffers/advanced.html` with sysadmin/cybersecurity keywords. Results are `<li class="selected">` elements with title in `span.text`, org in `span.orgName`, deadline in `span[id^="deadline_"]`, grade in `span.salary`, and external links via `a[title*="Stellenangebot im Original"]`.

## Key Conventions

- Async HTTP via `httpx.AsyncClient` with explicit User-Agent headers
- Rate limiting via `asyncio.sleep()` between scraper requests
- Database path: `jobs.db` in project root
- Design colors: ink (#0a0f1a), paper (#f4f1ec), accent (#1d4ed8)
