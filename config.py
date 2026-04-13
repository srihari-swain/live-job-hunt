import os
from pathlib import Path
from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # LinkedIn
    linkedin_email: str = ""
    linkedin_password: str = ""

    # Naukri
    naukri_email: str = ""
    naukri_password: str = ""

    # Wellfound
    wellfound_email: str = ""
    wellfound_password: str = ""

    # Job preferences
    expected_salary_min: int = 800000
    expected_salary_max: int = 2000000
    preferred_locations: str = "Mumbai,Bangalore,Remote"
    preferred_roles: str = "AI Engineer,ML Engineer,LLM Engineer,GenAI Engineer"
    min_match_score: int = 65

    # Resume
    resume_path: str = "../srihari_swain.pdf"

    # Scheduling
    scrape_interval_hours: int = 6

    # Mode
    run_mode: str = "scrape_only"  # scrape_only, match_only, full_auto
    dry_run: bool = True

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}

    @property
    def locations_list(self) -> list[str]:
        return [loc.strip() for loc in self.preferred_locations.split(",")]

    @property
    def roles_list(self) -> list[str]:
        return [role.strip() for role in self.preferred_roles.split(",")]

    @property
    def resume_abs_path(self) -> Path:
        base = Path(__file__).parent
        return (base / self.resume_path).resolve()

    @property
    def db_path(self) -> Path:
        return Path(__file__).parent / "data" / "job_agent.db"

    @property
    def cookies_dir(self) -> Path:
        p = Path(__file__).parent / "data" / "cookies"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def tailored_resumes_dir(self) -> Path:
        p = Path(__file__).parent / "data" / "tailored_resumes"
        p.mkdir(parents=True, exist_ok=True)
        return p


settings = Settings()
