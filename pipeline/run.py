"""
Active Jobs Pipeline — LinkedIn + Naukri + Wellfound
------------------------------------------------------
Usage:
    python -m pipeline.run --role "AI Engineer"
    python -m pipeline.run --role "ML Engineer" --platform naukri
    python -m pipeline.run --role "Backend Developer" --platform all --show-jd
    python -m pipeline.run --role "Data Scientist" --location "Bengaluru" --out results.json

Options:
    --role        (required) Job role to search
    --location    Location filter              [default: India]
    --platform    linkedin | naukri | wellfound | all  [default: all]
    --max         Max jobs per platform        [default: 25]
    --days        Recency window in days       [default: 2]
    --show-jd     Fetch full JDs (experience + salary extraction)
    --concurrency Parallel tabs for JD fetch  [default: 5]
    --headed      Run browser in visible mode
    --out         Save results to JSON file
"""

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from pipeline.models import ActiveJob
from pipeline.linkedin_active import LinkedInActiveScraper
from pipeline.indeed_active import IndeedActiveScraper
from pipeline.internshala_active import InternshalaActiveScraper
from pipeline.naukri_active import NaukriActiveScraper

logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")

PLATFORM_LABEL = {
    "linkedin":    "LinkedIn",
    "indeed":      "Indeed",
    "internshala": "Internshala",
    "naukri":      "Naukri",
}

SCRAPER_MAP = {
    "linkedin":    LinkedInActiveScraper,
    "indeed":      IndeedActiveScraper,
    "internshala": InternshalaActiveScraper,
    "naukri":      NaukriActiveScraper,
}


# ------------------------------------------------------------------ #
# Scraping helpers
# ------------------------------------------------------------------ #

async def _run_scraper(scraper_cls, role, location, days, max_results, show_jd, concurrency, headless):
    async with scraper_cls(days=days, headless=headless) as scraper:
        jobs = await scraper.scrape(role=role, location=location, max_results=max_results)
        if show_jd and jobs:
            await scraper.fetch_jds_parallel(jobs, concurrency=concurrency)
    return jobs


async def run_all(args) -> list[ActiveJob]:
    platforms = (
        ["linkedin", "naukri", "indeed", "internshala"]
        if args.platform == "all"
        else [args.platform]
    )

    print(f"\nSearching \"{args.role}\" in \"{args.location}\" "
          f"· last {args.days} day(s) · platforms: {', '.join(platforms)}\n")

    tasks = [
        _run_scraper(
            SCRAPER_MAP[p], args.role, args.location,
            args.days, args.max, args.show_jd, args.concurrency, not args.headed,
        )
        for p in platforms
    ]
    results = await asyncio.gather(*tasks)

    all_jobs: list[ActiveJob] = []
    for platform, jobs in zip(platforms, results):
        print(f"  {PLATFORM_LABEL[platform]}: {len(jobs)} job(s) found")
        all_jobs.extend(jobs)

    return all_jobs


# ------------------------------------------------------------------ #
# Formatting
# ------------------------------------------------------------------ #

def _trunc(s: str, n: int) -> str:
    return s[:n - 1] + "…" if len(s) > n else s


def _divider(char: str = "─", width: int = 110) -> str:
    return char * width


def _print_results(jobs: list[ActiveJob], role: str, location: str, days: int):
    print(f"\n{_divider('═')}")
    print(f"  Active Jobs  ·  Role: \"{role}\"  ·  Location: {location}  ·  Last {days} day(s)  ·  Total: {len(jobs)}")
    print(_divider('═'))

    if not jobs:
        print("  No jobs found. Try a broader role or different platforms.\n")
        return

    W = {"#": 4, "platform": 10, "title": 30, "company": 20, "location": 16,
         "exp": 15, "salary": 16, "posted": 13}

    header = (
        f"{'#':>{W['#']}}  {'Platform':<{W['platform']}}  {'Title':<{W['title']}}  "
        f"{'Company':<{W['company']}}  {'Location':<{W['location']}}  "
        f"{'Experience':<{W['exp']}}  {'Salary':<{W['salary']}}  {'Posted':<{W['posted']}}"
    )
    print(header)
    print(_divider())

    for i, job in enumerate(jobs, 1):
        print(
            f"{i:>{W['#']}}  "
            f"{_trunc(PLATFORM_LABEL.get(job.platform, job.platform), W['platform']):<{W['platform']}}  "
            f"{_trunc(job.title,    W['title'])   :<{W['title']}}  "
            f"{_trunc(job.company,  W['company']) :<{W['company']}}  "
            f"{_trunc(job.location, W['location']):<{W['location']}}  "
            f"{_trunc(job.experience or '-', W['exp']):<{W['exp']}}  "
            f"{_trunc(job.salary or '-',     W['salary']):<{W['salary']}}  "
            f"{_trunc(job.posted,   W['posted'])  :<{W['posted']}}"
        )

    print(_divider())
    print("\nURLs:")
    for i, job in enumerate(jobs, 1):
        print(f"  [{i}] [{PLATFORM_LABEL.get(job.platform, job.platform)}] {job.url}")
    print()


def _save_json(jobs: list[ActiveJob], path: str):
    data = [
        {
            "platform": j.platform,
            "title": j.title,
            "company": j.company,
            "location": j.location,
            "posted": j.posted,
            "experience": j.experience,
            "salary": j.salary,
            "url": j.url,
            "is_easy_apply": j.is_easy_apply,
            "skills": j.skills,
            "description": j.description,
        }
        for j in jobs
    ]
    out = Path(path)
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    print(f"Saved {len(jobs)} jobs → {out.resolve()}")


# ------------------------------------------------------------------ #
# Entry point
# ------------------------------------------------------------------ #

def main():
    parser = argparse.ArgumentParser(
        description="Scrape active jobs from LinkedIn, Naukri, and Wellfound.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--role",        required=True,  help="Job role to search for")
    parser.add_argument("--location",    default="India", help="Location filter (default: India)")
    parser.add_argument("--platform",    default="all",
                        choices=["linkedin", "naukri", "indeed", "internshala", "all"],
                        help="Platform to scrape (default: all)")
    parser.add_argument("--max",         type=int, default=25, help="Max results per platform")
    parser.add_argument("--days",        type=int, default=2,  help="Recency window in days")
    parser.add_argument("--show-jd",     action="store_true",  help="Fetch full JDs (slower but extracts exp+salary)")
    parser.add_argument("--concurrency", type=int, default=5,  help="Parallel tabs for JD fetch")
    parser.add_argument("--headed",      action="store_true",  help="Show browser window")
    parser.add_argument("--out",         default="",           help="Save output to JSON file")

    args = parser.parse_args()

    try:
        all_jobs = asyncio.run(run_all(args))
        _print_results(all_jobs, args.role, args.location, args.days)
        if args.out:
            _save_json(all_jobs, args.out)
    except KeyboardInterrupt:
        print("\nInterrupted.")
        sys.exit(0)


if __name__ == "__main__":
    main()
