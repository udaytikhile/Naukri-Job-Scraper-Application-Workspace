# Naukri Job Scraper & Application Workspace

[![CI](https://github.com/YOUR_USERNAME/Naukri-scraper-python/actions/workflows/ci.yml/badge.svg)](https://github.com/YOUR_USERNAME/Naukri-scraper-python/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

An interactive **Streamlit workspace** and **Python scraping engine** for collecting Naukri.com job listings, normalizing compensation and skills, scoring resume fit, detecting newly posted roles across runs, and tracking applications in local SQLite.

> **Zero-Setup Demo Mode:** Click **✨ Load Sample Jobs** in the UI to explore filtering, skill-match scoring, multi-city deduplication, analytics charts, and SQLite application tracking immediately without launching Chrome or scraping live pages.

---

## Screenshots

### Search, Filters & Resume Match
![Search Settings, Filters, and Resume Match](docs/img/Screenshot%202026-12-01%20124608.png)

### Analytics & Multi-Format Export
![Analytics Charts and CSV/Excel/JSON Downloads](docs/img/Screenshot%202026-12-01%20124629.png)

### Saved & Applied Tracker + Demo Mode
![Saved and Applied Tracker Tab with Demo Mode](docs/img/Screenshot%202026-12-01%20124700.png)

---

## Architecture

```mermaid
flowchart LR
    UI["app.py (Streamlit Workspace)"] --> ENG["engine.py (Selenium + BS4 Scraper & JD Cache)"]
    UI --> MAT["matcher.py (Resume Parser & Skill Match Scorer)"]
    UI --> STR["storage.py (SQLite Tracker, Diffing, Presets, Dedup)"]
    CLI["scraper.py (CLI Runner)"] --> ENG
    ENG --> CACHE["cache/jd_<id>.json"]
    STR --> DB["naukri_tracker.db"]
    STR --> JSONCFG["presets.json / blocked_companies.json"]
```

---

## Key Features

- **Resilient Scraping & Salary Normalization (`engine.py`, `scraper.py`)**
  - Canonical lowercase URL builder (`build_search_url`) supporting pre-scrape Naukri filters: experience (`experience`), work mode (`wfhType`), city (`l`), and job age (`jobAge`).
  - Duplicate-page signature detection and disabled-pagination early stopping during Selenium scraping.
  - Compensation parser (`parse_salary`) converting monthly stipends (`10,000/month` → `1.2 Lacs PA`), Cr, and LPA ranges into uniform numeric min/max columns.
  - On-demand Full JD fetcher (`fetch_job_detail`) with rate limiting (`min_delay`) and persistent `cache/jd_<id>.json` caching.
  - Multi-format exports to CSV (`utf-8-sig`), Excel (`.xlsx`), and JSON.

- **Resume & Skill Match Scoring (`matcher.py`)**
  - Upload `.txt` or `.pdf` resumes (via `pypdf`) or enter target skills directly.
  - Canonical alias normalization (`JS` ↔ `JavaScript`, `ML` ↔ `Machine Learning`, `Postgres` ↔ `PostgreSQL`, `PowerBI` ↔ `Power BI`) with cached boundary-safe regex matching (`_skill_pattern`) supporting symbols like `C++`, `.NET`, and `A/B Testing`.
  - Weighted scoring across job title (`1.5×`), listed skill tags (`1.2×`), and description + cached full JD (`1.0×`), displaying `Match %`, Matched Skills, and Missing Skills per role.

- **Persistent SQLite Application Tracker & New-Job Diffing (`storage.py`, `app.py`)**
  - Keyed by stable Naukri `job_id` extracted from listing URLs (with deterministic SHA-1 fallback).
  - Track application lifecycle (`New`, `Saved`, `Applied`, `Interview`, `Offer`, `Rejected`), notes, and follow-up dates in `naukri_tracker.db`.
  - **Saved & Applied** tab with KPI metrics, status filtering, inline updates, and CSV export.
  - Cross-run **New-Job Diffing** (`seen_jobs` table per `query_slug`) tagging listings `NEW` vs. `Seen`.

- **Smart Deduplication, Blocklists & Presets (`storage.py`)**
  - Merges multi-city duplicate `(Title, Company)` listings while combining unique locations/skills and preserving the highest rating, review count, disclosed salary, and active tracker status.
  - Exclude companies and spam/unpaid keywords via persistent `blocked_companies.json` and save auto-applied filter presets in `presets.json`.

---

## Quickstart

### 1. Clone & Install

```bash
git clone https://github.com/YOUR_USERNAME/Naukri-scraper-python.git
cd Naukri-scraper-python

python -m venv .venv
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
# macOS / Linux
# source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Launch the Streamlit Workspace

```bash
streamlit run app.py
```

- **Try immediately without Chrome:** Click **✨ Load Sample Jobs** on the landing screen or sidebar to load `sample_data/sample_jobs.csv` (12 sample listings including multi-city duplicates, remote/hybrid roles, monthly stipends, and an unpaid listing for testing filters).
- **Live Scraping:** Enter a query in the sidebar and click **🚀 Start Scraping** (requires local Google Chrome; toggle **Headless browser** off if Naukri blocks headless requests).

### 3. Run the CLI Scraper

```bash
python scraper.py
```

---

## Project Structure

```text
├── app.py                   # Streamlit UI (Search, Filters, Match %, Analytics, Tracker)
├── workspace_helpers.py     # Pure UI data normalization, work-mode inference & formatting
├── engine.py                # URL builder, Selenium scraper, HTML parser, JD cache & exports
├── matcher.py               # Resume text extraction, skill alias normalization & scoring
├── storage.py               # SQLite CRUD, seen-job diffing, presets, blocklist, dedup
├── scraper.py               # Interactive CLI runner wrapping engine.py
├── sample_data/
│   └── sample_jobs.csv      # Anonymized sample dataset for 1-click demo mode
├── docs/
│   └── INTERVIEW_GUIDE.md   # Architecture notes, trade-offs & interview Q&A
├── tests/                   # Pytest unit and integration test suite
├── .github/workflows/ci.yml # GitHub Actions CI (ruff + pytest across Python 3.11-3.13)
├── pyproject.toml           # Pytest & Ruff configuration
├── requirements.txt         # Runtime dependencies
└── requirements-dev.txt     # Development & CI dependencies (pytest, ruff)
```

---

## Testing & Code Quality

Install dev dependencies and run lint + tests:

```bash
pip install -r requirements-dev.txt
ruff check .
pytest -v
```

The test suite covers:
- URL construction, HTML card/detail parsing, salary normalization, and cached JD fetching (`tests/test_engine.py`)
- Skill alias normalization, PDF/TXT resume extraction, and weighted match scoring (`tests/test_matcher.py`)
- SQLite application CRUD, new-job diffing, presets, blocklists, and multi-city deduplication (`tests/test_storage.py`)
- End-to-end CSV pipeline, sample dataset loading, and UI helper logic (`tests/test_app.py`)

---

## Responsible Use

This project is intended for personal job-search organization and educational purposes. When scraping live pages, keep page counts moderate, respect Naukri.com's Terms of Service, and rely on cached job details (`cache/`) rather than re-fetching identical listings.

## License

Released under the [MIT License](LICENSE).
