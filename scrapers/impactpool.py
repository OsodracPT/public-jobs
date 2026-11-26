"""
impactpool.py — Impactpool.org scraper (international organisations, EU bodies, IFIs, NGOs).

Impactpool lists ~3,500 open posts and replaced Jobs-IO.de as the German
Federal Foreign Office's international job pool ("Deutscher Talentpool").
Search and job pages are public; no account is needed.

Scraping approach:
  - GET /search?page=N&per_page=100 (newest first) until a page comes back empty
  - Cards are div.job > a[href="/jobs/<id>"] with h3 title and three
    div[type=bodyEmphasis] lines: organization, location, grade
  - Keep only IT titles (keywords.is_it_title, ~10% of posts): the rest
    (health, finance, admin, programme...) would only be scored low, and fetching
    ~3,500 detail pages a week is too many requests
  - Fetch each kept job's page for the description (div.main-content, after
    "Description & Requirements" when present) and "Application deadline"
  - Many posts are also on UNjobs; those are flagged by database.mark_duplicates()
    and not scored
"""

import asyncio
import logging
import re
from datetime import datetime

import httpx
from bs4 import BeautifulSoup

from .base import BaseScraper
from .keywords import is_it_title

logger = logging.getLogger(__name__)

# ─── Configuration ───────────────────────────────────────────────────────────
IMPACTPOOL_BASE = "https://www.impactpool.org"
PER_PAGE = 100
MAX_PAGES = 60
REQUEST_DELAY = 1.0

def _deadline_iso(html: str) -> str:
    """Impactpool's own 'Application deadline: October 26, 2026' line → '2026-10-26'."""
    m = re.search(r"Application deadline:\s*(\w+ \d{1,2}, \d{4})", html)
    if not m:
        return ""
    try:
        return datetime.strptime(m.group(1), "%B %d, %Y").strftime("%Y-%m-%d")
    except ValueError:
        return m.group(1)


class ImpactpoolScraper(BaseScraper):
    name = "impactpool"

    async def scrape(self) -> list[dict]:
        jobs = {}
        seen = 0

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
                    self.listing_complete = False
                    logger.warning(f"Impactpool page {page} failed: {e}")
                    continue
                page_jobs = self._parse_results(resp.text)
                if not page_jobs:
                    break
                seen += len(page_jobs)
                for job in page_jobs:
                    if is_it_title(job["title"]):
                        jobs.setdefault(job["url"], job)
                if page % 10 == 0:
                    logger.info(f"Impactpool page {page} → {len(jobs)}/{seen} kept so far")
                await asyncio.sleep(REQUEST_DELAY)
            else:
                # Hit MAX_PAGES before the empty page that marks the end
                self.listing_complete = False
                logger.warning(f"Impactpool stopped at MAX_PAGES={MAX_PAGES} before the last page")

            for job in jobs.values():
                await asyncio.sleep(REQUEST_DELAY)
                try:
                    resp = await client.get(job["url"])
                    resp.raise_for_status()
                    job.update(self._parse_detail(resp.text))
                except Exception as e:
                    logger.warning(f"Impactpool detail failed {job['url']}: {e}")

        logger.info(f"Impactpool total unique jobs: {len(jobs)} kept of {seen} listed")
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

    def _parse_detail(self, html: str) -> dict:
        out = {"deadline": _deadline_iso(html)}
        main = BeautifulSoup(html, "lxml").select_one("div.main-content")
        if not main:
            return out
        text = main.get_text("\n", strip=True)
        text = text.split("Description & Requirements", 1)[-1]
        text = text.split("At Impactpool we do our best", 1)[0]
        out["description"] = text.strip()[:6000]
        return out
