"""
Internshala active jobs scraper — focused on junior/fresher roles.

Internshala doesn't expose a date filter via URL so we scrape sorted results
and rely on the posted-date text for recency filtering.
"""

import asyncio
import logging
import random
import re
from urllib.parse import quote_plus

from playwright.async_api import async_playwright, Page, TimeoutError as PlaywrightTimeout

from pipeline.models import ActiveJob, extract_skills, extract_salary, extract_experience

logger = logging.getLogger(__name__)

_POSTED_RE = re.compile(r"(\d+)\s*(minute|hour|day|week)", re.IGNORECASE)


def _posted_within_days(text: str, max_days: int) -> bool:
    m = _POSTED_RE.search(text)
    if not m:
        return True
    val, unit = int(m.group(1)), m.group(2).lower()
    if "minute" in unit:
        return True
    if "hour" in unit:
        return val <= max_days * 24
    if "day" in unit:
        return val <= max_days
    if "week" in unit:
        return False   # weeks > 2 days
    return True


class InternshalaActiveScraper:
    BASE_URL = "https://internshala.com"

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
        role_slug = role.lower().replace(" ", "-")
        search_url = f"{self.BASE_URL}/jobs/{role_slug}-jobs/"

        jobs: list[ActiveJob] = []
        seen_urls: set[str] = set()

        try:
            logger.info(f"Internshala: Navigating to {search_url}")
            await self._page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
            await self._delay(2, 4)

            # Dismiss modal if present
            try:
                close_btn = await self._page.query_selector(
                    ".close-button, button[aria-label='Close'], .modal-close, #closeButton"
                )
                if close_btn:
                    await close_btn.click()
                    await self._delay(0.5, 1)
            except Exception:
                pass

            await self._scroll(scrolls=4)
            cards = await self._page.query_selector_all(".individual_internship")
            logger.info(f"Internshala: Found {len(cards)} raw cards")

            for card in cards:
                try:
                    job = await self._parse_card(card)
                    if not job or job.url in seen_urls:
                        continue
                    if job.posted and not _posted_within_days(job.posted, self.days):
                        continue
                    seen_urls.add(job.url)
                    jobs.append(job)
                    if len(jobs) >= max_results:
                        break
                except Exception as e:
                    logger.debug(f"Internshala card parse error: {e}")

        except PlaywrightTimeout:
            logger.warning("Internshala search timed out")
        except Exception as e:
            logger.error(f"Internshala scrape failed: {e}")

        return jobs

    async def fetch_jds_parallel(self, jobs: list[ActiveJob], concurrency: int = 5) -> list[ActiveJob]:
        sem = asyncio.Semaphore(concurrency)

        async def _worker(job: ActiveJob, idx: int) -> ActiveJob:
            async with sem:
                page = await self._context.new_page()
                try:
                    print(f"  [Internshala {idx}/{len(jobs)}] {job.title} @ {job.company}")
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
            ".job-internship-name, h3.job-internship-name, "
            "a.job-title, h3 a, .profile"
        )
        title = (await title_el.inner_text()).strip() if title_el else ""

        # Company
        company_el = await card.query_selector(
            ".company-name, a[class*='company'], p.company-name"
        )
        company = (await company_el.inner_text()).strip() if company_el else ""

        # Location
        location_el = await card.query_selector(
            ".location_link, a[class*='location'], span[class*='location'], "
            ".locations a, .location span"
        )
        location = (await location_el.inner_text()).strip() if location_el else ""

        # Salary / Stipend
        salary_el = await card.query_selector(".stipend, span[class*='stipend'], .salary")
        salary = (await salary_el.inner_text()).strip() if salary_el else ""

        # Experience requirement
        exp_el = await card.query_selector(
            ".experience, span[class*='experience'], .other-detail-item:has(.ic-16-briefcase)"
        )
        experience = (await exp_el.inner_text()).strip() if exp_el else ""

        # Posted date
        posted_el = await card.query_selector(
            ".posted-by-container span, .status-container span, "
            "span[class*='posted'], .apply-by-date, .days-left"
        )
        posted = (await posted_el.inner_text()).strip() if posted_el else ""

        # URL
        link_el = await card.query_selector("a.job-title, .job-internship-name a, h3 a, a[href*='/jobs/detail/']")
        href = await link_el.get_attribute("href") if link_el else ""
        if href and not href.startswith("http"):
            url = f"{self.BASE_URL}{href}"
        else:
            url = href or ""

        # Fallback: use card id
        if not url:
            card_id = await card.get_attribute("id")  # e.g. "internship_meta_123456"
            if card_id:
                url = f"{self.BASE_URL}/jobs/detail/{card_id.split('_')[-1]}"

        if not title or not url:
            return None

        return ActiveJob(
            title=title, company=company, location=location,
            posted=posted, url=url,
            salary=salary, experience=experience,
            platform="internshala",
        )

    async def _fetch_jd_on_page(self, page: Page, job: ActiveJob) -> ActiveJob:
        try:
            await page.goto(job.url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(random.uniform(1.0, 2.0))

            desc_el = await page.query_selector(
                ".internship-detail-cover, .job-description, "
                "#about-internship, .about-section"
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
            logger.warning(f"Internshala JD fetch failed for {job.url}: {e}")

        return job

    async def _scroll(self, scrolls: int = 3):
        for _ in range(scrolls):
            await self._page.evaluate("window.scrollBy(0, window.innerHeight)")
            await self._delay(0.8, 1.5)

    async def _delay(self, lo: float = 1.0, hi: float = 2.5):
        await asyncio.sleep(random.uniform(lo, hi))
