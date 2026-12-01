"""Unit tests for storage.py (tracker, diffing, presets, blocklist, deduplication)."""
import pandas as pd

import storage


def test_extract_job_id_variants():
    url1 = "https://www.naukri.com/job-listings-data-analyst-thyrocare-bengaluru-1-to-3-years-100926013955"
    url2 = "https://www.naukri.com/job-listings-data-analyst-thyrocare-bengaluru-1-to-3-years-100926013955?src=cluster"
    assert storage.extract_job_id(url1) == "100926013955"
    assert storage.extract_job_id(url2) == "100926013955"

    # Non-Naukri fallback produces stable non-empty ID
    fb1 = storage.extract_job_id("", "Data Analyst", "Acme Corp")
    fb2 = storage.extract_job_id("", "Data Analyst", "Acme Corp")
    assert fb1 == fb2 and len(fb1) == 16


def test_application_tracker_crud_and_kpis(tmp_path):
    db_path = str(tmp_path / "tracker.db")
    storage.init_db(db_path)

    rec = storage.upsert_application(
        job_id="100926013955",
        title="Data Analyst",
        company="Thyrocare",
        link="https://www.naukri.com/job-listings-data-analyst-100926013955",
        status="Saved",
        notes="Strong Python match",
        follow_up="2026-12-10",
        db_path=db_path,
    )
    assert rec["status"] == "Saved"

    # Re-updating preserves job_id and updates status/notes
    storage.upsert_application(
        job_id="100926013955",
        title="Data Analyst",
        company="Thyrocare",
        link="https://www.naukri.com/job-listings-data-analyst-100926013955",
        status="Applied",
        notes="Applied via portal",
        follow_up="2026-12-15",
        db_path=db_path,
    )
    loaded = storage.get_application("100926013955", db_path=db_path)
    assert loaded is not None
    assert loaded["status"] == "Applied"
    assert loaded["notes"] == "Applied via portal"

    counts = storage.get_status_counts(db_path=db_path)
    assert counts["Applied"] == 1
    assert counts["Saved"] == 0

    df = storage.get_applications_df(db_path=db_path)
    assert len(df) == 1
    assert df.iloc[0]["company"] == "Thyrocare"

    storage.delete_application("100926013955", db_path=db_path)
    assert storage.get_application("100926013955", db_path=db_path) is None


def test_new_job_diff_detection(tmp_path):
    db_path = str(tmp_path / "diff.db")

    # First run for python_developer: all NEW
    diff1, seen1 = storage.record_seen_jobs(["101", "102"], "python_developer", db_path=db_path)
    assert diff1 == {"101": "NEW", "102": "NEW"}
    assert "101" in seen1

    # Second run for same query: 101 & 102 are Seen, 103 is NEW
    diff2, seen2 = storage.record_seen_jobs(["101", "102", "103"], "python_developer", db_path=db_path)
    assert diff2 == {"101": "Seen", "102": "Seen", "103": "NEW"}
    assert seen2["101"] == seen1["101"]

    # Different query maintains independent history
    diff_other, _ = storage.record_seen_jobs(["101"], "data_analyst", db_path=db_path)
    assert diff_other == {"101": "NEW"}


def test_presets_persistence(tmp_path):
    presets_path = str(tmp_path / "presets.json")
    storage.save_preset(
        "Remote Python >=3L",
        {"flt_work_mode": ["Remote"], "flt_min_salary": 3.0},
        set_default=True,
        auto_apply=True,
        path=presets_path,
    )
    loaded = storage.load_presets(presets_path)
    assert loaded["default_preset"] == "Remote Python >=3L"
    assert loaded["auto_apply"] is True
    assert loaded["presets"]["Remote Python >=3L"]["flt_min_salary"] == 3.0

    storage.delete_preset("Remote Python >=3L", path=presets_path)
    after_del = storage.load_presets(presets_path)
    assert after_del["presets"] == {}
    assert after_del["default_preset"] is None


def test_blocklist_and_exclusions(tmp_path):
    bl_path = str(tmp_path / "blocked_companies.json")
    storage.save_blocklist(["Spam Consultancy", "Fake Academy"], ["unpaid training"], path=bl_path)
    loaded = storage.load_blocklist(bl_path)
    assert loaded["companies"] == ["Fake Academy", "Spam Consultancy"]
    assert loaded["keywords"] == ["unpaid training"]

    df = pd.DataFrame([
        {"Title": "Python Developer", "Company": "Acme Tech", "Description": "Full time role", "Skills": "Python", "Salary": "8 Lacs PA"},
        {"Title": "Intern", "Company": "Spam Consultancy", "Description": "Join us", "Skills": "SQL", "Salary": "Unpaid"},
        {"Title": "Data Analyst", "Company": "XYZ Corp", "Description": "Unpaid training program", "Skills": "Excel", "Salary": "Unpaid"},
    ])
    filtered = storage.apply_exclusions(df, excluded_companies=loaded["companies"], blocked_keywords=loaded["keywords"])
    assert len(filtered) == 1
    assert filtered.iloc[0]["Company"] == "Acme Tech"


def test_smart_role_deduplication():
    df = pd.DataFrame([
        {
            "Title": "Data Analyst",
            "Company": "Forward Eye Technologies",
            "Rating": 4.2,
            "Reviews": "4 Reviews",
            "Reviews Count": 4.0,
            "Salary": "Not Disclosed",
            "Salary Min (Lacs)": None,
            "Salary Max (Lacs)": None,
            "Location": "Noida",
            "Skills": "SQL, Python",
            "Description": "Short desc",
            "Link": "https://www.naukri.com/job-11111111",
            "Diff": "Seen",
            "Status": "New",
        },
        {
            "Title": "Data  Analyst",
            "Company": "Forward Eye Technologies",
            "Rating": 4.9,
            "Reviews": "10 Reviews",
            "Reviews Count": 10.0,
            "Salary": "6-8 Lacs PA",
            "Salary Min (Lacs)": 6.0,
            "Salary Max (Lacs)": 8.0,
            "Location": "Pune, Noida",
            "Skills": "Python, Tableau",
            "Description": "Detailed role description",
            "Link": "https://www.naukri.com/job-22222222",
            "Diff": "NEW",
            "Status": "Saved",
        },
        {
            "Title": "ML Engineer",
            "Company": "Beta AI",
            "Rating": 4.0,
            "Reviews": "5 Reviews",
            "Reviews Count": 5.0,
            "Salary": "12 Lacs PA",
            "Salary Min (Lacs)": 12.0,
            "Salary Max (Lacs)": 12.0,
            "Location": "Bengaluru",
            "Skills": "Python, PyTorch",
            "Description": "ML role",
            "Link": "https://www.naukri.com/job-33333333",
            "Diff": "Seen",
            "Status": "New",
        },
    ])

    deduped = storage.deduplicate_jobs(df)
    assert len(deduped) == 2

    row0 = deduped[deduped["Company"] == "Forward Eye Technologies"].iloc[0]
    assert row0["Location"] == "Noida, Pune"
    assert row0["Skills"] == "SQL, Python, Tableau"
    assert row0["Rating"] == 4.9
    assert row0["Link"] == "https://www.naukri.com/job-22222222"
    assert row0["Salary Max (Lacs)"] == 8.0
    assert row0["Diff"] == "NEW"
    assert row0["Status"] == "Saved"
