import asyncio
import logging
from datetime import datetime

from config import settings
from core.models import (
    JobListing, Application, ApplicationStatus, ScrapeRun, Platform, RunMode,
)
from core.resume_profile import load_profile
from core.job_matcher import match_job
from storage.database import (
    init_db, get_session, save_job, save_application,
    update_application_status, save_scrape_run, complete_scrape_run,
    is_job_already_applied,
)
from scrapers.linkedin_scraper import LinkedInScraper
from scrapers.naukri_scraper import NaukriScraper
from scrapers.wellfound_scraper import WellfoundScraper
from appliers.linkedin_applier import LinkedInApplier
from appliers.naukri_applier import NaukriApplier
from appliers.wellfound_applier import WellfoundApplier
from agents.cover_letter_agent import generate_cover_letter

logger = logging.getLogger(__name__)

SCRAPER_MAP = {
    Platform.LINKEDIN: LinkedInScraper,
    Platform.NAUKRI: NaukriScraper,
    Platform.WELLFOUND: WellfoundScraper,
}

APPLIER_MAP = {
    Platform.LINKEDIN: LinkedInApplier(),
    Platform.NAUKRI: NaukriApplier(),
    Platform.WELLFOUND: WellfoundApplier(),
}


async def run_platform(
    platform: Platform,
    mode: RunMode,
    max_jobs_per_query: int = 25,
) -> dict:
    """Run scrape→match→apply pipeline for a single platform."""
    profile = load_profile()
    session = get_session()
    stats = {"scraped": 0, "matched": 0, "applied": 0, "errors": 0}

    scraper_cls = SCRAPER_MAP[platform]

    async with scraper_cls() as scraper:
        # Login only needed for apply mode — scraping works without credentials
        if mode == RunMode.FULL_AUTO:
            logged_in = await scraper.login()
            if not logged_in:
                logger.error(f"{platform.value}: Login failed — skipping")
                return stats
        else:
            logger.info(f"{platform.value}: Scraping without login (no credentials needed)")

        # Search for each role × location combination
        for role in profile.preferred_roles:
            for location in profile.preferred_locations:
                run = ScrapeRun(
                    platform=platform,
                    query=role,
                    location=location,
                )
                run_id = save_scrape_run(session, run)

                try:
                    # 1. SCRAPE
                    jobs = await scraper.search_jobs(role, location, max_jobs_per_query)
                    stats["scraped"] += len(jobs)

                    if mode == RunMode.SCRAPE_ONLY:
                        # Save jobs and move on
                        for job in jobs:
                            save_job(session, job)
                        complete_scrape_run(
                            session, run_id, len(jobs), 0, 0, "completed"
                        )
                        continue

                    matched_count = 0
                    applied_count = 0

                    for job in jobs:
                        try:
                            # Save job (deduplicates)
                            job_id = save_job(session, job)
                            if job_id is None:
                                continue  # Already seen
                            job.id = job_id

                            # Get full details
                            job = await scraper.get_job_details(job)

                            # 2. MATCH
                            match_result = match_job(job, profile)

                            if not match_result.is_good_match:
                                # Save as scraped but not matched
                                app = Application(
                                    job_id=job_id,
                                    status=ApplicationStatus.SKIPPED,
                                    match_score=match_result.overall_score,
                                )
                                save_application(session, app)
                                continue

                            matched_count += 1
                            stats["matched"] += 1

                            if mode == RunMode.MATCH_ONLY:
                                app = Application(
                                    job_id=job_id,
                                    status=ApplicationStatus.MATCHED,
                                    match_score=match_result.overall_score,
                                )
                                save_application(session, app)
                                continue

                            # 3. APPLY (full_auto mode)
                            if is_job_already_applied(session, job_id):
                                continue

                            # Generate cover letter
                            cover_letter = generate_cover_letter(job, profile)

                            # Create application record
                            app = Application(
                                job_id=job_id,
                                status=ApplicationStatus.APPLYING,
                                match_score=match_result.overall_score,
                                cover_letter=cover_letter,
                            )
                            app_id = save_application(session, app)

                            # Apply via platform applier
                            applier = APPLIER_MAP[platform]
                            success = await applier.apply(
                                page=scraper._page,
                                job=job,
                                resume_path=str(settings.resume_abs_path),
                                cover_letter=cover_letter,
                                profile_data=profile.model_dump(),
                            )

                            if success:
                                update_application_status(session, app_id, "applied")
                                applied_count += 1
                                stats["applied"] += 1
                                logger.info(
                                    f"Applied: {job.title} at {job.company} "
                                    f"(score: {match_result.overall_score})"
                                )
                            else:
                                update_application_status(
                                    session, app_id, "failed",
                                    "Application flow could not be completed"
                                )
                                stats["errors"] += 1

                        except Exception as e:
                            logger.error(f"Error processing job: {e}")
                            stats["errors"] += 1
                            continue

                    complete_scrape_run(
                        session, run_id, len(jobs), matched_count, applied_count, "completed"
                    )

                except Exception as e:
                    logger.error(f"Error in search '{role}' / '{location}': {e}")
                    complete_scrape_run(session, run_id, 0, 0, 0, "failed", str(e))
                    stats["errors"] += 1

    session.close()
    return stats


async def run_all_platforms(
    platforms: list[Platform] | None = None,
    mode: RunMode | None = None,
) -> dict:
    """Run the pipeline across all platforms."""
    init_db()

    if platforms is None:
        platforms = [Platform.LINKEDIN, Platform.NAUKRI, Platform.WELLFOUND]

    if mode is None:
        mode = RunMode(settings.run_mode)

    logger.info(f"Starting job agent — mode: {mode.value}, platforms: {[p.value for p in platforms]}")
    logger.info(f"Dry run: {settings.dry_run}")

    all_stats = {"scraped": 0, "matched": 0, "applied": 0, "errors": 0}

    # Run platforms sequentially (each needs its own browser)
    for platform in platforms:
        logger.info(f"\n{'='*50}")
        logger.info(f"Processing {platform.value}...")
        logger.info(f"{'='*50}")

        try:
            stats = await run_platform(platform, mode)
            for key in all_stats:
                all_stats[key] += stats[key]
        except Exception as e:
            logger.error(f"Platform {platform.value} failed: {e}")
            all_stats["errors"] += 1

    logger.info(f"\n{'='*50}")
    logger.info(f"JOB AGENT RUN COMPLETE")
    logger.info(f"Scraped: {all_stats['scraped']}")
    logger.info(f"Matched: {all_stats['matched']}")
    logger.info(f"Applied: {all_stats['applied']}")
    logger.info(f"Errors:  {all_stats['errors']}")
    logger.info(f"{'='*50}")

    return all_stats


def run_agent():
    """Entry point for running the agent."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    return asyncio.run(run_all_platforms())


if __name__ == "__main__":
    run_agent()
