"""Naukri Job Scraper — Core Engine (importable module)"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import urllib.parse
from datetime import datetime

import pandas as pd
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from storage import extract_job_id

# Resolve paths relative to this script, not CWD
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CACHE_DIR = os.path.join(BASE_DIR, "cache")

WFH_TYPE_OPTIONS: dict[str, list[str] | None] = {
    "Any": None,
    "Work from Office": ["0"],
    "Remote / WFH": ["2"],
    "Hybrid": ["3"],
    "Remote + Hybrid": ["2", "3"],
}

JOB_AGE_OPTIONS: dict[str, int | None] = {
    "Any": None,
    "Last 1 day": 1,
    "Last 3 days": 3,
    "Last 7 days": 7,
    "Last 15 days": 15,
    "Last 30 days": 30,
}

_last_detail_fetch_ts: float = 0.0


def _abs(path):
    """Return absolute path relative to project root."""
    return os.path.join(BASE_DIR, path)


def sanitize_slug(query):
    """Convert a search query into a filesystem-safe lowercase slug."""
    slug = re.sub(r"[^a-z0-9]+", "_", (query or "").strip().lower()).strip("_")
    return slug or "jobs"


def _url_slug(query):
    """Convert a search query into a canonical lowercase hyphenated URL slug."""
    slug = re.sub(r"[^a-z0-9]+", "-", (query or "").strip().lower()).strip("-")
    return slug or "jobs"


def build_search_url(
    query: str,
    page: int = 1,
    experience: int | str | None = None,
    wfh_type: str | None = None,
    city: str | None = None,
    job_age: int | str | None = None,
) -> str:
    """
    Build a canonical lowercase Naukri search URL with pre-scrape filters.
    Uses lowercase paths and omits pageNo/-1 so Naukri does not 301-redirect
    and strip experience/wfhType/jobAge query parameters.
    """
    clean_query = (query or "").strip()
    url_slug = _url_slug(clean_query)

    path = f"{url_slug}-jobs"
    if city and str(city).strip():
        primary_city = str(city).split(",")[0].strip()
        if primary_city:
            city_slug = _url_slug(primary_city)
            path = f"{path}-in-{city_slug}"
    if page > 1:
        path = f"{path}-{page}"

    params: list[tuple[str, str]] = [("k", clean_query.lower())]

    if experience is not None and str(experience).strip() not in ("", "Any", "None"):
        params.append(("experience", str(experience).strip()))

    if wfh_type is not None and str(wfh_type).strip() not in ("", "Any", "None"):
        raw_wfh = str(wfh_type).strip()
        mapped_wfh = WFH_TYPE_OPTIONS.get(raw_wfh)
        if mapped_wfh is None and raw_wfh not in WFH_TYPE_OPTIONS:
            mapped_wfh = [p.strip() for p in raw_wfh.split(",") if p.strip()]
        if mapped_wfh:
            for code in mapped_wfh:
                params.append(("wfhType", str(code)))

    if job_age is not None and str(job_age).strip() not in ("", "Any", "None"):
        mapped_age = JOB_AGE_OPTIONS.get(str(job_age).strip(), job_age)
        if mapped_age is not None:
            params.append(("jobAge", str(mapped_age)))

    query_str = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    return f"https://www.naukri.com/{path}?{query_str}"


def _create_chrome_driver(headless: bool = False):
    """Create a configured Chrome WebDriver instance."""
    options = webdriver.ChromeOptions()
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    if headless:
        options.add_argument("--headless=new")
        options.add_argument("--window-size=1920,1080")
        options.add_argument(
            "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    try:
        return webdriver.Chrome(options=options)
    except Exception as exc:
        raise RuntimeError(
            "Could not launch Chrome WebDriver. Ensure Google Chrome is installed "
            "or try disabling Headless mode."
        ) from exc


def scrape_html(
    query,
    pages=5,
    data_dir=None,
    headless=False,
    experience=None,
    wfh_type=None,
    city=None,
    job_age=None,
):
    """Scrape job cards from Naukri and save as HTML files. Returns (file_count, logs)."""
    if data_dir is None:
        data_dir = _abs("data")

    if os.path.exists(data_dir):
        shutil.rmtree(data_dir)
    os.makedirs(data_dir, exist_ok=True)

    driver = _create_chrome_driver(headless=headless)
    file_count = 0
    logs = []
    file_slug = sanitize_slug(query)
    card_selector = ".cust-job-tuple.layout-wrapper.lay-2.sjw__tuple, div.srp-jobtuple-wrapper"

    seen_page_sigs: set[tuple[str, ...]] = set()

    try:
        for page in range(1, pages + 1):
            url = build_search_url(
                query,
                page=page,
                experience=experience,
                wfh_type=wfh_type,
                city=city,
                job_age=job_age,
            )
            logs.append(f"[{page}/{pages}] {url}")

            for attempt in range(3):
                try:
                    driver.get(url)
                    WebDriverWait(driver, 10).until(
                        EC.presence_of_all_elements_located((By.CSS_SELECTOR, card_selector))
                    )
                    break
                except Exception:
                    if attempt == 2:
                        logs.append(f"  ⚠️ Page {page}: Failed after 3 retries")
                    time.sleep(2)
            else:
                continue

            products = driver.find_elements(By.CSS_SELECTOR, card_selector)
            sig = tuple(
                a.get_attribute("href") or ""
                for a in driver.find_elements(By.CSS_SELECTOR, "a.title")[:3]
            )
            if page > 1 and sig and sig in seen_page_sigs:
                logs.append(f"  ℹ️ Page {page} repeated earlier results — stopping early.")
                break
            if sig:
                seen_page_sigs.add(sig)

            logs.append(f"  Found {len(products)} jobs")

            for product in products:
                html = product.get_attribute("outerHTML")
                with open(os.path.join(data_dir, f"{file_slug}_{file_count}.html"), "w", encoding="utf-8") as f:
                    f.write(html)
                file_count += 1

            # Stop early if Naukri shows a disabled "Next" button (no more pages for filters)
            next_links = [
                a for a in driver.find_elements(By.CSS_SELECTOR, "div[class*='pagination'] a, a[class*='btn-secondary']")
                if "next" in (a.text or "").strip().lower()
            ]
            if next_links and (
                not next_links[0].get_attribute("href")
                or "disabled" in (next_links[0].get_attribute("class") or "").lower()
            ):
                logs.append(f"  ℹ️ Reached last available page ({page}) for current filters.")
                break

            if page < pages:
                time.sleep(1)
    finally:
        driver.quit()

    return file_count, logs


def parse_salary(salary_str):
    """Parse salary strings (e.g. '7-9 Lacs PA', '10,000/month') into (min_lacs, max_lacs)."""
    if not salary_str or str(salary_str).strip() in ("Not Disclosed", "Unpaid", "N/A", "nan"):
        return None, None

    text = str(salary_str).strip()
    lower = text.lower()
    cleaned = text.replace(",", "")
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", cleaned)]
    if not nums:
        return None, None

    if "/month" in lower or "month" in lower or "/mo" in lower:
        vals = [round(n * 12 / 100_000, 2) for n in nums[:2]]
    elif "cr" in lower:
        vals = [round(n * 100, 2) for n in nums[:2]]
    elif "lac" in lower or "lpa" in lower or "lakh" in lower:
        vals = [round(n / 100_000, 2) if n >= 1000 else round(n, 2) for n in nums[:2]]
    elif max(nums[:2]) >= 1000:
        vals = [round(n / 100_000, 2) for n in nums[:2]]
    else:
        vals = [round(n, 2) for n in nums[:2]]

    if len(vals) == 1:
        return vals[0], vals[0]
    return min(vals[0], vals[1]), max(vals[0], vals[1])


def parse_reviews_count(reviews_str):
    """Extract numeric review count from strings like '7  Reviews'."""
    if not reviews_str:
        return None
    match = re.search(r"(\d[\d,]*)", str(reviews_str))
    if not match:
        return None
    try:
        return int(match.group(1).replace(",", ""))
    except ValueError:
        return None


def _safe_float(text):
    """Convert text to float safely, returning None on failure."""
    if not text:
        return None
    try:
        return float(str(text).strip())
    except ValueError:
        return None


def parse_jobs(data_dir=None):
    """Parse saved HTML files and return a DataFrame."""
    if data_dir is None:
        data_dir = _abs("data")

    jobs = []
    seen_links = set()

    if not os.path.exists(data_dir):
        return pd.DataFrame()

    for file in sorted(os.listdir(data_dir)):
        if not file.endswith(".html"):
            continue
        filepath = os.path.join(data_dir, file)
        with open(filepath, encoding="utf-8") as f:
            html_doc = f.read()

        soup = BeautifulSoup(html_doc, "html.parser")
        job_cards = soup.select("div.cust-job-tuple.layout-wrapper.lay-2.sjw__tuple, div.srp-jobtuple-wrapper")

        for jc in job_cards:
            title_tag = jc.select_one("a.title")
            company_tag = jc.select_one("a.comp-name, span.comp-name")
            if not (title_tag and company_tag):
                continue

            link = title_tag.get("href", "").strip()
            if link and link in seen_links:
                continue
            if link:
                seen_links.add(link)

            rating_tag = jc.select_one("span.main-2")
            review_tag = jc.select_one("a.review, span.review")
            exp_tag = jc.select_one("span.expwdth, span.exp")
            sal_tag = jc.select_one(".sal-wrap span[title], span.sal span[title], span.sal")
            loc_tag = jc.select_one("span.locWdth, span.loc")
            desc_tag = jc.select_one("span.job-desc, div.job-desc")
            skill_tags = jc.select("li.tag-li, ul.tags-gt li")
            update_tag = jc.select_one("span.job-post-day, span.fleft.postedDate")

            salary_raw = (sal_tag.get("title") or sal_tag.get_text()).strip() if sal_tag else "Not Disclosed"
            sal_min, sal_max = parse_salary(salary_raw)
            reviews_clean = re.sub(r"\s+", " ", review_tag.get_text().strip()) if review_tag else "N/A"

            jobs.append({
                "Title": title_tag.get_text(strip=True),
                "Company": company_tag.get_text(strip=True),
                "Rating": _safe_float(rating_tag.get_text(strip=True)) if rating_tag else None,
                "Reviews": reviews_clean,
                "Reviews Count": parse_reviews_count(reviews_clean),
                "Experience": exp_tag.get_text(strip=True) if exp_tag else "N/A",
                "Salary": salary_raw,
                "Salary Min (Lacs)": sal_min,
                "Salary Max (Lacs)": sal_max,
                "Location": loc_tag.get_text(strip=True) if loc_tag else "N/A",
                "Description": desc_tag.get_text(strip=True) if desc_tag else "N/A",
                "Skills": ", ".join(t.get_text(strip=True) for t in skill_tags if t.get_text(strip=True)) or "N/A",
                "Last Updated": update_tag.get_text(strip=True) if update_tag else "N/A",
                "Link": link,
            })

    return pd.DataFrame(jobs)


def parse_job_detail_html(html: str, url: str = "") -> dict:
    """Parse full job description, key skills, and eligibility from a Naukri job page."""
    soup = BeautifulSoup(html or "", "html.parser")

    desc_node = soup.select_one(
        "div[class*='dang-inner-html'], div.dang-inner-html, "
        "section[class*='job-desc'] div[class*='desc'], div.job-desc, section.job-desc"
    )
    full_description = desc_node.get_text("\n", strip=True) if desc_node else ""

    skill_nodes = soup.select(
        "div[class*='key-skill'] a, div[class*='key-skill'] span, "
        "div.key-skill a, a[class*='chip'], span[class*='chip']"
    )
    skills: list[str] = []
    seen_skills: set[str] = set()
    for node in skill_nodes:
        text = node.get_text(strip=True)
        if text and text.lower() not in seen_skills and text.lower() not in ("key skills", "skills"):
            seen_skills.add(text.lower())
            skills.append(text)

    edu_nodes = soup.select("div[class*='education'] div[class*='details'], div.education, div[class*='education']")
    eligibility_parts = [n.get_text(" ", strip=True) for n in edu_nodes if n.get_text(strip=True)]
    eligibility = " | ".join(dict.fromkeys(eligibility_parts))

    details: dict[str, str] = {}
    for row in soup.select("div[class*='details'] div[class*='item'], div[class*='other-details'] > div"):
        label_node = row.select_one("label, span[class*='label']")
        if not label_node:
            continue
        label_raw = label_node.get_text(" ", strip=True)
        label = label_raw.rstrip(":")
        row_text = row.get_text(" ", strip=True)
        if row_text.startswith(label_raw):
            value = row_text[len(label_raw):].lstrip(": ").strip()
        else:
            value = row_text.replace(label_raw, "", 1).lstrip(": ").strip()
        if label and value:
            details[label] = value

    if not eligibility:
        edu_vals = [f"{k}: {v}" for k, v in details.items() if any(w in k.lower() for w in ("ug", "pg", "education", "eligib", "doctorate"))]
        eligibility = " | ".join(edu_vals)

    return {
        "job_id": extract_job_id(url),
        "url": url,
        "full_description": full_description,
        "eligibility": eligibility,
        "skills": skills,
        "details": details,
    }


def fetch_job_detail(
    url: str,
    cache_dir: str | None = None,
    headless: bool = True,
    min_delay: float = 1.5,
    driver=None,
    force_refresh: bool = False,
) -> dict:
    """
    Fetch full job description & eligibility for a Naukri URL with rate limiting
    and persistent JSON caching in cache/jd_<id>.json.
    """
    global _last_detail_fetch_ts

    clean_url = (url or "").strip()
    if not clean_url:
        raise ValueError("Job URL is required to fetch full JD.")

    target_cache_dir = cache_dir or DEFAULT_CACHE_DIR
    os.makedirs(target_cache_dir, exist_ok=True)
    job_id = extract_job_id(clean_url)
    cache_path = os.path.join(target_cache_dir, f"jd_{job_id}.json")

    if not force_refresh and os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as f:
                data = json.load(f)
            data["cached"] = True
            return data
        except (OSError, json.JSONDecodeError):
            pass

    elapsed = time.time() - _last_detail_fetch_ts
    if _last_detail_fetch_ts > 0 and elapsed < min_delay:
        time.sleep(min_delay - elapsed)

    owns_driver = driver is None
    active_driver = driver or _create_chrome_driver(headless=headless)
    try:
        active_driver.get(clean_url)
        try:
            WebDriverWait(active_driver, 10).until(
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, "div[class*='dang-inner-html'], div[class*='job-desc'], div.job-desc")
                )
            )
        except Exception:
            pass
        html = active_driver.page_source
        _last_detail_fetch_ts = time.time()
    finally:
        if owns_driver:
            active_driver.quit()

    parsed = parse_job_detail_html(html, url=clean_url)
    parsed["fetched_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    parsed["cached"] = False

    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(parsed, f, indent=2, ensure_ascii=False)

    return parsed


def load_cached_job_details(cache_dir: str | None = None) -> dict[str, dict]:
    """Load all cached jd_<id>.json entries from cache_dir keyed by job_id."""
    target_cache_dir = cache_dir or DEFAULT_CACHE_DIR
    if not os.path.exists(target_cache_dir):
        return {}
    cached: dict[str, dict] = {}
    for fname in os.listdir(target_cache_dir):
        if fname.startswith("jd_") and fname.endswith(".json"):
            fpath = os.path.join(target_cache_dir, fname)
            try:
                with open(fpath, encoding="utf-8") as f:
                    data = json.load(f)
                jid = str(data.get("job_id") or fname[3:-5])
                cached[jid] = data
            except (OSError, json.JSONDecodeError):
                continue
    return cached


def save_outputs(df, query):
    """Save DataFrame to CSV/Excel/JSON in output_<query>/ folder. Returns dict of file paths."""
    slug = sanitize_slug(query)
    output_dir = _abs(f"output_{slug}")
    os.makedirs(output_dir, exist_ok=True)

    paths = {
        "csv": os.path.join(output_dir, f"naukri_{slug}_jobs.csv"),
        "xlsx": os.path.join(output_dir, f"naukri_{slug}_jobs.xlsx"),
        "json": os.path.join(output_dir, f"naukri_{slug}_jobs.json"),
    }

    df.to_csv(paths["csv"], index=False, encoding="utf-8-sig")
    df.to_excel(paths["xlsx"], index=False)
    df.to_json(paths["json"], orient="records", indent=2)

    return paths
