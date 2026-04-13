import logging
from abc import ABC, abstractmethod
from playwright.async_api import Page
from core.models import JobListing, Platform

logger = logging.getLogger(__name__)


class BaseApplier(ABC):
    """Abstract base class for job application automation."""

    platform: Platform

    @abstractmethod
    async def apply(
        self,
        page: Page,
        job: JobListing,
        resume_path: str,
        cover_letter: str = "",
        profile_data: dict | None = None,
    ) -> bool:
        """
        Apply to a job listing.

        Args:
            page: Playwright page (already logged in)
            job: The job listing to apply to
            resume_path: Path to the resume PDF
            cover_letter: Optional cover letter text
            profile_data: Dict with user info (name, email, phone, etc.)

        Returns:
            True if application was submitted successfully
        """
        ...

    async def _safe_fill(self, page: Page, selector: str, value: str) -> bool:
        """Safely fill a form field if it exists."""
        try:
            el = await page.query_selector(selector)
            if el:
                await el.fill(value)
                return True
        except Exception as e:
            logger.debug(f"Could not fill {selector}: {e}")
        return False

    async def _safe_click(self, page: Page, selector: str) -> bool:
        """Safely click an element if it exists."""
        try:
            el = await page.query_selector(selector)
            if el:
                await el.click()
                return True
        except Exception as e:
            logger.debug(f"Could not click {selector}: {e}")
        return False

    async def _upload_file(self, page: Page, selector: str, file_path: str) -> bool:
        """Upload a file to a file input."""
        try:
            file_input = await page.query_selector(selector)
            if file_input:
                await file_input.set_input_files(file_path)
                return True
        except Exception as e:
            logger.debug(f"Could not upload file to {selector}: {e}")
        return False
