"""
unjobs.py — UNjobs.org HTML scraper.

UNjobs.org is server-rendered, so we can parse it with BeautifulSoup.
We scrape the main listing pages and extract job metadata.

The site structure (as of 2025):
  - Main listings: https://unjobs.org/
  - Paginated:     https://unjobs.org/?page=2
  - Detail page:   https://unjobs.org/vacancies/1234567890

Adjust PAGES_TO_SCRAPE to control how many pages we pull.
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
UNJOBS_BASE = "https://unjobs.org"
PAGES_TO_SCRAPE = 5  # Each page has ~20-30 jobs. Increase for more coverage.
REQUEST_DELAY = 1.0  # Seconds between listing page requests
DETAIL_DELAY = 0.5   # Seconds between detail page requests


class UNJobsScraper(BaseScraper):
    name = "unjobs"

    def __init__(self, pages: int = PAGES_TO_SCRAPE):
        self.pages = pages

    async def scrape(self) -> list[dict]:
        jobs = {}

        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.5",
            }
        ) as client:
            # Phase 1: collect job stubs from listing pages
            for page_num in range(1, self.pages + 1):
                try:
                    url = f"{UNJOBS_BASE}/" if page_num == 1 else f"{UNJOBS_BASE}/?page={page_num}"
                    resp = await client.get(url)
                    resp.raise_for_status()
                    page_jobs = self._parse_listing_page(resp.text)
                    for job in page_jobs:
                        if job["url"] not in jobs:
                            jobs[job["url"]] = job
                    logger.info(f"UNjobs page {page_num} → {len(page_jobs)} items")
                    await asyncio.sleep(REQUEST_DELAY)
                except Exception as e:
                    logger.warning(f"UNjobs page {page_num} failed: {e}")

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
                if (i + 1) % 20 == 0:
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

    def _parse_listing_page(self, html: str) -> list[dict]:
        """Parse a UNjobs listing page into job dicts."""
        soup = BeautifulSoup(html, "lxml")
        items = []

        # UNjobs lists jobs in a structured format.
        # We look for the common patterns: job links with titles,
        # organization names, locations, dates, and duty stations.

        # Strategy 1: Look for table rows or list items with job data
        # The site typically has a list of <a> links to vacancy pages
        # with associated metadata.

        # Try to find job entries — unjobs.org uses various layouts
        # We'll try multiple selectors for robustness

        # Pattern: links matching /vacancies/ or /duty_stations/ etc.
        vacancy_links = soup.find_all("a", href=re.compile(r"/vacancies/"))

        seen_urls = set()
        for link in vacancy_links:
            href = link.get("href", "")
            if not href:
                continue

            full_url = href if href.startswith("http") else f"{UNJOBS_BASE}{href}"

            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)

            title = link.get_text(strip=True)
            if not title or len(title) < 5:
                continue

            # Try to extract surrounding context for org, location, date
            parent = link.find_parent(["tr", "li", "div", "article"])
            org = ""
            location = ""
            date_posted = ""
            deadline = ""

            if parent:
                text = parent.get_text(" ", strip=True)

                # Try to find organization (often a known UN org name)
                org_match = re.search(
                    r"(UN\w+|UNICEF|UNDP|WHO|UNHCR|WFP|UNESCO|UNOPS|ILO|FAO|"
                    r"IAEA|IMO|ITU|WIPO|UNIDO|IFAD|UNODC|UN Women|"
                    r"OCHA|UNFPA|UNEP|UN-Habitat|UNCTAD|ITC|"
                    r"World Bank|IMF|NATO|OSCE|ICC|ICJ)",
                    text
                )
                if org_match:
                    org = org_match.group(1)

                # Try date patterns
                date_match = re.search(
                    r"(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})",
                    text
                )
                if date_match:
                    try:
                        dt = datetime.strptime(date_match.group(1), "%d %b %Y")
                        date_posted = dt.strftime("%Y-%m-%d")
                    except ValueError:
                        try:
                            dt = datetime.strptime(date_match.group(1), "%d %B %Y")
                            date_posted = dt.strftime("%Y-%m-%d")
                        except ValueError:
                            pass

                # Look for location patterns
                loc_match = re.search(
                    r"(?:Duty Station|Location)[:\s]+([A-Z][a-zA-Z\s,()-]+?)(?:\s*[|\-•]|\s*$)",
                    text
                )
                if loc_match:
                    location = loc_match.group(1).strip()

            job = {
                "title": title,
                "organization": org,
                "location": location,
                "url": full_url,
                "description": "",
                "source": "unjobs",
                "date_posted": date_posted,
                "category": "",
                "grade": "",
                "deadline": deadline,
            }
            items.append(job)

        return items
