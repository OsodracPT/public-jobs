"""
nato.py — NATO Taleo RSS feed parser.

NATO's Taleo portal exposes RSS feeds filtered by location and job field.
Each feed returns up to ~10 results, so we query multiple feeds to get
broader coverage.

To discover more feed URLs:
  1. Go to https://nato.taleo.net/careersection/2/jobsearch.ftl?lang=en
  2. Apply a filter (location, category, etc.)
  3. Click the RSS icon — copy that URL
  4. Add it to NATO_RSS_FEEDS below
"""

import asyncio
import re
import logging
from datetime import datetime
from urllib.parse import unquote
from xml.etree import ElementTree

import httpx
from bs4 import BeautifulSoup

from .base import BaseScraper

logger = logging.getLogger(__name__)

# ─── Configuration ───────────────────────────────────────────────────────────
# The real Taleo RSS endpoint is:
#   https://nato.taleo.net/careersection/feed/joblist.rss
# Required params: lang=en&portal=101430233&searchtype=1
# Filter params:   jobfield=<id>  OR  location=<id>
#
# To discover URLs for additional filters:
#   1. Open https://nato.taleo.net/careersection/2/jobsearch.ftl?lang=en in a browser
#   2. Apply a filter (Job Field or Location tab)
#   3. Click the RSS icon — your browser will navigate to the feed URL above
#   4. Copy that URL and add it below
DETAIL_DELAY = 0.4   # Seconds between detail page requests

NATO_RSS_FEEDS = [
    # By job field
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&jobfield=6270035151",   # ICT
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&jobfield=6270035152",   # Engineering
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&jobfield=6270035148",   # Administration
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&jobfield=6770035151",   # Security
    # By location
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&location=17470035151",  # Portugal
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&location=17470035147",  # Belgium
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&location=17470035150",  # Netherlands
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&location=17470035145",  # France
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&location=17470035149",  # Italy
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&location=17470035146",  # Germany
    "https://nato.taleo.net/careersection/feed/joblist.rss?lang=en&portal=101430233&searchtype=1&location=17470035154",  # USA/Norfolk
]


def _extract_job_id(url: str) -> str:
    """Pull job ID from a Taleo URL like ...&job=260108"""
    match = re.search(r"job=(\d+)", url)
    return match.group(1) if match else ""


def _extract_location(description: str) -> str:
    """Try to extract location from the description text."""
    # NATO descriptions often contain "Duty location: X" or location in structured text
    patterns = [
        r"Duty location:\s*(.+?)(?:\r?\n|$)",
        r"Location:\s*(.+?)(?:\r?\n|$)",
        r"location[s]?\s*(?:in|at)\s+([A-Z][a-zA-Z\s,()-]+?)(?:\r?\n|\.)",
    ]
    for pattern in patterns:
        match = re.search(pattern, description, re.IGNORECASE)
        if match:
            loc = match.group(1).strip().rstrip(",.")
            if len(loc) < 80:  # sanity check
                return loc
    return ""


def _extract_grade(description: str) -> str:
    """Extract NATO grade from description (e.g., 'NATO Grade G10')."""
    match = re.search(r"(?:NATO\s+)?Grade[:\s]+([A-Z]?\d+)", description, re.IGNORECASE)
    return match.group(1) if match else ""


def _extract_deadline(description: str) -> str:
    """Extract closing date from description."""
    match = re.search(r"Closing Date:\s*(.+?)(?:\r?\n|$)", description, re.IGNORECASE)
    if match:
        raw = match.group(1).strip()
        # Try to parse common formats
        for fmt in ("%d %B %Y", "%d %b %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        return raw
    return ""


def _parse_pub_date(date_str: str) -> str:
    """Parse RSS pubDate to ISO format."""
    # Format: "Tue, 17 Feb 2026 05:08:55 EST"
    try:
        # Strip timezone abbreviation (not reliably parseable)
        cleaned = re.sub(r"\s+[A-Z]{2,4}$", "", date_str.strip())
        dt = datetime.strptime(cleaned, "%a, %d %b %Y %H:%M:%S")
        return dt.strftime("%Y-%m-%d")
    except ValueError:
        return ""


class NATOScraper(BaseScraper):
    name = "nato"

    def __init__(self, feeds: list[str] | None = None):
        self.feeds = feeds or NATO_RSS_FEEDS

    async def scrape(self) -> list[dict]:
        jobs = {}  # keyed by URL to deduplicate

        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={"Accept": "application/rss+xml, application/xml, text/xml, text/html"}
        ) as client:
            # Phase 1: collect job stubs from RSS feeds
            for feed_url in self.feeds:
                try:
                    resp = await client.get(feed_url)
                    resp.raise_for_status()
                    items = self._parse_feed(resp.text)
                    for item in items:
                        if item["url"] not in jobs:
                            jobs[item["url"]] = item
                    logger.info(f"NATO feed {feed_url[:80]}... → {len(items)} items")
                except Exception as e:
                    self.listing_complete = False
                    logger.warning(f"NATO feed failed: {feed_url[:80]}... → {e}")

            # Phase 2: fetch each detail page for salary, grade, deadline, clean description
            job_list = list(jobs.values())
            logger.info(f"NATO fetching detail pages for {len(job_list)} jobs...")
            for i, job in enumerate(job_list):
                try:
                    resp = await client.get(job["url"])
                    resp.raise_for_status()
                    details = self._parse_detail_page(resp.text)
                    # Only overwrite fields when the detail page gives us something useful
                    for key, val in details.items():
                        if val:
                            job[key] = val
                    await asyncio.sleep(DETAIL_DELAY)
                except Exception as e:
                    logger.warning(f"NATO detail failed {job['url']}: {e}")
                if (i + 1) % 10 == 0:
                    logger.info(f"NATO details: {i + 1}/{len(job_list)}")

        logger.info(f"NATO total unique jobs: {len(jobs)}")
        return list(jobs.values())

    def _parse_feed(self, xml_text: str) -> list[dict]:
        """Parse RSS XML into job dicts."""
        items = []
        # Detect HTML response (wrong content — feed URL is not an RSS endpoint)
        stripped = xml_text.lstrip()
        if stripped.lower().startswith("<!doctype") or stripped[:200].lower().find("<html") != -1:
            logger.error(
                "NATO feed returned HTML instead of RSS XML. "
                "The feed URL is likely an HTML page — find the actual RSS endpoint "
                "and update NATO_RSS_FEEDS."
            )
            return []
        try:
            root = ElementTree.fromstring(xml_text)
        except ElementTree.ParseError as e:
            logger.error(f"Failed to parse NATO RSS XML: {e}")
            return []

        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            desc = (item.findtext("description") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()

            # Skip placeholder items from Taleo
            title_lower = title.lower()
            if "more jobs available" in title_lower or "no jobs found" in title_lower:
                continue

            if not link or not title:
                continue

            job = {
                "title": title,
                "organization": "NATO",
                "location": _extract_location(desc),
                "url": link,
                "description": self._strip_boilerplate(desc)[:2000],
                "source": "nato",
                "date_posted": _parse_pub_date(pub_date),
                "category": "",
                "grade": _extract_grade(desc),
                "deadline": _extract_deadline(desc),
                "salary": "",
            }
            items.append(job)

        return items

    def _parse_detail_page(self, html: str) -> dict:
        """
        Extract structured fields from a NATO Taleo job detail page.

        Taleo embeds all job data in a hidden input id="initialHistory" as a
        !|!-delimited string.  The structure (after splitting on !|!) is:
          ...title, job_num, location, location, '', '', org, org,
          schedule, schedule, deadline, deadline,
          salary, salary, currency, pay_basis,
          grade, grade, ''
          followed by !*! + URL-encoded HTML description
        """
        result = {}
        soup = BeautifulSoup(html, "lxml")

        el = soup.find("input", {"id": "initialHistory"})
        if not el:
            return result

        # BS4 decodes HTML entities; we still need to unescape %5C: → : (Taleo escapes colons)
        raw = el.get("value", "").replace("%5C:", ":")

        # Split metadata from URL-encoded HTML description
        if "!*!" in raw:
            meta, desc_encoded = raw.split("!*!", 1)
        else:
            meta, desc_encoded = raw, ""

        parts = [p.strip() for p in meta.split("!|!")]

        # Find "NATO Grade Gxx" and work backwards to get salary/deadline
        for i, p in enumerate(parts):
            if p.startswith("NATO Grade"):
                result["grade"] = p
                if i >= 4:
                    pay_basis = parts[i - 1]
                    currency  = parts[i - 2]
                    salary    = parts[i - 3]
                    if salary and currency:
                        result["salary"] = (
                            f"{salary} {currency} / {pay_basis}"
                            if pay_basis else f"{salary} {currency}"
                        )
                if i >= 6:
                    result["deadline"] = parts[i - 5]
                break

        # Location: appears as job_number!|!location!|!location (value is duplicated)
        # Use backreference to avoid matching session IDs like 144522!|!false!|!
        loc_m = re.search(r"!\|!(\d{5,6})!\|!([^!|]+)!\|!\2!\|!", meta)
        if loc_m:
            loc = loc_m.group(2).strip()
            if loc and loc.lower() not in ("false", "true", "null", "none", "undefined", "n/a"):
                result["location"] = loc

        # Organization: ORG!|!ORG!|!Full-time  (same value repeated)
        org_m = re.search(r"!\|!([^!|]{10,})!\|!\1!\|!(?:Full|Part)-time", meta)
        if org_m:
            result["organization"] = org_m.group(1).strip()

        # Description: URL-encoded HTML after !*!
        if desc_encoded:
            desc_html = unquote(desc_encoded)
            desc_text = self._extract_desc_text(desc_html)
            if desc_text:
                result["description"] = desc_text

        return result

    def _extract_desc_text(self, html: str) -> str:
        """Parse URL-decoded NATO HTML description and return clean text."""
        soup = BeautifulSoup(html, "lxml")
        for tag in soup(["script", "style"]):
            tag.decompose()
        text = soup.get_text("\n", strip=True)
        return self._strip_boilerplate(text)[:3000]

    def _strip_boilerplate(self, text: str) -> str:
        """Remove the NCIA 'Who we are' boilerplate intro from description text."""
        if not re.match(r"who we are", text, re.IGNORECASE):
            return text
        # Locate the first real section heading that follows the boilerplate
        for marker in [
            r"\n\d+\.",          # "1. SUMMARY", "2. THE ROLE" etc.
            r"\nPOST CONTEXT",
            r"\nSUMMARY\b",
            r"\nTHE ROLE",
            r"\nBACKGROUND",
            r"\nPlease note",
            r"\nPending budget",
        ]:
            m = re.search(marker, text, re.IGNORECASE)
            if m:
                return text[m.start():].lstrip("\n").strip()
        # Fallback: skip approximately the first 500 chars of boilerplate
        return text[500:].strip() if len(text) > 500 else text
