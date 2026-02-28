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
