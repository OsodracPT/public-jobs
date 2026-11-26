"""
app.py — FastAPI server for the Job Aggregator.

Run with:
    python app.py

Starts the web server on http://localhost:8000, initializes the database,
runs an initial scrape, and schedules weekly updates.
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from database import (init_db, upsert_jobs, log_scrape, search_jobs, get_stats, get_job,
                      cleanup_expired_jobs, mark_duplicates, prune_unseen_jobs)
from scrapers import (NATOScraper, UNJobsScraper, EuroBrusselsScraper, EMSAScraper,
                      InterpolScraper, ImpactpoolScraper)
from scheduler import start_scheduler, stop_scheduler
from analyzer import build_digest, format_digest_message, score_unscored_jobs

# ─── Logging ─────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("app")

# ─── Scrapers registry ──────────────────────────────────────────────────────
# Add new scrapers here — they'll automatically run on schedule.
# Order is also duplicate priority (see mark_duplicates): when the same post is
# on several sources, the earliest source's row is kept. Employers' own sites
# first, then aggregators, Impactpool (IT-keyword titles only) last.
SCRAPERS = [
    NATOScraper(),
    EMSAScraper(),
    InterpolScraper(),
    EuroBrusselsScraper(),
    UNJobsScraper(),
    ImpactpoolScraper(),
]


# ─── Scrape orchestration ───────────────────────────────────────────────────
async def run_all_scrapers():
    """Run every registered scraper and store results."""
    logger.info("Starting scrape of all sources...")
    for scraper in SCRAPERS:
        try:
            logger.info(f"Scraping {scraper.name}...")
            # SQLite datetime('now') format, so it compares with updated_at
            started = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            scraper.listing_complete = True
            jobs = await scraper.scrape()
            count = upsert_jobs(jobs)
            log_scrape(scraper.name, count, "success")
            logger.info(f"  → {scraper.name}: {count} jobs stored")
            # Posts gone from a complete listing have closed. An empty result
            # more likely means the site layout changed, so keep the rows.
            if scraper.full_listing and scraper.listing_complete and count:
                pruned = prune_unseen_jobs(scraper.name, started)
                if pruned:
                    logger.info(f"  → {scraper.name}: pruned {pruned} posts no longer listed")
            elif scraper.full_listing:
                logger.warning(f"  → {scraper.name}: incomplete listing, not pruning")
        except Exception as e:
            logger.error(f"  → {scraper.name} FAILED: {e}")
            log_scrape(scraper.name, 0, "error", str(e))
    logger.info("Scrape complete.")

    # Hide the same post seen on several sources before scoring, so each is scored once.
    try:
        mark_duplicates([s.name for s in SCRAPERS])
    except Exception as e:
        logger.error(f"Duplicate marking failed: {e}")

    # Score newly scraped (unscored) jobs via claude CLI so the WebUI relevance
    # ranking stays current. Errors here must not break the scrape pipeline.
    try:
        result = await score_unscored_jobs()
        logger.info(f"Auto-score after scrape: {result}")
    except Exception as e:
        logger.warning(f"Auto-score after scrape failed: {e}")


# ─── App lifecycle ───────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    init_db()
    logger.info("Database initialized")

    # Run initial scrape in background (don't block server startup)
    _bg = asyncio.create_task(run_all_scrapers())
    _bg.add_done_callback(
        lambda t: t.exception() and logger.error(f"Startup scrape task crashed: {t.exception()}")
    )

    # Run initial cleanup of expired jobs
    cleanup_expired_jobs()

    # Start weekly scraper + daily cleanup. The weekly digest is delivered by the
    # jobs-digest Nostr bot (cron → ~/jobs-digest-bot/bot.mjs send → /api/digest/preview → NIP-17 DM).
    start_scheduler(run_all_scrapers, cleanup_fn=cleanup_expired_jobs)

    yield

    # Shutdown
    stop_scheduler()


# ─── FastAPI app ─────────────────────────────────────────────────────────────
app = FastAPI(
    title="Job Aggregator",
    description="Aggregates jobs from NATO Taleo, UNjobs.org, EuroBrussels, EMSA, INTERPOL and Impactpool",
    lifespan=lifespan,
)

# Serve static files (JS, CSS, images)
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# Load HTML template
TEMPLATE_PATH = Path(__file__).parent / "templates" / "index.html"


# ─── Routes ──────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def index():
    """Serve the main web interface."""
    html = TEMPLATE_PATH.read_text()
    return HTMLResponse(content=html)


@app.get("/api/jobs")
async def api_jobs(
    q: str = Query("", description="Search query"),
    source: str = Query("", description="Filter by source: nato, unjobs, eurobrussels, emsa, interpol, impactpool"),
    location: str = Query("", description="Filter by location"),
    grade: str = Query("", description="Filter by grade"),
    page: int = Query(1, ge=1, description="Page number"),
    per_page: int = Query(20, ge=1, le=200, description="Results per page"),
    sort: str = Query("newest", description="Sort order: 'newest' or 'relevance'"),
    min_score: int = Query(0, ge=0, le=10, description="Minimum relevance score"),
):
    """Search and filter jobs."""
    results = search_jobs(
        query=q,
        source=source,
        location=location,
        grade=grade,
        page=page,
        per_page=per_page,
        sort=sort,
        min_score=min_score,
    )
    return JSONResponse(content=results)


@app.post("/api/score")
async def api_score():
    """Trigger relevance scoring for all jobs that don't yet have a score."""
    asyncio.create_task(score_unscored_jobs())
    return JSONResponse(content={"status": "started", "message": "Scoring running in background"})


@app.get("/api/jobs/{job_id}")
async def api_job(job_id: int):
    """Get a single job by ID."""
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JSONResponse(content=job)


@app.get("/api/stats")
async def api_stats():
    """Get source counts, last scrape times, available locations."""
    return JSONResponse(content=get_stats())


@app.post("/api/scrape")
async def api_scrape():
    """Trigger a manual re-scrape of all sources."""
    asyncio.create_task(run_all_scrapers())
    return JSONResponse(content={"status": "started", "message": "Scrape running in background"})


@app.get("/api/digest/preview")
async def api_digest_preview():
    """Build the digest (score recent jobs) but don't send. Returns the rendered DM."""
    digest = await build_digest()
    return JSONResponse(content={
        "window_days": digest["window_days"],
        "total_recent": digest["total_recent"],
        "scored": digest["scored"],
        "top": digest["top"],
        "message": format_digest_message(digest),
    })


# ─── Main ────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=8069)
