"""Run one site's collector on its own and write a review workbook.

Trial runner for the per-site collectors. Uses the same fetch + OCR as the
main pipeline, but does not touch run_ci.py, the merge step or the email.

Usage:
    python run_collector.py wowdeals                    # all live Abu Dhabi catalogs
    python run_collector.py wowdeals --max-catalogs 3   # quick check

Output: data/processed/collector_<site>_<YYYY-MM-DD_HHMM>.xlsx
    "<Site>"   - the offers, same 10 columns as the main Excel
    "Catalogs" - one row per catalog: store, dates, pages, rows, status
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from dataclasses import asdict
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from config.settings import CI_EXCEL_COLUMNS, PROCESSED_DIR
from src.web_scraper import WebScraper, load_sites

GST = dt.timezone(dt.timedelta(hours=4))
COLLECTORS = ("wowdeals",)


def write_workbook(path: Path, sheet: str, records: list, catalogs: list) -> int:
    df = pd.DataFrame(records)
    for col in CI_EXCEL_COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df = df[CI_EXCEL_COLUMNS]
    df["Price"] = pd.to_numeric(df["Price"], errors="coerce")
    cat = pd.DataFrame([asdict(c) for c in catalogs])

    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name=sheet, index=False)
        cat.to_excel(writer, sheet_name="Catalogs", index=False)

    wb = load_workbook(path)
    for ws in wb.worksheets:
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F497D")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for idx, column in enumerate(ws.columns, start=1):
            longest = max((len(str(c.value)) for c in column if c.value is not None), default=8)
            ws.column_dimensions[get_column_letter(idx)].width = min(max(longest + 2, 10), 60)
    wb.save(path)
    return len(df)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("site", choices=COLLECTORS)
    parser.add_argument("--max-catalogs", type=int, default=0, help="Only scrape the first N live catalogs")
    parser.add_argument("--no-cache", action="store_true", help="Ignore the OCR cache")
    args = parser.parse_args()

    from src.sites import wowdeals as collector

    site = next(s for s in load_sites() if s["site_id"] == collector.SITE_ID)
    started = dt.datetime.now(GST)
    scraper = WebScraper(use_cache=not args.no_cache)
    try:
        records, stats, catalogs = collector.collect(scraper, site, max_catalogs=args.max_catalogs)
    finally:
        scraper.close()

    out = Path(PROCESSED_DIR) / f"collector_{args.site}_{started:%Y-%m-%d_%H%M}.xlsx"
    rows = write_workbook(out, collector.SITE_NAME, records, catalogs)
    took = (dt.datetime.now(GST) - started).total_seconds()

    print()
    print(f"{collector.SITE_NAME}: {rows} row(s) in {took:.0f}s")
    print(f"  listing pages {stats['listing_pages']}, catalogs scraped {stats['catalogs']}, "
          f"expired skipped {stats['expired_catalogs_skipped']}, page images {stats['images']}")
    print(f"  prices found {stats['prices_detected']}, names built {stats['names_built']}, "
          f"skipped (no name) {stats['skipped_no_name']}")
    for err in stats["errors"][:5]:
        print(f"  error: {err}")
    print(f"Workbook: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
