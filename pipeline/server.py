"""
Pipeline API Server — FastAPI + SSE + AI engine.
Run: python -m pipeline.server
"""

import asyncio
import json
import logging
import uvicorn
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse
from sse_starlette.sse import EventSourceResponse

from pipeline.linkedin_active import LinkedInActiveScraper
from pipeline.naukri_active import NaukriActiveScraper
from pipeline.indeed_active import IndeedActiveScraper
from pipeline.internshala_active import InternshalaActiveScraper
from pipeline.models import ActiveJob
from pipeline.ai_engine import (
    AIKeys, parse_jd, match_resume, is_relevant,
    expand_query, extract_resume_text,
)

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(__name__)

app = FastAPI(title="Active Jobs Pipeline — AI Native")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

SCRAPER_MAP = {
    "linkedin":    LinkedInActiveScraper,
    "naukri":      NaukriActiveScraper,
    "indeed":      IndeedActiveScraper,
    "internshala": InternshalaActiveScraper,
}

STATIC_DIR = Path(__file__).parent / "static"

# In-memory resume store (per session — use Redis in production)
_resume_store: dict[str, str] = {}   # session_id → resume_text


# ── Resume upload ────────────────────────────────────────────────────────

@app.post("/api/resume")
async def upload_resume(file: UploadFile = File(...)):
    """Upload a PDF/TXT resume. Returns session_id for subsequent searches."""
    data = await file.read()
    text = extract_resume_text(data, file.filename or "resume.pdf")
    if not text.strip():
        return JSONResponse({"error": "Could not extract text from file"}, status_code=400)
    session_id = f"sess_{hash(text) % 10**8:08d}"
    _resume_store[session_id] = text
    word_count = len(text.split())
    return {"session_id": session_id, "words": word_count, "preview": text[:200]}


# ── Query expansion ──────────────────────────────────────────────────────

@app.get("/api/expand")
async def expand(role: str = "AI Engineer",
                 anthropic_key: str = "", openai_key: str = ""):
    keys = AIKeys(anthropic_key, openai_key)
    suggestions = await expand_query(role, keys)
    return {"role": role, "suggestions": suggestions}


# ── Main search (SSE streaming) ──────────────────────────────────────────

async def _scrape_and_enrich(
    role: str, location: str, platforms: list[str],
    days: int, max_r: int, show_jd: bool,
    session_id: str, filter_noise: bool,
    anthropic_key: str = "", openai_key: str = "",
):
    """
    Generator pipeline:
      scrape → AI parse JD → resume match → relevance filter → stream SSE
    """
    resume_text = _resume_store.get(session_id, "")
    keys = AIKeys(anthropic_key, openai_key)

    yield {"event": "start", "data": json.dumps({
        "role": role, "platforms": platforms,
        "has_resume": bool(resume_text),
        "has_ai": keys.has_ai,
    })}

    async def scrape_one(name: str) -> list[ActiveJob]:
        cls = SCRAPER_MAP[name]
        try:
            async with cls(days=days) as scraper:
                jobs = await scraper.scrape(role=role, location=location, max_results=max_r)
                if show_jd and jobs:
                    await scraper.fetch_jds_parallel(jobs, concurrency=4)
            return jobs
        except Exception as e:
            logger.error(f"{name} scrape failed: {e}")
            return []

    # Scrape all platforms concurrently
    tasks = {name: asyncio.create_task(scrape_one(name)) for name in platforms}
    done_names: set[str] = set()
    platform_counts: dict[str, int] = {}

    while len(done_names) < len(tasks):
        for name, task in tasks.items():
            if name in done_names or not task.done():
                continue
            done_names.add(name)
            jobs = task.result()

            # AI enrichment per job (parallel within platform)
            async def enrich(job: ActiveJob) -> dict | None:
                data = asdict(job)

                # 1. Relevance filter (LLM) — skip noise
                if filter_noise and job.description:
                    relevant = await is_relevant(job.title, job.description[:500], role, keys)
                    if not relevant:
                        return None

                # 2. AI JD parse (if we have a description and no structured data yet)
                if job.description and (not job.salary or not job.experience or not job.skills):
                    parsed = await parse_jd(job.title, job.company, job.description, keys)
                    if parsed:
                        data["salary"]     = data["salary"] or parsed.get("salary", "")
                        data["experience"] = data["experience"] or parsed.get("experience", "")
                        data["skills"]     = data["skills"] or parsed.get("skills", [])
                        data["seniority"]  = parsed.get("seniority", "")
                        data["work_type"]  = parsed.get("work_type", "")
                        data["summary_bullets"] = parsed.get("summary_bullets", [])

                # 3. Resume match score
                if resume_text and job.description:
                    match = await match_resume(
                        resume_text, job.title, job.description, data.get("skills", []), keys
                    )
                    data["match_score"]     = match.get("score", 0)
                    data["matched_skills"]  = match.get("matched_skills", [])
                    data["missing_skills"]  = match.get("missing_skills", [])
                    data["match_verdict"]   = match.get("verdict", "")
                else:
                    data["match_score"] = 0

                return data

            # Run enrichment in parallel (max 5 concurrent AI calls)
            sem = asyncio.Semaphore(5)
            async def enrich_safe(job):
                async with sem:
                    return await enrich(job)

            enriched = await asyncio.gather(*[enrich_safe(j) for j in jobs])
            sent = 0
            for item in enriched:
                if item is not None:
                    yield {"event": "job", "data": json.dumps(item)}
                    sent += 1

            platform_counts[name] = sent
            yield {"event": "platform_done", "data": json.dumps({"platform": name, "count": sent})}

        await asyncio.sleep(0.2)

    total = sum(platform_counts.values())
    yield {"event": "done", "data": json.dumps({"total": total})}


@app.get("/api/search")
async def search(
    role: str = "AI Engineer",
    location: str = "India",
    platforms: str = "linkedin,indeed,internshala",
    days: int = 2,
    max_r: int = 20,
    show_jd: bool = False,
    session_id: str = "",
    filter_noise: bool = True,
    anthropic_key: str = "",
    openai_key: str = "",
):
    platform_list = [p.strip() for p in platforms.split(",") if p.strip() in SCRAPER_MAP]
    return EventSourceResponse(
        _scrape_and_enrich(role, location, platform_list, days, max_r,
                           show_jd, session_id, filter_noise,
                           anthropic_key, openai_key)
    )


# Serve frontend
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

if __name__ == "__main__":
    uvicorn.run("pipeline.server:app", host="0.0.0.0", port=8088, reload=False)
