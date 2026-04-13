import asyncio
import logging
import random
from playwright.async_api import Page, TimeoutError as PlaywrightTimeout
from appliers.base_applier import BaseApplier
from core.models import JobListing, Platform
from config import settings

logger = logging.getLogger(__name__)


class NaukriApplier(BaseApplier):
    platform = Platform.NAUKRI

    async def apply(
        self,
        page: Page,
        job: JobListing,
        resume_path: str,
        cover_letter: str = "",
        profile_data: dict | None = None,
    ) -> bool:
        """Apply to a Naukri job listing."""
        try:
            # Navigate to job page
            await page.goto(job.url, wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(2, 3))

            # Find Apply button
            apply_btn = await page.query_selector(
                "button#apply-button, "
                "button:has-text('Apply'), "
                "button.apply-button, "
                "a:has-text('Apply on company site')"
            )

            if not apply_btn:
                logger.info(f"Naukri: No apply button found for '{job.title}' — skipping")
                return False

            # Check if it redirects to external site
            btn_text = (await apply_btn.inner_text()).strip().lower()
            if "company site" in btn_text or "external" in btn_text:
                logger.info(f"Naukri: External application for '{job.title}' — skipping")
                return False

            # Check if already applied
            if "applied" in btn_text:
                logger.info(f"Naukri: Already applied to '{job.title}'")
                return False

            if settings.dry_run:
                logger.info(f"Naukri [DRY RUN]: Would apply to '{job.title}' at {job.company}")
                return True

            await apply_btn.click()
            await asyncio.sleep(random.uniform(2, 3))

            # Handle post-click scenarios

            # Scenario 1: Direct application (one-click)
            success_msg = await page.query_selector(
                ".apply-message, .chatbot-message-success, "
                ":has-text('Application Submitted'), :has-text('Successfully Applied')"
            )
            if success_msg:
                logger.info(f"Naukri: Applied to '{job.title}' at {job.company}")
                return True

            # Scenario 2: Chatbot/Questionnaire appears
            chatbot = await page.query_selector(
                ".chatbot-container, .apply-questionnaire, .screening-questions"
            )
            if chatbot:
                await self._handle_questionnaire(page, profile_data or {})

            # Scenario 3: Resume upload required
            file_input = await page.query_selector("input[type='file']")
            if file_input:
                await file_input.set_input_files(resume_path)
                await asyncio.sleep(random.uniform(1, 2))

            # Try to submit
            submit_btn = await page.query_selector(
                "button:has-text('Submit'), button:has-text('Apply'), "
                "button[type='submit']"
            )
            if submit_btn:
                await submit_btn.click()
                await asyncio.sleep(random.uniform(2, 3))
                logger.info(f"Naukri: Applied to '{job.title}' at {job.company}")
                return True

            logger.warning(f"Naukri: Could not complete application for '{job.title}'")
            return False

        except PlaywrightTimeout:
            logger.error(f"Naukri: Timeout applying to '{job.title}'")
            return False
        except Exception as e:
            logger.error(f"Naukri: Error applying to '{job.title}': {e}")
            return False

    async def _handle_questionnaire(self, page: Page, profile: dict):
        """Handle Naukri screening questions/chatbot."""
        try:
            # Try answering common questions
            questions = await page.query_selector_all(
                ".chatbot-question, .question-container, .screening-question"
            )

            for q in questions:
                q_text = (await q.inner_text()).strip().lower()

                # Experience questions
                if "experience" in q_text or "years" in q_text:
                    input_el = await q.query_selector("input, select")
                    if input_el:
                        tag = await input_el.evaluate("el => el.tagName")
                        if tag == "SELECT":
                            await input_el.select_option(index=1)
                        else:
                            await input_el.fill("2")

                # Salary questions
                elif "salary" in q_text or "ctc" in q_text or "compensation" in q_text:
                    input_el = await q.query_selector("input")
                    if input_el:
                        await input_el.fill(str(settings.expected_salary_min // 100000))

                # Notice period
                elif "notice" in q_text:
                    input_el = await q.query_selector("input, select")
                    if input_el:
                        tag = await input_el.evaluate("el => el.tagName")
                        if tag == "SELECT":
                            await input_el.select_option(index=1)
                        else:
                            await input_el.fill("30")

                # Location preference
                elif "relocate" in q_text or "location" in q_text:
                    yes_btn = await q.query_selector(
                        "input[value='Yes'], label:has-text('Yes')"
                    )
                    if yes_btn:
                        await yes_btn.click()

                await asyncio.sleep(random.uniform(0.5, 1))

        except Exception as e:
            logger.warning(f"Naukri: Error handling questionnaire: {e}")
