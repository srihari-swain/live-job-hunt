import logging
import re
from urllib.parse import quote_plus
from playwright.async_api import TimeoutError as PlaywrightTimeout
from scrapers.base_scraper import BaseScraper
from core.models import JobListing, Platform
from config import settings

logger = logging.getLogger(__name__)


class NaukriScraper(BaseScraper):
    platform = Platform.NAUKRI
    base_url = "https://www.naukri.com"

    async def login(self) -> bool:
        """Login to Naukri using email/password."""
        try:
            await self._page.goto(f"{self.base_url}/nlogin/login", wait_until="domcontentloaded")
            await self._random_delay(2, 3)

            # Check if already logged in
            if await self._page.query_selector(".nI-gNb-drawer__icon, .user-info"):
                logger.info("Naukri: Already logged in via cookies")
                return True

            # Fill login form
            email_input = await self._page.query_selector("input[placeholder*='Email' i], input#usernameField")
            if email_input:
                await email_input.fill(settings.naukri_email)
                await self._random_delay(0.5, 1)

            pwd_input = await self._page.query_selector("input[type='password'], input#passwordField")
            if pwd_input:
                await pwd_input.fill(settings.naukri_password)
                await self._random_delay(0.5, 1)

            # Submit
            login_btn = await self._page.query_selector(
                "button[type='submit'], button:has-text('Login')"
            )
            if login_btn:
                await login_btn.click()
                await self._page.wait_for_load_state("domcontentloaded", timeout=15000)
                await self._random_delay(3, 5)

            # Verify login
            if await self._page.query_selector(".nI-gNb-drawer__icon, .user-info"):
                logger.info("Naukri: Login successful")
                await self._save_cookies()
                return True

            logger.warning(f"Naukri: Login may have failed. URL: {self._page.url}")
            return False

        except Exception as e:
            logger.error(f"Naukri login failed: {e}")
            return False

    async def search_jobs(self, query: str, location: str, max_results: int = 25) -> list[JobListing]:
        """Search Naukri for jobs."""
        jobs = []
        # Naukri URL format: naukri.com/ai-engineer-jobs-in-mumbai
        query_slug = query.lower().replace(" ", "-")
        location_slug = location.lower().replace(" ", "-")

        search_url = f"{self.base_url}/{query_slug}-jobs-in-{location_slug}?sort=date"

        try:
            await self._page.goto(search_url, wait_until="domcontentloaded")
            await self._random_delay(2, 4)
            await self._scroll_page(scrolls=3)

            # Parse job cards
            job_cards = await self._page.query_selector_all(
                "article.jobTuple, .srp-jobtuple-wrapper, .cust-job-tuple"
            )

            # Fallback selector
            if not job_cards:
                job_cards = await self._page.query_selector_all("[data-job-id], .jobTupleHeader")

            for card in job_cards[:max_results]:
                try:
                    job = await self._parse_job_card(card)
                    if job:
                        jobs.append(job)
                except Exception as e:
                    logger.debug(f"Failed to parse Naukri job card: {e}")
                    continue

            logger.info(f"Naukri: Found {len(jobs)} jobs for '{query}' in '{location}'")

        except PlaywrightTimeout:
            logger.warning(f"Naukri: Timeout searching for '{query}' in '{location}'")
        except Exception as e:
            logger.error(f"Naukri search failed: {e}")

        return jobs

    async def _parse_job_card(self, card) -> JobListing | None:
        """Extract job info from a Naukri job card."""
        try:
            # Title
            title_el = await card.query_selector(
                "a.title, .jobTupleHeader a, a.title-href, .row1 a"
            )
            title = (await title_el.inner_text()).strip() if title_el else ""

            # Company
            company_el = await card.query_selector(
                "a.subTitle, .comp-name, .companyInfo a"
            )
            company = (await company_el.inner_text()).strip() if company_el else ""

            # Location
            location_el = await card.query_selector(
                ".locWdth, .loc-wrap, .location span, .ni-gnb-loc-icon + span"
            )
            location = (await location_el.inner_text()).strip() if location_el else ""

            # Experience
            exp_el = await card.query_selector(".expwdth, .exp-wrap, .experience span")
            experience = (await exp_el.inner_text()).strip() if exp_el else ""

            # Salary
            salary_el = await card.query_selector(".sal-wrap, .salary span, .ni-gnb-sal")
            salary = (await salary_el.inner_text()).strip() if salary_el else ""

            # URL
            link_el = await card.query_selector("a.title, .jobTupleHeader a, a.title-href")
            href = await link_el.get_attribute("href") if link_el else ""
            url = href if href and href.startswith("http") else f"{self.base_url}{href}"

            # Skills/Tags
            skill_tags = await card.query_selector_all(".tag-li, .skill-tag, .tags-gt span")
            skills = []
            for tag in skill_tags:
                text = (await tag.inner_text()).strip()
                if text:
                    skills.append(text)

            if not title or not url:
                return None

            return JobListing(
                title=title,
                company=company,
                location=location,
                url=url,
                salary_range=salary,
                skills_required=skills,
                experience_required=experience,
                platform=Platform.NAUKRI,
            )

        except Exception as e:
            logger.debug(f"Error parsing Naukri card: {e}")
            return None

    async def get_job_details(self, job: JobListing) -> JobListing:
        """Navigate to Naukri job page and extract full details."""
        try:
            await self._page.goto(job.url, wait_until="domcontentloaded")
            await self._random_delay(2, 3)

            # Description
            desc_el = await self._page.query_selector(
                ".job-desc, .dang-inner-html, .styles_JDC__dang-inner-html__h0K4t, section.job-desc"
            )
            if desc_el:
                job.description = (await desc_el.inner_text()).strip()

            # Skills (from detail page)
            skill_tags = await self._page.query_selector_all(
                ".key-skill a, .chip-body span, .tags-gt span"
            )
            if skill_tags:
                job.skills_required = []
                for tag in skill_tags:
                    text = (await tag.inner_text()).strip()
                    if text:
                        job.skills_required.append(text)

            # Salary (from detail page)
            if not job.salary_range:
                salary_el = await self._page.query_selector(
                    ".salary .val, .styles_jhc__salary__jdfEC"
                )
                if salary_el:
                    job.salary_range = (await salary_el.inner_text()).strip()

            # Experience
            if not job.experience_required:
                exp_el = await self._page.query_selector(
                    ".exp .val, .styles_jhc__exp__k_giM"
                )
                if exp_el:
                    job.experience_required = (await exp_el.inner_text()).strip()

            logger.info(f"Naukri: Got details for '{job.title}' at {job.company}")

        except Exception as e:
            logger.warning(f"Failed to get Naukri job details: {e}")

        return job
