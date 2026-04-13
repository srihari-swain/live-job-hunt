import json
import logging
from openai import OpenAI
from core.models import JobListing, UserProfile
from config import settings

logger = logging.getLogger(__name__)


def generate_cover_letter(job: JobListing, profile: UserProfile) -> str:
    """Generate a tailored cover letter for a specific job."""
    client = OpenAI(api_key=settings.openai_api_key)

    prompt = f"""Write a concise, professional cover letter (under 250 words) for this job application.

JOB DETAILS:
- Title: {job.title}
- Company: {job.company}
- Location: {job.location}
- Required Skills: {', '.join(job.skills_required[:15])}
- Description: {job.description[:1000]}

CANDIDATE PROFILE:
- Name: {profile.name}
- Current Role: {profile.experience[0].get('title', 'AI Engineer') if profile.experience else 'AI Engineer'}
- Years of Experience: {profile.total_experience_years}
- Key Skills: {', '.join(profile.skills[:15])}
- Summary: {profile.summary}

INSTRUCTIONS:
- Address to "Hiring Manager" (not a specific name)
- Open with genuine enthusiasm for the role and company
- Highlight 2-3 specific experiences that directly match the job requirements
- Use concrete metrics/achievements from the candidate's background
- Close with a confident call-to-action
- Keep it professional but not generic — make it feel tailored
- Do NOT use placeholder brackets or template language
- Do NOT exceed 250 words
- Return ONLY the cover letter text, no extra formatting"""

    try:
        response = client.chat.completions.create(
            model=settings.openai_model,
            messages=[
                {
                    "role": "system",
                    "content": "You are an expert career coach who writes compelling, concise cover letters.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.7,
            max_tokens=500,
        )

        letter = response.choices[0].message.content.strip()
        logger.info(f"Generated cover letter for '{job.title}' at {job.company} ({len(letter.split())} words)")
        return letter

    except Exception as e:
        logger.error(f"Failed to generate cover letter: {e}")
        return ""
