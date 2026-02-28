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
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from database import init_db, upsert_jobs, log_scrape, search_jobs, get_stats, get_job, cleanup_expired_jobs
from scrapers import NATOScraper, UNJobsScraper, JobsIOScraper
from scheduler import start_scheduler, stop_scheduler

# ─── Logging ─────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("app")

# ─── Scrapers registry ──────────────────────────────────────────────────────
# Add new scrapers here — they'll automatically run on schedule
SCRAPERS = [
    NATOScraper(),
    UNJobsScraper(),
    JobsIOScraper(),
]


# ─── Scrape orchestration ───────────────────────────────────────────────────
async def run_all_scrapers():
    """Run every registered scraper and store results."""
    logger.info("Starting scrape of all sources...")
    for scraper in SCRAPERS:
        try:
            logger.info(f"Scraping {scraper.name}...")
            jobs = await scraper.scrape()
            count = upsert_jobs(jobs)
            log_scrape(scraper.name, count, "success")
            logger.info(f"  → {scraper.name}: {count} jobs stored")
        except Exception as e:
            logger.error(f"  → {scraper.name} FAILED: {e}")
            log_scrape(scraper.name, 0, "error", str(e))
    logger.info("Scrape complete.")


# ─── App lifecycle ───────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    init_db()
    logger.info("Database initialized")

    # Run initial scrape in background (don't block server startup)
    asyncio.create_task(run_all_scrapers())

    # Run initial cleanup of expired jobs
    cleanup_expired_jobs()

    # Start weekly scraper + daily cleanup scheduler
    start_scheduler(run_all_scrapers, cleanup_fn=cleanup_expired_jobs)

    yield

    # Shutdown
    stop_scheduler()


# ─── FastAPI app ─────────────────────────────────────────────────────────────
app = FastAPI(
    title="Job Aggregator",
    description="Aggregates jobs from UNjobs.org and NATO Taleo",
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
    source: str = Query("", description="Filter by source: nato, unjobs, jobsio"),
    location: str = Query("", description="Filter by location"),
    grade: str = Query("", description="Filter by grade"),
    page: int = Query(1, ge=1, description="Page number"),
    per_page: int = Query(20, ge=1, le=200, description="Results per page"),
):
    """Search and filter jobs."""
    results = search_jobs(
        query=q,
        source=source,
        location=location,
        grade=grade,
        page=page,
        per_page=per_page,
    )
    return JSONResponse(content=results)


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


# ─── Main ────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=8000)
