"""
eurobrussels.py — EuroBrussels.com scraper (EU affairs, EU institutions, IO jobs).

EuroBrussels is server-rendered. The whole site holds ~100 live jobs, so we take
all of them and let relevance scoring do the filtering.

Scraping approach:
  - Read the category checkboxes (input[name="category[]"]) on /job_search
  - GET /job_search/category/<value> for each (a category page lists all its jobs;
    the plain /job_search page only shows the latest few)
  - Parse <li> cards in ul.searchList, deduplicate by job id across categories
  - Fetch each /job_display/<id> page for the full description (div.jobDisplay);
    only "Top Job" cards carry a summary in the listing
"""

import asyncio
import logging
import re
from datetime import date, datetime

import httpx
from bs4 import BeautifulSoup

from .base import BaseScraper

logger = logging.getLogger(__name__)

# ─── Configuration ───────────────────────────────────────────────────────────
EUROBRUSSELS_BASE = "https://www.eurobrussels.com"
REQUEST_DELAY = 1.0


def _deadline_iso(text: str) -> str:
    """'25 November' (no year) → next such date as YYYY-MM-DD; unparseable text is kept."""
    try:
        d = datetime.strptime(text, "%d %B").date()
    except ValueError:
        return text
    today = date.today()
    d = d.replace(year=today.year)
    if d < today:
        d = d.replace(year=today.year + 1)
    return d.isoformat()


class EuroBrusselsScraper(BaseScraper):
    name = "eurobrussels"

    async def scrape(self) -> list[dict]:
        jobs = {}

        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.5",
            },
        ) as client:
            resp = await client.get(f"{EUROBRUSSELS_BASE}/job_search")
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")
            categories = sorted({
                i["value"] for i in soup.select('input[name="category[]"][value]')
            })
            if not categories:
                raise RuntimeError("no categories found on /job_search (layout changed?)")

            for category in categories:
                await asyncio.sleep(REQUEST_DELAY)
                try:
                    resp = await client.get(f"{EUROBRUSSELS_BASE}/job_search/category/{category}")
                    resp.raise_for_status()
                    page_jobs = self._parse_results(resp.text)
                    new = 0
                    for job in page_jobs:
                        if job["url"] not in jobs:
                            jobs[job["url"]] = job
                            new += 1
                    logger.info(f"EuroBrussels '{category}' → {len(page_jobs)} items ({new} new)")
                except Exception as e:
                    self.listing_complete = False
                    logger.warning(f"EuroBrussels category '{category}' failed: {e}")

            for job in jobs.values():
                await asyncio.sleep(REQUEST_DELAY)
                try:
                    resp = await client.get(job["url"])
                    resp.raise_for_status()
                    el = BeautifulSoup(resp.text, "lxml").select_one("div.jobDisplay")
                    if el:
                        job["description"] = el.get_text("\n", strip=True)[:3000]
                except Exception as e:
                    logger.warning(f"EuroBrussels detail failed {job['url']}: {e}")

        logger.info(f"EuroBrussels total unique jobs: {len(jobs)}")
        return list(jobs.values())

    def _parse_results(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "lxml")
        items = []
        for li in soup.select("ul.searchList > li"):
            try:
                job = self._parse_card(li)
                if job:
                    items.append(job)
            except Exception as e:
                logger.debug(f"EuroBrussels card parse error: {e}")
        return items

    def _parse_card(self, li) -> dict | None:
        link = li.select_one('h3 a[href*="/job_display/"]')
        if not link:
            return None
        title = link.get_text(strip=True)
        # Canonical URL is /job_display/<id>; the slug after it is cosmetic.
        m = re.search(r"/job_display/(\d+)", link["href"])
        if not title or not m:
            return None

        def text(selector: str) -> str:
            el = li.select_one(selector)
            return el.get_text(" ", strip=True) if el else ""

        tags = [t.get_text(strip=True) for t in li.select("span.bg-job-tag")]
        deadline = ""
        dm = re.search(r"Deadline\s+(.+)$", text("div.postedDate"))
        if dm:
            deadline = _deadline_iso(dm.group(1).strip())

        return {
            "title": title,
            "organization": text("div.companyName"),
            "location": text("div.location"),
            "url": f"{EUROBRUSSELS_BASE}/job_display/{m.group(1)}",
            "description": text("div.row p"),
            "source": "eurobrussels",
            "date_posted": "",
            "category": ", ".join(tags),
            "grade": "",
            "deadline": deadline,
        }
