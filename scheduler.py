"""
scheduler.py — Background job scheduler.

Runs scraper tasks on a weekly schedule using APScheduler.
"""

import logging
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger(__name__)

scheduler = AsyncIOScheduler()


def start_scheduler(scrape_fn):
    """
    Start the background scheduler.

    Args:
        scrape_fn: An async function that runs all scrapers.
                   Will be called on schedule.
    """
    # Run every Monday at 06:00 UTC
    scheduler.add_job(
        scrape_fn,
        trigger=CronTrigger(day_of_week="mon", hour=6, minute=0),
        id="weekly_scrape",
        name="Weekly job scrape",
        replace_existing=True,
    )

    scheduler.start()
    logger.info("Scheduler started — next scrape: Monday 06:00 UTC")


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown()
        logger.info("Scheduler stopped")
