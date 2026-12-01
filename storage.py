"""Persistence, application tracking, diffing, presets, blocklist, and deduplication."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import urllib.parse
from datetime import datetime

import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "naukri_tracker.db")
DEFAULT_PRESETS_PATH = os.path.join(BASE_DIR, "presets.json")
DEFAULT_BLOCKLIST_PATH = os.path.join(BASE_DIR, "blocked_companies.json")

APPLICATION_STATUSES = ["New", "Saved", "Applied", "Interview", "Offer", "Rejected"]


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def extract_job_id(link: str | None, title: str = "", company: str = "") -> str:
    """Extract a stable job_id from a Naukri URL, with deterministic hash fallback."""
    raw_link = (link or "").strip()
    if raw_link:
        parsed = urllib.parse.urlparse(raw_link)
        path = parsed.path.rstrip("/")
        # Naukri listing URLs usually end with -<8..15 digits>
        match = re.search(r"-(\d{6,16})$", path)
        if match:
            return match.group(1)
        # Alternate path forms such as /job/<digits>
        alt_match = re.search(r"/(\d{6,16})$", path)
        if alt_match:
            return alt_match.group(1)
        canonical_url = f"{parsed.scheme}://{parsed.netloc}{path}".lower()
        return hashlib.sha1(canonical_url.encode("utf-8")).hexdigest()[:16]

    fallback = f"{(title or '').strip().lower()}|{(company or '').strip().lower()}"
    return hashlib.sha1(fallback.encode("utf-8")).hexdigest()[:16]


def _connect(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or DEFAULT_DB_PATH
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str | None = None) -> None:
    """Initialize SQLite tables for application tracking and seen-job diffing."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS applications (
                job_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                company TEXT NOT NULL,
                link TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'New',
                notes TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                follow_up TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS seen_jobs (
                job_id TEXT NOT NULL,
                query_slug TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                PRIMARY KEY (job_id, query_slug)
            )
            """
        )
        conn.commit()


def upsert_application(
    job_id: str,
    title: str,
    company: str,
    link: str,
    status: str = "New",
    notes: str = "",
    follow_up: str = "",
    db_path: str | None = None,
) -> dict:
    """Insert or update an application record in SQLite."""
    init_db(db_path)
    clean_status = status if status in APPLICATION_STATUSES else "New"
    now = _now_iso()
    record = {
        "job_id": str(job_id),
        "title": str(title or ""),
        "company": str(company or ""),
        "link": str(link or ""),
        "status": clean_status,
        "notes": str(notes or ""),
        "updated_at": now,
        "follow_up": str(follow_up or ""),
    }
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO applications (job_id, title, company, link, status, notes, updated_at, follow_up)
            VALUES (:job_id, :title, :company, :link, :status, :notes, :updated_at, :follow_up)
            ON CONFLICT(job_id) DO UPDATE SET
                title = excluded.title,
                company = excluded.company,
                link = excluded.link,
                status = excluded.status,
                notes = excluded.notes,
                updated_at = excluded.updated_at,
                follow_up = excluded.follow_up
            """,
            record,
        )
        conn.commit()
    return record


def get_application(job_id: str, db_path: str | None = None) -> dict | None:
    """Fetch a single tracked application by job_id."""
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM applications WHERE job_id = ?", (str(job_id),)).fetchone()
    return dict(row) if row else None


def delete_application(job_id: str, db_path: str | None = None) -> None:
    """Remove an application record from the tracker."""
    init_db(db_path)
    with _connect(db_path) as conn:
        conn.execute("DELETE FROM applications WHERE job_id = ?", (str(job_id),))
        conn.commit()


def load_tracker_map(db_path: str | None = None) -> dict[str, dict]:
    """Return {job_id: record_dict} for all tracked jobs."""
    init_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM applications ORDER BY updated_at DESC").fetchall()
    return {row["job_id"]: dict(row) for row in rows}


def get_applications_df(include_new: bool = False, db_path: str | None = None) -> pd.DataFrame:
    """Return tracked applications as a DataFrame."""
    init_db(db_path)
    query = "SELECT * FROM applications"
    if not include_new:
        query += " WHERE status != 'New' OR TRIM(notes) != '' OR TRIM(follow_up) != ''"
    query += " ORDER BY updated_at DESC"
    with _connect(db_path) as conn:
        rows = conn.execute(query).fetchall()
    cols = ["job_id", "title", "company", "link", "status", "notes", "updated_at", "follow_up"]
    if not rows:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame([dict(r) for r in rows], columns=cols)


def get_status_counts(db_path: str | None = None) -> dict[str, int]:
    """Return counts per application status."""
    init_db(db_path)
    counts = {s: 0 for s in APPLICATION_STATUSES}
    with _connect(db_path) as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM applications GROUP BY status").fetchall()
    for row in rows:
        if row["status"] in counts:
            counts[row["status"]] = int(row["cnt"])
    return counts


# ─── New-Job Diff Detection ───

def record_seen_jobs(
    job_ids: list[str],
    query_slug: str,
    db_path: str | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """
    Compare job_ids against prior runs for query_slug, persist unseen ones, and
    return (diff_status_map, first_seen_map) where diff_status is 'NEW' or 'Seen'.
    """
    init_db(db_path)
    clean_slug = (query_slug or "jobs").strip().lower() or "jobs"
    unique_ids = [jid for jid in dict.fromkeys(str(j) for j in job_ids if j)]
    if not unique_ids:
        return {}, {}

    now = _now_iso()
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT job_id, first_seen_at FROM seen_jobs WHERE query_slug = ?",
            (clean_slug,),
        ).fetchall()
        existing = {row["job_id"]: row["first_seen_at"] for row in rows}

        diff_map: dict[str, str] = {}
        first_seen_map: dict[str, str] = {}
        to_insert = []
        to_update = []

        for jid in unique_ids:
            if jid in existing:
                diff_map[jid] = "Seen"
                first_seen_map[jid] = existing[jid]
                to_update.append((now, jid, clean_slug))
            else:
                diff_map[jid] = "NEW"
                first_seen_map[jid] = now
                to_insert.append((jid, clean_slug, now, now))

        if to_insert:
            conn.executemany(
                "INSERT INTO seen_jobs (job_id, query_slug, first_seen_at, last_seen_at) VALUES (?, ?, ?, ?)",
                to_insert,
            )
        if to_update:
            conn.executemany(
                "UPDATE seen_jobs SET last_seen_at = ? WHERE job_id = ? AND query_slug = ?",
                to_update,
            )
        conn.commit()

    return diff_map, first_seen_map


# ─── Saved Filter Presets (presets.json) ───

def _read_json(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: str, data) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def load_presets(path: str | None = None) -> dict:
    """Load saved filter presets configuration from JSON."""
    target = path or DEFAULT_PRESETS_PATH
    data = _read_json(target, {})
    if not isinstance(data, dict):
        data = {}
    presets = data.get("presets", {})
    if not isinstance(presets, dict):
        presets = {}
    return {
        "default_preset": data.get("default_preset"),
        "auto_apply": bool(data.get("auto_apply", False)),
        "presets": presets,
    }


def save_preset(
    name: str,
    filters: dict,
    set_default: bool = False,
    auto_apply: bool | None = None,
    path: str | None = None,
) -> dict:
    """Save or overwrite a named filter preset."""
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Preset name cannot be empty.")
    target = path or DEFAULT_PRESETS_PATH
    store = load_presets(target)
    store["presets"][clean_name] = dict(filters)
    if set_default:
        store["default_preset"] = clean_name
    if auto_apply is not None:
        store["auto_apply"] = bool(auto_apply)
    _write_json(target, store)
    return store


def delete_preset(name: str, path: str | None = None) -> dict:
    """Delete a named filter preset."""
    target = path or DEFAULT_PRESETS_PATH
    store = load_presets(target)
    store["presets"].pop(name, None)
    if store.get("default_preset") == name:
        store["default_preset"] = None
    _write_json(target, store)
    return store


def update_preset_settings(
    default_preset: str | None = None,
    auto_apply: bool | None = None,
    path: str | None = None,
) -> dict:
    """Update default preset / startup auto-apply flag."""
    target = path or DEFAULT_PRESETS_PATH
    store = load_presets(target)
    if default_preset is not None:
        store["default_preset"] = default_preset if default_preset in store["presets"] else None
    if auto_apply is not None:
        store["auto_apply"] = bool(auto_apply)
    _write_json(target, store)
    return store


# ─── Company & Keyword Blocklist (blocked_companies.json) ───

def load_blocklist(path: str | None = None) -> dict[str, list[str]]:
    """Load blocked companies and blocked keywords from JSON."""
    target = path or DEFAULT_BLOCKLIST_PATH
    data = _read_json(target, {})
    if isinstance(data, list):
        companies = [str(c).strip() for c in data if str(c).strip()]
        keywords: list[str] = []
    elif isinstance(data, dict):
        companies = [str(c).strip() for c in data.get("companies", []) if str(c).strip()]
        keywords = [str(k).strip() for k in data.get("keywords", []) if str(k).strip()]
    else:
        companies, keywords = [], []
    return {
        "companies": sorted(set(companies), key=str.lower),
        "keywords": sorted(set(keywords), key=str.lower),
    }


def save_blocklist(
    companies: list[str],
    keywords: list[str] | None = None,
    path: str | None = None,
) -> dict[str, list[str]]:
    """Persist blocked companies and optional blocked keywords to JSON."""
    target = path or DEFAULT_BLOCKLIST_PATH
    existing = load_blocklist(target)
    clean_companies = sorted({str(c).strip() for c in companies if str(c).strip()}, key=str.lower)
    clean_keywords = (
        sorted({str(k).strip() for k in keywords if str(k).strip()}, key=str.lower)
        if keywords is not None
        else existing["keywords"]
    )
    payload = {"companies": clean_companies, "keywords": clean_keywords}
    _write_json(target, payload)
    return payload


def apply_exclusions(
    df: pd.DataFrame,
    excluded_companies: list[str] | None = None,
    blocked_keywords: list[str] | None = None,
) -> pd.DataFrame:
    """Filter out rows matching excluded companies (case-insensitive) or blocked keywords."""
    if df.empty:
        return df
    out = df.copy()

    if excluded_companies and "Company" in out.columns:
        excluded_lower = {str(c).strip().lower() for c in excluded_companies if str(c).strip()}
        if excluded_lower:
            comp_norm = out["Company"].fillna("").astype(str).str.strip().str.lower()
            out = out[~comp_norm.isin(excluded_lower)]

    if blocked_keywords and not out.empty:
        clean_kws = [str(k).strip() for k in blocked_keywords if str(k).strip()]
        if clean_kws:
            search_cols = [c for c in ["Title", "Company", "Description", "Skills", "Salary"] if c in out.columns]
            if search_cols:
                pattern = "|".join(re.escape(k) for k in clean_kws)
                hit = pd.Series(False, index=out.index)
                for col in search_cols:
                    hit |= out[col].fillna("").astype(str).str.contains(pattern, case=False, regex=True)
                out = out[~hit]

    return out


# ─── Smart Role Deduplication ───

def _normalize_text_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _merge_token_strings(values: list) -> str:
    seen_lower = set()
    merged: list[str] = []
    for val in values:
        for part in str(val or "").split(","):
            token = part.strip()
            if not token or token in ("N/A", "None", "nan"):
                continue
            low = token.lower()
            if low not in seen_lower:
                seen_lower.add(low)
                merged.append(token)
    return ", ".join(merged) if merged else "N/A"


def deduplicate_jobs(df: pd.DataFrame) -> pd.DataFrame:
    """
    Merge duplicate roles sharing normalized (Title, Company).
    Combines multi-city Locations and Skills while keeping the highest-rated
    canonical row's link, rating, reviews, and disclosed salary.
    """
    if df.empty or "Title" not in df.columns or "Company" not in df.columns:
        return df

    groups: dict[tuple[str, str], list[int]] = {}
    passthrough_indices: list[int] = []

    for idx, row in df.iterrows():
        norm_title = _normalize_text_key(row.get("Title", ""))
        norm_comp = _normalize_text_key(row.get("Company", ""))
        if not norm_title or not norm_comp:
            passthrough_indices.append(idx)
            continue
        groups.setdefault((norm_title, norm_comp), []).append(idx)

    merged_rows: list[dict] = []
    for idx in passthrough_indices:
        merged_rows.append(df.loc[idx].to_dict())

    for _, indices in groups.items():
        if len(indices) == 1:
            merged_rows.append(df.loc[indices[0]].to_dict())
            continue

        group_df = df.loc[indices]

        def _row_rank(r) -> tuple:
            rating = r.get("Rating")
            rating_val = float(rating) if pd.notna(rating) else -1.0
            rev = r.get("Reviews Count")
            rev_val = float(rev) if pd.notna(rev) else -1.0
            sal_max = r.get("Salary Max (Lacs)")
            has_sal = 1 if pd.notna(sal_max) else 0
            desc = str(r.get("Description", "") or "")
            desc_len = 0 if desc in ("N/A", "None", "nan") else len(desc)
            return (rating_val, rev_val, has_sal, desc_len)

        best_idx = max(indices, key=lambda i: _row_rank(df.loc[i]))
        canonical = df.loc[best_idx].to_dict()

        if "Location" in group_df.columns:
            canonical["Location"] = _merge_token_strings(group_df["Location"].tolist())
        if "Skills" in group_df.columns:
            canonical["Skills"] = _merge_token_strings(group_df["Skills"].tolist())

        # Ensure highest numeric Rating & Reviews Count are retained
        if "Rating" in group_df.columns and group_df["Rating"].notna().any():
            canonical["Rating"] = float(group_df["Rating"].max())
        if "Reviews Count" in group_df.columns and group_df["Reviews Count"].notna().any():
            max_rev_idx = group_df["Reviews Count"].idxmax()
            canonical["Reviews Count"] = float(group_df.loc[max_rev_idx, "Reviews Count"])
            if "Reviews" in group_df.columns:
                canonical["Reviews"] = group_df.loc[max_rev_idx, "Reviews"]

        # Prefer disclosed salary if canonical lacked one
        if (
            "Salary Max (Lacs)" in group_df.columns
            and pd.isna(canonical.get("Salary Max (Lacs)"))
            and group_df["Salary Max (Lacs)"].notna().any()
        ):
            sal_idx = group_df["Salary Max (Lacs)"].idxmax()
            for col in ("Salary", "Salary Min (Lacs)", "Salary Max (Lacs)"):
                if col in group_df.columns:
                    canonical[col] = group_df.loc[sal_idx, col]

        # Preserve highest-priority non-New status / NEW diff if columns exist
        if "Diff" in group_df.columns and (group_df["Diff"] == "NEW").any():
            canonical["Diff"] = "NEW"
        if "Status" in group_df.columns:
            priority = {"Offer": 5, "Interview": 4, "Applied": 3, "Saved": 2, "Rejected": 1, "New": 0}
            best_status = max(
                (str(s) for s in group_df["Status"].tolist()),
                key=lambda s: priority.get(s, 0),
            )
            canonical["Status"] = best_status

        merged_rows.append(canonical)

    result = pd.DataFrame(merged_rows)
    return result.reindex(columns=[c for c in df.columns if c in result.columns] + [c for c in result.columns if c not in df.columns])
