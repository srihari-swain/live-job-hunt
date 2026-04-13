import asyncio
import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, BackgroundTasks, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from config import settings
from core.models import Platform, RunMode
from storage.database import (
    init_db, get_session, get_all_jobs, get_all_applications,
    get_dashboard_stats, get_job_by_id, JobRow,
)
from agents.orchestrator import run_all_platforms, run_platform

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# Track background run status
_run_status = {"running": False, "last_result": None}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize database and start scheduler on startup."""
    init_db()
    logger.info("Database initialized")

    # Start APScheduler if configured
    if settings.scrape_interval_hours > 0:
        try:
            from apscheduler.schedulers.asyncio import AsyncIOScheduler
            scheduler = AsyncIOScheduler()
            scheduler.add_job(
                _scheduled_run,
                "interval",
                hours=settings.scrape_interval_hours,
                id="job_scraper",
                replace_existing=True,
            )
            scheduler.start()
            logger.info(f"Scheduler started — running every {settings.scrape_interval_hours} hours")
        except Exception as e:
            logger.warning(f"Could not start scheduler: {e}")

    yield


app = FastAPI(
    title="Job Apply Agent",
    description="Proactive job scraping, matching, and auto-apply agent",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


async def _scheduled_run():
    """Background scheduled job run."""
    if _run_status["running"]:
        logger.info("Skipping scheduled run — previous run still in progress")
        return
    await _run_agent_background()


async def _run_agent_background(
    platforms: list[Platform] | None = None,
    mode: RunMode | None = None,
):
    """Run the agent pipeline in background."""
    _run_status["running"] = True
    try:
        result = await run_all_platforms(platforms=platforms, mode=mode)
        _run_status["last_result"] = result
    except Exception as e:
        logger.error(f"Agent run failed: {e}")
        _run_status["last_result"] = {"error": str(e)}
    finally:
        _run_status["running"] = False


# ---- API Endpoints ----

class RunRequest(BaseModel):
    platforms: list[str] | None = None
    mode: str | None = None


@app.post("/run")
async def trigger_run(req: RunRequest, background_tasks: BackgroundTasks):
    """Trigger a scrape+match+apply cycle."""
    if _run_status["running"]:
        raise HTTPException(status_code=409, detail="A run is already in progress")

    platforms = None
    if req.platforms:
        platforms = [Platform(p) for p in req.platforms]

    mode = RunMode(req.mode) if req.mode else None

    background_tasks.add_task(_run_agent_background, platforms, mode)
    return {"status": "started", "message": "Agent run started in background"}


@app.get("/status")
async def get_status():
    """Get current agent status."""
    return {
        "running": _run_status["running"],
        "last_result": _run_status["last_result"],
        "config": {
            "mode": settings.run_mode,
            "dry_run": settings.dry_run,
            "platforms": ["linkedin", "naukri", "wellfound"],
            "interval_hours": settings.scrape_interval_hours,
        },
    }


@app.get("/jobs")
async def list_jobs(
    platform: str | None = None,
    limit: int = Query(default=50, le=200),
):
    """List scraped jobs."""
    session = get_session()
    try:
        rows = get_all_jobs(session, platform=platform, limit=limit)
        return [
            {
                "id": r.id,
                "title": r.title,
                "company": r.company,
                "location": r.location,
                "url": r.url,
                "salary_range": r.salary_range,
                "skills_required": json.loads(r.skills_required) if r.skills_required else [],
                "platform": r.platform,
                "is_easy_apply": r.is_easy_apply,
                "scraped_at": str(r.scraped_at),
            }
            for r in rows
        ]
    finally:
        session.close()


@app.get("/applications")
async def list_applications(
    status: str | None = None,
    limit: int = Query(default=50, le=200),
):
    """List all applications."""
    session = get_session()
    try:
        rows = get_all_applications(session, status=status, limit=limit)
        result = []
        for r in rows:
            job = get_job_by_id(session, r.job_id)
            result.append({
                "id": r.id,
                "job_id": r.job_id,
                "job_title": job.title if job else "Unknown",
                "company": job.company if job else "Unknown",
                "platform": job.platform if job else "Unknown",
                "status": r.status,
                "match_score": r.match_score,
                "applied_at": str(r.applied_at) if r.applied_at else None,
                "error_message": r.error_message,
            })
        return result
    finally:
        session.close()


@app.get("/stats")
async def get_stats():
    """Dashboard statistics."""
    session = get_session()
    try:
        return get_dashboard_stats(session)
    finally:
        session.close()


@app.get("/profile")
async def get_profile():
    """View parsed resume profile."""
    try:
        from core.resume_profile import load_profile
        profile = load_profile()
        return profile.model_dump()
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=f"Resume file not found: {e}")
    except Exception as e:
        error_msg = str(e)
        if "401" in error_msg or "Unauthorized" in error_msg or "api_key" in error_msg.lower():
            raise HTTPException(
                status_code=401,
                detail="OpenAI API key is missing or invalid. Update OPENAI_API_KEY in your .env file.",
            )
        raise HTTPException(status_code=500, detail=error_msg)


class ConfigUpdate(BaseModel):
    preferred_roles: str | None = None
    preferred_locations: str | None = None
    expected_salary_min: int | None = None
    expected_salary_max: int | None = None
    min_match_score: int | None = None
    run_mode: str | None = None
    dry_run: bool | None = None


@app.post("/config")
async def update_config(update: ConfigUpdate):
    """Update runtime configuration."""
    if update.preferred_roles is not None:
        settings.preferred_roles = update.preferred_roles
    if update.preferred_locations is not None:
        settings.preferred_locations = update.preferred_locations
    if update.expected_salary_min is not None:
        settings.expected_salary_min = update.expected_salary_min
    if update.expected_salary_max is not None:
        settings.expected_salary_max = update.expected_salary_max
    if update.min_match_score is not None:
        settings.min_match_score = update.min_match_score
    if update.run_mode is not None:
        settings.run_mode = update.run_mode
    if update.dry_run is not None:
        settings.dry_run = update.dry_run

    return {"status": "updated", "config": {
        "preferred_roles": settings.preferred_roles,
        "preferred_locations": settings.preferred_locations,
        "expected_salary_min": settings.expected_salary_min,
        "expected_salary_max": settings.expected_salary_max,
        "min_match_score": settings.min_match_score,
        "run_mode": settings.run_mode,
        "dry_run": settings.dry_run,
    }}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
