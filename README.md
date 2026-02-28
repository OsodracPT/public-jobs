# Intl Job Radar

Job aggregator that scrapes **NATO Taleo**, **UNjobs.org**, and **Jobs-IO.de** (German Federal Foreign Office international job portal), stores results in SQLite, and serves them via a FastAPI web UI with search, filtering, and pagination.

## Architecture

```
public-jobs/
├── app.py                  # FastAPI server + routes
├── database.py             # SQLite setup & queries
├── scrapers/
│   ├── __init__.py
│   ├── base.py             # Abstract scraper interface
│   ├── nato.py             # NATO Taleo RSS feed parser
│   ├── unjobs.py           # UNjobs.org HTML scraper
│   └── jobsio.py           # Jobs-IO.de keyword search scraper
├── scheduler.py            # Weekly refresh scheduler (APScheduler)
├── static/
│   └── app.js              # Frontend JS (search, filters, rendering)
├── templates/
│   └── index.html          # Main HTML page (Tailwind CSS)
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── README.md
```

## Quick Start

### Run locally

```bash
pip install -r requirements.txt
python app.py
# Server starts at http://localhost:8000
```

### Run with Docker

```bash
docker compose up -d
# Server starts at http://localhost:8000
# Database is persisted in a Docker volume
```

To rebuild after code changes:

```bash
docker compose up -d --build
```

## Data Sources

| Source | Method | Notes |
|--------|--------|-------|
| NATO Taleo | RSS feeds + detail pages | Multiple feeds by job field and location. Two-phase: RSS stubs then detail page enrichment for salary, grade, deadline. |
| UNjobs.org | HTML scraping + detail pages | Server-rendered listing pages. Two-phase: listing links then individual vacancy pages for descriptions. |
| Jobs-IO.de | POST keyword search | German Federal Foreign Office portal. Single-phase: POST searches with sysadmin/cybersecurity keywords. |

## Scraping Schedule

- **On startup**: scrapes all sources immediately (non-blocking)
- **Weekly**: background scheduler re-scrapes every Monday at 06:00 UTC
- **Manual**: click the Refresh button in the UI or `POST /api/scrape`

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Main web interface |
| `/api/jobs` | GET | Search/filter jobs |
| `/api/jobs/{id}` | GET | Single job detail |
| `/api/stats` | GET | Source counts, last scrape times, locations, grades |
| `/api/scrape` | POST | Trigger a manual re-scrape |

### Query parameters for `/api/jobs`

| Param | Type | Description |
|-------|------|-------------|
| `q` | string | Full-text search across title, organization, description, location |
| `source` | string | Filter by source: `nato`, `unjobs`, `jobsio` |
| `location` | string | Filter by location (partial match) |
| `grade` | string | Filter by grade (partial match) |
| `page` | int | Page number (default: 1) |
| `per_page` | int | Results per page (default: 20, max: 200) |

## Adding a New Scraper

1. Create `scrapers/newscraper.py` with a class extending `BaseScraper`
2. Set `name = "source_id"` and implement `async scrape() -> list[dict]`
3. Export from `scrapers/__init__.py`
4. Add instance to `SCRAPERS` list in `app.py`
5. Add source badge CSS class (`.badge-<name>`) in `index.html`, badge rendering in `app.js`, source name in `sourceNames` map, and a filter pill button in `index.html`

Each job dict should contain:

```python
{
    "title": str,           # required
    "url": str,             # required, used as unique key
    "source": str,          # required, e.g. "nato", "unjobs", "jobsio"
    "organization": str,
    "location": str,
    "description": str,
    "date_posted": str,     # ISO format (YYYY-MM-DD)
    "category": str,
    "grade": str,
    "deadline": str,
    "salary": str,
}
```

## Configuration

| Setting | Location | Description |
|---------|----------|-------------|
| `NATO_RSS_FEEDS` | `scrapers/nato.py` | List of RSS feed URLs to pull from |
| `PAGES_TO_SCRAPE` | `scrapers/unjobs.py` | Number of UNjobs listing pages to scrape |
| `KEYWORDS` | `scrapers/jobsio.py` | Search keywords for Jobs-IO.de |
| `DB_PATH` | env var or `database.py` | SQLite database path (default: `./jobs.db`) |
| Scheduler | `scheduler.py` | Cron trigger for weekly scrapes |

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DB_PATH` | `./jobs.db` | Path to the SQLite database file |
