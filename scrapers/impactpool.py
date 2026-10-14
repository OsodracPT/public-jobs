"""
impactpool.py — Impactpool.org scraper (international organisations, EU bodies, IFIs, NGOs).

Impactpool lists ~3,500 open posts and replaced Jobs-IO.de as the German
Federal Foreign Office's international job pool ("Deutscher Talentpool").
Search and job pages are public; no account is needed.

Scraping approach:
  - GET /search?page=N&per_page=100 (newest first) until a page comes back empty
  - Cards are div.job > a[href="/jobs/<id>"] with h3 title and three
    div[type=bodyEmphasis] lines: organization, location, grade
  - Listing only: detail pages for ~3,500 jobs a week are too many requests,
    and title/org/location/grade are enough for scoring. Many posts are also on
    UNjobs; those are flagged by database.mark_duplicates() and not scored.
"""

import asyncio
import logging

import httpx
from bs4 import BeautifulSoup

from .base import BaseScraper

logger = logging.getLogger(__name__)

# ─── Configuration ───────────────────────────────────────────────────────────
IMPACTPOOL_BASE = "https://www.impactpool.org"
PER_PAGE = 100
MAX_PAGES = 60
REQUEST_DELAY = 1.0


class ImpactpoolScraper(BaseScraper):
    name = "impactpool"

    async def scrape(self) -> list[dict]:
        jobs = {}

        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
                "Accept-Language": "en-US,en;q=0.5",
            },
        ) as client:
            for page in range(1, MAX_PAGES + 1):
                try:
                    resp = await client.get(
                        f"{IMPACTPOOL_BASE}/search", params={"page": page, "per_page": PER_PAGE}
                    )
                    resp.raise_for_status()
                except Exception as e:
                    logger.warning(f"Impactpool page {page} failed: {e}")
                    continue
                page_jobs = self._parse_results(resp.text)
                if not page_jobs:
                    break
                for job in page_jobs:
                    jobs.setdefault(job["url"], job)
                if page % 10 == 0:
                    logger.info(f"Impactpool page {page} → {len(jobs)} jobs so far")
                await asyncio.sleep(REQUEST_DELAY)

        logger.info(f"Impactpool total unique jobs: {len(jobs)}")
        return list(jobs.values())

    def _parse_results(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "lxml")
        items = []
        for card in soup.select('div.job > a[href^="/jobs/"]'):
            title_el = card.select_one("h3")
            if not title_el:
                continue
            lines = [d.get_text(" ", strip=True) for d in card.select("div[type=bodyEmphasis]")]
            org, location, grade = (lines + ["", "", ""])[:3]
            items.append({
                "title": title_el.get_text(strip=True),
                "organization": org,
                "location": location.replace(" | ", ", "),
                "url": f"{IMPACTPOOL_BASE}{card['href']}",
                "description": "",
                "source": "impactpool",
                "date_posted": "",
                "category": "",
                "grade": grade,
                "deadline": "",
            })
        return items
