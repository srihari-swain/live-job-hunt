"""
LinkedIn active jobs scraper — returns jobs posted within the last N days.
Uses LinkedIn's public guest search with f_TPR (time-posted-range) filter.
No login required.
"""

import asyncio
import logging
import random
from urllib.parse import quote_plus

from playwright.async_api import async_playwright, Page, TimeoutError as PlaywrightTimeout

from pipeline.models import ActiveJob, extract_skills, extract_salary, extract_experience

logger = logging.getLogger(__name__)


class LinkedInActiveScraper:
    BASE_URL = "https://www.linkedin.com"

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
        f_tpr = self.days * 86400
        search_url = (
            f"{self.BASE_URL}/jobs/search/"
            f"?keywords={quote_plus(role)}"
            f"&location={quote_plus(location)}"
            f"&f_TPR=r{f_tpr}"
            f"&sortBy=DD"
        )
        jobs: list[ActiveJob] = []
        try:
            await self._page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
            await self._delay(2, 4)
            await self._scroll(scrolls=4)
            cards = await self._page.query_selector_all(
                ".base-card, .base-search-card, .jobs-search-results__list-item"
            )
            for card in cards[:max_results]:
                try:
                    job = await self._parse_card(card)
                    if job:
                        jobs.append(job)
                except Exception as e:
                    logger.debug(f"Card parse error: {e}")
        except PlaywrightTimeout:
            logger.warning("LinkedIn search timed out")
        except Exception as e:
            logger.error(f"LinkedIn scrape failed: {e}")
        return jobs

    async def fetch_jds_parallel(self, jobs: list[ActiveJob], concurrency: int = 5) -> list[ActiveJob]:
        sem = asyncio.Semaphore(concurrency)

        async def _worker(job: ActiveJob, idx: int) -> ActiveJob:
            async with sem:
                page = await self._context.new_page()
                try:
                    print(f"  [LinkedIn {idx}/{len(jobs)}] {job.title} @ {job.company}")
                    await self._fetch_jd_on_page(page, job)
                finally:
                    await page.close()
            return job

        return await asyncio.gather(*[_worker(j, i + 1) for i, j in enumerate(jobs)])

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    async def _parse_card(self, card) -> ActiveJob | None:
        title_el = await card.query_selector(
            "h3.base-search-card__title, .job-card-list__title, "
            ".job-card-container__link, a.job-card-list__title--link"
        )
        title = (await title_el.inner_text()).strip() if title_el else ""

        company_el = await card.query_selector(
            "h4.base-search-card__subtitle, .job-card-container__primary-description, "
            "a.hidden-nested-link"
        )
        company = (await company_el.inner_text()).strip() if company_el else ""

        location_el = await card.query_selector(
            "span.job-search-card__location, .job-card-container__metadata-wrapper"
        )
        location = (await location_el.inner_text()).strip() if location_el else ""

        time_el = await card.query_selector(
            "time.job-search-card__listdate, time.job-search-card__listdate--new, time"
        )
        posted = ""
        if time_el:
            posted = (await time_el.inner_text()).strip()
            if not posted:
                posted = await time_el.get_attribute("datetime") or ""

        salary_el = await card.query_selector(
            ".job-search-card__salary-info, span.job-search-card__salary-info"
        )
        salary = (await salary_el.inner_text()).strip() if salary_el else ""

        link_el = await card.query_selector(
            "a.base-card__full-link, a[href*='/jobs/view/'], a.base-search-card--link"
        )
        href = await link_el.get_attribute("href") if link_el else ""
        if href and not href.startswith("http"):
            href = f"{self.BASE_URL}{href}"
        url = href.split("?")[0] if href else ""

        easy_apply_el = await card.query_selector(
            ".job-card-container__apply-method, span.job-search-card__easy-apply-label"
        )

        if not title or not url:
            return None

        return ActiveJob(
            title=title, company=company, location=location,
            posted=posted, url=url, salary=salary,
            platform="linkedin",
            is_easy_apply=easy_apply_el is not None,
        )

    async def _fetch_jd_on_page(self, page: Page, job: ActiveJob) -> ActiveJob:
        try:
            await page.goto(job.url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(random.uniform(1.0, 2.0))
            try:
                btn = await page.query_selector(
                    "button.show-more-less-html__button, button[aria-label='Show more'], "
                    "button.jobs-description__footer-button"
                )
                if btn:
                    await btn.click()
                    await asyncio.sleep(0.5)
            except Exception:
                pass
            desc = ""
            for sel in [
                ".show-more-less-html__markup", ".description__text",
                "section.description .show-more-less-html",
                "#job-details", ".jobs-description__content",
            ]:
                try:
                    el = await page.query_selector(sel)
                    if el:
                        desc = (await el.inner_text()).strip()
                        if len(desc) > 50:
                            break
                except Exception:
                    continue
            if desc:
                job.description = desc
                job.skills = extract_skills(desc)
                if not job.salary:
                    job.salary = extract_salary(desc)
                if not job.experience:
                    job.experience = extract_experience(desc)
        except Exception as e:
            logger.warning(f"JD fetch failed for {job.url}: {e}")
        return job

    async def _scroll(self, scrolls: int = 3):
        for _ in range(scrolls):
            await self._page.evaluate("window.scrollBy(0, window.innerHeight)")
            await self._delay(0.8, 1.5)

    async def _delay(self, lo: float = 1.0, hi: float = 2.5):
        await asyncio.sleep(random.uniform(lo, hi))
