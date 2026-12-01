"""Naukri Job Scraper — Streamlit Workspace"""
import io
import os
import re
import shutil

import pandas as pd
import streamlit as st

from engine import (
    JOB_AGE_OPTIONS,
    WFH_TYPE_OPTIONS,
    _abs,
    build_search_url,
    fetch_job_detail,
    load_cached_job_details,
    parse_jobs,
    sanitize_slug,
    save_outputs,
    scrape_html,
)
from matcher import (
    combine_user_skills,
    extract_text_from_resume,
    score_jobs_df,
)
from storage import (
    APPLICATION_STATUSES,
    apply_exclusions,
    deduplicate_jobs,
    delete_application,
    delete_preset,
    get_applications_df,
    get_status_counts,
    init_db,
    load_blocklist,
    load_presets,
    load_tracker_map,
    record_seen_jobs,
    save_blocklist,
    save_preset,
    update_preset_settings,
    upsert_application,
)
from workspace_helpers import (
    format_status_badge,
    infer_work_mode,
    load_sample_dataframe,
    normalize_dataframe,
    safe_filter_options,
    split_token_options,
)

# ─── Page Config ───
st.set_page_config(page_title="Naukri Job Scraper", page_icon="💼", layout="wide")
init_db()

# ─── Custom CSS ───
st.markdown(
    """
    <style>
        .main-header { font-size: 2.2rem; font-weight: 700; color: #1a73e8; margin-bottom: 0; }
        .sub-header { font-size: 1rem; color: #666; margin-top: 0; }
        div[data-testid="stDataFrame"] { border: 1px solid #e0e0e0; border-radius: 8px; }
        .badge-new { background:#e6f4ea; color:#137333; padding:2px 8px; border-radius:10px; font-weight:600; font-size:0.8rem; }
        .badge-seen { background:#f1f3f4; color:#5f6368; padding:2px 8px; border-radius:10px; font-weight:600; font-size:0.8rem; }
    </style>
    """,
    unsafe_allow_html=True,
)

FILTER_DEFAULTS = {
    "flt_keyword": "",
    "flt_locations": [],
    "flt_work_mode": [],
    "flt_companies": [],
    "flt_exclude_companies": [],
    "flt_block_keywords": "",
    "flt_apply_blocklist": True,
    "flt_skills": [],
    "flt_skills_mode": "Any",
    "flt_exp": [],
    "flt_salary_type": "All",
    "flt_min_salary": 0.0,
    "flt_min_rating": 0.0,
    "flt_include_unrated": True,
    "flt_updated": [],
    "flt_min_match": 0,
    "flt_hide_applied": False,
    "flt_only_new": False,
    "flt_merge_dups": True,
    "flt_sort": "Default",
}

PRESET_FILTER_KEYS = list(FILTER_DEFAULTS.keys())

# ─── Session State Initialization ───
if "df" not in st.session_state:
    st.session_state.df = pd.DataFrame()
if "search_history" not in st.session_state:
    st.session_state.search_history = []
if "saved_paths" not in st.session_state:
    st.session_state.saved_paths = {}
if "last_uploaded_key" not in st.session_state:
    st.session_state.last_uploaded_key = None
if "active_slug" not in st.session_state:
    st.session_state.active_slug = "naukri_jobs"
if "diff_status_map" not in st.session_state:
    st.session_state.diff_status_map = {}
if "first_seen_map" not in st.session_state:
    st.session_state.first_seen_map = {}
if "resume_text" not in st.session_state:
    st.session_state.resume_text = ""
if "last_resume_key" not in st.session_state:
    st.session_state.last_resume_key = None
if "jd_cache" not in st.session_state:
    st.session_state.jd_cache = load_cached_job_details()
if "preset_auto_applied" not in st.session_state:
    preset_store = load_presets()
    default_name = preset_store.get("default_preset")
    if preset_store.get("auto_apply") and default_name and default_name in preset_store.get("presets", {}):
        for k, v in preset_store["presets"][default_name].items():
            if k in FILTER_DEFAULTS:
                st.session_state[k] = v
    st.session_state.preset_auto_applied = True


# ─── Helpers ───
def register_dataset_diff(df, query_slug):
    """Persist seen jobs for query_slug once per load/scrape and cache diff map in session."""
    if df.empty or "Job ID" not in df.columns:
        st.session_state.diff_status_map = {}
        st.session_state.first_seen_map = {}
        return
    diff_map, first_seen_map = record_seen_jobs(df["Job ID"].tolist(), query_slug=query_slug)
    st.session_state.diff_status_map = diff_map
    st.session_state.first_seen_map = first_seen_map


def reset_filters():
    """Clear all filter widget states."""
    for key, val in FILTER_DEFAULTS.items():
        st.session_state[key] = list(val) if isinstance(val, list) else val


def collect_current_filters():
    """Capture active filter widget values for saving a preset."""
    return {k: st.session_state.get(k, FILTER_DEFAULTS[k]) for k in PRESET_FILTER_KEYS}


def apply_preset_values(preset_dict):
    """Apply a preset dictionary into session_state before widgets render."""
    for key, default_val in FILTER_DEFAULTS.items():
        val = preset_dict.get(key, default_val)
        st.session_state[key] = list(val) if isinstance(val, list) else val


def sanitize_multiselect_state(key, valid_options):
    """Drop stale multiselect values absent from the current dataset."""
    if key in st.session_state and isinstance(st.session_state[key], list):
        valid_set = set(valid_options)
        st.session_state[key] = [v for v in st.session_state[key] if v in valid_set]


def sanitize_scalar_state(key, valid_options, fallback):
    """Reset invalid scalar selection to fallback."""
    if key in st.session_state and st.session_state[key] not in valid_options:
        st.session_state[key] = fallback


# ─── Header ───
st.markdown('<p class="main-header">💼 Naukri Job Scraper</p>', unsafe_allow_html=True)
st.markdown(
    '<p class="sub-header">Scrape, filter, score against your resume, and track applications persistently</p>',
    unsafe_allow_html=True,
)
st.divider()

# ─── Sidebar ───
with st.sidebar:
    st.header("🔍 Search Settings")

    query = st.text_input("Job Search Query", value="Data Analysis", placeholder="e.g. Python Developer")
    pages = st.slider("Pages to scrape", min_value=1, max_value=50, value=5)
    headless = st.checkbox(
        "Headless browser",
        value=False,
        help="Run Chrome without a visible window (disable if Naukri blocks headless)",
    )

    with st.expander("⚙️ Pre-Scrape URL Filters", expanded=False):
        exp_choices = ["Any"] + [str(i) for i in range(0, 21)]
        pre_exp = st.selectbox("Experience (yrs)", exp_choices, index=0)
        pre_wfh = st.selectbox("Work Mode (WFH/Hybrid)", list(WFH_TYPE_OPTIONS.keys()), index=0)
        pre_city = st.text_input("City (optional)", placeholder="e.g. Bengaluru")
        pre_age = st.selectbox("Job Age", list(JOB_AGE_OPTIONS.keys()), index=0)
        if query.strip():
            preview_url = build_search_url(
                query.strip(),
                page=1,
                experience=None if pre_exp == "Any" else pre_exp,
                wfh_type=pre_wfh,
                city=pre_city,
                job_age=pre_age,
            )
            st.caption(f"Target URL: `{preview_url}`")

    scrape_btn = st.button("🚀 Start Scraping", type="primary", use_container_width=True)

    st.divider()

    # ─── Resume & Skill Match Scorer ───
    st.subheader("📄 Resume & Skill Match")
    resume_file = st.file_uploader("Upload Resume (.txt / .pdf)", type=["txt", "pdf"], key="resume_uploader")
    if resume_file is not None:
        r_key = f"{resume_file.name}:{resume_file.size}"
        if r_key != st.session_state.last_resume_key:
            try:
                st.session_state.resume_text = extract_text_from_resume(resume_file.getvalue(), resume_file.name)
                st.session_state.last_resume_key = r_key
                st.success(f"Parsed {resume_file.name}")
            except Exception as exc:
                st.warning(str(exc))

    target_skills_input = st.text_area(
        "Target Skills (comma-separated)",
        placeholder="Python, SQL, ML, Postgres, Power BI",
        height=72,
        key="target_skills_text",
        help="Aliases like JS↔JavaScript, ML↔Machine Learning, Postgres↔PostgreSQL are normalized automatically.",
    )

    dataset_skill_vocab = (
        split_token_options(st.session_state.df["Skills"])
        if not st.session_state.df.empty and "Skills" in st.session_state.df.columns
        else []
    )
    active_user_skills = combine_user_skills(
        target_skills_text=target_skills_input,
        resume_text=st.session_state.resume_text,
        extra_vocab=dataset_skill_vocab,
    )
    if active_user_skills:
        preview = ", ".join(active_user_skills[:12])
        suffix = f" (+{len(active_user_skills) - 12} more)" if len(active_user_skills) > 12 else ""
        st.caption(f"✅ {len(active_user_skills)} normalized skills: {preview}{suffix}")
    else:
        st.caption("Add skills or upload a resume to enable Match % scoring.")

    st.divider()

    # ─── Saved Filter Presets ───
    st.subheader("🔖 Filter Presets")
    preset_store = load_presets()
    preset_names = sorted(preset_store.get("presets", {}).keys())

    selected_preset = st.selectbox(
        "Saved Presets",
        ["(None)"] + preset_names,
        index=(
            (["(None)"] + preset_names).index(preset_store["default_preset"])
            if preset_store.get("default_preset") in preset_names
            else 0
        ),
        key="sidebar_selected_preset",
    )
    new_preset_name = st.text_input("Preset Name", placeholder="e.g. Remote Python >=3L", key="sidebar_preset_name")

    pc1, pc2, pc3 = st.columns(3)
    with pc1:
        if st.button("💾 Save", use_container_width=True, help="Save Current Filters"):
            target_name = new_preset_name.strip() or (selected_preset if selected_preset != "(None)" else "")
            if target_name:
                save_preset(target_name, collect_current_filters())
                st.success(f"Saved '{target_name}'")
                st.rerun()
            else:
                st.warning("Enter a preset name")
    with pc2:
        if st.button("✅ Apply", use_container_width=True, disabled=(selected_preset == "(None)")):
            apply_preset_values(preset_store["presets"][selected_preset])
            st.rerun()
    with pc3:
        if st.button("🗑️ Delete", use_container_width=True, disabled=(selected_preset == "(None)")):
            delete_preset(selected_preset)
            st.rerun()

    auto_apply_val = st.checkbox(
        "Auto-apply default preset on startup",
        value=bool(preset_store.get("auto_apply", False)),
        key="sidebar_auto_apply",
    )
    if auto_apply_val != bool(preset_store.get("auto_apply", False)):
        update_preset_settings(auto_apply=auto_apply_val)
    if selected_preset != "(None)" and selected_preset != preset_store.get("default_preset"):
        if st.button(f"⭐ Set '{selected_preset}' as Default", use_container_width=True):
            update_preset_settings(default_preset=selected_preset, auto_apply=auto_apply_val)
            st.rerun()

    st.divider()

    # ─── Persistent Blocklist ───
    with st.expander("🚫 Persistent Blocklist", expanded=False):
        blocklist_data = load_blocklist()
        blocked_comp_text = st.text_area(
            "Blocked Companies (one per line or comma)",
            value="\n".join(blocklist_data["companies"]),
            height=80,
            key="sidebar_blocked_companies",
        )
        blocked_kw_text = st.text_area(
            "Blocked Keywords (one per line or comma)",
            value="\n".join(blocklist_data["keywords"]),
            placeholder="unpaid training\ntraining institute",
            height=68,
            key="sidebar_blocked_keywords",
        )
        if st.button("💾 Save Blocklist", use_container_width=True):
            comp_list = [x.strip() for x in re.split(r"[,\n]+", blocked_comp_text) if x.strip()]
            kw_list = [x.strip() for x in re.split(r"[,\n]+", blocked_kw_text) if x.strip()]
            save_blocklist(comp_list, kw_list)
            st.success("Blocklist saved")
            st.rerun()

    st.divider()

    # Load existing HTML data without re-scraping
    data_dir = _abs("data")
    if os.path.exists(data_dir) and os.listdir(data_dir):
        st.subheader("📂 Existing HTML Data")
        file_count = len(os.listdir(data_dir))
        st.caption(f"{file_count} HTML files in data/")
        if st.button("📊 Parse Existing Data", use_container_width=True):
            parsed_df = normalize_dataframe(parse_jobs())
            if not parsed_df.empty:
                slug_val = sanitize_slug(query)
                st.session_state.df = parsed_df
                st.session_state.active_slug = f"naukri_{slug_val}_jobs"
                register_dataset_diff(parsed_df, slug_val)
                st.success(f"Parsed {len(parsed_df)} jobs from existing HTML files")
            else:
                st.warning("No jobs found in existing HTML files")

        if st.button("🗑️ Delete HTML Data", use_container_width=True):
            shutil.rmtree(data_dir)
            st.success("Deleted data/ folder")
            st.rerun()
        st.divider()

    # Demo Sample Dataset
    sample_csv_path = _abs(os.path.join("sample_data", "sample_jobs.csv"))
    if os.path.exists(sample_csv_path):
        st.subheader("🧪 Demo Mode")
        if st.button("✨ Load Sample Jobs", use_container_width=True, key="sidebar_load_sample"):
            sample_df = load_sample_dataframe()
            st.session_state.df = sample_df
            st.session_state.active_slug = "sample_jobs"
            register_dataset_diff(sample_df, "sample_jobs")
            st.success(f"Loaded {len(sample_df)} sample jobs")

    # Upload CSV
    st.subheader("📤 Upload CSV")
    uploaded = st.file_uploader("Upload a CSV file", type=["csv"])
    if uploaded is not None:
        upload_key = f"{uploaded.name}:{uploaded.size}"
        if upload_key != st.session_state.last_uploaded_key:
            try:
                raw_csv_df = pd.read_csv(uploaded)
                missing_cols = {"Title", "Company"} - set(raw_csv_df.columns)
                if missing_cols:
                    st.error(f"CSV missing required columns: {', '.join(sorted(missing_cols))}")
                else:
                    loaded_df = normalize_dataframe(raw_csv_df)
                    slug_val = sanitize_slug(os.path.splitext(uploaded.name)[0])
                    st.session_state.df = loaded_df
                    st.session_state.last_uploaded_key = upload_key
                    st.session_state.active_slug = slug_val
                    register_dataset_diff(loaded_df, slug_val)
                    st.success(f"Loaded {len(loaded_df)} jobs")
            except Exception as exc:
                st.error(f"Could not read CSV file: {exc}")

    # Search history
    if st.session_state.search_history:
        st.divider()
        st.subheader("📋 Search History")
        for h in st.session_state.search_history[-5:]:
            st.caption(f"• {h}")

    # Show saved file paths
    if st.session_state.saved_paths:
        st.divider()
        st.subheader("💾 Last Saved Files")
        for _, path in st.session_state.saved_paths.items():
            st.caption(f"📁 {os.path.basename(path)}")

# ─── Scraping Execution ───
if scrape_btn and query.strip():
    clean_query = query.strip()
    slug = sanitize_slug(clean_query)
    with st.status(f"Scraping '{clean_query}' — {pages} pages...", expanded=True) as status:
        st.write("🌐 Opening Chrome browser...")
        try:
            _, logs = scrape_html(
                clean_query,
                pages,
                headless=headless,
                experience=None if pre_exp == "Any" else pre_exp,
                wfh_type=pre_wfh,
                city=pre_city,
                job_age=pre_age,
            )
            for log in logs:
                st.write(log)

            st.write("📊 Parsing job data...")
            scraped_df = normalize_dataframe(parse_jobs())
            st.session_state.df = scraped_df
            st.session_state.active_slug = f"naukri_{slug}_jobs"

            if not scraped_df.empty:
                register_dataset_diff(scraped_df, slug)
                st.write("💾 Saving CSV, Excel, and JSON...")
                paths = save_outputs(scraped_df, clean_query)
                st.session_state.saved_paths = paths

                entry = f"{clean_query} ({len(scraped_df)} jobs, {pages} pages)"
                if entry not in st.session_state.search_history:
                    st.session_state.search_history.append(entry)

                status.update(label=f"✅ Found {len(scraped_df)} unique jobs! Saved to output_{slug}/", state="complete")
            else:
                status.update(label="⚠️ No jobs found. Try a different query.", state="error")
        except Exception as e:
            status.update(label=f"❌ Error: {e}", state="error")


# ─── Top-Level Tabs ───
tab_search, tab_tracker = st.tabs(["🔍 Job Search & Results", "📌 Saved & Applied"])

with tab_search:
    raw_df = st.session_state.df
    if raw_df.empty:
        st.info(
            "👆 Enter a search query and click **Start Scraping**, upload a CSV, "
            "or try the **Sample Dataset** below to explore filters, Match %, and tracking."
        )
        if os.path.exists(_abs(os.path.join("sample_data", "sample_jobs.csv"))):
            if st.button("✨ Load Sample Jobs (12 Roles)", type="primary", key="main_load_sample"):
                sample_df = load_sample_dataframe()
                st.session_state.df = sample_df
                st.session_state.active_slug = "sample_jobs"
                register_dataset_diff(sample_df, "sample_jobs")
                st.rerun()
    else:
        # Enrich with SQLite tracker status, New-Job Diff tags, and Resume Match %
        tracker_map = load_tracker_map()
        work_df = raw_df.copy()
        work_df["Status"] = [
            tracker_map.get(jid, {}).get("status", "New") for jid in work_df["Job ID"]
        ]
        work_df["Diff"] = [
            st.session_state.diff_status_map.get(jid, "NEW") for jid in work_df["Job ID"]
        ]
        if active_user_skills:
            work_df = score_jobs_df(work_df, active_user_skills, jd_cache=st.session_state.jd_cache)

        # ─── Filters Header ───
        header_col, reset_col = st.columns([5, 1])
        with header_col:
            st.subheader("🎯 Filter Results")
        with reset_col:
            st.button("🔄 Reset Filters", on_click=reset_filters, use_container_width=True)

        # Row 1: Keyword, Location, Work Mode, Company
        loc_options = split_token_options(work_df["Location"]) if "Location" in work_df.columns else []
        work_mode_series = work_df.apply(infer_work_mode, axis=1)
        work_mode_options = sorted(work_mode_series.unique())
        comp_options = safe_filter_options(work_df["Company"]) if "Company" in work_df.columns else []

        sanitize_multiselect_state("flt_locations", loc_options)
        sanitize_multiselect_state("flt_work_mode", work_mode_options)
        sanitize_multiselect_state("flt_companies", comp_options)
        sanitize_multiselect_state("flt_exclude_companies", comp_options)

        r1c1, r1c2, r1c3, r1c4 = st.columns(4)
        with r1c1:
            keyword = st.text_input(
                "🔎 Keyword Search",
                placeholder="Title, skill, company, desc...",
                key="flt_keyword",
            )
        with r1c2:
            sel_locations = st.multiselect("📍 Location (City)", loc_options, key="flt_locations")
        with r1c3:
            sel_work_modes = st.multiselect("🏠 Work Mode", work_mode_options, key="flt_work_mode")
        with r1c4:
            sel_companies = st.multiselect("🏢 Company", comp_options, key="flt_companies")

        # Row 2: Exclude Companies, Skills (+ Any/All), Experience, Last Updated
        skill_options = split_token_options(work_df["Skills"]) if "Skills" in work_df.columns else []
        exp_options = safe_filter_options(work_df["Experience"]) if "Experience" in work_df.columns else []
        upd_options = safe_filter_options(work_df["Last Updated"]) if "Last Updated" in work_df.columns else []

        sanitize_multiselect_state("flt_skills", skill_options)
        sanitize_multiselect_state("flt_exp", exp_options)
        sanitize_multiselect_state("flt_updated", upd_options)

        r2c1, r2c2, r2c3, r2c4 = st.columns(4)
        with r2c1:
            sel_exclude_companies = st.multiselect("🚫 Exclude Companies", comp_options, key="flt_exclude_companies")
        with r2c2:
            sel_skills = st.multiselect("🛠️ Skills", skill_options, key="flt_skills")
            skills_mode = (
                st.radio(
                    "Skill match",
                    ["Any", "All"],
                    horizontal=True,
                    key="flt_skills_mode",
                    label_visibility="collapsed",
                )
                if sel_skills
                else "Any"
            )
        with r2c3:
            sel_exp = st.multiselect("📅 Experience", exp_options, key="flt_exp")
        with r2c4:
            sel_updated = st.multiselect("🕒 Last Updated", upd_options, key="flt_updated")

        # Row 3: Salary Type, Min Salary, Min Rating, Include Unrated
        max_sal_avail = (
            float(work_df["Salary Max (Lacs)"].dropna().max())
            if "Salary Max (Lacs)" in work_df.columns and work_df["Salary Max (Lacs)"].notna().any()
            else 0.0
        )
        if "flt_min_salary" in st.session_state and max_sal_avail > 0:
            st.session_state["flt_min_salary"] = min(float(st.session_state["flt_min_salary"]), round(max_sal_avail, 1))
        elif "flt_min_salary" in st.session_state and max_sal_avail == 0:
            st.session_state["flt_min_salary"] = 0.0

        r3c1, r3c2, r3c3, r3c4 = st.columns(4)
        with r3c1:
            salary_type = st.selectbox(
                "💰 Salary Type",
                ["All", "Paid / Disclosed", "Unpaid", "Not Disclosed"],
                key="flt_salary_type",
            )
        with r3c2:
            if max_sal_avail > 0:
                min_salary = st.slider(
                    "💵 Min Salary (Lacs PA)",
                    min_value=0.0,
                    max_value=round(max_sal_avail, 1),
                    step=0.5,
                    key="flt_min_salary",
                )
            else:
                min_salary = 0.0
                st.caption("💵 No numeric salary data to slide")
        with r3c3:
            min_rating = st.slider("⭐ Min Rating", min_value=0.0, max_value=5.0, step=0.5, key="flt_min_rating")
        with r3c4:
            st.write("")
            include_unrated = st.checkbox("Include unrated jobs", value=True, key="flt_include_unrated")

        # Row 4: Smart Scoring, Diffing, Deduplication, Exclusions, Sort
        sort_options = [
            "Default",
            "Best Match (High→Low)",
            "Rating (High→Low)",
            "Reviews (High→Low)",
            "Salary Max (High→Low)",
            "Salary Min (High→Low)",
            "Company A→Z",
            "Title A→Z",
        ]
        sanitize_scalar_state("flt_sort", sort_options, "Default")

        r4c1, r4c2, r4c3, r4c4 = st.columns(4)
        with r4c1:
            min_match = st.slider(
                "🎯 Min Match %",
                min_value=0,
                max_value=100,
                step=5,
                key="flt_min_match",
                disabled=not bool(active_user_skills),
            )
        with r4c2:
            block_kw_input = st.text_input(
                "🛑 Block Keywords",
                placeholder="unpaid training, fee...",
                key="flt_block_keywords",
            )
        with r4c3:
            sort_by = st.selectbox("📊 Sort by", sort_options, key="flt_sort")
        with r4c4:
            apply_blocklist = st.checkbox(
                "Apply persistent blocklist",
                value=True,
                key="flt_apply_blocklist",
            )
            hide_applied = st.checkbox("Hide Applied roles", value=False, key="flt_hide_applied")
            only_new = st.checkbox("Only NEW Jobs", value=False, key="flt_only_new")
            merge_dups = st.checkbox("Merge Duplicate Roles", value=True, key="flt_merge_dups")

        # ─── Apply Filters ───
        filtered = work_df.copy()
        filtered["_work_mode"] = work_mode_series

        # Exclusions & persistent blocklist
        blocklist = load_blocklist()
        excl_companies = list(sel_exclude_companies)
        excl_keywords = [k.strip() for k in re.split(r"[,;\n]+", block_kw_input) if k.strip()]
        if apply_blocklist:
            excl_companies.extend(blocklist.get("companies", []))
            excl_keywords.extend(blocklist.get("keywords", []))
        filtered = apply_exclusions(filtered, excluded_companies=excl_companies, blocked_keywords=excl_keywords)

        # Smart deduplication before city/company filters & analytics so charts aren't skewed
        if merge_dups:
            filtered = deduplicate_jobs(filtered)
            if not filtered.empty:
                filtered["_work_mode"] = filtered.apply(infer_work_mode, axis=1)

        if keyword.strip():
            kw = keyword.strip()
            search_cols = [c for c in ["Title", "Company", "Skills", "Description", "Location"] if c in filtered.columns]
            if search_cols:
                mask = pd.Series(False, index=filtered.index)
                for col in search_cols:
                    mask |= filtered[col].astype(str).str.contains(re.escape(kw), case=False, na=False)
                filtered = filtered[mask]

        if sel_locations and "Location" in filtered.columns:
            loc_set = set(sel_locations)
            filtered = filtered[
                filtered["Location"].apply(lambda v: bool(loc_set.intersection({p.strip() for p in str(v).split(",")})))
            ]

        if sel_work_modes:
            filtered = filtered[filtered["_work_mode"].isin(sel_work_modes)]

        if sel_companies and "Company" in filtered.columns:
            filtered = filtered[filtered["Company"].isin(sel_companies)]

        if sel_skills and "Skills" in filtered.columns:
            req_skills = set(sel_skills)

            def _match_skills(val):
                job_skills = {p.strip() for p in str(val).split(",") if p.strip()}
                return req_skills.issubset(job_skills) if skills_mode == "All" else bool(req_skills.intersection(job_skills))

            filtered = filtered[filtered["Skills"].apply(_match_skills)]

        if sel_exp and "Experience" in filtered.columns:
            filtered = filtered[filtered["Experience"].isin(sel_exp)]

        if sel_updated and "Last Updated" in filtered.columns:
            filtered = filtered[filtered["Last Updated"].isin(sel_updated)]

        if salary_type != "All" and "Salary" in filtered.columns:
            sal_text = filtered["Salary"].astype(str).str.strip().str.lower()
            if salary_type == "Unpaid":
                filtered = filtered[sal_text == "unpaid"]
            elif salary_type == "Not Disclosed":
                filtered = filtered[sal_text.isin(["not disclosed", "n/a", "nan", ""])]
            elif salary_type == "Paid / Disclosed":
                filtered = filtered[~sal_text.isin(["unpaid", "not disclosed", "n/a", "nan", ""])]

        if min_salary > 0 and "Salary Max (Lacs)" in filtered.columns:
            filtered = filtered[filtered["Salary Max (Lacs)"].fillna(-1) >= min_salary]

        if "Rating" in filtered.columns and (min_rating > 0 or not include_unrated):
            if include_unrated:
                filtered = filtered[filtered["Rating"].isna() | (filtered["Rating"] >= min_rating)]
            else:
                filtered = filtered[filtered["Rating"].notna() & (filtered["Rating"] >= min_rating)]

        if hide_applied:
            filtered = filtered[~filtered["Status"].isin(["Applied", "Interview", "Offer"])]

        if only_new:
            filtered = filtered[filtered["Diff"] == "NEW"]

        if active_user_skills and min_match > 0 and "Match %" in filtered.columns:
            filtered = filtered[filtered["Match %"] >= min_match]

        # Apply sort
        if sort_by == "Best Match (High→Low)" and "Match %" in filtered.columns:
            filtered = filtered.sort_values(["Match %", "Rating"], ascending=[False, False], na_position="last")
        elif sort_by == "Rating (High→Low)" and "Rating" in filtered.columns:
            filtered = filtered.sort_values("Rating", ascending=False, na_position="last")
        elif sort_by == "Reviews (High→Low)" and "Reviews Count" in filtered.columns:
            filtered = filtered.sort_values("Reviews Count", ascending=False, na_position="last")
        elif sort_by == "Salary Max (High→Low)" and "Salary Max (Lacs)" in filtered.columns:
            filtered = filtered.sort_values("Salary Max (Lacs)", ascending=False, na_position="last")
        elif sort_by == "Salary Min (High→Low)" and "Salary Min (Lacs)" in filtered.columns:
            filtered = filtered.sort_values("Salary Min (Lacs)", ascending=False, na_position="last")
        elif sort_by == "Company A→Z" and "Company" in filtered.columns:
            filtered = filtered.sort_values("Company")
        elif sort_by == "Title A→Z" and "Title" in filtered.columns:
            filtered = filtered.sort_values("Title")

        filtered = filtered.drop(columns=["_work_mode"], errors="ignore")

        # ─── Metrics ───
        st.divider()
        m1, m2, m3, m4, m5 = st.columns(5)
        with m1:
            st.metric("Filtered Jobs", f"{len(filtered)} / {len(work_df)}")
        with m2:
            st.metric("Companies", filtered["Company"].nunique() if "Company" in filtered.columns else 0)
        with m3:
            new_count = int((filtered["Diff"] == "NEW").sum()) if not filtered.empty else 0
            st.metric("NEW Jobs", new_count)
        with m4:
            if "Rating" in filtered.columns:
                avg_rating = filtered["Rating"].mean()
                st.metric("Avg Rating", f"{avg_rating:.1f} ⭐" if pd.notna(avg_rating) else "N/A")
            else:
                st.metric("Avg Rating", "N/A")
        with m5:
            if active_user_skills and "Match %" in filtered.columns and not filtered.empty:
                st.metric("Avg Match", f"{filtered['Match %'].mean():.0f}%")
            elif "Salary Max (Lacs)" in filtered.columns and not filtered.empty:
                sal_max = filtered["Salary Max (Lacs)"].max()
                st.metric("Top Salary (PA)", f"₹{sal_max:.1f}L" if pd.notna(sal_max) else "N/A")
            else:
                st.metric("Top Salary (PA)", "N/A")

        if filtered.empty:
            st.warning("No jobs match the current filters. Try clicking **Reset Filters**.")
        else:
            # ─── Data Table ───
            st.divider()
            st.subheader(f"📋 Job Listings ({len(filtered)})")

            table_df = filtered.copy()
            table_df["Diff"] = table_df["Diff"].map(lambda d: "🆕 NEW" if d == "NEW" else "Seen")
            table_df["Status"] = table_df["Status"].map(format_status_badge)

            base_display_cols = [
                "Diff",
                "Status",
                *(["Match %"] if active_user_skills and "Match %" in table_df.columns else []),
                "Title",
                "Company",
                "Rating",
                "Reviews",
                "Experience",
                "Salary",
                "Location",
                "Skills",
                "Last Updated",
                "Link",
            ]
            display_cols = [c for c in base_display_cols if c in table_df.columns]

            col_config = {
                "Diff": st.column_config.TextColumn("Diff", width="small"),
                "Status": st.column_config.TextColumn("Tracker", width="small"),
            }
            if "Match %" in display_cols:
                col_config["Match %"] = st.column_config.ProgressColumn(
                    "🎯 Match %",
                    min_value=0,
                    max_value=100,
                    format="%.0f%%",
                )
            if "Rating" in display_cols:
                col_config["Rating"] = st.column_config.NumberColumn("⭐ Rating", format="%.1f")
            if "Title" in display_cols:
                col_config["Title"] = st.column_config.TextColumn("Job Title", width="large")
            if "Skills" in display_cols:
                col_config["Skills"] = st.column_config.TextColumn("Skills", width="large")
            if "Link" in display_cols:
                col_config["Link"] = st.column_config.LinkColumn("Apply", display_text="Open 🔗")

            st.dataframe(table_df[display_cols], use_container_width=True, height=420, column_config=col_config)

            # ─── Job Detail Cards (Tracker, Skill Gaps, Full JD Fetch) ───
            with st.expander("🗂️ Job Detail Cards — Track Status, Skill Gaps & Fetch Full JD (top 25)", expanded=False):
                for row_idx, (_, row) in enumerate(filtered.head(25).iterrows()):
                    jid = row["Job ID"]
                    title = row.get("Title", "Job")
                    company = row.get("Company", "")
                    location = row.get("Location", "")
                    salary = row.get("Salary", "")
                    exp = row.get("Experience", "")
                    link = row.get("Link", "")
                    diff_tag = "🆕 NEW" if row.get("Diff") == "NEW" else "Seen"
                    cur_record = tracker_map.get(jid, {})
                    cur_status = cur_record.get("status", "New")
                    cur_notes = cur_record.get("notes", "")
                    cur_follow = cur_record.get("follow_up", "")

                    match_badge = f" | 🎯 **{row['Match %']:.0f}% Match**" if active_user_skills and "Match %" in row else ""
                    with st.container(border=True):
                        st.markdown(
                            f"**[{title}]({link or '#'})** at **{company}** · {location} · {salary} · {exp} "
                            f"· `{diff_tag}` · `{format_status_badge(cur_status)}`{match_badge}"
                        )

                        if active_user_skills and "Matched Skills" in row:
                            mc1, mc2 = st.columns(2)
                            with mc1:
                                st.caption(f"✅ **Matched Skills:** {row.get('Matched Skills') or 'None'}")
                            with mc2:
                                st.caption(f"⚠️ **Missing Skills:** {row.get('Missing Skills') or 'None'}")

                        cached_jd = st.session_state.jd_cache.get(jid)
                        if cached_jd:
                            if cached_jd.get("full_description"):
                                with st.expander("📄 Full Role Description & Eligibility (Cached)", expanded=False):
                                    if cached_jd.get("eligibility"):
                                        st.markdown(f"**Eligibility:** {cached_jd['eligibility']}")
                                    if cached_jd.get("skills"):
                                        st.markdown(f"**Key Skills:** {', '.join(cached_jd['skills'])}")
                                    st.write(cached_jd["full_description"])
                        else:
                            desc_preview = str(row.get("Description", "") or "")
                            if desc_preview and desc_preview != "N/A":
                                st.caption(desc_preview)

                        ac1, ac2, ac3, ac4, ac5 = st.columns([1.3, 2.2, 1.3, 1.0, 1.2])
                        with ac1:
                            new_status = st.selectbox(
                                "Status",
                                APPLICATION_STATUSES,
                                index=APPLICATION_STATUSES.index(cur_status) if cur_status in APPLICATION_STATUSES else 0,
                                key=f"card_status_{jid}_{row_idx}",
                                label_visibility="collapsed",
                            )
                        with ac2:
                            new_notes = st.text_input(
                                "Notes",
                                value=cur_notes,
                                placeholder="Add application notes...",
                                key=f"card_notes_{jid}_{row_idx}",
                                label_visibility="collapsed",
                            )
                        with ac3:
                            new_follow = st.text_input(
                                "Follow-up",
                                value=cur_follow,
                                placeholder="Follow-up (e.g. 2026-12-05)",
                                key=f"card_follow_{jid}_{row_idx}",
                                label_visibility="collapsed",
                            )
                        with ac4:
                            if st.button("💾 Save", key=f"card_save_{jid}_{row_idx}", use_container_width=True):
                                upsert_application(
                                    job_id=jid,
                                    title=title,
                                    company=company,
                                    link=link,
                                    status=new_status,
                                    notes=new_notes,
                                    follow_up=new_follow,
                                )
                                st.toast(f"Updated '{title}' → {new_status}")
                                st.rerun()
                        with ac5:
                            btn_label = "🔄 Refresh JD" if cached_jd else "📄 Fetch Full JD"
                            if st.button(
                                btn_label,
                                key=f"card_jd_{jid}_{row_idx}",
                                use_container_width=True,
                                disabled=not bool(link),
                            ):
                                with st.spinner("Fetching Full JD..."):
                                    try:
                                        detail = fetch_job_detail(
                                            link,
                                            headless=headless,
                                            force_refresh=bool(cached_jd),
                                        )
                                        st.session_state.jd_cache[jid] = detail
                                        st.toast("Full JD cached & Match % updated")
                                        st.rerun()
                                    except Exception as exc:
                                        st.error(f"Failed to fetch JD: {exc}")

            # ─── Analytics ───
            st.divider()
            st.subheader("📈 Analytics")
            atab1, atab2, atab3, atab4 = st.tabs(["Top Companies", "Top Skills", "Locations", "Salary"])

            with atab1:
                if "Company" in filtered.columns:
                    top_companies = filtered["Company"].value_counts().head(10)
                    st.bar_chart(top_companies)
                else:
                    st.info("No company data available")

            with atab2:
                if "Skills" in filtered.columns:
                    all_skills = filtered["Skills"].dropna().astype(str).str.split(",").explode().str.strip()
                    all_skills = all_skills[~all_skills.isin(["", "N/A", "None", "nan"])]
                    if not all_skills.empty:
                        st.bar_chart(all_skills.value_counts().head(15))
                    else:
                        st.info("No skills data available")
                else:
                    st.info("No skills data available")

            with atab3:
                if "Location" in filtered.columns:
                    all_locs = filtered["Location"].dropna().astype(str).str.split(",").explode().str.strip()
                    all_locs = all_locs[~all_locs.isin(["", "N/A", "None", "nan"])]
                    if not all_locs.empty:
                        st.bar_chart(all_locs.value_counts().head(10))
                    else:
                        st.info("No location data available")
                else:
                    st.info("No location data available")

            with atab4:
                if "Salary Min (Lacs)" in filtered.columns and "Salary Max (Lacs)" in filtered.columns:
                    sal_df = filtered.dropna(subset=["Salary Min (Lacs)", "Salary Max (Lacs)"]).head(20).copy()
                    if not sal_df.empty:
                        sal_df["_label"] = [
                            f"{row.get('Title', 'Job')} ({row.get('Company', '')})"
                            for _, row in sal_df.iterrows()
                        ]
                        counts = sal_df.groupby("_label").cumcount()
                        sal_df["_label"] = [
                            f"{lbl} #{idx + 1}" if cnt > 0 else lbl
                            for idx, (lbl, cnt) in enumerate(zip(sal_df["_label"], counts, strict=False))
                        ]
                        chart_data = sal_df[["_label", "Salary Min (Lacs)", "Salary Max (Lacs)"]].set_index("_label")
                        st.bar_chart(chart_data)
                    else:
                        st.info("No numeric salary data available")
                else:
                    st.info("No salary data available")

            # ─── Downloads ───
            st.divider()
            st.subheader("💾 Download Results")
            d1, d2, d3 = st.columns(3)
            file_prefix = st.session_state.active_slug or "naukri_jobs"

            with d1:
                csv_data = filtered.to_csv(index=False, encoding="utf-8-sig")
                st.download_button("📥 Download CSV", csv_data, f"{file_prefix}.csv", "text/csv", use_container_width=True)

            with d2:
                buffer = io.BytesIO()
                filtered.to_excel(buffer, index=False)
                st.download_button(
                    "📥 Download Excel",
                    buffer.getvalue(),
                    f"{file_prefix}.xlsx",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True,
                )

            with d3:
                json_data = filtered.to_json(orient="records", indent=2)
                st.download_button("📥 Download JSON", json_data, f"{file_prefix}.json", "application/json", use_container_width=True)


with tab_tracker:
    st.subheader("📌 Saved & Applied Jobs")
    counts = get_status_counts()
    k1, k2, k3, k4, k5, k6 = st.columns(6)
    tracked_df = get_applications_df(include_new=False)
    k1.metric("Total Tracked", len(tracked_df))
    k2.metric("Saved", counts.get("Saved", 0))
    k3.metric("Applied", counts.get("Applied", 0))
    k4.metric("Interview", counts.get("Interview", 0))
    k5.metric("Offer", counts.get("Offer", 0))
    k6.metric("Rejected", counts.get("Rejected", 0))

    if tracked_df.empty:
        st.info("No saved or applied jobs yet. Update a job's status in **Job Search & Results** to track it here.")
    else:
        tf1, tf2 = st.columns([3, 1])
        with tf1:
            status_filter = st.multiselect(
                "Filter by Status",
                [s for s in APPLICATION_STATUSES if s != "New"],
                default=[],
                key="tracker_status_filter",
            )
        with tf2:
            st.write("")
            tracker_csv = tracked_df.to_csv(index=False, encoding="utf-8-sig")
            st.download_button(
                "📥 Export Tracker CSV",
                tracker_csv,
                "naukri_saved_applied.csv",
                "text/csv",
                use_container_width=True,
            )

        view_tracked = tracked_df[tracked_df["status"].isin(status_filter)] if status_filter else tracked_df

        st.dataframe(
            view_tracked[["status", "title", "company", "notes", "follow_up", "updated_at", "link"]],
            use_container_width=True,
            column_config={
                "status": st.column_config.TextColumn("Status"),
                "title": st.column_config.TextColumn("Job Title", width="large"),
                "company": st.column_config.TextColumn("Company"),
                "notes": st.column_config.TextColumn("Notes", width="large"),
                "follow_up": st.column_config.TextColumn("Follow-up"),
                "updated_at": st.column_config.TextColumn("Updated"),
                "link": st.column_config.LinkColumn("Link", display_text="Open 🔗"),
            },
        )

        st.subheader("✏️ Manage Tracked Applications")
        for _, trow in view_tracked.iterrows():
            t_jid = trow["job_id"]
            with st.container(border=True):
                st.markdown(
                    f"**[{trow['title']}]({trow['link'] or '#'})** at **{trow['company']}** "
                    f"· Updated `{trow['updated_at']}`"
                )
                tc1, tc2, tc3, tc4, tc5 = st.columns([1.3, 2.5, 1.3, 0.9, 0.9])
                with tc1:
                    t_status = st.selectbox(
                        "Status",
                        APPLICATION_STATUSES,
                        index=APPLICATION_STATUSES.index(trow["status"]) if trow["status"] in APPLICATION_STATUSES else 0,
                        key=f"trk_status_{t_jid}",
                        label_visibility="collapsed",
                    )
                with tc2:
                    t_notes = st.text_input(
                        "Notes",
                        value=trow["notes"],
                        placeholder="Application notes...",
                        key=f"trk_notes_{t_jid}",
                        label_visibility="collapsed",
                    )
                with tc3:
                    t_follow = st.text_input(
                        "Follow-up",
                        value=trow["follow_up"],
                        placeholder="Follow-up date/note",
                        key=f"trk_follow_{t_jid}",
                        label_visibility="collapsed",
                    )
                with tc4:
                    if st.button("💾 Save", key=f"trk_save_{t_jid}", use_container_width=True):
                        upsert_application(
                            job_id=t_jid,
                            title=trow["title"],
                            company=trow["company"],
                            link=trow["link"],
                            status=t_status,
                            notes=t_notes,
                            follow_up=t_follow,
                        )
                        st.toast("Application updated")
                        st.rerun()
                with tc5:
                    if st.button("🗑️ Remove", key=f"trk_del_{t_jid}", use_container_width=True):
                        delete_application(t_jid)
                        st.toast("Removed from tracker")
                        st.rerun()
