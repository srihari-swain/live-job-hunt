"""
Wellfound (AngelList) active jobs scraper.

Wellfound has no URL-level date filter, so we scrape the first page
(sorted by recent) and rely on the card's posted-date text to keep
only jobs within the last N days.
"""

import asyncio
import logging
import random
import re
from urllib.parse import quote_plus

from playwright.async_api import async_playwright, Page, TimeoutError as PlaywrightTimeout

from pipeline.models import ActiveJob, extract_skills, extract_salary, extract_experience

logger = logging.getLogger(__name__)

# Matches "Xh", "Xd", "X hours", "X days", "X minutes" from Wellfound cards
_POSTED_RE = re.compile(r"(\d+)\s*(m(?:in)?|h(?:our)?|d(?:ay)?)", re.IGNORECASE)


def _posted_within_days(posted_text: str, max_days: int) -> bool:
    """Return True if the posted text indicates the job is within max_days."""
    m = _POSTED_RE.search(posted_text)
    if not m:
        return True  # unknown → keep it
    value, unit = int(m.group(1)), m.group(2).lower()
    if unit.startswith("m"):
        return True                    # minutes → always recent
    if unit.startswith("h"):
        return value <= max_days * 24  # hours
    if unit.startswith("d"):
        return value <= max_days       # days
    return True


class WellfoundActiveScraper:
    BASE_URL = "https://wellfound.com"

    def __init__(self, days: int = 2, headless: bool = True):
        self.days = days
        self.headless = headless
        self._playwright = None
        self._browser = None
        self._context = None
        self._page: Page | None = None

    async def __aenter__(self):
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=self.headless,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        self._context = await self._browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        self._page = await self._context.new_page()
        return self

    async def __aexit__(self, *_):
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    async def scrape(self, role: str, location: str = "India", max_results: int = 25) -> list[ActiveJob]:
        search_url = (
            f"{self.BASE_URL}/jobs"
            f"?role={quote_plus(role)}"
            f"&location={quote_plus(location)}"
        )

        jobs: list[ActiveJob] = []
        try:
            logger.info(f"Wellfound: Navigating to {search_url}")
            await self._page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
            await self._delay(2, 4)
            await self._scroll(scrolls=5)

            cards = await self._page.query_selector_all(
                "[data-test='StartupResult'], "
                ".styles_result__rPRSS, "
                "div[class*='JobListing'], "
                "div[class*='job-listing'], "
                "div.mb-6"
            )
            if not cards:
                cards = await self._page.query_selector_all("a[href*='/jobs/']")

            logger.info(f"Wellfound: Found {len(cards)} raw cards")

            seen_urls: set[str] = set()
            for card in cards:
                try:
                    job = await self._parse_card(card)
                    if not job or job.url in seen_urls:
                        continue
                    # Filter by recency using the posted text
                    if job.posted and not _posted_within_days(job.posted, self.days):
                        continue
                    seen_urls.add(job.url)
                    jobs.append(job)
                    if len(jobs) >= max_results:
                        break
                except Exception as e:
                    logger.debug(f"Wellfound card parse error: {e}")

        except PlaywrightTimeout:
            logger.warning("Wellfound search timed out")
        except Exception as e:
            logger.error(f"Wellfound scrape failed: {e}")

        return jobs

    async def fetch_jds_parallel(self, jobs: list[ActiveJob], concurrency: int = 5) -> list[ActiveJob]:
        sem = asyncio.Semaphore(concurrency)

        async def _worker(job: ActiveJob, idx: int) -> ActiveJob:
            async with sem:
                page = await self._context.new_page()
                try:
                    print(f"  [Wellfound {idx}/{len(jobs)}] {job.title} @ {job.company}")
                    await self._fetch_jd_on_page(page, job)
                finally:
                    await page.close()
            return job

        return await asyncio.gather(*[_worker(j, i + 1) for i, j in enumerate(jobs)])

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    async def _parse_card(self, card) -> ActiveJob | None:
        # Title
        title_el = await card.query_selector(
            "h2, [data-test='JobListingTitle'], a[class*='title'], "
            "span[class*='title'], div[class*='title']"
        )
        title = (await title_el.inner_text()).strip() if title_el else ""

        # Company
        company_el = await card.query_selector(
            "h3, [data-test='StartupName'], a[class*='company'], "
            "span[class*='company'], div[class*='startup']"
        )
        company = (await company_el.inner_text()).strip() if company_el else ""

        # Location
        location_el = await card.query_selector(
            "span[class*='location'], div[class*='location'], "
            "span:has-text('Remote'), span:has-text('India')"
        )
        location = (await location_el.inner_text()).strip() if location_el else ""

        # Salary / Equity
        salary_el = await card.query_selector(
            "[class*='salary'], [class*='compensation'], [class*='equity']"
        )
        salary = (await salary_el.inner_text()).strip() if salary_el else ""

        # Posted date — Wellfound shows "Xd", "Xh" on listing cards
        posted_el = await card.query_selector(
            "span[class*='posted'], span[class*='date'], time, "
            "span[class*='ago'], div[class*='posted']"
        )
        posted = (await posted_el.inner_text()).strip() if posted_el else ""

        # URL
        link_el = await card.query_selector("a[href*='/jobs/'], a[href*='/l/']")
        href = await link_el.get_attribute("href") if link_el else ""
        if href and not href.startswith("http"):
            url = f"{self.BASE_URL}{href}"
        else:
            url = href or ""

        if not title or not url:
            return None

        return ActiveJob(
            title=title, company=company, location=location,
            posted=posted, url=url, salary=salary,
            platform="wellfound",
        )

    async def _fetch_jd_on_page(self, page: Page, job: ActiveJob) -> ActiveJob:
        try:
            await page.goto(job.url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(random.uniform(1.0, 2.0))

            # Description
            desc_el = await page.query_selector(
                "[data-test='JobDescription'], .styles_description, "
                "div[class*='description'], section.job-description"
            )
            desc = (await desc_el.inner_text()).strip() if desc_el else ""

            # Skills
            skill_tags = await page.query_selector_all(
                "[data-test='SkillTag'], span[class*='skill'], .tag"
            )
            if skill_tags:
                job.skills = [
                    (await t.inner_text()).strip()
                    for t in skill_tags
                    if (await t.inner_text()).strip()
                ]

            # Salary from detail page
            if not job.salary:
                sal_el = await page.query_selector(
                    "[class*='compensation'], [class*='salary']"
                )
                if sal_el:
                    job.salary = (await sal_el.inner_text()).strip()

            if desc:
                job.description = desc
                if not job.skills:
                    job.skills = extract_skills(desc)
                if not job.salary:
                    job.salary = extract_salary(desc)
                if not job.experience:
                    job.experience = extract_experience(desc)

        except Exception as e:
            logger.warning(f"Wellfound JD fetch failed for {job.url}: {e}")

        return job

    async def _scroll(self, scrolls: int = 3):
        for _ in range(scrolls):
            await self._page.evaluate("window.scrollBy(0, window.innerHeight)")
            await self._delay(0.8, 1.5)

    async def _delay(self, lo: float = 1.0, hi: float = 2.5):
        await asyncio.sleep(random.uniform(lo, hi))
