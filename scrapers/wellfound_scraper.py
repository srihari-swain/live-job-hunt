import logging
from urllib.parse import quote_plus
from playwright.async_api import TimeoutError as PlaywrightTimeout
from scrapers.base_scraper import BaseScraper
from core.models import JobListing, Platform
from config import settings

logger = logging.getLogger(__name__)


class WellfoundScraper(BaseScraper):
    platform = Platform.WELLFOUND
    base_url = "https://wellfound.com"

    async def login(self) -> bool:
        """Login to Wellfound using email/password."""
        try:
            await self._page.goto(f"{self.base_url}/login", wait_until="domcontentloaded")
            await self._random_delay(2, 3)

            # Check if already logged in
            if await self._page.query_selector("[data-test='UserAvatar'], .styles_avatar"):
                logger.info("Wellfound: Already logged in via cookies")
                return True

            # Fill login form
            email_input = await self._page.query_selector(
                "input[name='email'], input[type='email'], input[placeholder*='Email' i]"
            )
            if email_input:
                await email_input.fill(settings.wellfound_email)
                await self._random_delay(0.5, 1)

            pwd_input = await self._page.query_selector(
                "input[name='password'], input[type='password']"
            )
            if pwd_input:
                await pwd_input.fill(settings.wellfound_password)
                await self._random_delay(0.5, 1)

            # Submit
            login_btn = await self._page.query_selector(
                "button[type='submit'], button:has-text('Log in'), button:has-text('Sign in')"
            )
            if login_btn:
                await login_btn.click()
                await self._page.wait_for_load_state("domcontentloaded", timeout=15000)
                await self._random_delay(3, 5)

            # Verify
            if await self._page.query_selector("[data-test='UserAvatar'], .styles_avatar"):
                logger.info("Wellfound: Login successful")
                await self._save_cookies()
                return True

            logger.warning(f"Wellfound: Login may have failed. URL: {self._page.url}")
            return False

        except Exception as e:
            logger.error(f"Wellfound login failed: {e}")
            return False

    async def search_jobs(self, query: str, location: str, max_results: int = 25) -> list[JobListing]:
        """Search Wellfound for startup jobs."""
        jobs = []

        # Wellfound uses role-based search
        search_url = (
            f"{self.base_url}/jobs"
            f"?role={quote_plus(query)}"
            f"&location={quote_plus(location)}"
        )

        try:
            await self._page.goto(search_url, wait_until="domcontentloaded")
            await self._random_delay(2, 4)
            await self._scroll_page(scrolls=4)

            # Parse job cards
            job_cards = await self._page.query_selector_all(
                "[data-test='StartupResult'], "
                ".styles_result__rPRSS, "
                ".styles_jobListing, "
                "div[class*='JobListing']"
            )

            # Fallback: try broader selectors
            if not job_cards:
                job_cards = await self._page.query_selector_all(
                    "a[href*='/jobs/'], div.mb-6"
                )

            for card in job_cards[:max_results]:
                try:
                    job = await self._parse_job_card(card)
                    if job:
                        jobs.append(job)
                except Exception as e:
                    logger.debug(f"Failed to parse Wellfound job card: {e}")
                    continue

            logger.info(f"Wellfound: Found {len(jobs)} jobs for '{query}' in '{location}'")

        except PlaywrightTimeout:
            logger.warning(f"Wellfound: Timeout searching for '{query}' in '{location}'")
        except Exception as e:
            logger.error(f"Wellfound search failed: {e}")

        return jobs

    async def _parse_job_card(self, card) -> JobListing | None:
        """Extract job info from a Wellfound job card."""
        try:
            # Title
            title_el = await card.query_selector(
                "h2, [data-test='JobListingTitle'], a[class*='title']"
            )
            title = (await title_el.inner_text()).strip() if title_el else ""

            # Company
            company_el = await card.query_selector(
                "h3, [data-test='StartupName'], a[class*='company']"
            )
            company = (await company_el.inner_text()).strip() if company_el else ""

            # Location
            location_el = await card.query_selector(
                "[class*='location'], span:has-text('Remote'), span:has-text('India')"
            )
            location = (await location_el.inner_text()).strip() if location_el else ""

            # Salary / Equity
            salary_el = await card.query_selector("[class*='salary'], [class*='compensation']")
            salary = (await salary_el.inner_text()).strip() if salary_el else ""

            # URL
            link_el = await card.query_selector("a[href*='/jobs/'], a[href*='/l/']")
            href = await link_el.get_attribute("href") if link_el else ""
            if href and not href.startswith("http"):
                url = f"{self.base_url}{href}"
            else:
                url = href or ""

            if not title or not url:
                return None

            return JobListing(
                title=title,
                company=company,
                location=location,
                url=url,
                salary_range=salary,
                platform=Platform.WELLFOUND,
            )

        except Exception as e:
            logger.debug(f"Error parsing Wellfound card: {e}")
            return None

    async def get_job_details(self, job: JobListing) -> JobListing:
        """Navigate to Wellfound job page and extract full details."""
        try:
            await self._page.goto(job.url, wait_until="domcontentloaded")
            await self._random_delay(2, 3)

            # Description
            desc_el = await self._page.query_selector(
                "[data-test='JobDescription'], "
                ".styles_description, "
                "div[class*='description'], "
                "section.job-description"
            )
            if desc_el:
                job.description = (await desc_el.inner_text()).strip()

            # Skills
            skill_tags = await self._page.query_selector_all(
                "[data-test='SkillTag'], span[class*='skill'], .tag"
            )
            if skill_tags:
                job.skills_required = []
                for tag in skill_tags:
                    text = (await tag.inner_text()).strip()
                    if text:
                        job.skills_required.append(text)

            # Salary/Equity from detail page
            if not job.salary_range:
                salary_el = await self._page.query_selector(
                    "[class*='compensation'], [class*='salary']"
                )
                if salary_el:
                    job.salary_range = (await salary_el.inner_text()).strip()

            # Company size, funding stage
            meta_els = await self._page.query_selector_all(
                "[data-test='CompanyMeta'] span, .styles_company-meta span"
            )
            meta_info = []
            for el in meta_els:
                text = (await el.inner_text()).strip()
                if text:
                    meta_info.append(text)

            if meta_info:
                job.description = f"Company Info: {', '.join(meta_info)}\n\n{job.description}"

            logger.info(f"Wellfound: Got details for '{job.title}' at {job.company}")

        except Exception as e:
            logger.warning(f"Failed to get Wellfound job details: {e}")

        return job
