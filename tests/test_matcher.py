"""Unit tests for matcher.py (alias normalization, resume parsing, match scoring)."""
from types import SimpleNamespace

import pandas as pd
import pytest

import matcher


def test_alias_normalization():
    assert matcher.normalize_skill("JS") == "JavaScript"
    assert matcher.normalize_skill("javascript") == "JavaScript"
    assert matcher.normalize_skill("ML") == "Machine Learning"
    assert matcher.normalize_skill("machine learning") == "Machine Learning"
    assert matcher.normalize_skill("Postgres") == "PostgreSQL"
    assert matcher.normalize_skill("postgresql") == "PostgreSQL"
    assert matcher.normalize_skill("PowerBI") == "Power BI"


def test_parse_skill_list_deduplicates_aliases():
    parsed = matcher.parse_skill_list("JS, JavaScript, ML, Machine Learning, Postgres, C++")
    assert parsed == ["JavaScript", "Machine Learning", "PostgreSQL", "C++"]


def test_extract_text_from_resume_txt_and_pdf(monkeypatch):
    txt = matcher.extract_text_from_resume(b"Skills: Python, Postgres, ML, Power BI", "resume.txt")
    assert "Postgres" in txt
    skills = matcher.extract_skills_from_text(txt)
    assert set(["Python", "PostgreSQL", "Machine Learning", "Power BI"]).issubset(set(skills))

    # Mock pypdf.PdfReader for PDF parsing
    def fake_reader(_buf):
        return SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: "Experienced in JS and React")])

    monkeypatch.setattr(matcher, "pypdf", SimpleNamespace(PdfReader=fake_reader))
    pdf_txt = matcher.extract_text_from_resume(b"%PDF-1.4 fake", "cv.pdf")
    assert "Experienced in JS and React" in pdf_txt
    pdf_skills = matcher.extract_skills_from_text(pdf_txt)
    assert "JavaScript" in pdf_skills and "React" in pdf_skills

    # Missing pypdf raises helpful ImportError
    monkeypatch.setattr(matcher, "pypdf", None)
    with pytest.raises(ImportError, match="pypdf"):
        matcher.extract_text_from_resume(b"%PDF-1.4", "cv.pdf")


def test_score_job_and_dataframe_with_full_jd():
    row = {
        "Job ID": "999000111",
        "Title": "Python & ML Engineer",
        "Skills": "Python, SQL, Docker",
        "Description": "Build data pipelines using Postgres.",
    }
    user_skills = ["Python", "ML", "PostgreSQL"]

    res = matcher.score_job(row, user_skills=user_skills)
    assert "Python" in res["matched_skills"]
    assert "Machine Learning" in res["matched_skills"]
    assert "PostgreSQL" in res["matched_skills"]
    assert "SQL" in res["missing_skills"]
    assert "Docker" in res["missing_skills"]
    assert 0 < res["match_pct"] < 100

    # Full JD introduces Kubernetes which candidate lacks -> lowers match % and adds to missing
    df = pd.DataFrame([row])
    jd_cache = {
        "999000111": {
            "full_description": "Must have Kubernetes and Airflow experience.",
            "skills": ["Kubernetes", "Airflow"],
            "eligibility": "B.Tech",
        }
    }
    scored = matcher.score_jobs_df(df, user_skills=user_skills, jd_cache=jd_cache)
    assert scored.iloc[0]["Match %"] < res["match_pct"]
    assert "Kubernetes" in scored.iloc[0]["Missing Skills"]
    assert "Airflow" in scored.iloc[0]["Missing Skills"]


def test_skill_pattern_is_cached():
    matcher._skill_pattern.cache_clear()
    matcher.extract_skills_from_text("Python, SQL, Power BI")
    matcher.extract_skills_from_text("Python, PostgreSQL, Docker")
    info = matcher._skill_pattern.cache_info()
    assert info.hits > 0
