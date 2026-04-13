import asyncio
import logging
import random
from playwright.async_api import Page, TimeoutError as PlaywrightTimeout
from appliers.base_applier import BaseApplier
from core.models import JobListing, Platform
from config import settings

logger = logging.getLogger(__name__)


class LinkedInApplier(BaseApplier):
    platform = Platform.LINKEDIN

    async def apply(
        self,
        page: Page,
        job: JobListing,
        resume_path: str,
        cover_letter: str = "",
        profile_data: dict | None = None,
    ) -> bool:
        """Apply to a LinkedIn Easy Apply job."""
        profile = profile_data or {}

        try:
            # Navigate to job page
            await page.goto(job.url, wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(2, 3))

            # Find and click Easy Apply button
            easy_apply_btn = await page.query_selector(
                "button.jobs-apply-button, "
                "button:has-text('Easy Apply'), "
                "button[aria-label*='Easy Apply']"
            )

            if not easy_apply_btn:
                logger.info(f"LinkedIn: No Easy Apply button for '{job.title}' — skipping")
                return False

            await easy_apply_btn.click()
            await asyncio.sleep(random.uniform(1.5, 2.5))

            # Handle multi-step Easy Apply form
            max_steps = 8
            for step in range(max_steps):
                await asyncio.sleep(random.uniform(1, 2))

                # Check if modal is open
                modal = await page.query_selector(
                    ".jobs-easy-apply-modal, [data-test-modal-id='easy-apply-modal']"
                )
                if not modal:
                    break

                # Fill any contact info fields
                await self._fill_contact_fields(page, profile)

                # Upload resume if file input is present
                await self._upload_file(
                    page,
                    "input[type='file'][name*='resume'], input[type='file']",
                    resume_path,
                )

                # Fill additional questions
                await self._answer_questions(page, profile, cover_letter)

                # Check for submit vs next button
                submit_btn = await page.query_selector(
                    "button[aria-label*='Submit'], button:has-text('Submit application')"
                )

                if submit_btn:
                    if settings.dry_run:
                        logger.info(f"LinkedIn [DRY RUN]: Would submit application for '{job.title}'")
                        # Close the modal
                        dismiss_btn = await page.query_selector(
                            "button[aria-label='Dismiss'], button:has-text('Discard')"
                        )
                        if dismiss_btn:
                            await dismiss_btn.click()
                            # Confirm discard
                            confirm = await page.query_selector("button:has-text('Discard')")
                            if confirm:
                                await confirm.click()
                        return True

                    await submit_btn.click()
                    await asyncio.sleep(random.uniform(2, 3))
                    logger.info(f"LinkedIn: Applied to '{job.title}' at {job.company}")
                    return True

                # Click "Next" or "Review" to advance
                next_btn = await page.query_selector(
                    "button[aria-label*='Continue'], "
                    "button:has-text('Next'), "
                    "button:has-text('Review')"
                )
                if next_btn:
                    await next_btn.click()
                else:
                    logger.warning(f"LinkedIn: No next/submit button at step {step + 1}")
                    break

            logger.warning(f"LinkedIn: Could not complete application for '{job.title}'")
            return False

        except PlaywrightTimeout:
            logger.error(f"LinkedIn: Timeout applying to '{job.title}'")
            return False
        except Exception as e:
            logger.error(f"LinkedIn: Error applying to '{job.title}': {e}")
            return False

    async def _fill_contact_fields(self, page: Page, profile: dict):
        """Fill contact info fields if empty."""
        field_map = {
            "input[name*='phone'], input[label*='phone' i]": profile.get("phone", settings.naukri_email),
            "input[name*='email'], input[label*='email' i]": profile.get("email", ""),
        }

        for selector, value in field_map.items():
            if value:
                try:
                    el = await page.query_selector(selector)
                    if el:
                        current = await el.input_value()
                        if not current.strip():
                            await el.fill(value)
                except Exception:
                    pass

    async def _answer_questions(self, page: Page, profile: dict, cover_letter: str):
        """Answer common Easy Apply questions."""
        # Years of experience
        exp_input = await page.query_selector(
            "input[label*='years' i], input[aria-label*='years of experience' i]"
        )
        if exp_input:
            current = await exp_input.input_value()
            if not current.strip():
                await exp_input.fill("2")

        # Salary expectation
        salary_input = await page.query_selector(
            "input[label*='salary' i], input[aria-label*='salary' i], "
            "input[label*='compensation' i]"
        )
        if salary_input:
            current = await salary_input.input_value()
            if not current.strip():
                await salary_input.fill(str(settings.expected_salary_min))

        # Work authorization / visa
        visa_select = await page.query_selector(
            "select[label*='authorized' i], select[aria-label*='authorized' i]"
        )
        if visa_select:
            await visa_select.select_option(index=0)

        # Yes/No radio buttons — try selecting "Yes" for authorization
        yes_radio = await page.query_selector(
            "input[type='radio'][value='Yes'], label:has-text('Yes') input[type='radio']"
        )
        if yes_radio:
            await yes_radio.click()

        # Cover letter text area
        if cover_letter:
            cover_input = await page.query_selector(
                "textarea[label*='cover' i], textarea[name*='cover' i], "
                "textarea[aria-label*='cover' i], textarea[placeholder*='cover' i]"
            )
            if cover_input:
                await cover_input.fill(cover_letter)

        # Handle dropdowns (select first non-empty option as fallback)
        selects = await page.query_selector_all("select:not([style*='display: none'])")
        for select in selects:
            try:
                options = await select.query_selector_all("option")
                if len(options) > 1:
                    # Check if no option is selected
                    selected = await select.evaluate("el => el.value")
                    if not selected:
                        await select.select_option(index=1)
            except Exception:
                pass
