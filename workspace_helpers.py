"""Pure data-normalization and UI helper functions for app.py."""
from __future__ import annotations

import os

import pandas as pd

from engine import _abs, parse_reviews_count, parse_salary
from storage import extract_job_id


def safe_filter_options(series: pd.Series) -> list[str]:
    """Get sorted unique values, excluding None and N/A."""
    vals = series.dropna().unique().tolist()
    cleaned = [str(v).strip() for v in vals if v and str(v).strip() not in ("N/A", "None", "nan", "")]
    return sorted(set(cleaned))


def split_token_options(series: pd.Series) -> list[str]:
    """Extract sorted unique comma-separated tokens (e.g. multi-city locations or skills)."""
    tokens: set[str] = set()
    for val in series.dropna():
        for part in str(val).split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in ("N/A", "None", "nan"):
                tokens.add(cleaned)
    return sorted(tokens)


def normalize_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Ensure Job ID, Rating, Reviews Count, and Salary Lacs columns are cleanly parsed."""
    if df.empty:
        return df
    out = df.copy()
    if "Rating" in out.columns:
        out["Rating"] = pd.to_numeric(out["Rating"], errors="coerce")
    if "Reviews" in out.columns and "Reviews Count" not in out.columns:
        out["Reviews Count"] = out["Reviews"].apply(parse_reviews_count)
    if "Salary" in out.columns:
        parsed = out["Salary"].apply(parse_salary)
        out["Salary Min (Lacs)"] = parsed.apply(lambda x: x[0])
        out["Salary Max (Lacs)"] = parsed.apply(lambda x: x[1])
    out["Job ID"] = [
        extract_job_id(row.get("Link", ""), row.get("Title", ""), row.get("Company", ""))
        for _, row in out.iterrows()
    ]
    return out


def load_sample_dataframe(sample_path: str | None = None) -> pd.DataFrame:
    """Load bundled sample jobs CSV for zero-setup demoing."""
    target = sample_path or _abs(os.path.join("sample_data", "sample_jobs.csv"))
    return normalize_dataframe(pd.read_csv(target))


def infer_work_mode(row: dict | pd.Series) -> str:
    """Classify a listing as Remote, Hybrid, or On-site from Location and Title."""
    text = f"{row.get('Location', '')} {row.get('Title', '')}".lower()
    if "remote" in text or "work from home" in text or "wfh" in text:
        return "Remote"
    if "hybrid" in text:
        return "Hybrid"
    return "On-site"


def format_status_badge(status: str) -> str:
    """Return a status label prefixed with a readable status icon."""
    icons = {
        "New": "⚪ New",
        "Saved": "🔖 Saved",
        "Applied": "✅ Applied",
        "Interview": "💬 Interview",
        "Offer": "🎉 Offer",
        "Rejected": "❌ Rejected",
    }
    return icons.get(status, status)
