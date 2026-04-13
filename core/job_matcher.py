from core.models import JobListing, MatchResult, UserProfile
from config import settings


def _normalize(text: str) -> str:
    return text.lower().strip()


# Keywords that indicate AI/ML relevance — used when job has no skills data
_AI_ML_KEYWORDS = {
    "ai", "ml", "machine learning", "deep learning", "nlp", "llm", "gpt",
    "generative ai", "genai", "computer vision", "data science", "neural",
    "transformer", "langchain", "langgraph", "rag", "embedding", "vector",
    "pytorch", "tensorflow", "hugging face", "fine-tuning", "lora",
    "mlops", "model", "inference", "training", "agent", "agentic",
    "prompt engineer", "ai engineer", "ml engineer", "data engineer",
    "python", "fastapi", "ocr", "document ai",
}

# Keywords that clearly indicate non-matching roles
_EXCLUDE_KEYWORDS = {
    "sales", "marketing", "hr", "human resource", "recruiter", "accountant",
    "finance manager", "legal", "lawyer", "nurse", "doctor", "teacher",
    "content writer", "graphic design", "ui/ux", "product manager",
    "business analyst", "project manager", "scrum master", "qa manual",
    "support engineer", "customer support", "customer success",
}


def _title_relevance(job_title: str, user_skills: list[str], preferred_roles: list[str]) -> float:
    """
    Score 0-100: how relevant is this job title to the user?
    This is the primary matching signal when we don't have job skills data.
    """
    title_lower = _normalize(job_title)
    title_words = set(title_lower.split())

    # Hard reject: title contains exclude keywords
    for kw in _EXCLUDE_KEYWORDS:
        if kw in title_lower:
            return 0.0

    score = 0.0

    # 1. Direct match with preferred roles (strongest signal)
    for role in preferred_roles:
        role_lower = _normalize(role)
        if role_lower in title_lower or title_lower in role_lower:
            return 95.0  # Near-perfect match
        # Partial word overlap
        role_words = set(role_lower.split())
        overlap = role_words & title_words
        if role_words:
            partial = (len(overlap) / len(role_words)) * 80
            score = max(score, partial)

    # 2. Title contains AI/ML keywords
    matched_kw = 0
    for kw in _AI_ML_KEYWORDS:
        if kw in title_lower:
            matched_kw += 1
    if matched_kw >= 2:
        score = max(score, 85.0)
    elif matched_kw == 1:
        score = max(score, 60.0)

    # 3. Title contains user's core skills
    user_lower = [_normalize(s) for s in user_skills]
    skill_hits = 0
    for skill in user_lower:
        if len(skill) >= 3 and skill in title_lower:
            skill_hits += 1
    if skill_hits >= 2:
        score = max(score, 75.0)
    elif skill_hits == 1:
        score = max(score, 50.0)

    return score


def _skill_overlap(user_skills: list[str], job_skills: list[str]) -> tuple[list[str], list[str]]:
    """Return (matched, missing) skills using substring matching."""
    user_lower = [_normalize(s) for s in user_skills]
    matched = []
    missing = []

    for skill in job_skills:
        skill_lower = _normalize(skill)
        found = any(
            skill_lower in us or us in skill_lower
            for us in user_lower
        )
        if found:
            matched.append(skill)
        else:
            missing.append(skill)

    return matched, missing


def _location_match(job_location: str, preferred: list[str]) -> float:
    job_loc = _normalize(job_location)
    if not job_loc or "remote" in job_loc:
        return 100.0

    for loc in preferred:
        if _normalize(loc) in job_loc or job_loc in _normalize(loc):
            return 100.0

    return 20.0


def match_job(job: JobListing, profile: UserProfile) -> MatchResult:
    """
    Compute match score between a job listing and user profile.
    Works well even when job has no skills data (link-only scraping).
    """
    has_skills_data = bool(job.skills_required)

    if has_skills_data:
        # Full matching with skills
        all_job_skills = job.skills_required + job.skills_preferred
        matched_skills, missing_skills = _skill_overlap(profile.skills, all_job_skills)
        skill_score = (len(matched_skills) / max(len(all_job_skills), 1)) * 100

        # Role title relevance
        role_score = _title_relevance(job.title, profile.skills, profile.preferred_roles)

        # Location
        location_score = _location_match(job.location, profile.preferred_locations)

        # Weighted: skills 45%, role 30%, location 25%
        overall = (skill_score * 0.45) + (role_score * 0.30) + (location_score * 0.25)

    else:
        # No skills data — rely heavily on job title relevance
        matched_skills = []
        missing_skills = []
        skill_score = 0.0

        # Title is the primary signal
        role_score = _title_relevance(job.title, profile.skills, profile.preferred_roles)

        # Location
        location_score = _location_match(job.location, profile.preferred_locations)

        # Weighted: role 75%, location 25%
        overall = (role_score * 0.75) + (location_score * 0.25)

    return MatchResult(
        job_id=job.id or 0,
        overall_score=round(overall, 1),
        skill_score=round(skill_score, 1),
        experience_score=round(role_score, 1),
        location_score=round(location_score, 1),
        salary_match=True,
        matched_skills=matched_skills,
        missing_skills=missing_skills,
        is_good_match=overall >= 60,
    )
