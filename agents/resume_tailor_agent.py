import sys
import logging
from pathlib import Path
from openai import OpenAI
from core.models import JobListing, UserProfile, MatchResult
from config import settings

logger = logging.getLogger(__name__)

# Add resume-optimizer to path
RESUME_OPTIMIZER_DIR = Path(__file__).parent.parent.parent / "resume-optimizer"
if str(RESUME_OPTIMIZER_DIR) not in sys.path:
    sys.path.insert(0, str(RESUME_OPTIMIZER_DIR))


def tailor_resume(
    job: JobListing,
    profile: UserProfile,
    match_result: MatchResult,
    original_resume_text: str,
) -> str | None:
    """
    Create a job-specific tailored resume PDF.

    Returns the path to the tailored resume, or None if failed.
    """
    try:
        # Try using resume-optimizer's optimizer module
        from optimizer import optimize_resume
        from resume_generator import generate_resume

        client = OpenAI(api_key=settings.openai_api_key)

        job_details = {
            "job_title": job.title,
            "company": job.company,
            "required_skills": job.skills_required,
            "preferred_skills": job.skills_preferred,
            "responsibilities": [job.description[:500]] if job.description else [],
            "qualifications": [],
            "keywords": job.skills_required + job.skills_preferred,
        }

        match_data = {
            "overall_match": match_result.overall_score,
            "skill_score": match_result.skill_score,
            "matched_skills": match_result.matched_skills,
            "missing_skills": match_result.missing_skills,
        }

        resume_data = {
            "name": profile.name,
            "email": profile.email,
            "phone": profile.phone,
            "skills": profile.skills,
            "experience": profile.experience,
            "education": profile.education,
            "projects": profile.projects,
        }

        # Optimize the resume text
        optimized_text = optimize_resume(
            resume_data=resume_data,
            job_details=job_details,
            match_result=match_data,
            original_resume_text=original_resume_text,
            client=client,
            model=settings.openai_model,
        )

        if not optimized_text:
            logger.warning("Resume optimization returned empty text")
            return None

        # Generate PDF
        company_slug = job.company.lower().replace(" ", "_")[:20]
        title_slug = job.title.lower().replace(" ", "_")[:20]
        output_filename = f"resume_{company_slug}_{title_slug}.pdf"
        output_path = str(settings.tailored_resumes_dir / output_filename)

        generate_resume(
            optimized_text=optimized_text,
            output_path=output_path,
            fmt="pdf",
            original_path=str(settings.resume_abs_path),
        )

        logger.info(f"Tailored resume saved to {output_path}")
        return output_path

    except ImportError:
        logger.warning("resume-optimizer modules not available — using original resume")
        return None
    except Exception as e:
        logger.error(f"Failed to tailor resume: {e}")
        return None
