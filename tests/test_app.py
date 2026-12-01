"""Integration tests verifying CSV workflow and module readiness."""
import ast
import io
import os

import pandas as pd

import engine
import matcher
import scraper
import storage
import workspace_helpers

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SAMPLE_CSV = """Title,Company,Rating,Reviews,Reviews Count,Experience,Salary,Salary Min (Lacs),Salary Max (Lacs),Location,Description,Skills,Last Updated,Link
Data Analyst,Forward Eye Technologies,4.9,4 Reviews,4.0,1-3 Yrs,Not Disclosed,,,Noida,SQL and Python analytics role,"Python, SQL, Tableau",Today,https://www.naukri.com/job-listings-data-analyst-forward-eye-noida-1-to-3-years-271126919400
Data Analyst,Forward Eye Technologies,4.9,4 Reviews,4.0,1-3 Yrs,Not Disclosed,,,Pune,SQL and Python analytics role,"Python, SQL, Power BI",Today,https://www.naukri.com/job-listings-data-analyst-forward-eye-pune-1-to-3-years-271126919567
Data Analyst Intern,Demo Institute,4.0,5 Reviews,5.0,0-1 Yrs,Unpaid,,,Delhi,Unpaid training program,"Excel",Today,https://www.naukri.com/job-listings-data-analyst-intern-demo-delhi-0-to-1-years-271126505839
"""


def test_all_python_files_parse_cleanly():
    for fname in ("app.py", "engine.py", "matcher.py", "storage.py", "scraper.py", "workspace_helpers.py"):
        path = os.path.join(ROOT_DIR, fname)
        with open(path, encoding="utf-8") as f:
            ast.parse(f.read(), filename=path)
    assert callable(scraper.main)


def test_csv_dedup_match_and_tracker_integration(tmp_path):
    df = pd.read_csv(io.StringIO(SAMPLE_CSV))
    assert len(df) == 3

    parsed_sal = df["Salary"].apply(engine.parse_salary)
    df["Salary Min (Lacs)"] = parsed_sal.apply(lambda x: x[0])
    df["Salary Max (Lacs)"] = parsed_sal.apply(lambda x: x[1])
    df["Job ID"] = [
        storage.extract_job_id(r.get("Link", ""), r.get("Title", ""), r.get("Company", ""))
        for _, r in df.iterrows()
    ]

    # Deduplication merges multi-city Noida + Pune duplicate into 1 row
    deduped = storage.deduplicate_jobs(df)
    assert len(deduped) == 2

    # Exclude unpaid listings via keyword blocklist
    filtered = storage.apply_exclusions(deduped, blocked_keywords=["Unpaid"])
    assert len(filtered) == 1

    # Score against target skills with aliases
    scored = matcher.score_jobs_df(filtered, matcher.parse_skill_list("Python, SQL, ML, PowerBI"))
    assert "Match %" in scored.columns
    assert scored["Match %"].max() > 0

    # Persist diff & application tracking in temp SQLite
    db_path = str(tmp_path / "integration.db")
    diff_map, _ = storage.record_seen_jobs(scored["Job ID"].tolist(), "data_analysis", db_path=db_path)
    assert all(v == "NEW" for v in diff_map.values())

    first = scored.iloc[0]
    storage.upsert_application(
        job_id=first["Job ID"],
        title=first["Title"],
        company=first["Company"],
        link=first["Link"],
        status="Saved",
        notes="Top match",
        db_path=db_path,
    )
    assert storage.get_status_counts(db_path=db_path)["Saved"] == 1


def test_sample_csv_loads_and_scores_cleanly():
    sample_path = os.path.join(ROOT_DIR, "sample_data", "sample_jobs.csv")
    assert os.path.exists(sample_path)
    df = pd.read_csv(sample_path)
    assert len(df) == 12

    df["Job ID"] = [
        storage.extract_job_id(r.get("Link", ""), r.get("Title", ""), r.get("Company", ""))
        for _, r in df.iterrows()
    ]
    deduped = storage.deduplicate_jobs(df)
    assert len(deduped) == 11  # Forward Eye Noida + Pune merged

    filtered = storage.apply_exclusions(deduped, blocked_keywords=["Unpaid"])
    assert len(filtered) == 10

    scored = matcher.score_jobs_df(filtered, ["Python", "SQL", "Power BI"])
    assert scored["Match %"].max() > 0


def test_workspace_helpers_normalization_and_filters():
    df = workspace_helpers.load_sample_dataframe()
    assert len(df) == 12
    assert "Job ID" in df.columns
    assert df["Job ID"].str.len().gt(0).all()

    modes = [workspace_helpers.infer_work_mode(r) for _, r in df.iterrows()]
    assert "Remote" in modes and "Hybrid" in modes and "On-site" in modes

    skills = workspace_helpers.split_token_options(df["Skills"])
    assert "Python" in skills and "Power BI" in skills
    assert "N/A" not in workspace_helpers.safe_filter_options(pd.Series(["N/A", "Bengaluru", "Pune"]))
    assert workspace_helpers.format_status_badge("Interview") == "💬 Interview"
