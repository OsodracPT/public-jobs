"""
base.py — Abstract interface for all scrapers.

Subclass this and implement `scrape()` to add a new job source.
"""

from abc import ABC, abstractmethod
import logging

logger = logging.getLogger(__name__)


class BaseScraper(ABC):
    """Base class for job scrapers."""

    name: str = "base"

    # True when one scrape returns every open post the source lists, so posts
    # missing from a run have closed and run_all_scrapers prunes them. Sources
    # that only walk recent pages (UNjobs) set False and rely on the age-based
    # cleanup instead.
    full_listing: bool = True

    # Reset to True before each run; scrape() sets False when a listing page or
    # feed failed, so a partial run never prunes posts it simply didn't see.
    listing_complete: bool = True

    @abstractmethod
    async def scrape(self) -> list[dict]:
        """
        Fetch and parse job listings from the source.

        Returns a list of dicts, each with at minimum:
            title, url, source
        And optionally:
            organization, location, description, date_posted,
            category, grade, deadline
        """
        ...

    def __repr__(self):
        return f"<{self.__class__.__name__} source='{self.name}'>"
