"""
interpol.py — INTERPOL careers scraper (SAP SuccessFactors "jobs2web" career site).

INTERPOL has only a few dozen open posts, so we take all of them and let
relevance scoring do the filtering. The site's RSS lives under /services/,
which robots.txt disallows, so we read the HTML search results instead.

Scraping approach:
  - Phase 1: GET /search/?startrow=N (25 rows/page, newest first), rows are
    tr.data-row with a.jobTitle-link and span.jobFacility (location)
  - Phase 2: fetch each job page for span.jobdescription, itemprop=datePosted
    and the "Deadline for applications: <date>" line
"""

import asyncio
import logging
import re
from datetime import datetime

import httpx
from bs4 import BeautifulSoup

from .base import BaseScraper

logger = logging.getLogger(__name__)

# ─── Configuration ───────────────────────────────────────────────────────────
INTERPOL_BASE = "https://209400.jobs2web.com"
PAGE_SIZE = 25
MAX_PAGES = 10
REQUEST_DELAY = 1.0


class InterpolScraper(BaseScraper):
    name = "interpol"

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
            for page in range(MAX_PAGES):
                resp = await client.get(
                    f"{INTERPOL_BASE}/search/",
                    params={"q": "", "sortColumn": "referencedate", "sortDirection": "desc",
                            "startrow": page * PAGE_SIZE},
                )
                resp.raise_for_status()
                rows = self._parse_results(resp.text)
                for job in rows:
                    jobs.setdefault(job["url"], job)
                logger.info(f"Interpol page {page + 1} → {len(rows)} items")
                if len(rows) < PAGE_SIZE:
                    break
                await asyncio.sleep(REQUEST_DELAY)

            for job in jobs.values():
                await asyncio.sleep(REQUEST_DELAY)
                try:
                    resp = await client.get(job["url"])
                    resp.raise_for_status()
                    job.update(self._parse_detail(resp.text))
                except Exception as e:
                    logger.warning(f"Interpol detail failed {job['url']}: {e}")

        logger.info(f"Interpol total unique jobs: {len(jobs)}")
        return list(jobs.values())

    def _parse_results(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "lxml")
        items = []
        for row in soup.select("tr.data-row"):
            link = row.select_one("a.jobTitle-link[href]")
            if not link:
                continue
            loc = row.select_one("td.colFacility span.jobFacility") or row.select_one("span.jobFacility")
            items.append({
                "title": link.get_text(strip=True),
                "organization": "INTERPOL",
                "location": loc.get_text(strip=True) if loc else "",
                "url": f"{INTERPOL_BASE}{link['href']}",
                "description": "",
                "source": "interpol",
                "date_posted": "",
                "category": "",
                "grade": "",
                "deadline": "",
            })
        return items

    def _parse_detail(self, html: str) -> dict:
        soup = BeautifulSoup(html, "lxml")
        out = {}

        desc_el = soup.select_one("span.jobdescription")
        description = desc_el.get_text("\n", strip=True) if desc_el else ""
        if description:
            out["description"] = description[:6000]

        posted = soup.select_one('[itemprop="datePosted"]')
        if posted and posted.get("content"):
            try:
                out["date_posted"] = datetime.strptime(
                    posted["content"], "%a %b %d %H:%M:%S %Z %Y"
                ).strftime("%Y-%m-%d")
            except ValueError:
                pass

        m = re.search(r"Deadline for applications?:\s*(\d{1,2} \w+ \d{4})", description)
        if m:
            try:
                out["deadline"] = datetime.strptime(m.group(1), "%d %B %Y").strftime("%Y-%m-%d")
            except ValueError:
                out["deadline"] = m.group(1)
        return out
