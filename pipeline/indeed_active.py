"""
Indeed India active jobs scraper — jobs posted within the last N days.

Uses Indeed's fromage={days} URL parameter (no login required).
"""

import asyncio
import logging
import random
from urllib.parse import quote_plus

from playwright.async_api import async_playwright, Page, TimeoutError as PlaywrightTimeout

from pipeline.models import ActiveJob, extract_skills, extract_salary, extract_experience

logger = logging.getLogger(__name__)


class IndeedActiveScraper:
    BASE_URL = "https://in.indeed.com"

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
            f"?q={quote_plus(role)}"
            f"&l={quote_plus(location)}"
            f"&fromage={self.days}"   # posted within N days
            f"&sort=date"
        )
        jobs: list[ActiveJob] = []
        seen_jks: set[str] = set()
        try:
            logger.info(f"Indeed: Navigating to {search_url}")
            await self._page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
            await self._delay(2, 4)
            await self._scroll(scrolls=3)

            cards = await self._page.query_selector_all(".job_seen_beacon")
            logger.info(f"Indeed: Found {len(cards)} raw cards")

            for card in cards:
                if len(jobs) >= max_results:
                    break
                try:
                    # data-jk is on the <a> title link inside the card
                    jk_el = await card.query_selector("[data-jk]")
                    jk = await jk_el.get_attribute("data-jk") if jk_el else ""
                    if jk and jk in seen_jks:
                        continue
                    job = await self._parse_card(card, jk)
                    if job:
                        seen_jks.add(jk)
                        jobs.append(job)
                except Exception as e:
                    logger.debug(f"Indeed card parse error: {e}")

        except PlaywrightTimeout:
            logger.warning("Indeed search timed out")
        except Exception as e:
            logger.error(f"Indeed scrape failed: {e}")

        return jobs

    async def fetch_jds_parallel(self, jobs: list[ActiveJob], concurrency: int = 5) -> list[ActiveJob]:
        sem = asyncio.Semaphore(concurrency)

        async def _worker(job: ActiveJob, idx: int) -> ActiveJob:
            async with sem:
                page = await self._context.new_page()
                try:
                    print(f"  [Indeed {idx}/{len(jobs)}] {job.title} @ {job.company}")
                    await self._fetch_jd_on_page(page, job)
                finally:
                    await page.close()
            return job

        return await asyncio.gather(*[_worker(j, i + 1) for i, j in enumerate(jobs)])

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    async def _parse_card(self, card, jk: str = "") -> ActiveJob | None:
        # Title
        title_el = await card.query_selector("h2.jobTitle a, h2[class*='jobTitle'] a, a[class*='jcs-JobTitle']")
        title = (await title_el.inner_text()).strip() if title_el else ""

        # Company
        company_el = await card.query_selector(
            "[data-testid='company-name'], .companyName, span[class*='companyName']"
        )
        company = (await company_el.inner_text()).strip() if company_el else ""

        # Location
        location_el = await card.query_selector(
            "[data-testid='text-location'], .companyLocation, div[class*='companyLocation']"
        )
        location = (await location_el.inner_text()).strip() if location_el else ""

        # Salary
        salary_el = await card.query_selector(
            ".salary-snippet-container, .salaryOnly, div[class*='salary']"
        )
        salary = (await salary_el.inner_text()).strip() if salary_el else ""

        # Posted date
        posted_el = await card.query_selector(".date, span[class*='date'], .result-link-bar-container .date")
        posted = (await posted_el.inner_text()).strip() if posted_el else ""

        url = f"{self.BASE_URL}/viewjob?jk={jk}" if jk else ""

        if not title or not url:
            return None

        return ActiveJob(
            title=title, company=company, location=location,
            posted=posted, url=url, salary=salary,
            platform="indeed",
        )

    async def _fetch_jd_on_page(self, page: Page, job: ActiveJob) -> ActiveJob:
        try:
            await page.goto(job.url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(random.uniform(1.0, 2.0))

            desc_el = await page.query_selector(
                "#jobDescriptionText, .jobsearch-jobDescriptionText, "
                "div[class*='jobDescription']"
            )
            desc = (await desc_el.inner_text()).strip() if desc_el else ""

            if desc:
                job.description = desc
                job.skills = extract_skills(desc)
                if not job.salary:
                    job.salary = extract_salary(desc)
                if not job.experience:
                    job.experience = extract_experience(desc)

        except Exception as e:
            logger.warning(f"Indeed JD fetch failed for {job.url}: {e}")

        return job

    async def _scroll(self, scrolls: int = 3):
        for _ in range(scrolls):
            await self._page.evaluate("window.scrollBy(0, window.innerHeight)")
            await self._delay(0.8, 1.5)

    async def _delay(self, lo: float = 1.0, hi: float = 2.5):
        await asyncio.sleep(random.uniform(lo, hi))
