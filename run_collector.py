"""Run one site's collector on its own, write its workbook, optionally email it.

Separate from the old pipeline: does not use run_ci.py, merge_shards.py or
email_report.py. It reuses WebScraper (fetch + OCR) and src/notifier.send_email
without changing them.

Usage:
    python run_collector.py wowdeals                    # all live Abu Dhabi catalogs
    python run_collector.py d4d --max-catalogs 3        # quick check
    python run_collector.py d4d --email                 # also email the workbook

Each site writes its own file: data/processed/FlyerPulse_<Site>_<YYYY-MM-DD_HHMM>.xlsx
    "<Site>"   - clean offers, the same 10 columns as the main Excel
    "Removed"  - rows taken out, with the original OCR text and the reason
    "Catalogs" - one row per catalog: store, dates, pages, rows, status
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import importlib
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
# command-line name -> collector module (each has SITE_ID, SITE_NAME and collect())
COLLECTORS = {
    "wowdeals": "src.sites.wowdeals",
    "d4d": "src.sites.d4d",
    "clicflyer": "src.sites.clicflyer",
    "shoppinginformer": "src.sites.shoppinginformer",
    "leafletstore": "src.sites.leafletstore",
}
REMOVED_COLUMNS = ["Removed Because", "Original OCR Text", "Product Name", "Pack Size / Unit",
                   "Price", "Promo Validity", "Page", "Link"]


def _frame(rows: list, columns: list) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    for col in columns:
        if col not in df.columns:
            df[col] = ""
    df = df[columns]
    if "Price" in df.columns:
        df["Price"] = pd.to_numeric(df["Price"], errors="coerce")
    return df


def write_workbook(path: Path, sheet: str, records: list, removed: list, catalogs: list) -> int:
    offers = _frame(records, CI_EXCEL_COLUMNS)
    gone = _frame(removed, REMOVED_COLUMNS)
    cats = pd.DataFrame([asdict(c) for c in catalogs])

    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        offers.to_excel(writer, sheet_name=sheet, index=False)
        gone.to_excel(writer, sheet_name="Removed", index=False)
        cats.to_excel(writer, sheet_name="Catalogs", index=False)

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
    return len(offers)


def summary_text(site_name: str, rows: int, stats: dict, removed: list, catalogs: list,
                 started: dt.datetime, ended: dt.datetime, workbook: Path) -> str:
    reasons = collections.Counter(r.get("Removed Because", "") for r in removed)
    minutes, seconds = divmod(int((ended - started).total_seconds()), 60)
    scraped = [c for c in catalogs if c.status == "ok"]
    lines = [
        "Assalam-o-Alaikum,",
        "",
        f"The {site_name} run finished. The Excel is attached.",
        "",
        "Summary",
        "-------",
        f"Started        : {started:%Y-%m-%d %H:%M} GST",
        f"Duration       : {minutes}m {seconds}s",
        f"Clean offers   : {rows:,}  (sheet '{site_name}')",
        f"Catalogs read  : {len(scraped)}  (expired skipped: {stats.get('expired_catalogs_skipped', 0)})",
        f"Flyer pages    : {stats.get('images', 0):,}",
        "",
        "Data quality",
        "------------",
        f"Rows read by OCR          : {stats.get('ocr_rows', 0):,}",
        f"Removed (sheet 'Removed') : {stats.get('removed_rows', 0):,}",
    ]
    for reason, count in reasons.most_common():
        lines.append(f"  - {reason}: {count:,}")
    lines += [
        f"Duplicates merged         : {stats.get('duplicate_rows', 0):,}",
        "",
        "Weight / pack size is in its own column. Every row carries its catalog's validity.",
        "Sheet 'Catalogs' lists every catalog with its pages and rows.",
    ]
    if stats.get("errors"):
        lines += ["", "Problems", "--------"] + [f"- {e}" for e in stats["errors"][:10]]
    lines += ["", f"Workbook: {workbook.name}", "", "Regards,", "FlyerPulse"]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("site", choices=sorted(COLLECTORS))
    parser.add_argument("--max-catalogs", type=int, default=0, help="Only scrape the first N live catalogs")
    parser.add_argument("--no-cache", action="store_true", help="Ignore the OCR cache")
    parser.add_argument("--email", action="store_true", help="Email the workbook (needs SMTP_* and MAIL_TO)")
    args = parser.parse_args()

    from src.sites import clean

    collector = importlib.import_module(COLLECTORS[args.site])
    file_tag = getattr(collector, "FILE_TAG", collector.SITE_NAME)

    hint = clean.is_available()
    if hint:
        print(f"[warn] {hint}. Run: pip install -r requirements-collectors.txt", flush=True)

    site = next(s for s in load_sites() if s["site_id"] == collector.SITE_ID)
    started = dt.datetime.now(GST)
    scraper = WebScraper(use_cache=not args.no_cache)
    try:
        records, stats, catalogs, removed = collector.collect(scraper, site, max_catalogs=args.max_catalogs)
    finally:
        scraper.close()
    ended = dt.datetime.now(GST)

    out = Path(PROCESSED_DIR) / f"FlyerPulse_{file_tag}_{started:%Y-%m-%d_%H%M}.xlsx"
    rows = write_workbook(out, collector.SITE_NAME, records, removed, catalogs)
    body = summary_text(collector.SITE_NAME, rows, stats, removed, catalogs, started, ended, out)
    print()
    print(body)

    if args.email:
        from src.notifier import send_email

        label = "Morning Run" if started.hour < 12 else "Evening Run"
        subject = f"FlyerPulse {collector.SITE_NAME} - {label} - {started:%d %b %Y} - {rows:,} offers"
        send_email(subject, body, out)
        print(f"Email sent: {subject}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
