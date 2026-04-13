"""
AI Engine — production-grade LLM + embedding layer for the jobs pipeline.

Uses Anthropic Claude (primary) with OpenAI as fallback.
All functions are async and fail gracefully back to regex extraction.

AI features:
  1. parse_jd()        — structured extraction from raw JD text (salary, exp, skills, summary)
  2. match_resume()    — TF-IDF + LLM scoring of job vs resume (0-100 match %)
  3. rank_jobs()       — sort jobs by relevance to a role/resume
  4. is_relevant()     — filter out noise (unrelated listings)
  5. expand_query()    — suggest related search roles
"""

import asyncio
import json
import logging
import os
import re
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

# ── Client setup ────────────────────────────────────────────────────────

def _make_anthropic(key: str):
    try:
        import anthropic
        resolved = key or os.getenv("ANTHROPIC_API_KEY", "")
        if resolved:
            return anthropic.AsyncAnthropic(api_key=resolved)
    except ImportError:
        pass
    return None


def _make_openai(key: str):
    try:
        from openai import AsyncOpenAI
        resolved = key or os.getenv("OPENAI_API_KEY", "")
        if resolved:
            return AsyncOpenAI(api_key=resolved)
    except ImportError:
        pass
    return None


async def _llm(prompt: str, system: str = "", max_tokens: int = 512,
               anthropic_key: str = "", openai_key: str = "") -> str:
    """Call Claude (if key given), fall back to OpenAI, fall back to empty string."""
    client = _make_anthropic(anthropic_key)
    if client:
        try:
            msg = await client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=max_tokens,
                system=system or "You are a precise data extractor. Return valid JSON only.",
                messages=[{"role": "user", "content": prompt}],
            )
            return msg.content[0].text.strip()
        except Exception as e:
            logger.warning(f"Claude call failed: {e}")

    client = _make_openai(openai_key)
    if client:
        try:
            resp = await client.chat.completions.create(
                model="gpt-4o-mini",
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": system or "You are a precise data extractor. Return valid JSON only."},
                    {"role": "user", "content": prompt},
                ],
                temperature=0,
            )
            return resp.choices[0].message.content.strip()
        except Exception as e:
            logger.warning(f"OpenAI call failed: {e}")

    return ""


# ── Shared key context ───────────────────────────────────────────────────

class AIKeys:
    """Holds user-provided API keys for a single request."""
    def __init__(self, anthropic_key: str = "", openai_key: str = ""):
        self.anthropic = anthropic_key
        self.openai    = openai_key

    def llm(self, prompt: str, system: str = "", max_tokens: int = 512):
        return _llm(prompt, system, max_tokens, self.anthropic, self.openai)

    @property
    def has_ai(self) -> bool:
        return bool(self.anthropic or self.openai or
                    os.getenv("ANTHROPIC_API_KEY") or os.getenv("OPENAI_API_KEY"))


# ── 1. JD Parser ────────────────────────────────────────────────────────

async def parse_jd(title: str, company: str, raw_jd: str,
                   keys: "AIKeys | None" = None) -> dict:
    """
    Use LLM to extract structured fields from a raw job description.
    Returns dict with: salary, experience, skills, seniority,
                       work_type, summary_bullets, is_relevant.
    Falls back to empty values if LLM unavailable.
    """
    if not raw_jd or len(raw_jd) < 50:
        return {}

    prompt = f"""Extract information from this job description. Return ONLY a JSON object with these exact keys:

{{
  "salary": "salary range as string, empty if not mentioned",
  "experience": "experience requirement as string, e.g. '2-4 years', empty if not clear",
  "skills": ["list", "of", "required", "technical", "skills"],
  "seniority": "one of: Intern, Junior, Mid, Senior, Lead, Principal, Staff",
  "work_type": "one of: Remote, Hybrid, Onsite, Not specified",
  "summary_bullets": ["what you will do", "what we need", "what we offer"],
  "is_relevant_ai_ml": true or false
}}

JOB TITLE: {title}
COMPANY: {company}
DESCRIPTION:
{raw_jd[:3000]}"""

    if not keys or not keys.has_ai:
        return {}
    raw = await keys.llm(prompt, max_tokens=600)
    try:
        m = re.search(r'\{[\s\S]*\}', raw)
        if m:
            return json.loads(m.group())
    except Exception:
        pass
    return {}


# ── 2. Resume Matcher ───────────────────────────────────────────────────

def _tfidf_score(resume_text: str, jd_text: str) -> float:
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
        vec = TfidfVectorizer(stop_words="english", max_features=5000)
        tfidf = vec.fit_transform([resume_text, jd_text])
        return round(float(cosine_similarity(tfidf[0:1], tfidf[1:2])[0][0]) * 100, 1)
    except Exception:
        return 0.0


async def match_resume(resume_text: str, job_title: str, job_desc: str,
                       job_skills: list[str], keys: "AIKeys | None" = None) -> dict:
    if not resume_text or not job_desc:
        return {"score": 0, "matched_skills": [], "missing_skills": [], "verdict": "No resume"}

    tfidf = _tfidf_score(resume_text, job_desc)

    llm_result = {}
    if job_skills and keys and keys.has_ai:
        prompt = f"""Score how well this resume matches the job. Return ONLY JSON:

{{
  "score": <integer 0-100>,
  "matched_skills": ["skills from job found in resume"],
  "missing_skills": ["important job skills absent from resume"],
  "verdict": "one sentence why this is/isn't a good match"
}}

JOB: {job_title}
REQUIRED SKILLS: {', '.join(job_skills[:20])}
RESUME (excerpt): {resume_text[:2000]}"""
        raw = await keys.llm(prompt, max_tokens=300)
        try:
            m = re.search(r'\{[\s\S]*\}', raw)
            if m:
                llm_result = json.loads(m.group())
        except Exception:
            pass

    if llm_result:
        blended = round(tfidf * 0.3 + llm_result.get("score", tfidf) * 0.7, 1)
        return {
            "score": blended,
            "matched_skills": llm_result.get("matched_skills", []),
            "missing_skills": llm_result.get("missing_skills", []),
            "verdict": llm_result.get("verdict", ""),
        }
    return {"score": tfidf, "matched_skills": [], "missing_skills": [], "verdict": ""}


# ── 3. Relevance Filter ─────────────────────────────────────────────────

async def is_relevant(title: str, description: str, target_role: str,
                      keys: "AIKeys | None" = None) -> bool:
    """
    Quick LLM check: is this job actually relevant to the target role?
    Used to filter noise from Internshala/Indeed.
    """
    if not keys or not keys.has_ai:
        return True  # No key → keep all

    prompt = f"""Is the job "{title}" relevant to someone searching for "{target_role}"?
Reply with ONLY: true or false"""

    result = await keys.llm(prompt, max_tokens=5)
    return "true" in result.lower()


# ── 4. Query Expander ───────────────────────────────────────────────────

async def expand_query(role: str, keys: "AIKeys | None" = None) -> list[str]:
    if not keys or not keys.has_ai:
        return []

    prompt = f"""List 4 alternative job titles similar to "{role}" that someone might also apply for.
Return ONLY a JSON array of strings. Example: ["title1", "title2"]"""

    raw = await keys.llm(prompt, max_tokens=80)
    try:
        m = re.search(r'\[.*\]', raw, re.DOTALL)
        if m:
            titles = json.loads(m.group())
            return [t for t in titles if t.lower() != role.lower()][:4]
    except Exception:
        pass
    return []


# ── 5. PDF Resume Extractor ─────────────────────────────────────────────

def extract_resume_text(file_bytes: bytes, filename: str) -> str:
    """Extract plain text from PDF or TXT resume bytes."""
    if filename.lower().endswith(".pdf"):
        try:
            import pdfplumber, io
            with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                return "\n".join(p.extract_text() or "" for p in pdf.pages)
        except Exception as e:
            logger.warning(f"PDF extract failed: {e}")
            return ""
    return file_bytes.decode("utf-8", errors="ignore")
