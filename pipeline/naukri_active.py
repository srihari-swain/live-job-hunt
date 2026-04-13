"""
Naukri active jobs scraper — navigates via homepage first to bypass bot detection.

Key insight: directly hitting the SRP URL triggers Akamai WAF.
Navigating homepage → search → SRP works fine with a real browser.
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
        return True   # unknown → keep
    val, unit = int(m.group(1)), m.group(2).lower()
    if "minute" in unit:
        return True
    if "hour" in unit:
        return val <= max_days * 24
    if "day" in unit:
        return val <= max_days
    if "week" in unit:
        return False
    return True


class NaukriActiveScraper:
    BASE_URL = "https://www.naukri.com"

    def __init__(self, days: int = 2, headless: bool = True):
        self.days = days
        self.headless = headless
        self._playwright = None
        self._browser = None
        self._context = None
        self._page: Page | None = None

    async def __aenter__(self):
        self._playwright = await async_playwright().start()
        # Naukri requires headed (non-headless) mode to bypass bot detection
        self._browser = await self._playwright.chromium.launch(
            headless=False,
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

        # Visit homepage first — sets cookies, passes bot checks
        await self._page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=30000)
        await self._delay(2, 3)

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
        """Search via homepage form (type + Enter), then sort by date."""
        jobs: list[ActiveJob] = []
        try:
            # Type in the search box and press Enter — form submit bypasses bot detection
            search_box = await self._page.query_selector('input[placeholder*="skills"]')
            if not search_box:
                logger.error("Naukri: search box not found on homepage")
                return jobs
            await search_box.click()
            await self._delay(0.3, 0.6)
            await search_box.type(role, delay=80)
            await self._delay(0.5, 1)
            await search_box.press("Enter")
            await self._page.wait_for_load_state("domcontentloaded", timeout=15000)
            await self._delay(2, 3)

            # Click "Date" sort via the dropdown (avoids URL navigation which crashes the SRP)
            try:
                sort_btn = await self._page.query_selector(
                    "[class*='sort-droop-label'], [class*='sort-by-container']"
                )
                if sort_btn:
                    await sort_btn.click()
                    await self._delay(0.5, 1)
                    date_option = await self._page.query_selector(
                        "[class*='sort-droop-list'] li:nth-child(2), "
                        "[class*='sort-droop-list'] [value='date'], "
                        "[class*='sort-droop-list'] li"
                    )
                    if date_option:
                        await date_option.click()
                        await self._delay(2, 3)
            except Exception as e:
                logger.debug(f"Sort click failed (continuing without): {e}")

            await self._scroll(scrolls=3)
            raw = await self._extract_jobs()
            logger.info(f"Naukri: {len(raw)} raw cards on SRP")
            logger.info(f"Naukri: Found {len(raw)} raw jobs")

            for job_data in raw:
                if len(jobs) >= max_results:
                    break
                posted = job_data.get("posted", "")
                if posted and not _posted_within_days(posted, self.days):
                    continue
                jobs.append(ActiveJob(
                    title=job_data["title"],
                    company=job_data["company"],
                    location=job_data["location"],
                    posted=posted,
                    url=job_data["url"],
                    salary=job_data["salary"],
                    experience=job_data["exp"],
                    platform="naukri",
                ))

        except PlaywrightTimeout:
            logger.warning("Naukri search timed out")
        except Exception as e:
            logger.error(f"Naukri scrape failed: {e}")

        return jobs

    async def fetch_jds_parallel(self, jobs: list[ActiveJob], concurrency: int = 5) -> list[ActiveJob]:
        sem = asyncio.Semaphore(concurrency)

        async def _worker(job: ActiveJob, idx: int) -> ActiveJob:
            async with sem:
                page = await self._context.new_page()
                try:
                    print(f"  [Naukri {idx}/{len(jobs)}] {job.title} @ {job.company}")
                    await self._fetch_jd_on_page(page, job)
                finally:
                    await page.close()
            return job

        return await asyncio.gather(*[_worker(j, i + 1) for i, j in enumerate(jobs)])

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    async def _extract_jobs(self) -> list[dict]:
        """Run JS in-page to extract all job cards with confirmed selectors."""
        return await self._page.evaluate("""() => {
            const cards = document.querySelectorAll('.srp-jobtuple-wrapper');
            const results = [];
            const seen = new Set();
            cards.forEach((card) => {
                const titleEl = card.querySelector('a.title, a[class*="title"]');
                const title = titleEl?.innerText?.trim() || '';
                const url = titleEl?.href || '';
                if (!title || seen.has(url)) return;
                seen.add(url);
                const company = card.querySelector('a.comp-name, a[class*="comp-name"]')?.innerText?.trim() || '';
                const exp = card.querySelector('span.expwdth, li[class*="exp"] span')?.innerText?.trim() || '';
                const salary = card.querySelector('span[class*="sal"] span')?.innerText?.trim() || '';
                const location = card.querySelector('span.locWdth, li[class*="loc"] span')?.innerText?.trim() || '';
                const posted = card.querySelector('span.job-post-day, span[class*="postDay"]')?.innerText?.trim() || '';
                results.push({ title, company, exp, salary, location, posted, url });
            });
            return results;
        }""")

    async def _fetch_jd_on_page(self, page: Page, job: ActiveJob) -> ActiveJob:
        try:
            await page.goto(job.url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(random.uniform(1.0, 2.0))

            desc_el = await page.query_selector(
                ".job-desc, .dang-inner-html, "
                ".styles_JDC__dang-inner-html__h0K4t, section.job-desc"
            )
            desc = (await desc_el.inner_text()).strip() if desc_el else ""

            # Salary from detail page
            if not job.salary:
                sal_el = await page.query_selector(".salary .val, [class*='salary'] span")
                if sal_el:
                    job.salary = (await sal_el.inner_text()).strip()

            # Experience from detail page
            if not job.experience:
                exp_el = await page.query_selector(".exp .val, [class*='exp'] span")
                if exp_el:
                    job.experience = (await exp_el.inner_text()).strip()

            if desc:
                job.description = desc
                job.skills = extract_skills(desc)
                if not job.salary:
                    job.salary = extract_salary(desc)
                if not job.experience:
                    job.experience = extract_experience(desc)

        except Exception as e:
            logger.warning(f"Naukri JD fetch failed for {job.url}: {e}")

        return job

    async def _scroll(self, scrolls: int = 3):
        for _ in range(scrolls):
            await self._page.evaluate("window.scrollBy(0, window.innerHeight)")
            await self._delay(0.8, 1.5)

    async def _delay(self, lo: float = 1.0, hi: float = 2.5):
        await asyncio.sleep(random.uniform(lo, hi))
