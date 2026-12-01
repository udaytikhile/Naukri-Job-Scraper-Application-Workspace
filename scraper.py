"""Naukri Job Scraper — CLI entry point delegating to engine.py."""
import os
import shutil
import sys

from engine import _abs, parse_jobs, save_outputs, scrape_html


def main():
    query = input("🔍 Enter job search query (e.g. Data Analysis): ").strip()
    if not query:
        print("❌ No query entered. Exiting.")
        sys.exit(1)

    pages_raw = input("📄 Number of pages to scrape (default 5): ").strip()
    pages = int(pages_raw) if pages_raw.isdigit() and int(pages_raw) > 0 else 5

    print(f"\n🚀 Scraping '{query}' — {pages} pages from Naukri.com\n")
    data_dir = _abs("data")

    try:
        file_count, logs = scrape_html(query, pages=pages, data_dir=data_dir)
        for line in logs:
            print(line)
        print(f"\n✅ Scraped {file_count} job cards total")
    except Exception as e:
        print(f"❌ Browser error: {e}")
        sys.exit(1)

    print("📊 Parsing job data...")
    df = parse_jobs(data_dir=data_dir)

    if df.empty:
        print("❌ No jobs found. Try a different query.")
        sys.exit(1)

    paths = save_outputs(df, query)
    print(f"\n✅ Done! Extracted {len(df)} unique jobs ({len(df.columns)} columns)")
    for fmt, path in paths.items():
        print(f"   📁 [{fmt.upper()}] {path}")

    delete = input("\n🗑️  Delete HTML data folder? (y/n, default n): ").strip().lower()
    if delete == "y" and os.path.exists(data_dir):
        shutil.rmtree(data_dir)
        print("   Deleted data/ folder")

    try:
        os.startfile(paths["csv"])
    except Exception:
        pass


if __name__ == "__main__":
    main()
