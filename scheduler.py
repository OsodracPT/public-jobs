"""
scheduler.py — Background job scheduler.

Runs scraper tasks on a weekly schedule using APScheduler.
All cron triggers run in the Europe/Brussels timezone (CET/CEST).
"""

import logging
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger(__name__)

TZ = "Europe/Brussels"

scheduler = AsyncIOScheduler(timezone=TZ)


def start_scheduler(scrape_fn, cleanup_fn=None):
    """
    Start the background scheduler.

    Args:
        scrape_fn: Async function that runs all scrapers (Mon 06:00 Brussels).
        cleanup_fn: Optional sync function to clean expired jobs (daily 02:00 Brussels).
    """
    scheduler.add_job(
        scrape_fn,
        trigger=CronTrigger(day_of_week="mon", hour=6, minute=0, timezone=TZ),
        id="weekly_scrape",
        name="Weekly job scrape",
        replace_existing=True,
        misfire_grace_time=3600,
    )

    if cleanup_fn:
        scheduler.add_job(
            cleanup_fn,
            trigger=CronTrigger(hour=2, minute=0, timezone=TZ),
            id="daily_cleanup",
            name="Daily expired job cleanup",
            replace_existing=True,
            misfire_grace_time=3600,
        )

    scheduler.start()
    logger.info(f"Scheduler started — scrape: Mon 06:00, cleanup: daily 02:00 {TZ}")


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown()
        logger.info("Scheduler stopped")
