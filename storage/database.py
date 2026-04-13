import json
from datetime import datetime
from sqlalchemy import (
    create_engine, Column, Integer, String, Float, Boolean, DateTime, Text,
    UniqueConstraint
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from config import settings

Base = declarative_base()


class JobRow(Base):
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String, nullable=False)
    company = Column(String, nullable=False)
    location = Column(String, default="")
    url = Column(String, nullable=False)
    url_hash = Column(String, nullable=False, index=True)
    salary_range = Column(String, default="")
    skills_required = Column(Text, default="[]")  # JSON list
    skills_preferred = Column(Text, default="[]")  # JSON list
    description = Column(Text, default="")
    experience_required = Column(String, default="")
    platform = Column(String, nullable=False)
    is_easy_apply = Column(Boolean, default=False)
    scraped_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("url_hash", "platform", name="uq_job_url_platform"),
    )


class ApplicationRow(Base):
    __tablename__ = "applications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(Integer, nullable=False, index=True)
    status = Column(String, default="scraped")
    match_score = Column(Float, default=0.0)
    cover_letter = Column(Text, default="")
    tailored_resume_path = Column(String, default="")
    applied_at = Column(DateTime, nullable=True)
    error_message = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)


class ScrapeRunRow(Base):
    __tablename__ = "scrape_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    platform = Column(String, nullable=False)
    query = Column(String, default="")
    location = Column(String, default="")
    jobs_found = Column(Integer, default=0)
    jobs_matched = Column(Integer, default=0)
    jobs_applied = Column(Integer, default=0)
    started_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)
    status = Column(String, default="running")
    error_message = Column(Text, default="")


def get_engine():
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(f"sqlite:///{settings.db_path}", echo=False)


def init_db():
    engine = get_engine()
    Base.metadata.create_all(engine)
    return engine


def get_session() -> Session:
    engine = get_engine()
    SessionLocal = sessionmaker(bind=engine)
    return SessionLocal()


def _url_hash(url: str) -> str:
    import hashlib
    return hashlib.sha256(url.encode()).hexdigest()[:16]


def save_job(session: Session, job) -> int | None:
    """Save a job listing. Returns job ID, or None if duplicate."""
    h = _url_hash(job.url)
    existing = session.query(JobRow).filter_by(url_hash=h, platform=job.platform.value).first()
    if existing:
        return None

    row = JobRow(
        title=job.title,
        company=job.company,
        location=job.location,
        url=job.url,
        url_hash=h,
        salary_range=job.salary_range,
        skills_required=json.dumps(job.skills_required),
        skills_preferred=json.dumps(job.skills_preferred),
        description=job.description,
        experience_required=job.experience_required,
        platform=job.platform.value,
        is_easy_apply=job.is_easy_apply,
        scraped_at=job.scraped_at,
    )
    session.add(row)
    session.commit()
    return row.id


def save_application(session: Session, app) -> int:
    row = ApplicationRow(
        job_id=app.job_id,
        status=app.status.value,
        match_score=app.match_score,
        cover_letter=app.cover_letter,
        tailored_resume_path=app.tailored_resume_path,
        applied_at=app.applied_at,
        error_message=app.error_message,
    )
    session.add(row)
    session.commit()
    return row.id


def update_application_status(session: Session, app_id: int, status: str, error: str = ""):
    row = session.query(ApplicationRow).get(app_id)
    if row:
        row.status = status
        if status == "applied":
            row.applied_at = datetime.utcnow()
        if error:
            row.error_message = error
        session.commit()


def save_scrape_run(session: Session, run) -> int:
    row = ScrapeRunRow(
        platform=run.platform.value,
        query=run.query,
        location=run.location,
        jobs_found=run.jobs_found,
        jobs_matched=run.jobs_matched,
        jobs_applied=run.jobs_applied,
        started_at=run.started_at,
        status=run.status,
    )
    session.add(row)
    session.commit()
    return row.id


def complete_scrape_run(session: Session, run_id: int, jobs_found: int, jobs_matched: int,
                        jobs_applied: int, status: str = "completed", error: str = ""):
    row = session.query(ScrapeRunRow).get(run_id)
    if row:
        row.jobs_found = jobs_found
        row.jobs_matched = jobs_matched
        row.jobs_applied = jobs_applied
        row.completed_at = datetime.utcnow()
        row.status = status
        row.error_message = error
        session.commit()


def get_all_jobs(session: Session, platform: str | None = None, limit: int = 100):
    q = session.query(JobRow)
    if platform:
        q = q.filter_by(platform=platform)
    return q.order_by(JobRow.scraped_at.desc()).limit(limit).all()


def get_all_applications(session: Session, status: str | None = None, limit: int = 100):
    q = session.query(ApplicationRow)
    if status:
        q = q.filter_by(status=status)
    return q.order_by(ApplicationRow.created_at.desc()).limit(limit).all()


def get_job_by_id(session: Session, job_id: int) -> JobRow | None:
    return session.query(JobRow).get(job_id)


def is_job_already_applied(session: Session, job_id: int) -> bool:
    return session.query(ApplicationRow).filter(
        ApplicationRow.job_id == job_id,
        ApplicationRow.status.in_(["applied", "applying", "interview"])
    ).first() is not None


def get_dashboard_stats(session: Session) -> dict:
    total_jobs = session.query(JobRow).count()
    total_apps = session.query(ApplicationRow).count()
    total_applied = session.query(ApplicationRow).filter_by(status="applied").count()

    from sqlalchemy import func
    avg_score = session.query(func.avg(ApplicationRow.match_score)).scalar() or 0.0

    platform_counts = {}
    for platform in ["linkedin", "naukri", "wellfound"]:
        platform_counts[platform] = session.query(JobRow).filter_by(platform=platform).count()

    recent = session.query(ApplicationRow).order_by(
        ApplicationRow.created_at.desc()
    ).limit(10).all()

    recent_list = []
    for app in recent:
        job = session.query(JobRow).get(app.job_id)
        recent_list.append({
            "job_title": job.title if job else "Unknown",
            "company": job.company if job else "Unknown",
            "platform": job.platform if job else "Unknown",
            "match_score": app.match_score,
            "status": app.status,
            "applied_at": str(app.applied_at) if app.applied_at else None,
        })

    return {
        "total_jobs_scraped": total_jobs,
        "total_applications": total_apps,
        "total_applied": total_applied,
        "avg_match_score": round(avg_score, 1),
        "platform_breakdown": platform_counts,
        "recent_applications": recent_list,
    }
