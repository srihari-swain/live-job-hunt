import json
import logging
import re
from urllib.parse import quote_plus
from playwright.async_api import TimeoutError as PlaywrightTimeout
from scrapers.base_scraper import BaseScraper
from core.models import JobListing, Platform
from config import settings

logger = logging.getLogger(__name__)


class LinkedInScraper(BaseScraper):
    platform = Platform.LINKEDIN
    base_url = "https://www.linkedin.com"

    async def login(self) -> bool:
        """Login to LinkedIn using email/password."""
        try:
            await self._page.goto(f"{self.base_url}/login", wait_until="domcontentloaded")
            await self._random_delay(1, 2)

            # Check if already logged in (cookie session)
            if "/feed" in self._page.url or "/jobs" in self._page.url:
                logger.info("LinkedIn: Already logged in via cookies")
                return True

            # Fill login form
            await self._page.fill('#username', settings.linkedin_email)
            await self._random_delay(0.5, 1)
            await self._page.fill('#password', settings.linkedin_password)
            await self._random_delay(0.5, 1)

            # Submit
            await self._page.click('button[type="submit"]')
            await self._page.wait_for_load_state("domcontentloaded", timeout=15000)
            await self._random_delay(2, 4)

            # Verify login success
            if "/feed" in self._page.url or "/jobs" in self._page.url:
                logger.info("LinkedIn: Login successful")
                await self._save_cookies()
                return True

            # Check for security challenge
            if "checkpoint" in self._page.url or "challenge" in self._page.url:
                logger.warning("LinkedIn: Security challenge detected. Manual intervention may be needed.")
                return False

            logger.warning(f"LinkedIn: Unexpected post-login URL: {self._page.url}")
            return False

        except Exception as e:
            logger.error(f"LinkedIn login failed: {e}")
            return False

    async def search_jobs(self, query: str, location: str, max_results: int = 25) -> list[JobListing]:
        """Search LinkedIn jobs and return listings. Works without login."""
        jobs = []
        encoded_query = quote_plus(query)
        encoded_location = quote_plus(location)

        # Use public guest job search URL (no login required)
        search_url = (
            f"{self.base_url}/jobs/search/"
            f"?keywords={encoded_query}"
            f"&location={encoded_location}"
            f"&sortBy=DD"  # Sort by date
        )

        try:
            await self._page.goto(search_url, wait_until="domcontentloaded")
            await self._random_delay(2, 4)
            await self._scroll_page(scrolls=3)

            # Parse job cards — supports both logged-in and guest selectors
            job_cards = await self._page.query_selector_all(
                ".job-card-container, .jobs-search-results__list-item, "
                ".base-card, .base-search-card"
            )

            for card in job_cards[:max_results]:
                try:
                    job = await self._parse_job_card(card)
                    if job:
                        jobs.append(job)
                except Exception as e:
                    logger.debug(f"Failed to parse job card: {e}")
                    continue

            logger.info(f"LinkedIn: Found {len(jobs)} jobs for '{query}' in '{location}'")

        except PlaywrightTimeout:
            logger.warning(f"LinkedIn: Timeout searching for '{query}' in '{location}'")
        except Exception as e:
            logger.error(f"LinkedIn search failed: {e}")

        return jobs

    async def _parse_job_card(self, card) -> JobListing | None:
        """Extract job info from a LinkedIn job card element (works for both guest and logged-in views)."""
        try:
            # Title — guest pages use .base-search-card__title, logged-in uses .job-card-list__title
            title_el = await card.query_selector(
                ".job-card-list__title, .job-card-container__link, "
                "a.job-card-list__title--link, "
                ".base-search-card__title, h3.base-search-card__title"
            )
            title = (await title_el.inner_text()).strip() if title_el else ""

            # Company — guest uses .base-search-card__subtitle
            company_el = await card.query_selector(
                ".job-card-container__primary-description, .artdeco-entity-lockup__subtitle, "
                ".base-search-card__subtitle, h4.base-search-card__subtitle, "
                "a.hidden-nested-link"
            )
            company = (await company_el.inner_text()).strip() if company_el else ""

            # Location — guest uses .job-search-card__location
            location_el = await card.query_selector(
                ".job-card-container__metadata-wrapper, .artdeco-entity-lockup__caption, "
                ".job-search-card__location, span.job-search-card__location"
            )
            location = (await location_el.inner_text()).strip() if location_el else ""

            # URL — guest cards use a.base-card__full-link
            link_el = await card.query_selector(
                "a[href*='/jobs/view/'], a.base-card__full-link, a.base-search-card--link"
            )
            href = await link_el.get_attribute("href") if link_el else ""
            url = f"{self.base_url}{href}" if href and not href.startswith("http") else href

            # Clean URL (remove tracking params)
            if url and "?" in url:
                url = url.split("?")[0]

            if not title or not url:
                return None

            return JobListing(
                title=title,
                company=company,
                location=location,
                url=url,
                platform=Platform.LINKEDIN,
                is_easy_apply=False,  # Can't determine without login
            )

        except Exception as e:
            logger.debug(f"Error parsing LinkedIn card: {e}")
            return None

    async def get_job_details(self, job: JobListing) -> JobListing:
        """Navigate to job page and extract full JD. Works for both guest and logged-in pages."""
        try:
            await self._page.goto(job.url, wait_until="domcontentloaded")
            await self._random_delay(2, 3)

            # Click "Show more" if present (logged-in view)
            try:
                show_more = await self._page.query_selector(
                    "button.jobs-description__footer-button, "
                    "button[aria-label='Show more'], "
                    "button.show-more-less-html__button"
                )
                if show_more:
                    await show_more.click()
                    await self._random_delay(0.5, 1)
            except Exception:
                pass

            # Extract full description — try multiple selectors for guest vs logged-in
            description = ""
            desc_selectors = [
                ".jobs-description__content",
                ".jobs-box__html-content",
                "#job-details",
                ".show-more-less-html__markup",           # guest view
                ".description__text",                      # guest view
                "section.description .show-more-less-html", # guest view
                "article .description",
            ]
            for sel in desc_selectors:
                try:
                    el = await self._page.query_selector(sel)
                    if el:
                        description = (await el.inner_text()).strip()
                        if len(description) > 50:
                            break
                except Exception:
                    continue

            if description:
                job.description = description

            # Extract skills from description text
            if job.description:
                job.skills_required = self._extract_skills_from_text(job.description)

            logger.info(f"LinkedIn: Got JD for '{job.title}' at {job.company} ({len(job.skills_required)} skills found)")

        except Exception as e:
            logger.warning(f"Failed to get LinkedIn job details: {e}")

        return job

    def _extract_skills_from_text(self, text: str) -> list[str]:
        """Extract common tech skills from job description text."""
        known_skills = [
            "python", "javascript", "typescript", "java", "go", "rust", "c++",
            "react", "angular", "vue", "node.js", "next.js", "fastapi", "django", "flask",
            "aws", "azure", "gcp", "docker", "kubernetes", "terraform",
            "postgresql", "mongodb", "redis", "kafka", "elasticsearch",
            "langchain", "langgraph", "langsmith", "openai", "llm", "gpt",
            "machine learning", "deep learning", "nlp", "computer vision",
            "pytorch", "tensorflow", "hugging face", "transformers",
            "rag", "vector database", "embeddings", "fine-tuning", "lora",
            "ci/cd", "git", "linux", "rest api", "graphql", "microservices",
            "sql", "nosql", "data engineering", "mlops", "devops",
            "agile", "scrum", "jira",
        ]

        text_lower = text.lower()
        found = []
        for skill in known_skills:
            if skill in text_lower:
                found.append(skill)

        return found
