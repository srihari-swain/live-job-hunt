"""
Shared data models and extraction helpers for the pipeline scrapers.
"""

import re
from dataclasses import dataclass, field


@dataclass
class ActiveJob:
    title: str
    company: str
    location: str
    posted: str           # e.g. "2 hours ago", "1 day ago"
    url: str
    platform: str = ""    # "linkedin" | "naukri" | "wellfound"
    salary: str = ""
    experience: str = ""
    is_easy_apply: bool = False
    description: str = ""
    skills: list[str] = field(default_factory=list)


# ── Skills ─────────────────────────────────────────────────────────────

_KNOWN_SKILLS = [
    "python", "javascript", "typescript", "java", "go", "rust", "c++",
    "react", "angular", "vue", "node.js", "next.js", "fastapi", "django", "flask",
    "aws", "azure", "gcp", "docker", "kubernetes", "terraform",
    "postgresql", "mongodb", "redis", "kafka", "elasticsearch",
    "langchain", "langgraph", "openai", "llm", "gpt",
    "machine learning", "deep learning", "nlp", "computer vision",
    "pytorch", "tensorflow", "hugging face", "transformers",
    "rag", "vector database", "embeddings", "fine-tuning",
    "ci/cd", "git", "linux", "rest api", "graphql", "microservices",
    "sql", "nosql", "data engineering", "mlops", "devops",
]


def extract_skills(text: str) -> list[str]:
    low = text.lower()
    return [s for s in _KNOWN_SKILLS if s in low]


# ── Salary ─────────────────────────────────────────────────────────────

_SALARY_RE = re.compile(
    r"(?:"
    r"(?:₹\s*)?\d[\d,.]*\s*(?:[-–to]+\s*\d[\d,.]*\s*)?(?:LPA|lakhs?(?:\s*per\s*annum)?|L\.?P\.?A\.?)"
    r"|"
    r"\$\s*\d[\d,]*(?:K|k)?\s*[-–]\s*\$?\s*\d[\d,]*(?:K|k)?(?:\s*/\s*(?:yr|year|annum))?"
    r"|"
    r"(?:salary|ctc|compensation)[:\s]+[\$₹]?\s*\d[\d,.]*(?:\s*[-–]\s*\d[\d,.]*)?(?:\s*(?:LPA|lakh|K|k))?"
    r")",
    re.IGNORECASE,
)


def extract_salary(text: str) -> str:
    m = _SALARY_RE.search(text) if text else None
    return m.group(0).strip() if m else ""


# ── Experience ─────────────────────────────────────────────────────────

_EXP_RE = re.compile(
    r"(?:"
    r"\d+\s*[\+\-–]?\s*(?:to\s*\d+\s*)?years?(?:\s+of)?(?:\s+relevant|\s+work|\s+industry|\s+professional)?(?:\s+experience)?"
    r"|"
    r"experience\s+of\s+\d+\s*[\+]?\s*years?"
    r"|"
    r"(?:at\s+least|minimum|min\.?)\s+\d+\s*years?"
    r")",
    re.IGNORECASE,
)


def extract_experience(text: str) -> str:
    m = _EXP_RE.search(text) if text else None
    return m.group(0).strip() if m else ""
