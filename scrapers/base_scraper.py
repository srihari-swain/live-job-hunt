import asyncio
import random
import logging
from abc import ABC, abstractmethod
from pathlib import Path
from playwright.async_api import async_playwright, Browser, BrowserContext, Page
from core.models import JobListing, Platform
from config import settings

logger = logging.getLogger(__name__)


class BaseScraper(ABC):
    """Abstract base class for all job platform scrapers."""

    platform: Platform
    base_url: str

    def __init__(self):
        self._playwright = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None

    async def _init_browser(self, headless: bool = True):
        """Initialize Playwright browser with anti-detection settings."""
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
        )

        # Load cookies if available
        cookie_file = settings.cookies_dir / f"{self.platform.value}_cookies.json"
        storage_state = str(cookie_file) if cookie_file.exists() else None

        self._context = await self._browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            storage_state=storage_state,
        )
        self._page = await self._context.new_page()

    async def _save_cookies(self):
        """Save browser cookies for session persistence."""
        if self._context:
            cookie_file = settings.cookies_dir / f"{self.platform.value}_cookies.json"
            await self._context.storage_state(path=str(cookie_file))
            logger.info(f"Cookies saved for {self.platform.value}")

    async def _random_delay(self, min_sec: float = 2.0, max_sec: float = 5.0):
        """Human-like random delay between actions."""
        delay = random.uniform(min_sec, max_sec)
        await asyncio.sleep(delay)

    async def _scroll_page(self, scrolls: int = 3):
        """Scroll down the page to load dynamic content."""
        for _ in range(scrolls):
            await self._page.evaluate("window.scrollBy(0, window.innerHeight)")
            await self._random_delay(1.0, 2.0)

    @abstractmethod
    async def login(self) -> bool:
        """Authenticate with the platform. Returns True if successful."""
        ...

    @abstractmethod
    async def search_jobs(self, query: str, location: str, max_results: int = 25) -> list[JobListing]:
        """Search for jobs matching query and location."""
        ...

    @abstractmethod
    async def get_job_details(self, job: JobListing) -> JobListing:
        """Enrich a job listing with full description and details."""
        ...

    async def close(self):
        """Cleanup browser resources."""
        try:
            await self._save_cookies()
        except Exception as e:
            logger.warning(f"Failed to save cookies: {e}")

        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None

    async def __aenter__(self):
        await self._init_browser()
        return self

    async def __aexit__(self, *args):
        await self.close()
