"""
Active Jobs Pipeline — Streamlit UI
Run: streamlit run pipeline/app.py
"""

import asyncio
import json
import time
from dataclasses import asdict

import pandas as pd
import streamlit as st

from pipeline.linkedin_active import LinkedInActiveScraper
from pipeline.indeed_active import IndeedActiveScraper
from pipeline.internshala_active import InternshalaActiveScraper
from pipeline.naukri_active import NaukriActiveScraper
from pipeline.models import ActiveJob

# ── Page config ────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Active Jobs Pipeline",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Styling ─────────────────────────────────────────────────────────────
st.markdown("""
<style>
/* Sidebar */
[data-testid="stSidebar"] { background: #0f172a; }
[data-testid="stSidebar"] * { color: #e2e8f0 !important; }
[data-testid="stSidebar"] .stSelectbox label,
[data-testid="stSidebar"] .stSlider label,
[data-testid="stSidebar"] .stTextInput label { color: #94a3b8 !important; font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.05em; }

/* Cards */
.metric-card {
    background: linear-gradient(135deg, #1e293b, #0f172a);
    border: 1px solid #334155;
    border-radius: 12px;
    padding: 1.2rem 1.5rem;
    text-align: center;
}
.metric-card .num  { font-size: 2.2rem; font-weight: 700; color: #38bdf8; }
.metric-card .lbl  { font-size: 0.8rem; color: #64748b; text-transform: uppercase; letter-spacing: 0.08em; margin-top: 4px; }

/* Platform badges */
.badge-linkedin    { background:#0077b5; color:#fff; padding:2px 9px; border-radius:12px; font-size:0.72rem; font-weight:600; }
.badge-naukri      { background:#f17f21; color:#fff; padding:2px 9px; border-radius:12px; font-size:0.72rem; font-weight:600; }
.badge-indeed      { background:#2164f3; color:#fff; padding:2px 9px; border-radius:12px; font-size:0.72rem; font-weight:600; }
.badge-internshala { background:#16a34a; color:#fff; padding:2px 9px; border-radius:12px; font-size:0.72rem; font-weight:600; }

/* Table tweaks */
.stDataFrame { border-radius: 10px; overflow: hidden; }

/* Buttons */
.stButton > button {
    background: linear-gradient(135deg, #0ea5e9, #6366f1);
    color: white; border: none; border-radius: 8px;
    padding: 0.55rem 1.8rem; font-weight: 600; font-size: 1rem;
    transition: opacity 0.2s;
}
.stButton > button:hover { opacity: 0.85; }

/* Section headers */
.section-title {
    font-size: 1.1rem; font-weight: 700; color: #e2e8f0;
    border-left: 3px solid #38bdf8; padding-left: 10px;
    margin: 1.5rem 0 0.8rem;
}
</style>
""", unsafe_allow_html=True)

# ── Constants ───────────────────────────────────────────────────────────
SCRAPER_MAP = {
    "LinkedIn":    LinkedInActiveScraper,
    "Naukri":      NaukriActiveScraper,
    "Indeed":      IndeedActiveScraper,
    "Internshala": InternshalaActiveScraper,
}
PLATFORM_KEY = {
    "LinkedIn": "linkedin", "Naukri": "naukri",
    "Indeed": "indeed", "Internshala": "internshala",
}
BADGE = {
    "linkedin":    '<span class="badge-linkedin">LinkedIn</span>',
    "naukri":      '<span class="badge-naukri">Naukri</span>',
    "indeed":      '<span class="badge-indeed">Indeed</span>',
    "internshala": '<span class="badge-internshala">Internshala</span>',
}


# ── Async runner ────────────────────────────────────────────────────────
async def _scrape_platform(name: str, role: str, location: str,
                            days: int, max_r: int, show_jd: bool) -> list[ActiveJob]:
    cls = SCRAPER_MAP[name]
    async with cls(days=days) as scraper:
        jobs = await scraper.scrape(role=role, location=location, max_results=max_r)
        if show_jd and jobs:
            await scraper.fetch_jds_parallel(jobs, concurrency=5)
    return jobs


def run_scrape(platforms, role, location, days, max_r, show_jd) -> list[ActiveJob]:
    async def _all():
        tasks = [
            _scrape_platform(p, role, location, days, max_r, show_jd)
            for p in platforms
        ]
        results = await asyncio.gather(*tasks)
        return [j for batch in results for j in batch]
    return asyncio.run(_all())


# ── Sidebar ─────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("## 🔍 Job Search")
    st.markdown("---")

    role     = st.text_input("Job Role", placeholder="e.g. AI Engineer", value="AI Engineer")
    location = st.text_input("Location", placeholder="e.g. India, Remote, Bengaluru", value="India")

    st.markdown('<div class="section-title">Platforms</div>', unsafe_allow_html=True)
    col1, col2 = st.columns(2)
    with col1:
        use_linkedin    = st.checkbox("LinkedIn",    value=True)
        use_indeed      = st.checkbox("Indeed",      value=True)
    with col2:
        use_naukri      = st.checkbox("Naukri",      value=True)
        use_internshala = st.checkbox("Internshala", value=True)

    st.markdown('<div class="section-title">Filters</div>', unsafe_allow_html=True)
    days    = st.slider("Posted within (days)", 1, 14, 2)
    max_r   = st.slider("Max results / platform", 5, 50, 20)
    show_jd = st.toggle("Extract exp + salary (slower)", value=False)

    st.markdown("---")
    search_clicked = st.button("🚀 Search Jobs", use_container_width=True)

# ── Main area ───────────────────────────────────────────────────────────
st.markdown("# 🧑‍💻 Active Jobs Pipeline")
st.markdown("Scrape real-time job listings across platforms, posted within the last **N days**.")

if "jobs" not in st.session_state:
    st.session_state.jobs = []
if "last_query" not in st.session_state:
    st.session_state.last_query = {}

if search_clicked:
    platforms = [
        p for p, use in [
            ("LinkedIn", use_linkedin), ("Naukri", use_naukri),
            ("Indeed", use_indeed), ("Internshala", use_internshala),
        ] if use
    ]
    if not role.strip():
        st.error("Please enter a job role.")
    elif not platforms:
        st.error("Select at least one platform.")
    else:
        st.session_state.last_query = {
            "role": role, "location": location, "days": days,
            "platforms": platforms, "max_r": max_r, "show_jd": show_jd,
        }
        with st.spinner(f"Searching **{role}** across {', '.join(platforms)}..."):
            t0 = time.time()
            jobs = run_scrape(platforms, role, location, days, max_r, show_jd)
            elapsed = time.time() - t0
        st.session_state.jobs = jobs
        st.success(f"Found **{len(jobs)}** jobs in {elapsed:.1f}s")

jobs: list[ActiveJob] = st.session_state.jobs
q = st.session_state.last_query

# ── Summary metrics ─────────────────────────────────────────────────────
if jobs:
    platform_counts = {}
    for j in jobs:
        platform_counts[j.platform] = platform_counts.get(j.platform, 0) + 1

    cols = st.columns(len(platform_counts) + 1)
    with cols[0]:
        st.markdown(f"""
        <div class="metric-card">
            <div class="num">{len(jobs)}</div>
            <div class="lbl">Total Jobs</div>
        </div>""", unsafe_allow_html=True)

    for i, (platform, count) in enumerate(platform_counts.items(), 1):
        with cols[i]:
            label = platform.capitalize()
            st.markdown(f"""
            <div class="metric-card">
                <div class="num">{count}</div>
                <div class="lbl">{label}</div>
            </div>""", unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    # ── Filters ─────────────────────────────────────────────────────────
    st.markdown('<div class="section-title">Filter Results</div>', unsafe_allow_html=True)
    fc1, fc2, fc3 = st.columns([2, 2, 3])
    with fc1:
        plat_filter = st.multiselect(
            "Platform", options=list(platform_counts.keys()),
            default=list(platform_counts.keys()),
            format_func=lambda x: x.capitalize()
        )
    with fc2:
        has_salary = st.checkbox("Only show jobs with salary", value=False)
    with fc3:
        search_filter = st.text_input("Search in title / company", placeholder="e.g. Senior, Bengaluru")

    # Apply filters
    filtered = [
        j for j in jobs
        if j.platform in plat_filter
        and (not has_salary or j.salary)
        and (not search_filter or search_filter.lower() in j.title.lower()
             or search_filter.lower() in j.company.lower()
             or search_filter.lower() in j.location.lower())
    ]

    st.markdown(f"**{len(filtered)}** result(s) shown")

    # ── Table ────────────────────────────────────────────────────────────
    st.markdown('<div class="section-title">Results</div>', unsafe_allow_html=True)

    for i, job in enumerate(filtered, 1):
        with st.container():
            c1, c2, c3, c4, c5, c6 = st.columns([0.4, 2.5, 2, 1.5, 1.5, 1.2])
            with c1:
                st.markdown(f"**{i}**")
            with c2:
                st.markdown(f"**{job.title}**")
                st.markdown(BADGE.get(job.platform, job.platform), unsafe_allow_html=True)
            with c3:
                st.markdown(f"🏢 {job.company}")
                st.markdown(f"📍 {job.location or '—'}")
            with c4:
                st.markdown(f"💼 {job.experience or '—'}")
                st.markdown(f"💰 {job.salary or '—'}")
            with c5:
                st.markdown(f"🕐 {job.posted or '—'}")
            with c6:
                st.link_button("Apply →", job.url, use_container_width=True)

            if job.skills:
                st.markdown(" ".join(f"`{s}`" for s in job.skills[:8]))

            if job.description:
                with st.expander("View JD"):
                    st.text(job.description[:1500] + ("..." if len(job.description) > 1500 else ""))

            st.divider()

    # ── Download ─────────────────────────────────────────────────────────
    st.markdown('<div class="section-title">Export</div>', unsafe_allow_html=True)
    dc1, dc2 = st.columns(2)

    with dc1:
        data = [
            {
                "platform": j.platform, "title": j.title, "company": j.company,
                "location": j.location, "experience": j.experience,
                "salary": j.salary, "posted": j.posted,
                "skills": ", ".join(j.skills), "url": j.url,
            }
            for j in filtered
        ]
        df = pd.DataFrame(data)
        csv = df.to_csv(index=False).encode("utf-8")
        st.download_button("⬇ Download CSV", csv, "jobs.csv", "text/csv", use_container_width=True)

    with dc2:
        json_str = json.dumps([asdict(j) for j in filtered], indent=2, ensure_ascii=False)
        st.download_button("⬇ Download JSON", json_str, "jobs.json", "application/json", use_container_width=True)

else:
    # Empty state
    st.markdown("""
    <div style="text-align:center; padding: 4rem 2rem; color: #475569;">
        <div style="font-size:4rem;">🔍</div>
        <h3 style="color:#64748b; margin-top:1rem;">No results yet</h3>
        <p>Configure your search in the sidebar and click <strong>Search Jobs</strong></p>
    </div>
    """, unsafe_allow_html=True)
