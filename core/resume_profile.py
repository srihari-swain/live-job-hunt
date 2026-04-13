import sys
import json
from pathlib import Path
from openai import OpenAI
from config import settings
from core.models import UserProfile

# Add resume-optimizer to path for reusing its modules
RESUME_OPTIMIZER_DIR = Path(__file__).parent.parent.parent / "resume-optimizer"
if str(RESUME_OPTIMIZER_DIR) not in sys.path:
    sys.path.insert(0, str(RESUME_OPTIMIZER_DIR))

_cached_profile: UserProfile | None = None


def _parse_resume_with_openai(resume_text: str) -> dict:
    """Parse resume text into structured data using OpenAI."""
    client = OpenAI(api_key=settings.openai_api_key)

    response = client.chat.completions.create(
        model=settings.openai_model,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a resume parser. Extract structured data from the resume text. "
                    "Return a JSON object with these fields: "
                    "name, email, phone, location, summary, "
                    "skills (flat list of all technical skills), "
                    "experience (list of {title, company, duration, bullets}), "
                    "education (list of {degree, institution, year}), "
                    "projects (list of {name, description, technologies}), "
                    "links (list of URLs), "
                    "total_experience_years (float estimate)."
                ),
            },
            {"role": "user", "content": resume_text},
        ],
    )

    return json.loads(response.choices[0].message.content)


def load_profile(force_reload: bool = False) -> UserProfile:
    """Load and cache the user's resume profile."""
    global _cached_profile
    if _cached_profile and not force_reload:
        return _cached_profile

    resume_path = settings.resume_abs_path
    if not resume_path.exists():
        raise FileNotFoundError(f"Resume not found at {resume_path}")

    # Try to use resume-optimizer's parser first
    try:
        from resume_parser import extract_text, parse_resume

        text, _ = extract_text(str(resume_path))
        client = OpenAI(api_key=settings.openai_api_key)
        parsed = parse_resume(text, client, settings.openai_model)
    except ImportError:
        # Fallback: parse directly
        import pdfplumber

        text = ""
        with pdfplumber.open(str(resume_path)) as pdf:
            for page in pdf.pages:
                text += page.extract_text() or ""

        parsed = _parse_resume_with_openai(text)

    profile = UserProfile(
        name=parsed.get("name", ""),
        email=parsed.get("email", ""),
        phone=parsed.get("phone", ""),
        location=parsed.get("location", ""),
        summary=parsed.get("summary", ""),
        skills=parsed.get("skills", []),
        experience=parsed.get("experience", []),
        education=parsed.get("education", []),
        projects=parsed.get("projects", []),
        links=parsed.get("links", []),
        expected_salary_min=settings.expected_salary_min,
        expected_salary_max=settings.expected_salary_max,
        preferred_locations=settings.locations_list,
        preferred_roles=settings.roles_list,
        total_experience_years=parsed.get("total_experience_years", 2.0),
    )

    _cached_profile = profile
    return profile
