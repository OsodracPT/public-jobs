"""
jobsio.py — Jobs-IO.de scraper (German Federal Foreign Office job portal).

Jobs-IO.de is the international job pool of the German Federal Foreign Office
(Auswärtiges Amt). It aggregates postings from EU institutions, international
organizations, and related bodies.

Scraping approach:
  - POST to the advanced search form with each keyword
  - Parse the HTML result list using BeautifulSoup
  - Deduplicate across keywords by external URL
"""

import asyncio
import re
import logging
from datetime import datetime

import httpx
from bs4 import BeautifulSoup

from .base import BaseScraper

logger = logging.getLogger(__name__)

# ─── Configuration ───────────────────────────────────────────────────────────
JOBSIO_URL = "https://jobs-io.de/joboffers/advanced.html"
REQUEST_DELAY = 1.0

KEYWORDS = [
    "system administrator",
    "system engineer",
    "security engineer",
    "system analyst",
    "network administrator",
    "linux administrator",
    "cybersecurity",
    "IT security",
    "DevOps",
    "cloud engineer",
    "penetration test",
    "infrastructure engineer",
    "system",
    "linux",
    "Systemadministrator",
    "IT-Sicherheit",
]


class JobsIOScraper(BaseScraper):
    name = "jobsio"

    def __init__(self, keywords: list[str] | None = None):
        self.keywords = keywords or KEYWORDS

    async def scrape(self) -> list[dict]:
        jobs = {}

        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.5,de;q=0.3",
            },
        ) as client:
            for keyword in self.keywords:
                try:
                    resp = await client.post(
                        JOBSIO_URL,
                        data={
                            "filterMode": "ADVANCED",
                            "name": keyword,
                            "sortType": "RECENTLY_PUBLISHED",
                            "doSearch": "Suchen",
                        },
                    )
                    resp.raise_for_status()
                    page_jobs = self._parse_results(resp.text)
                    new = 0
                    for job in page_jobs:
                        if job["url"] not in jobs:
                            jobs[job["url"]] = job
                            new += 1
                    logger.info(f"JobsIO '{keyword}' → {len(page_jobs)} items ({new} new)")
                    await asyncio.sleep(REQUEST_DELAY)
                except Exception as e:
                    logger.warning(f"JobsIO keyword '{keyword}' failed: {e}")

        logger.info(f"JobsIO total unique jobs: {len(jobs)}")
        return list(jobs.values())

    def _parse_results(self, html: str) -> list[dict]:
        """Parse jobs-io.de search results page."""
        soup = BeautifulSoup(html, "lxml")
        items = []

        for li in soup.select("li.selected"):
            try:
                job = self._parse_listing(li)
                if job:
                    items.append(job)
            except Exception as e:
                logger.debug(f"JobsIO listing parse error: {e}")

        return items

    def _parse_listing(self, li) -> dict | None:
        """Parse a single <li class="selected"> element into a job dict."""
        # Title
        title_el = li.select_one("span.text")
        if not title_el:
            return None
        title = title_el.get_text(strip=True)
        if not title or len(title) < 3:
            return None

        # External link (the actual job posting URL)
        link_el = li.select_one('a[title*="Stellenangebot im Original"]')
        url = ""
        if link_el:
            url = link_el.get("href", "")

        # Deadline ID (used to make URL unique if external link is generic)
        deadline = ""
        deadline_el = li.select_one('span[id^="deadline_"]')
        deadline_id = ""
        if deadline_el:
            deadline = deadline_el.get_text(strip=True)
            deadline_id = deadline_el.get("id", "").replace("deadline_", "")

        # If no external link or it's a generic career section link, skip
        if not url:
            return None
        # Make generic links unique by appending the internal ID as fragment
        if deadline_id and "?" not in url and not url.endswith(".pdf"):
            url = f"{url}#{deadline_id}"

        # Grade/salary band
        grade = ""
        salary_el = li.select_one("span.salary a")
        if salary_el:
            grade = salary_el.get_text(strip=True)

        # Location and organization
        location = ""
        org = ""
        loc_el = li.select_one("span.location")
        if loc_el:
            org_el = loc_el.select_one("span.orgName a")
            if org_el:
                org = org_el.get_text(strip=True)

            loc_text = loc_el.get_text(" ", strip=True)
            loc_match = re.search(r"Ort:\s*([^|]+)", loc_text)
            if loc_match:
                location = loc_match.group(1).strip().rstrip(",").strip()

        # Published date
        date_posted = ""
        pub_el = li.select_one("span.creationDate")
        if pub_el:
            pub_text = pub_el.get_text(strip=True)
            date_match = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", pub_text)
            if date_match:
                day, month, year = date_match.groups()
                date_posted = f"{year}-{month}-{day}"

        # Description from the detail section
        description = ""
        dl = li.select_one("dl")
        if dl:
            parts = []
            dts = dl.find_all("dt")
            for dt in dts:
                dd = dt.find_next_sibling("dd")
                if dd:
                    label = dt.get_text(strip=True)
                    value = dd.get_text(strip=True)
                    parts.append(f"{label} {value}")
            description = " | ".join(parts)

        return {
            "title": title,
            "organization": org,
            "location": location,
            "url": url,
            "description": description,
            "source": "jobsio",
            "date_posted": date_posted,
            "category": "",
            "grade": grade,
            "deadline": deadline,
        }
