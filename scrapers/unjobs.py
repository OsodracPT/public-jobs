"""
unjobs.py — UNjobs.org HTML scraper.

UNjobs.org is server-rendered, so we can parse it with BeautifulSoup.
Listing pages are ordered by last update, newest first (~150 jobs/day).

The site structure (as of 2026):
  - Main listings: https://unjobs.org/
  - Paginated:     https://unjobs.org/?page=2   (25 jobs/page, site stops at page 40)
  - Listing entry: <div class="job"><a class="jtitle" href=".../vacancies/N">Title</a>
                   <br>ORG - Full name<br>Updated: <time datetime="...Z">
  - Detail page:   https://unjobs.org/vacancies/1234567890

Pages are walked until entries are older than MAX_AGE_DAYS, so a weekly
scrape covers the whole week instead of only the newest few pages. Only IT
titles (keywords.is_it_title) are kept and have their detail pages fetched.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
from bs4 import BeautifulSoup

from .base import BaseScraper
from .keywords import is_it_title

logger = logging.getLogger(__name__)

# ─── Configuration ───────────────────────────────────────────────────────────
UNJOBS_BASE = "https://unjobs.org"
MAX_AGE_DAYS = 7     # Walk listing pages back this far (matches the weekly scrape)
MAX_PAGES = 40       # UNjobs does not serve pages beyond 40
REQUEST_DELAY = 1.0  # Seconds between listing page requests
DETAIL_DELAY = 0.5   # Seconds between detail page requests


class UNJobsScraper(BaseScraper):
    name = "unjobs"
    full_listing = False  # walks only the last MAX_AGE_DAYS of listing pages

    def __init__(self, max_age_days: int = MAX_AGE_DAYS):
        self.max_age_days = max_age_days

    async def scrape(self) -> list[dict]:
        jobs = {}
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.max_age_days)

        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.5",
            }
        ) as client:
            # Phase 1: collect job stubs from listing pages until past the cutoff
            for page_num in range(1, MAX_PAGES + 1):
                try:
                    url = f"{UNJOBS_BASE}/" if page_num == 1 else f"{UNJOBS_BASE}/?page={page_num}"
                    resp = await client.get(url)
                    resp.raise_for_status()
                    page_jobs = self._parse_listing_page(resp.text)
                except Exception as e:
                    self.listing_complete = False
                    logger.warning(f"UNjobs page {page_num} failed: {e}")
                    continue
                if not page_jobs:
                    break
                fresh = [(job, updated) for job, updated in page_jobs if updated is None or updated >= cutoff]
                kept = [job for job, _ in fresh if is_it_title(job["title"])]
                for job in kept:
                    jobs.setdefault(job["url"], job)
                logger.info(f"UNjobs page {page_num} → {len(page_jobs)} items "
                            f"({len(fresh)} within {self.max_age_days}d, {len(kept)} IT titles)")
                if len(fresh) < len(page_jobs):
                    break
                await asyncio.sleep(REQUEST_DELAY)

            # Phase 2: fetch each detail page to get the full description
            job_list = list(jobs.values())
            logger.info(f"UNjobs fetching descriptions for {len(job_list)} jobs...")
            for i, job in enumerate(job_list):
                try:
                    resp = await client.get(job["url"])
                    resp.raise_for_status()
                    job["description"] = self._parse_description(resp.text)
                    await asyncio.sleep(DETAIL_DELAY)
                except Exception as e:
                    logger.warning(f"UNjobs detail failed {job['url']}: {e}")
                if (i + 1) % 100 == 0:
                    logger.info(f"UNjobs descriptions: {i + 1}/{len(job_list)}")

        logger.info(f"UNjobs total unique jobs: {len(jobs)}")
        return list(jobs.values())

    def _parse_description(self, html: str) -> str:
        """Extract the job description text from a UNjobs vacancy detail page."""
        soup = BeautifulSoup(html, "lxml")

        # Strip noise elements before extracting text
        for tag in soup(["nav", "header", "footer", "aside", "script", "style"]):
            tag.decompose()

        # Try selectors from most to least specific
        # UNjobs uses div.fp-snippet for vacancy description content
        for selector in [
            "div.fp-snippet",
            "div.jobinfo", "#jobinfo",
            "div.job-info", "#job-info",
            "div.job-description", "#job-description",
            "div.description", "#description",
            "div.vacancy-description",
            "div.vacancy-content",
            "article",
            "div.content", "#content",
            "main",
        ]:
            el = soup.select_one(selector)
            if el:
                text = el.get_text("\n", strip=True)
                if len(text) > 30:
                    return text[:3000]

        # Fallback: try to get meaningful text from the body
        body = soup.find("body")
        if body:
            text = body.get_text("\n", strip=True)
            if len(text) > 100:
                return text[:3000]

        return ""

    def _parse_listing_page(self, html: str) -> list[tuple[dict, datetime | None]]:
        """Parse a UNjobs listing page into (job dict, last-updated time) pairs."""
        soup = BeautifulSoup(html, "lxml")
        items = []

        for div in soup.select("div.job"):
            link = div.select_one("a.jtitle")
            if not link or not link.get("href"):
                continue
            title = link.get_text(strip=True)
            if len(title) < 5:
                continue

            # Organization is the text line right after the title link
            org = ""
            for node in link.next_siblings:
                text = node.get_text(strip=True) if hasattr(node, "get_text") else str(node).strip()
                if text and not text.startswith("Updated"):
                    org = text
                    break

            updated = None
            time_el = div.select_one("time[datetime]")
            if time_el:
                try:
                    updated = datetime.fromisoformat(time_el["datetime"].replace("Z", "+00:00"))
                except ValueError:
                    pass

            job = {
                "title": title,
                "organization": org,
                "location": "",
                "url": link["href"] if link["href"].startswith("http") else f"{UNJOBS_BASE}{link['href']}",
                "description": "",
                "source": "unjobs",
                "date_posted": updated.strftime("%Y-%m-%d") if updated else "",
                "category": "",
                "grade": "",
                "deadline": "",
            }
            items.append((job, updated))

        return items
