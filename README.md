# AI Job Pulse ⚡

> An AI-native, real-time job scraping pipeline built by an AI Engineer — for AI Engineers.

Stop manually refreshing LinkedIn. **AI Job Pulse** scrapes fresh job listings (posted within N days) across **LinkedIn, Naukri, Indeed, and Internshala**, then runs them through an LLM pipeline to extract structure, score against your resume, and surface only what's relevant — streamed live to a modern web UI.

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.135-009688?logo=fastapi&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-Async-2EAD33?logo=playwright&logoColor=white)
![Claude](https://img.shields.io/badge/Claude-Haiku-D97706?logo=anthropic&logoColor=white)
![OpenAI](https://img.shields.io/badge/OpenAI-GPT--4o--mini-412991?logo=openai&logoColor=white)

---

## Why I Built This

As an AI Engineer, finding fresh roles means:
- Checking 4+ job boards every day
- Reading wall-of-text JDs to extract salary, experience, and tech stack
- Manually comparing each role to your skill set

AI Job Pulse automates the entire pipeline — **scrape → parse → match → rank → display** — in real time.

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                     Web UI (SSE)                        │
│         Tailwind CSS + Vanilla JS + EventSource         │
└────────────────────┬────────────────────────────────────┘
                     │ HTTP / SSE stream
┌────────────────────▼────────────────────────────────────┐
│              FastAPI Backend (server.py)                 │
│         Async SSE streaming · Resume store              │
└──────┬─────────────┬──────────────┬─────────────────────┘
       │             │              │
┌──────▼──┐   ┌──────▼──┐   ┌──────▼──────────────────┐
│Scrapers │   │AI Engine│   │  Resume Upload + Store   │
│(asyncio)│   │(LLM API)│   │  pdfplumber · TF-IDF     │
└──┬──────┘   └──┬──────┘   └──────────────────────────┘
   │             │
   ▼             ▼
LinkedIn   parse_jd()         → salary, exp, skills, seniority,
Naukri     match_resume()     → TF-IDF + LLM match score (0-100%)
Indeed     is_relevant()      → noise filter (LLM)
Internshala expand_query()    → related role suggestions
```

---

## AI Features

| Feature | Implementation | Model |
|---|---|---|
| **JD Parser** | Extracts salary, experience, required skills, seniority, work type, 3-bullet summary from raw JD text | Claude Haiku / GPT-4o-mini |
| **Resume Matcher** | TF-IDF cosine similarity (fast) blended with LLM scoring (deep) → 0–100% match score | TF-IDF + Claude/GPT |
| **Relevance Filter** | Binary LLM classifier — removes unrelated listings before they reach the UI | Claude Haiku |
| **Query Expander** | Suggests 4 related job titles to search alongside your query | Claude Haiku |
| **PDF Extractor** | Pulls clean text from uploaded resume (PDF or TXT) | pdfplumber |

> **Without an API key:** Scraping, regex extraction, and TF-IDF matching all work normally.  
> **With an API key:** Every AI feature activates automatically — no code changes needed.

---

## Scraping Strategy

| Platform | Auth | Date Filter | Anti-bot |
|---|---|---|---|
| LinkedIn | None (guest) | `f_TPR=r{seconds}` URL param | Stealth headers |
| Indeed India | None (guest) | `fromage={days}` URL param | Standard |
| Naukri | None | Post-scrape text filter | **Headed browser + form search** (Akamai bypass) |
| Internshala | None (guest) | Post-scrape text filter | Standard |

**Naukri insight:** Direct URL navigation is blocked by Akamai WAF. The fix — navigate homepage → type in search box → press Enter — mimics real user behavior and bypasses detection entirely.

---

## Web UI

Real-time streaming interface — job cards appear as each platform finishes, not after all are done.

**Key UI features:**
- 🔑 **API key input** — paste Claude or OpenAI key directly in the browser; key is never stored on the server
- 📄 **Resume upload** — enables AI match % scoring per job
- 📊 **Match score ring** — color-coded (green ≥70%, yellow ≥40%, red <40%)
- 🧠 **AI summary bullets** — 3-line LLM-generated JD summary
- ✓✗ **Skill diff** — matched skills (green) vs missing skills (red) per job
- 🔎 **Live filter** — filter by platform, title, company, location
- ↕ **Sort by** — match %, recency, or salary
- ⬇ **Export** — CSV or JSON download

---

## Quick Start

```bash
git clone https://github.com/srihari-swain/ai-job-pulse
cd ai-job-pulse

python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

### Start the web UI

```bash
python -m pipeline.server
# Open http://localhost:8088
```

Paste your Claude or OpenAI key in the sidebar — AI features activate instantly.

### CLI usage

```bash
# Search across all platforms (last 2 days)
python -m pipeline.run --role "AI Engineer"

# LinkedIn + Indeed with full JD fetch (exp + salary extraction)
python -m pipeline.run --role "ML Engineer" --platform linkedin --show-jd

# Naukri with 7-day window (more results)
python -m pipeline.run --role "GenAI Engineer" --platform naukri --days 7

# All platforms, parallel JD fetch, save output
python -m pipeline.run --role "LLM Engineer" --show-jd --concurrency 8 --out jobs.json
```

| Flag | Default | Description |
|---|---|---|
| `--role` | required | Target job role |
| `--platform` | `all` | `linkedin / naukri / indeed / internshala / all` |
| `--location` | `India` | City, region, or Remote |
| `--days` | `2` | Max age of listings |
| `--max` | `25` | Max results per platform |
| `--show-jd` | off | Fetch full JD per job (slower, enables exp + salary) |
| `--concurrency` | `5` | Parallel browser tabs for JD fetching |
| `--out` | — | Save to JSON file |

---

## Project Structure

```
ai-job-pulse/
├── pipeline/
│   ├── models.py              # ActiveJob dataclass + regex helpers
│   ├── linkedin_active.py     # LinkedIn guest scraper
│   ├── naukri_active.py       # Naukri headed-browser scraper
│   ├── indeed_active.py       # Indeed India scraper
│   ├── internshala_active.py  # Internshala scraper
│   ├── ai_engine.py           # LLM pipeline (parse · match · filter · expand)
│   ├── server.py              # FastAPI + SSE streaming API
│   ├── run.py                 # CLI entry point
│   └── static/
│       └── index.html         # Web UI
├── agents/
│   └── cover_letter_agent.py  # GPT-powered cover letter generation
├── core/
│   ├── models.py              # Pydantic models
│   └── job_matcher.py         # Skill overlap + location scoring
├── scrapers/                  # Base scraper + platform scrapers
├── storage/                   # SQLAlchemy + SQLite
├── config.py                  # Pydantic settings (.env)
├── main.py                    # FastAPI app (full auto-apply mode)
└── requirements.txt
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| Scraping | Playwright (async Chromium) |
| Backend | FastAPI + SSE-Starlette |
| AI — Primary | Anthropic Claude Haiku |
| AI — Fallback | OpenAI GPT-4o-mini |
| Similarity | scikit-learn TF-IDF + cosine |
| Resume parsing | pdfplumber |
| UI | Tailwind CSS (CDN) + Vanilla JS |
| Storage | SQLite + SQLAlchemy |

---

## Roadmap

- [ ] Embeddings-based semantic resume matching (OpenAI / sentence-transformers)
- [ ] Daily scheduled scrape with email digest
- [ ] Cover letter auto-generation per job (GPT-4o)
- [ ] One-click Easy Apply (LinkedIn)
- [ ] Wellfound support (requires login flow)
- [ ] Docker + deploy to Railway/Render

---

## Author

Built by [Srihari Swain](https://github.com/srihari-swain) — AI Engineer passionate about LLMs, agentic systems, and automation.

---

## License

MIT — use it, extend it, build on it.
