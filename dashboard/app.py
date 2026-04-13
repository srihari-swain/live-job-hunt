import sys
import os
import json
import asyncio
import tempfile
import logging
from pathlib import Path

import streamlit as st
import pandas as pd
import pdfplumber
from openai import OpenAI

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from config import settings
from core.models import Platform, JobListing, UserProfile
from core.job_matcher import match_job

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

st.set_page_config(page_title="Job Apply Agent", page_icon="briefcase", layout="wide")

st.markdown("""
<style>
    .skill-tag {
        display: inline-block; background: #1e3a5f; color: white;
        padding: 5px 14px; border-radius: 20px; margin: 3px; font-size: 0.85rem;
    }
    .match-high { color: #00c853; font-weight: bold; }
    .match-mid { color: #ff9800; font-weight: bold; }
    .match-low { color: #f44336; }
</style>
""", unsafe_allow_html=True)


# ---- Helpers ----

def extract_text_from_upload(file_bytes: bytes, filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name
        text = ""
        with pdfplumber.open(tmp_path) as pdf:
            for page in pdf.pages:
                text += (page.extract_text() or "") + "\n"
        os.unlink(tmp_path)
        return text.strip()
    elif suffix == ".txt":
        return file_bytes.decode("utf-8", errors="ignore").strip()
    return ""


def parse_resume(text: str) -> dict:
    client = OpenAI(api_key=settings.openai_api_key)
    resp = client.chat.completions.create(
        model=settings.openai_model,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": (
                "You are a resume parser. Extract structured data. Return JSON with:\n"
                "- name (string)\n- email (string)\n- phone (string)\n- location (string)\n"
                "- skills (flat list of ALL technical skills)\n"
                "- experience (list of {title, company, duration})\n"
                "- total_experience_years (float)\n"
                "- suggested_roles (list of 5 job titles this person should search for)"
            )},
            {"role": "user", "content": text},
        ],
    )
    return json.loads(resp.choices[0].message.content)


def _title_matches_resume(title: str, user_skills: list[str], preferred_roles: list[str]) -> bool:
    """Stage 1: Quick check — does the job title match the user's profile?"""
    from core.job_matcher import _title_relevance
    score = _title_relevance(title, user_skills, preferred_roles)
    return score >= 55  # Pass titles with decent relevance


def _jd_matches_resume(jd_skills: list[str], user_skills: list[str]) -> tuple[float, list[str]]:
    """Stage 2: Match JD skills against user skills. Returns (score, matched_skills)."""
    if not jd_skills:
        return 0.0, []

    user_lower = [s.lower().strip() for s in user_skills]
    matched = []
    for skill in jd_skills:
        sl = skill.lower().strip()
        if any(sl in us or us in sl for us in user_lower):
            matched.append(skill)

    score = (len(matched) / len(jd_skills)) * 100
    return score, matched


async def scrape_with_two_stage_match(
    platform_name: str,
    queries: list[str],
    locations: list[str],
    user_skills: list[str],
    preferred_roles: list[str],
    max_per: int = 25,
    progress_callback=None,
) -> list[dict]:
    """
    Two-stage scraping:
      Stage 1: Scrape job cards → filter by title match against resume
      Stage 2: For matching titles → fetch JD → match JD skills against resume
    Only returns jobs that pass BOTH stages.
    """
    if platform_name == "linkedin":
        from scrapers.linkedin_scraper import LinkedInScraper
        scraper_cls = LinkedInScraper
    elif platform_name == "naukri":
        from scrapers.naukri_scraper import NaukriScraper
        scraper_cls = NaukriScraper
    elif platform_name == "wellfound":
        from scrapers.wellfound_scraper import WellfoundScraper
        scraper_cls = WellfoundScraper
    else:
        return []

    final_jobs = []
    seen_urls = set()

    async with scraper_cls() as scraper:
        # Stage 1: Scrape all job cards
        all_cards = []
        for query in queries:
            for location in locations:
                try:
                    jobs = await scraper.search_jobs(query, location, max_per)
                    for job in jobs:
                        if job.url not in seen_urls:
                            seen_urls.add(job.url)
                            all_cards.append(job)
                except Exception as e:
                    logger.error(f"[{platform_name}] Search error {query}/{location}: {e}")

        if progress_callback:
            progress_callback(f"{platform_name}: Found {len(all_cards)} jobs, filtering by title...")

        # Stage 1 filter: title must match resume
        title_matched = [
            job for job in all_cards
            if _title_matches_resume(job.title, user_skills, preferred_roles)
        ]

        if progress_callback:
            progress_callback(
                f"{platform_name}: {len(title_matched)}/{len(all_cards)} titles match resume. "
                f"Fetching JDs..."
            )

        # Stage 2: Fetch JD for title-matched jobs and check skill overlap
        for i, job in enumerate(title_matched):
            try:
                job = await scraper.get_job_details(job)

                jd_skills = job.skills_required
                jd_score, matched_skills = _jd_matches_resume(jd_skills, user_skills)

                # Pass stage 2: need at least 30% skill overlap OR no skills found (can't verify)
                if jd_score >= 30 or not jd_skills:
                    final_jobs.append({
                        "title": job.title,
                        "company": job.company,
                        "location": job.location,
                        "url": job.url,
                        "salary": job.salary_range,
                        "skills": jd_skills,
                        "matched_skills": matched_skills,
                        "jd_score": round(jd_score, 1),
                        "platform": platform_name,
                        "description": job.description[:200] if job.description else "",
                    })

            except Exception as e:
                logger.warning(f"[{platform_name}] JD fetch failed for '{job.title}': {e}")

        if progress_callback:
            progress_callback(
                f"{platform_name}: {len(final_jobs)} jobs passed both title + JD matching"
            )

    return final_jobs


# ---- Session State ----
for key, default in [("profile", None), ("jobs", []), ("step", 1)]:
    if key not in st.session_state:
        st.session_state[key] = default


# ================================================================
# STEP 1 — Upload Resume (auto-parse on upload)
# ================================================================
st.title("Job Apply Agent")

if st.session_state.step == 1:
    st.subheader("Upload Your Resume")

    uploaded = st.file_uploader("Drop your resume here (PDF or TXT)", type=["pdf", "txt"])

    if uploaded:
        with st.spinner("Parsing your resume..."):
            raw = extract_text_from_upload(uploaded.getvalue(), uploaded.name)
            if not raw:
                st.error("Could not read the file.")
                st.stop()
            try:
                parsed = parse_resume(raw)
                st.session_state.profile = parsed
                st.session_state.step = 2
                st.rerun()
            except Exception as e:
                st.error(f"Resume parsing failed: {e}")


# ================================================================
# STEP 2 — Show Profile + Ask Location & Salary + Pick Platforms
# ================================================================
if st.session_state.step == 2 and st.session_state.profile:
    profile = st.session_state.profile

    st.subheader("Your Profile")

    # Info row
    c1, c2, c3 = st.columns(3)
    c1.markdown(f"**{profile.get('name', '')}**")
    c2.markdown(f"{profile.get('email', '')}")
    c3.markdown(f"{profile.get('total_experience_years', 0)} years experience")

    # Skills
    skills = profile.get("skills", [])
    if skills:
        st.markdown(" ".join(f'<span class="skill-tag">{s}</span>' for s in skills), unsafe_allow_html=True)

    # Experience
    for exp in profile.get("experience", []):
        st.markdown(f"- **{exp.get('title','')}** at {exp.get('company','')} ({exp.get('duration','')})")

    st.divider()

    # ---- User Inputs: Location, Salary, Platforms ----
    st.subheader("Your Preferences")

    col1, col2 = st.columns(2)
    with col1:
        locations_input = st.text_input("Preferred Locations (comma-separated)", "Mumbai, Bangalore, Remote, Pune, Hyderabad")
        salary_min = st.number_input("Min Expected Salary (INR/yr)", value=800000, step=100000)
        salary_max = st.number_input("Max Expected Salary (INR/yr)", value=2000000, step=100000)

    with col2:
        suggested = profile.get("suggested_roles", [])
        default_roles = ", ".join(suggested[:4]) if suggested else "AI Engineer, ML Engineer"
        roles_input = st.text_input("Job Roles to Search", default_roles)
        max_results = st.slider("Max jobs per search query", 5, 50, 15)

        st.markdown("**Platforms:**")
        use_linkedin = st.checkbox("LinkedIn", value=True)
        use_naukri = st.checkbox("Naukri", value=True)
        use_wellfound = st.checkbox("Wellfound", value=False)

    st.markdown("")

    if st.button("Find Matching Jobs", type="primary", use_container_width=True):
        queries = [q.strip() for q in roles_input.split(",") if q.strip()]
        locations = [l.strip() for l in locations_input.split(",") if l.strip()]
        user_skills = profile.get("skills", [])

        if not queries:
            st.error("Enter at least one job role.")
            st.stop()

        platforms_to_scrape = []
        if use_linkedin:
            platforms_to_scrape.append("linkedin")
        if use_naukri:
            platforms_to_scrape.append("naukri")
        if use_wellfound:
            platforms_to_scrape.append("wellfound")

        if not platforms_to_scrape:
            st.error("Select at least one platform.")
            st.stop()

        status_text = st.empty()
        progress = st.progress(0, text="Starting two-stage matching...")

        all_jobs = []

        for i, pname in enumerate(platforms_to_scrape):
            def update_status(msg, _pname=pname):
                status_text.text(msg)

            update_status(f"Stage 1: Scraping {pname} job cards...")
            progress.progress(i / len(platforms_to_scrape))

            try:
                jobs = asyncio.run(
                    scrape_with_two_stage_match(
                        platform_name=pname,
                        queries=queries,
                        locations=locations,
                        user_skills=user_skills,
                        preferred_roles=queries,
                        max_per=max_results,
                        progress_callback=update_status,
                    )
                )
                all_jobs.extend(jobs)
            except Exception as e:
                st.warning(f"{pname} failed: {e}")

        progress.progress(1.0, text="Done!")
        status_text.text(f"Found {len(all_jobs)} matching jobs across all platforms")

        # Sort by JD skill match score, keep top 15
        all_jobs.sort(key=lambda j: j.get("jd_score", 0), reverse=True)
        all_jobs = all_jobs[:15]

        # Set match_score for display (use jd_score)
        for j in all_jobs:
            j["match_score"] = j.get("jd_score", 0)

        st.session_state.jobs = all_jobs
        st.session_state.step = 3
        st.rerun()


# ================================================================
# STEP 3 — Show Scraped Job Links (clickable)
# ================================================================
if st.session_state.step == 3:
    jobs = st.session_state.jobs
    profile = st.session_state.profile

    st.subheader(f"Found {len(jobs)} Active Job Links")

    if not jobs:
        st.warning("No jobs found. Try different roles or locations.")
    else:
        # Stats
        c1, c2, c3 = st.columns(3)
        c1.metric("Total Jobs", len(jobs))
        platforms = set(j["platform"] for j in jobs)
        c2.metric("Platforms", ", ".join(p.title() for p in platforms))
        avg = sum(j.get("match_score", 0) for j in jobs) / len(jobs)
        c3.metric("Avg Match", f"{avg:.0f}%")

        st.divider()

        # Filter
        fcol1, fcol2 = st.columns([1, 1])
        with fcol1:
            pf = st.selectbox("Platform", ["All"] + sorted(platforms))
        with fcol2:
            min_score = st.slider("Min Match %", 0, 100, 0)

        filtered = jobs
        if pf != "All":
            filtered = [j for j in filtered if j["platform"] == pf]
        filtered = [j for j in filtered if j.get("match_score", 0) >= min_score]

        st.markdown(f"**Showing {len(filtered)} jobs:**")
        st.markdown("")

        # Job list
        for job in filtered:
            score = job.get("match_score", 0)
            if score >= 60:
                score_color = "match-high"
            elif score >= 35:
                score_color = "match-mid"
            else:
                score_color = "match-low"

            row1, row2, row3 = st.columns([5, 1, 1])

            with row1:
                st.markdown(f"**{job['title']}**")
                st.markdown(f"{job['company']} | {job.get('location', '')} | `{job['platform'].title()}`")

                # Show matched skills from JD
                matched = job.get("matched_skills", [])
                if matched:
                    tags = " ".join(
                        f'<span style="background:#1b5e20;color:white;padding:2px 8px;'
                        f'border-radius:10px;font-size:0.75rem;margin:1px;display:inline-block">{s}</span>'
                        for s in matched[:8]
                    )
                    st.markdown(f"Matching: {tags}", unsafe_allow_html=True)

            with row2:
                st.markdown(
                    f'<p style="font-size:1.5rem;text-align:center;margin:0;">'
                    f'<span class="{score_color}">{score:.0f}%</span></p>',
                    unsafe_allow_html=True,
                )

            with row3:
                st.link_button("Apply", job["url"], use_container_width=True)

            st.divider()

        # Download CSV
        st.markdown("")
        export = [{
            "Title": j["title"],
            "Company": j["company"],
            "Location": j.get("location", ""),
            "Platform": j["platform"],
            "JD Match %": j.get("match_score", 0),
            "Matched Skills": ", ".join(j.get("matched_skills", [])),
            "URL": j["url"],
        } for j in filtered]
        csv = pd.DataFrame(export).to_csv(index=False)
        st.download_button("Download CSV", csv, "jobs.csv", "text/csv")

    # Start over
    st.markdown("---")
    if st.button("Start Over"):
        st.session_state.profile = None
        st.session_state.jobs = []
        st.session_state.step = 1
        st.rerun()
