# Technical Interview Guide — Naukri Job Scraper & Workspace

Use this guide when walking interviewers through the architecture, engineering trade-offs, and test strategy of this repository.

---

## 1. 30-Second Elevator Pitch

> "I built an end-to-end Python and Streamlit job-search workspace that scrapes Naukri listings with Selenium and BeautifulSoup, normalizes messy salary formats and skill aliases, scores job descriptions against a candidate's resume, deduplicates multi-city reposts, tracks newly seen postings across runs, and persists application statuses in SQLite—all backed by an automated pytest suite and CI."

---

## 2. System Architecture & Module Boundaries

The project uses a clean separation of concerns so business logic is testable without launching a browser or Streamlit server:

| Module | Responsibility | Key Interfaces |
| :--- | :--- | :--- |
| `engine.py` | Web scraping, HTML parsing, salary normalization, cached JD fetching, file exports | `build_search_url`, `scrape_html`, `parse_jobs`, `parse_salary`, `fetch_job_detail`, `save_outputs` |
| `matcher.py` | Resume parsing (`pypdf` / text), canonical skill alias mapping, weighted job scoring | `normalize_skill`, `extract_text_from_resume`, `extract_skills_from_text`, `score_job`, `score_jobs_df` |
| `storage.py` | Persistence, cross-run diffing, blocklists, filter presets, multi-city role deduplication | `extract_job_id`, `upsert_application`, `record_seen_jobs`, `apply_exclusions`, `deduplicate_jobs` |
| `app.py` | Stateful Streamlit workspace (filters, metrics, detail cards, analytics, tracker tab, demo mode) | `register_dataset_diff`, `reset_filters`, `collect_current_filters` |
| `workspace_helpers.py` | Pure UI data normalization, sample loader, work-mode inference, and badge helpers | `normalize_dataframe`, `load_sample_dataframe`, `infer_work_mode`, `format_status_badge` |
| `scraper.py` | Minimal interactive CLI entrypoint delegating directly to `engine.py` | `main` |

---

## 3. Key Engineering Decisions & Trade-Offs

### Why save raw HTML cards first (`scrape_html`) before parsing (`parse_jobs`)?
- **Decoupling I/O from parsing:** Scraping is slow and brittle; parsing is fast and deterministic. Saving card HTML to `data/` lets you iterate on CSS selectors or re-parse offline (`Parse Existing Data`) without hitting Naukri again.
- **Trade-off:** Extra local disk I/O during a scrape; mitigated by cleaning `data/` cleanly on fresh runs or via the UI/CLI cleanup option.

### How does cross-run "NEW vs. Seen" diffing stay stable across scrapes?
- `storage.extract_job_id` parses the numeric 6–16 digit Naukri job ID from listing URLs while ignoring query parameters (`?src=cluster`), falling back to a deterministic `sha1` hash of the canonical URL or `(title, company)` pair.
- `seen_jobs` uses a composite primary key `(job_id, query_slug)`, so searching `"data_analysis"` and `"python_developer"` tracks unseen history independently per search topic.

### How did you handle duplicate multi-city job postings without losing data?
- Companies frequently post identical roles across Noida, Pune, and Bengaluru with different URLs.
- `deduplicate_jobs` groups by normalized `(title, company)`, selects the highest-ranked canonical row by `(Rating, Reviews Count, has_disclosed_salary, description_length)`, merges distinct `Location` and `Skills` tokens, promotes any disclosed salary if the canonical row lacked one, and preserves the highest-priority tracker `Status` (`Offer > Interview > Applied > Saved > Rejected > New`) and `NEW` diff flag.

### Why weighted regex + alias normalization instead of heavy LLM/embedding matching?
- **Predictable, fast, zero-cost, offline-first:** `SKILL_ALIASES` normalizes variants (`JS` ↔ `JavaScript`, `Postgres` ↔ `PostgreSQL`, `ML` ↔ `Machine Learning`), while `_skill_pattern` uses custom lookaround boundaries (`(?<![A-Za-z0-9_+#.])...(?![A-Za-z0-9_+#])`) so `C++`, `.NET`, and `A/B Testing` match accurately without false positives on substrings (e.g., `Java` inside `JavaScript`, or single-letter `R`).
- **Performance fix:** Decorating `_skill_pattern` with `@lru_cache(maxsize=1024)` avoids recompiling ~140 regexes per job card during batch scoring.
- **Weighting:** Skills found in `Title` (`1.5×`), listed `Skills` (`1.2×`), and `Description` / full JD (`1.0×`) reflect real hiring signal priority and produce explainable `Matched Skills` vs. `Missing Skills`.

### How do you prevent Naukri URL redirects from stripping filters & rate-limit JD fetches?
- `build_search_url` builds lowercase paths (`/python-developer-jobs-in-bengaluru-2`) and omits `pageNo` / `-1` suffixes that trigger 301 redirects that strip `experience`, `wfhType`, and `jobAge`.
- `fetch_job_detail` enforces a `min_delay` rate limit between Selenium requests and caches responses in `cache/jd_<id>.json`, so subsequent UI reruns and re-scoring read from disk with zero network calls.

### How is the app tested without a live browser or Naukri network calls?
- **Unit & Integration tests (`tests/`):** Feed realistic fixture HTML into `parse_jobs` and `parse_job_detail_html`, inject a `FakeDriver` into `fetch_job_detail` to verify caching, monkeypatch `pypdf.PdfReader`, and run SQLite tests against `tmp_path` databases.
- **UI Logic Separation (`workspace_helpers.py`, `tests/test_app.py`):** Pure DataFrame normalization, token splitting, work-mode classification, and sample-dataset scoring live in `workspace_helpers.py` so they can be unit-tested in milliseconds without launching Streamlit or a browser.

---

## 4. Scaling & Future Improvements (If Asked "What Would You Change for Production?")

1. **Browser pooling / headless Playwright or API ingestion:** Reusing a single browser session across detail fetches instead of opening per-URL drivers, or replacing Selenium with an async worker queue if an official feed/API is available.
2. **PostgreSQL + full-text / vector search:** Moving from local SQLite (`naukri_tracker.db`) to PostgreSQL + `pgvector` for multi-user deployment and semantic JD matching alongside exact skill tags.
3. **Structured logging & retry backoff:** Replacing `time.sleep` retries with exponential backoff + jitter and structured telemetry on selector drift.
