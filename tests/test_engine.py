"""Unit and integration tests for engine.py (parsing, URL builder, JD caching, pipeline)."""
import json
import urllib.parse

import engine
import matcher
import storage

SAMPLE_CARD_HTML = """
<div class="cust-job-tuple layout-wrapper lay-2 sjw__tuple">
  <a class="title" href="https://www.naukri.com/job-listings-python-developer-acme-bengaluru-2-to-5-years-123456789012">Python Developer</a>
  <a class="comp-name">Acme Tech</a>
  <span class="main-2">4.3</span>
  <a class="review">120 Reviews</a>
  <span class="expwdth">2-5 Yrs</span>
  <span class="sal"><span title="8-12 Lacs PA">8-12 Lacs PA</span></span>
  <span class="locWdth">Bengaluru</span>
  <span class="job-desc">Build APIs using Python, FastAPI and PostgreSQL.</span>
  <ul class="tags-gt"><li>Python</li><li>FastAPI</li><li>PostgreSQL</li></ul>
  <span class="job-post-day">1 day ago</span>
</div>
<div class="srp-jobtuple-wrapper">
  <a class="title" href="https://www.naukri.com/job-listings-python-intern-beta-labs-pune-0-to-1-years-987654321098">Python Intern</a>
  <span class="comp-name">Beta Labs</span>
  <span class="exp">0-1 Yrs</span>
  <span class="sal">15,000/month</span>
  <span class="loc">Remote - Pune</span>
  <div class="job-desc">Learn Python and SQL.</div>
  <li class="tag-li">Python</li><li class="tag-li">SQL</li>
  <span class="fleft postedDate">Today</span>
</div>
"""

SAMPLE_DETAIL_HTML = """
<html><body>
  <div class="styles_JDC__dang-inner-html__h0K4t">
    We are looking for a backend engineer proficient in Python, FastAPI, Docker, and Kubernetes.
  </div>
  <div class="styles_key-skill__GIPn_">
    <a>Python</a><a>FastAPI</a><a>Docker</a><a>Kubernetes</a>
  </div>
  <div class="styles_education__KXFkO">
    <div class="styles_details__Y424J">UG: B.Tech/B.E. in Computer Science</div>
  </div>
</body></html>
"""


def test_parse_salary_and_reviews():
    assert engine.parse_salary("7-9 Lacs PA") == (7.0, 9.0)
    assert engine.parse_salary("10,000/month") == (1.2, 1.2)
    assert engine.parse_salary("50,000-3 Lacs PA") == (0.5, 3.0)
    assert engine.parse_salary("1.5 Cr PA") == (150.0, 150.0)
    assert engine.parse_salary("Not Disclosed") == (None, None)
    assert engine.parse_salary("Unpaid") == (None, None)
    assert engine.parse_reviews_count("1,339 Reviews") == 1339


def test_build_search_url_params():
    url_p1 = engine.build_search_url(
        "Python Developer",
        page=1,
        experience=3,
        wfh_type="Remote + Hybrid",
        city="Bengaluru",
        job_age="Last 7 days",
    )
    parsed1 = urllib.parse.urlparse(url_p1)
    qs1 = urllib.parse.parse_qs(parsed1.query)
    assert parsed1.path == "/python-developer-jobs-in-bengaluru"
    assert qs1["k"] == ["python developer"]
    assert "pageNo" not in qs1
    assert qs1["experience"] == ["3"]
    assert qs1["wfhType"] == ["2", "3"]
    assert qs1["jobAge"] == ["7"]

    url_p2 = engine.build_search_url("Data Analysis", page=2, wfh_type="Remote / WFH")
    parsed2 = urllib.parse.urlparse(url_p2)
    qs2 = urllib.parse.parse_qs(parsed2.query)
    assert parsed2.path == "/data-analysis-jobs-2"
    assert qs2["wfhType"] == ["2"]
    assert "pageNo" not in qs2


def test_parse_jobs_from_html_dir(tmp_path):
    html_file = tmp_path / "python_0.html"
    html_file.write_text(SAMPLE_CARD_HTML, encoding="utf-8")

    df = engine.parse_jobs(data_dir=str(tmp_path))
    assert len(df) == 2
    assert df.iloc[0]["Title"] == "Python Developer"
    assert df.iloc[0]["Salary Min (Lacs)"] == 8.0
    assert df.iloc[1]["Salary Min (Lacs)"] == 1.8
    assert df.iloc[1]["Rating"] != df.iloc[1]["Rating"] or df.iloc[1]["Rating"] is None


def test_fetch_job_detail_caches_and_rate_limits(tmp_path):
    cache_dir = str(tmp_path / "cache")
    url = "https://www.naukri.com/job-listings-python-developer-acme-bengaluru-2-to-5-years-123456789012"

    class FakeDriver:
        def __init__(self):
            self.calls = 0
            self.page_source = SAMPLE_DETAIL_HTML

        def get(self, target_url):
            self.calls += 1
            self.last_url = target_url

        def find_element(self, *args, **kwargs):
            return True

        def find_elements(self, *args, **kwargs):
            return [True]

    fake_driver = FakeDriver()

    # First fetch hits driver and writes cache/jd_123456789012.json
    first = engine.fetch_job_detail(url, cache_dir=cache_dir, min_delay=0.0, driver=fake_driver)
    assert first["cached"] is False
    assert first["job_id"] == "123456789012"
    assert "Kubernetes" in first["skills"]
    assert "B.Tech" in first["eligibility"]
    assert fake_driver.calls == 1

    cache_file = tmp_path / "cache" / "jd_123456789012.json"
    assert cache_file.exists()
    assert json.loads(cache_file.read_text(encoding="utf-8"))["job_id"] == "123456789012"

    # Second fetch hits cache and does NOT call driver
    second = engine.fetch_job_detail(url, cache_dir=cache_dir, min_delay=0.0, driver=fake_driver)
    assert second["cached"] is True
    assert fake_driver.calls == 1

    loaded = engine.load_cached_job_details(cache_dir=cache_dir)
    assert "123456789012" in loaded


def test_parse_job_detail_preserves_repeated_label_in_value():
    html = """
    <div class="other-details">
      <div><label>Role:</label><span>Backend Role Developer</span></div>
      <div><label>Department:</label><span>Data & Analytics Department</span></div>
    </div>
    """
    parsed = engine.parse_job_detail_html(html, url="https://www.naukri.com/job-12345678")
    assert parsed["details"]["Role"] == "Backend Role Developer"
    assert parsed["details"]["Department"] == "Data & Analytics Department"


def test_chrome_driver_error_is_descriptive(monkeypatch):
    def _fail_chrome(*args, **kwargs):
        raise OSError("chrome binary not found")

    monkeypatch.setattr(engine.webdriver, "Chrome", _fail_chrome)
    try:
        engine._create_chrome_driver(headless=True)
        raise AssertionError("Expected RuntimeError")
    except RuntimeError as exc:
        assert "Chrome WebDriver" in str(exc)


def test_end_to_end_pipeline_integration(tmp_path):
    """Integration: HTML -> parse_jobs -> dedup -> diff -> tracker -> skill match."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "jobs_0.html").write_text(SAMPLE_CARD_HTML, encoding="utf-8")

    db_path = str(tmp_path / "tracker.db")
    df = engine.parse_jobs(data_dir=str(data_dir))
    df["Job ID"] = [storage.extract_job_id(r["Link"], r["Title"], r["Company"]) for _, r in df.iterrows()]

    diff_map, _ = storage.record_seen_jobs(df["Job ID"].tolist(), "python_developer", db_path=db_path)
    df["Diff"] = df["Job ID"].map(diff_map)
    assert all(df["Diff"] == "NEW")

    storage.upsert_application(
        job_id="123456789012",
        title="Python Developer",
        company="Acme Tech",
        link=df.iloc[0]["Link"],
        status="Applied",
        notes="Submitted resume",
        db_path=db_path,
    )
    tracker = storage.load_tracker_map(db_path=db_path)
    df["Status"] = [tracker.get(j, {}).get("status", "New") for j in df["Job ID"]]

    deduped = storage.deduplicate_jobs(df)
    scored = matcher.score_jobs_df(deduped, ["Python", "FastAPI", "Postgres"])
    top = scored[scored["Job ID"] == "123456789012"].iloc[0]
    assert top["Status"] == "Applied"
    assert top["Match %"] == 100.0
