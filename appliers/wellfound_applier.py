import asyncio
import logging
import random
from playwright.async_api import Page, TimeoutError as PlaywrightTimeout
from appliers.base_applier import BaseApplier
from core.models import JobListing, Platform
from config import settings

logger = logging.getLogger(__name__)


class WellfoundApplier(BaseApplier):
    platform = Platform.WELLFOUND

    async def apply(
        self,
        page: Page,
        job: JobListing,
        resume_path: str,
        cover_letter: str = "",
        profile_data: dict | None = None,
    ) -> bool:
        """Apply to a Wellfound/AngelList job listing."""
        try:
            # Navigate to job page
            await page.goto(job.url, wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(2, 3))

            # Find Apply button
            apply_btn = await page.query_selector(
                "button:has-text('Apply Now'), "
                "button:has-text('Apply'), "
                "button[data-test='ApplyButton'], "
                "a:has-text('Apply Now')"
            )

            if not apply_btn:
                logger.info(f"Wellfound: No apply button found for '{job.title}' — skipping")
                return False

            # Check if already applied
            btn_text = (await apply_btn.inner_text()).strip().lower()
            if "applied" in btn_text:
                logger.info(f"Wellfound: Already applied to '{job.title}'")
                return False

            if settings.dry_run:
                logger.info(f"Wellfound [DRY RUN]: Would apply to '{job.title}' at {job.company}")
                return True

            await apply_btn.click()
            await asyncio.sleep(random.uniform(2, 3))

            # Handle application form
            await self._fill_application_form(page, resume_path, cover_letter, profile_data or {})

            # Submit
            submit_btn = await page.query_selector(
                "button:has-text('Submit Application'), "
                "button:has-text('Submit'), "
                "button[type='submit']"
            )

            if submit_btn:
                await submit_btn.click()
                await asyncio.sleep(random.uniform(2, 3))

                # Check for success
                success = await page.query_selector(
                    ":has-text('Application submitted'), "
                    ":has-text('Successfully applied'), "
                    ".success-message"
                )
                if success:
                    logger.info(f"Wellfound: Applied to '{job.title}' at {job.company}")
                    return True

                # Assume success if no error appeared
                error = await page.query_selector(".error-message, .alert-danger")
                if not error:
                    logger.info(f"Wellfound: Likely applied to '{job.title}' at {job.company}")
                    return True

            logger.warning(f"Wellfound: Could not complete application for '{job.title}'")
            return False

        except PlaywrightTimeout:
            logger.error(f"Wellfound: Timeout applying to '{job.title}'")
            return False
        except Exception as e:
            logger.error(f"Wellfound: Error applying to '{job.title}': {e}")
            return False

    async def _fill_application_form(
        self, page: Page, resume_path: str, cover_letter: str, profile: dict
    ):
        """Fill the Wellfound application form."""
        try:
            # Upload resume
            file_input = await page.query_selector(
                "input[type='file'][accept*='pdf'], input[type='file']"
            )
            if file_input:
                await file_input.set_input_files(resume_path)
                await asyncio.sleep(random.uniform(1, 2))

            # Cover letter
            if cover_letter:
                cover_input = await page.query_selector(
                    "textarea[name*='cover' i], "
                    "textarea[placeholder*='cover' i], "
                    "textarea[placeholder*='why' i], "
                    "textarea[name*='note' i]"
                )
                if cover_input:
                    await cover_input.fill(cover_letter)

            # LinkedIn URL
            linkedin_input = await page.query_selector(
                "input[name*='linkedin' i], input[placeholder*='linkedin' i]"
            )
            if linkedin_input:
                current = await linkedin_input.input_value()
                if not current.strip():
                    await linkedin_input.fill("https://linkedin.com/in/srihari-swain")

            # GitHub URL
            github_input = await page.query_selector(
                "input[name*='github' i], input[placeholder*='github' i]"
            )
            if github_input:
                current = await github_input.input_value()
                if not current.strip():
                    await github_input.fill("https://github.com/srihari-swain")

            # Portfolio/Website
            website_input = await page.query_selector(
                "input[name*='website' i], input[name*='portfolio' i], "
                "input[placeholder*='website' i]"
            )
            if website_input:
                current = await website_input.input_value()
                if not current.strip():
                    links = profile.get("links", [])
                    if links:
                        await website_input.fill(links[0])

            # Phone
            await self._safe_fill(
                page,
                "input[name*='phone' i], input[type='tel']",
                profile.get("phone", "+91 9348582280"),
            )

            # Answer any additional questions
            await self._answer_questions(page)

        except Exception as e:
            logger.warning(f"Wellfound: Error filling application form: {e}")

    async def _answer_questions(self, page: Page):
        """Answer common Wellfound application questions."""
        try:
            # Willing to relocate
            relocate = await page.query_selector(
                "input[type='radio'][value='yes'], "
                "label:has-text('Yes') input[type='radio']"
            )
            if relocate:
                await relocate.click()

            # Years of experience - fill text inputs
            exp_inputs = await page.query_selector_all(
                "input[label*='experience' i], input[aria-label*='experience' i]"
            )
            for inp in exp_inputs:
                current = await inp.input_value()
                if not current.strip():
                    await inp.fill("2")

            # Select dropdowns
            selects = await page.query_selector_all("select")
            for select in selects:
                try:
                    selected = await select.evaluate("el => el.value")
                    if not selected:
                        options = await select.query_selector_all("option")
                        if len(options) > 1:
                            await select.select_option(index=1)
                except Exception:
                    pass

        except Exception as e:
            logger.debug(f"Wellfound: Error answering questions: {e}")
