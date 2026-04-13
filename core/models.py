from datetime import datetime
from enum import Enum
from pydantic import BaseModel, Field


class Platform(str, Enum):
    LINKEDIN = "linkedin"
    NAUKRI = "naukri"
    WELLFOUND = "wellfound"


class ApplicationStatus(str, Enum):
    SCRAPED = "scraped"
    MATCHED = "matched"
    APPLYING = "applying"
    APPLIED = "applied"
    SKIPPED = "skipped"
    FAILED = "failed"
    INTERVIEW = "interview"
    REJECTED = "rejected"


class RunMode(str, Enum):
    SCRAPE_ONLY = "scrape_only"
    MATCH_ONLY = "match_only"
    FULL_AUTO = "full_auto"


class JobListing(BaseModel):
    id: int | None = None
    title: str
    company: str
    location: str = ""
    url: str
    salary_range: str = ""
    skills_required: list[str] = Field(default_factory=list)
    skills_preferred: list[str] = Field(default_factory=list)
    description: str = ""
    experience_required: str = ""
    platform: Platform
    is_easy_apply: bool = False
    scraped_at: datetime = Field(default_factory=datetime.utcnow)


class MatchResult(BaseModel):
    job_id: int
    overall_score: float = 0.0
    skill_score: float = 0.0
    experience_score: float = 0.0
    location_score: float = 0.0
    salary_match: bool = True
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    is_good_match: bool = False


class Application(BaseModel):
    id: int | None = None
    job_id: int
    status: ApplicationStatus = ApplicationStatus.SCRAPED
    match_score: float = 0.0
    cover_letter: str = ""
    tailored_resume_path: str = ""
    applied_at: datetime | None = None
    error_message: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)


class UserProfile(BaseModel):
    name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    summary: str = ""
    skills: list[str] = Field(default_factory=list)
    experience: list[dict] = Field(default_factory=list)
    education: list[dict] = Field(default_factory=list)
    projects: list[dict] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)
    expected_salary_min: int = 0
    expected_salary_max: int = 0
    preferred_locations: list[str] = Field(default_factory=list)
    preferred_roles: list[str] = Field(default_factory=list)
    total_experience_years: float = 2.0


class ScrapeRun(BaseModel):
    id: int | None = None
    platform: Platform
    query: str = ""
    location: str = ""
    jobs_found: int = 0
    jobs_matched: int = 0
    jobs_applied: int = 0
    started_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: datetime | None = None
    status: str = "running"
    error_message: str = ""


class DashboardStats(BaseModel):
    total_jobs_scraped: int = 0
    total_applications: int = 0
    total_applied: int = 0
    avg_match_score: float = 0.0
    platform_breakdown: dict[str, int] = Field(default_factory=dict)
    recent_applications: list[dict] = Field(default_factory=list)
