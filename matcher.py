"""Resume parsing, skill alias normalization, and job match scoring."""
from __future__ import annotations

import io
import re
from functools import lru_cache

import pandas as pd

try:
    import pypdf  # type: ignore
except ImportError:  # pragma: no cover - optional dependency
    pypdf = None

# Canonical alias map (all keys lowercase)
SKILL_ALIASES: dict[str, str] = {
    "js": "JavaScript",
    "javascript": "JavaScript",
    "ecmascript": "JavaScript",
    "ts": "TypeScript",
    "typescript": "TypeScript",
    "py": "Python",
    "python": "Python",
    "python3": "Python",
    "ml": "Machine Learning",
    "machine learning": "Machine Learning",
    "dl": "Deep Learning",
    "deep learning": "Deep Learning",
    "ai": "Artificial Intelligence",
    "artificial intelligence": "Artificial Intelligence",
    "genai": "Generative AI",
    "gen ai": "Generative AI",
    "generative ai": "Generative AI",
    "llm": "LLM",
    "llms": "LLM",
    "large language model": "LLM",
    "large language models": "LLM",
    "nlp": "NLP",
    "natural language processing": "NLP",
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "psql": "PostgreSQL",
    "mysql": "MySQL",
    "mssql": "SQL Server",
    "sql server": "SQL Server",
    "ms sql": "SQL Server",
    "sqlite": "SQLite",
    "sql": "SQL",
    "nosql": "NoSQL",
    "mongodb": "MongoDB",
    "mongo": "MongoDB",
    "powerbi": "Power BI",
    "power bi": "Power BI",
    "ms power bi": "Power BI",
    "bi": "Business Intelligence",
    "business intelligence": "Business Intelligence",
    "tableau": "Tableau",
    "looker": "Looker",
    "excel": "Excel",
    "ms excel": "Excel",
    "microsoft excel": "Excel",
    "advanced excel": "Excel",
    "vba": "VBA",
    "pandas": "Pandas",
    "numpy": "NumPy",
    "scipy": "SciPy",
    "sklearn": "Scikit-learn",
    "scikit learn": "Scikit-learn",
    "scikit-learn": "Scikit-learn",
    "tf": "TensorFlow",
    "tensorflow": "TensorFlow",
    "pytorch": "PyTorch",
    "torch": "PyTorch",
    "keras": "Keras",
    "matplotlib": "Matplotlib",
    "seaborn": "Seaborn",
    "plotly": "Plotly",
    "streamlit": "Streamlit",
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "react": "React",
    "reactjs": "React",
    "react.js": "React",
    "node": "Node.js",
    "nodejs": "Node.js",
    "node.js": "Node.js",
    "next": "Next.js",
    "nextjs": "Next.js",
    "next.js": "Next.js",
    "html": "HTML",
    "html5": "HTML",
    "css": "CSS",
    "css3": "CSS",
    "java": "Java",
    "c++": "C++",
    "cpp": "C++",
    "c#": "C#",
    "csharp": "C#",
    ".net": ".NET",
    "dotnet": ".NET",
    "golang": "Go",
    "rust": "Rust",
    "r": "R",
    "sas": "SAS",
    "spss": "SPSS",
    "spark": "Spark",
    "apache spark": "Spark",
    "pyspark": "PySpark",
    "hadoop": "Hadoop",
    "hive": "Hive",
    "kafka": "Kafka",
    "airflow": "Airflow",
    "apache airflow": "Airflow",
    "dbt": "dbt",
    "snowflake": "Snowflake",
    "snowflake db": "Snowflake",
    "bigquery": "BigQuery",
    "redshift": "Redshift",
    "databricks": "Databricks",
    "data bricks": "Databricks",
    "alteryx": "Alteryx",
    "teradata": "Teradata",
    "etl": "ETL",
    "elt": "ELT",
    "data warehousing": "Data Warehousing",
    "data warehouse": "Data Warehousing",
    "data visualization": "Data Visualization",
    "data visualisation": "Data Visualization",
    "data analysis": "Data Analysis",
    "data analytics": "Data Analytics",
    "data science": "Data Science",
    "data engineering": "Data Engineering",
    "data modeling": "Data Modeling",
    "data governance": "Data Governance",
    "predictive modeling": "Predictive Modeling",
    "predictive analytics": "Predictive Analytics",
    "statistics": "Statistics",
    "statistical modeling": "Statistical Modeling",
    "regression": "Regression",
    "a/b testing": "A/B Testing",
    "ab testing": "A/B Testing",
    "dashboards": "Dashboards",
    "dashboard": "Dashboards",
    "reporting": "Reporting",
    "aws": "AWS",
    "amazon web services": "AWS",
    "gcp": "GCP",
    "google cloud": "GCP",
    "google cloud platform": "GCP",
    "azure": "Azure",
    "microsoft azure": "Azure",
    "docker": "Docker",
    "k8s": "Kubernetes",
    "kubernetes": "Kubernetes",
    "git": "Git",
    "github": "GitHub",
    "ci/cd": "CI/CD",
    "cicd": "CI/CD",
    "linux": "Linux",
    "rest api": "REST API",
    "restful api": "REST API",
    "graphql": "GraphQL",
    "selenium": "Selenium",
    "beautifulsoup": "BeautifulSoup",
    "bs4": "BeautifulSoup",
    "rag": "RAG",
    "langchain": "LangChain",
    "sap": "SAP",
    "jira": "Jira",
    "agile": "Agile",
}

_GENERIC_SKIP_TOKENS = {"n/a", "none", "nan", ""}


def normalize_skill(skill: str) -> str:
    """Normalize a skill string using canonical alias mapping."""
    cleaned = re.sub(r"\s+", " ", str(skill or "").strip())
    if not cleaned:
        return ""
    low = cleaned.lower()
    if low in _GENERIC_SKIP_TOKENS:
        return ""
    if low in SKILL_ALIASES:
        return SKILL_ALIASES[low]
    # Also try stripping dots/hyphens/extra spaces for loose alias matches (e.g. 'Power-BI')
    compact = re.sub(r"[-_]+", " ", low).strip()
    if compact in SKILL_ALIASES:
        return SKILL_ALIASES[compact]
    return cleaned


@lru_cache(maxsize=1024)
def _skill_pattern(term: str) -> re.Pattern:
    """Build and cache a boundary-safe regex matching a skill phrase (supports C++, .NET, A/B Testing)."""
    escaped = re.escape(term.strip())
    return re.compile(rf"(?<![A-Za-z0-9_+#.]){escaped}(?![A-Za-z0-9_+#])", re.IGNORECASE)


def extract_text_from_resume(file_bytes: bytes, filename: str) -> str:
    """Extract plain text from an uploaded .txt or .pdf resume."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in (filename or "") else "txt"
    if ext == "pdf":
        if pypdf is None:
            raise ImportError("PDF resume parsing requires 'pypdf'. Install with: pip install pypdf")
        reader = pypdf.PdfReader(io.BytesIO(file_bytes))
        pages_text = [page.extract_text() or "" for page in reader.pages]
        return "\n".join(pages_text).strip()

    for encoding in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return file_bytes.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
    return file_bytes.decode("utf-8", errors="ignore").strip()


def parse_skill_list(raw_text: str) -> list[str]:
    """Parse comma/newline/pipe-separated target skills and deduplicate after alias normalization."""
    if not raw_text:
        return []
    tokens = re.split(r"[,;\n|]+", str(raw_text))
    seen: dict[str, str] = {}
    for tok in tokens:
        cleaned = tok.strip(" \t\r\n•-*")
        norm = normalize_skill(cleaned)
        if norm and norm.lower() not in seen:
            seen[norm.lower()] = norm
    return list(seen.values())


def extract_skills_from_text(text: str, extra_vocab: list[str] | set[str] | None = None) -> list[str]:
    """Extract normalized skills appearing in free-form text (resume, title, or JD)."""
    if not text or str(text).strip() in ("N/A", "None", "nan"):
        return []
    haystack = str(text)
    found: dict[str, str] = {}

    # Check all known aliases & canonical names
    candidates: dict[str, str] = dict(SKILL_ALIASES)
    if extra_vocab:
        for item in extra_vocab:
            norm = normalize_skill(item)
            if norm and len(norm) >= 2:
                candidates.setdefault(item.strip().lower(), norm)
                candidates.setdefault(norm.lower(), norm)

    for raw_term, canonical in candidates.items():
        if len(raw_term) == 1:
            if raw_term == "r" and re.search(r"(?<![A-Za-z0-9_+#.])R(?![A-Za-z0-9_+#.&])", haystack):
                found.setdefault(canonical.lower(), canonical)
            continue
        if _skill_pattern(raw_term).search(haystack):
            found.setdefault(canonical.lower(), canonical)

    return list(found.values())


def combine_user_skills(
    target_skills_text: str = "",
    resume_text: str = "",
    extra_vocab: list[str] | set[str] | None = None,
) -> list[str]:
    """Combine pasted target skills and skills extracted from resume text."""
    combined: dict[str, str] = {}
    for skill in parse_skill_list(target_skills_text):
        combined.setdefault(skill.lower(), skill)
    for skill in extract_skills_from_text(resume_text, extra_vocab=extra_vocab):
        combined.setdefault(skill.lower(), skill)
    return list(combined.values())


def _parse_listed_skills(skills_str: str) -> list[str]:
    if not skills_str or str(skills_str).strip() in ("N/A", "None", "nan"):
        return []
    out: dict[str, str] = {}
    for part in str(skills_str).split(","):
        norm = normalize_skill(part)
        if norm:
            out.setdefault(norm.lower(), norm)
    return list(out.values())


def score_job(
    row: dict | pd.Series,
    user_skills: list[str] | set[str],
    full_jd_text: str = "",
    extra_vocab: list[str] | set[str] | None = None,
) -> dict:
    """
    Score a single job row against user_skills using Title, Skills, Description,
    and optional Full JD text. Returns match_pct (0-100), matched_skills, missing_skills.
    """
    user_map: dict[str, str] = {}
    for s in user_skills:
        norm = normalize_skill(s)
        if norm:
            user_map.setdefault(norm.lower(), norm)

    if not user_map:
        return {"match_pct": 0.0, "matched_skills": [], "missing_skills": [], "job_skills": []}

    vocab = set(user_map.values())
    if extra_vocab:
        vocab.update(extra_vocab)

    title_text = str(row.get("Title", "") or "")
    skills_text = str(row.get("Skills", "") or "")
    desc_text = str(row.get("Description", "") or "")
    combined_desc = f"{desc_text}\n{full_jd_text}".strip()

    title_skills = {s.lower(): s for s in extract_skills_from_text(title_text, extra_vocab=vocab)}
    listed_skills = {s.lower(): s for s in _parse_listed_skills(skills_text)}
    desc_skills = {s.lower(): s for s in extract_skills_from_text(combined_desc, extra_vocab=vocab)}

    # Assign requirement weight per detected skill (max across sources)
    weights: dict[str, tuple[str, float]] = {}
    for src_dict, weight in ((desc_skills, 1.0), (listed_skills, 1.2), (title_skills, 1.5)):
        for key, label in src_dict.items():
            prev_label, prev_w = weights.get(key, (label, 0.0))
            weights[key] = (prev_label if prev_w >= weight else label, max(prev_w, weight))

    if not weights:
        return {"match_pct": 0.0, "matched_skills": [], "missing_skills": [], "job_skills": []}

    matched = sorted([label for k, (label, _) in weights.items() if k in user_map], key=str.lower)
    missing = sorted([label for k, (label, _) in weights.items() if k not in user_map], key=str.lower)

    total_weight = sum(w for _, w in weights.values())
    matched_weight = sum(w for k, (_, w) in weights.items() if k in user_map)
    match_pct = round(100.0 * matched_weight / total_weight, 1) if total_weight > 0 else 0.0

    return {
        "match_pct": match_pct,
        "matched_skills": matched,
        "missing_skills": missing,
        "job_skills": sorted([label for _, (label, _) in weights.items()], key=str.lower),
    }


def score_jobs_df(
    df: pd.DataFrame,
    user_skills: list[str] | set[str],
    jd_cache: dict[str, dict] | None = None,
) -> pd.DataFrame:
    """Add Match %, Matched Skills, and Missing Skills columns to a DataFrame."""
    out = df.copy()
    if out.empty or not user_skills:
        out["Match %"] = 0.0 if not out.empty else pd.Series(dtype=float)
        out["Matched Skills"] = "" if not out.empty else pd.Series(dtype=str)
        out["Missing Skills"] = "" if not out.empty else pd.Series(dtype=str)
        return out

    # Collect dataset skill vocabulary so niche skills on resumes/JDs align cleanly
    vocab: set[str] = set()
    if "Skills" in out.columns:
        for val in out["Skills"].dropna():
            for s in str(val).split(","):
                norm = normalize_skill(s)
                if norm:
                    vocab.add(norm)

    jd_cache = jd_cache or {}
    pcts: list[float] = []
    matched_col: list[str] = []
    missing_col: list[str] = []

    for _, row in out.iterrows():
        job_id = str(row.get("Job ID", "") or "")
        cached = jd_cache.get(job_id, {})
        jd_parts = [
            str(cached.get("full_description", "") or ""),
            ", ".join(cached.get("skills", []) or []),
            str(cached.get("eligibility", "") or ""),
        ]
        full_jd_text = "\n".join(p for p in jd_parts if p.strip())

        res = score_job(row, user_skills=user_skills, full_jd_text=full_jd_text, extra_vocab=vocab)
        pcts.append(res["match_pct"])
        matched_col.append(", ".join(res["matched_skills"]))
        missing_col.append(", ".join(res["missing_skills"]))

    out["Match %"] = pcts
    out["Matched Skills"] = matched_col
    out["Missing Skills"] = missing_col
    return out
