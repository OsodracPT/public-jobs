"""
emsa.py — European Maritime Safety Agency (EMSA, Lisbon) vacancies scraper.

EMSA publishes its open calls (temporary agents, contract agents, traineeships)
in an RSS feed. Each item links to an ASP.NET notice page whose fields are
<span id="ctl00_cphMain_VacNotice_Lab*"> elements.

Seconded national expert (SNE) calls are not in the e-recruitment tool or its
feed: they are only on the website's "Open Vacancies" table, which lists every
open call (ref, title, published, deadline) with a PDF notice per call.

Scraping approach:
  - Phase 1: read the RSS feed (title, notice link, closing date, pubDate)
  - Phase 2: fetch each notice for unit, grade and duties/requirements
  - Phase 3: add Open Vacancies rows whose reference the feed didn't have
    (SNE calls); rows without a deadline are standing notices and skipped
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
EMSA_RSS = "https://recruitment.emsa.europa.eu/Vacancies/RssFeedVacancies1.aspx"
EMSA_SITE = "https://www.emsa.europa.eu"
EMSA_VACANCIES = f"{EMSA_SITE}/jobs/vacancies.html"
DETAIL_DELAY = 1.0
FIELD = "ctl00_cphMain_VacNotice_"


class EMSAScraper(BaseScraper):
    name = "emsa"

    async def scrape(self) -> list[dict]:
        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
            },
        ) as client:
            resp = await client.get(EMSA_RSS)
            resp.raise_for_status()
            jobs = self._parse_rss(resp.content)
            logger.info(f"EMSA RSS → {len(jobs)} vacancies")

            for job in jobs:
                await asyncio.sleep(DETAIL_DELAY)
                try:
                    resp = await client.get(job["url"])
                    resp.raise_for_status()
                    details = self._parse_notice(resp.text)
                    details["category"] = " · ".join(x for x in (job["category"], details["category"]) if x)
                    job.update(details)
                except Exception as e:
                    logger.warning(f"EMSA notice failed {job['url']}: {e}")

            try:
                resp = await client.get(EMSA_VACANCIES)
                resp.raise_for_status()
                # category starts with the reference; notices append " · type · unit"
                feed_refs = {j["category"].split(" · ")[0] for j in jobs}
                extra = [j for j in self._parse_vacancies(resp.text) if j["category"] not in feed_refs]
                logger.info(f"EMSA Open Vacancies → {len(extra)} calls not in the feed")
                jobs.extend(extra)
            except Exception as e:
                self.listing_complete = False
                logger.warning(f"EMSA Open Vacancies page failed: {e}")

        return jobs

    def _parse_vacancies(self, html: str) -> list[dict]:
        """Website "Open Vacancies" table: ref link | title | published | deadline (DD.MM.YYYY)."""
        def iso(text: str) -> str:
            m = re.search(r"\d{2}\.\d{2}\.\d{4}", text)
            return datetime.strptime(m.group(0), "%d.%m.%Y").strftime("%Y-%m-%d") if m else ""

        jobs = []
        for row in BeautifulSoup(html, "lxml").select("table.adminlist tr.sectiontableentry"):
            cells = row.find_all("td")
            link = cells[0].select_one("a[href]") if cells else None
            if len(cells) < 4 or not link:
                continue
            deadline = iso(cells[3].get_text())
            if not deadline:
                continue
            ref = link.get_text(strip=True)
            # First <p> is the title; a second one holds notes like "Deadline extended"
            first_p = cells[1].find("p")
            title = (first_p or cells[1]).get_text(" ", strip=True)
            notes = cells[1].get_text(" ", strip=True)
            jobs.append({
                "title": title,
                "organization": "EMSA - European Maritime Safety Agency",
                "location": "Lisbon, Portugal",
                "url": EMSA_SITE + link["href"] if link["href"].startswith("/") else link["href"],
                "description": f"{ref} · {notes}. Call notice (PDF) on the vacancy page.",
                "source": "emsa",
                "date_posted": iso(cells[2].get_text()),
                "category": ref,
                "grade": "SNE" if "/SNE/" in ref else "",
                "deadline": deadline,
            })
        return jobs

    def _parse_rss(self, xml: bytes) -> list[dict]:
        soup = BeautifulSoup(xml, "xml")
        jobs = []
        for item in soup.find_all("item"):
            title = item.title.get_text(strip=True) if item.title else ""
            # "EMSA/AD/2026/10 - Officer - Strategic Support": keep the reference out of
            # the title so the post matches its copy on other sites (mark_duplicates).
            ref, sep, post = title.partition(" - ")
            if sep and ref.startswith("EMSA/"):
                title = post
            else:
                ref = ""
            url = item.link.get_text(strip=True) if item.link else ""
            if not title or not url:
                continue
            # Feed links have a doubled slash ("…europa.eu//Vacancies/…")
            url = re.sub(r"(?<!:)//+", "/", url)

            date_posted = ""
            if item.pubDate:
                try:
                    dt = datetime.strptime(item.pubDate.get_text(strip=True), "%d/%m/%Y %H:%M:%S")
                    date_posted = dt.strftime("%Y-%m-%d")
                except ValueError:
                    pass

            deadline = ""
            desc = item.description.get_text(strip=True) if item.description else ""
            m = re.search(r"Closing date for applications:\s*\w+,\s*(\d{1,2} \w+ \d{4})", desc)
            if m:
                try:
                    deadline = datetime.strptime(m.group(1), "%d %b %Y").strftime("%Y-%m-%d")
                except ValueError:
                    deadline = m.group(1)

            jobs.append({
                "title": title,
                "organization": "EMSA - European Maritime Safety Agency",
                "location": "Lisbon, Portugal",
                "url": url,
                "description": desc,
                "source": "emsa",
                "date_posted": date_posted,
                "category": ref,
                "grade": "",
                "deadline": deadline,
            })
        return jobs

    def _parse_notice(self, html: str) -> dict:
        soup = BeautifulSoup(html, "lxml")

        def field(name: str) -> str:
            el = soup.find(id=FIELD + name)
            return el.get_text("\n", strip=True) if el else ""

        out = {"category": " · ".join(x for x in (field("LabTypeOfPoste"), field("LabUnit")) if x)}
        if grade := field("LabGrade"):
            out["grade"] = grade
        sections = [
            ("Functions and duties", field("LabDuties")),
            ("Essential requirements", field("PnlEssential")),
            ("Advantageous", field("PnlAdvantageous")),
        ]
        description = "\n\n".join(f"{h}\n{body}" for h, body in sections if body)
        if description:
            out["description"] = description[:6000]
        return out
