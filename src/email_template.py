"""Clean, status-free email template for the delivered FlyerPulse Excel."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.settings import CI_EXCEL_COLUMNS, NO_EXPIRY_TEXT

_GOOD_STATUSES = {"OK", "COMPLETED", "SUCCESS", "DONE"}


def _format_duration(seconds: Any) -> str:
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return ""
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _site_reason(site: Dict[str, Any]) -> str:
    errors = site.get("errors") or []
    if not errors:
        return ""
    text = " ".join(str(errors[0]).split())
    return text[:180] + ("..." if len(text) > 180 else "")


def _coverage_sections(
    site_stats: List[Dict[str, Any]],
    site_counts: Dict[str, int],
) -> tuple[List[str], List[str]]:
    coverage: List[str] = []
    skipped: List[str] = []
    for site in site_stats:
        name = str(site.get("site") or "Unknown site")
        status = str(site.get("status") or "UNKNOWN").upper()
        count = site_counts.get(name)
        if count is None:
            try:
                count = int(site.get("records", 0) or 0)
            except (TypeError, ValueError):
                count = 0
        dur = _format_duration(site.get("duration_seconds"))
        dur_part = f" ({dur})" if dur else ""
        reason = _site_reason(site)
        line = f"- {name}: {status} - {count:,} offer(s){dur_part}"
        if reason:
            line += f" - {reason}"
        coverage.append(line)
        if status not in _GOOD_STATUSES:
            skipped.append(f"- {name} ({status}): {reason or 'no reason recorded'}")
    return coverage, skipped


def build_subject(now: dt.datetime, session_label: str, rows: int) -> str:
    return f"FlyerPulse | {now:%d %b %Y}, {now:%H:%M} GST | {rows:,} offers"


def build_body(
    excel_path: Path,
    rows: int,
    now: dt.datetime,
    session_label: str,
    site_stats: Optional[List[Dict[str, Any]]] = None,
    site_counts: Optional[Dict[str, int]] = None,
    run_meta: Optional[Dict[str, Any]] = None,
) -> str:
    columns = ", ".join(CI_EXCEL_COLUMNS)
    meta = run_meta or {}
    timing_lines = ""
    if meta.get("started_at") or meta.get("ended_at") or meta.get("duration_seconds") is not None:
        parts = []
        if meta.get("started_at"):
            parts.append(f"Started       : {str(meta['started_at'])[:19].replace('T', ' ')} GST")
        if meta.get("ended_at"):
            parts.append(f"Ended         : {str(meta['ended_at'])[:19].replace('T', ' ')} GST")
        dur_str = _format_duration(meta.get("duration_seconds"))
        if dur_str:
            parts.append(f"Duration      : {dur_str}")
        if parts:
            timing_lines = "\n" + "\n".join(parts)

    coverage_lines, skipped_lines = _coverage_sections(
        site_stats or [], site_counts or {}
    )
    coverage_block = ""
    if coverage_lines:
        coverage_block = (
            "\nWebsite coverage\n"
            "----------------\n"
            + "\n".join(coverage_lines)
            + "\n"
        )
    skipped_block = ""
    if skipped_lines:
        skipped_block = (
            "\nSkipped / incomplete websites\n"
            "-----------------------------\n"
            + "\n".join(skipped_lines)
            + "\n"
        )
    quality_block = ""
    if site_stats:
        prices = sum(int(s.get("prices_detected", 0) or 0) for s in site_stats)
        named = sum(int(s.get("names_built", 0) or 0) for s in site_stats)
        skipped_rows = sum(int(s.get("skipped_no_name", 0) or 0) for s in site_stats)
        stacked_rows = sum(int(s.get("stacked_prices_skipped", 0) or 0) for s in site_stats)
        dated_catalogs = sum(int(s.get("validity_from_listing", 0) or 0) for s in site_stats)
        all_catalogs = sum(int(s.get("catalogs", 0) or 0) for s in site_stats)
        expired_catalogs = sum(int(s.get("expired_catalogs_skipped", 0) or 0) for s in site_stats)
        if prices or named or skipped_rows:
            quality_block = (
                "\nData quality\n"
                "------------\n"
                f"Price blocks found           : {prices:,}\n"
                f"Product names built          : {named:,}\n"
                f"Rows skipped (no valid name) : {skipped_rows:,}\n"
                f"Stacked old prices ignored   : {stacked_rows:,}\n"
                f"Catalogs dated from listing  : {dated_catalogs:,} of {all_catalogs:,}\n"
                f"Expired catalogs skipped     : {expired_catalogs:,}\n"
            )
    return f"""Assalam-o-Alaikum,

FlyerPulse run finished. The Excel is attached.

Summary
-------
Run session   : {session_label}
Generated at  : {now:%d %b %Y}, {now:%H:%M} GST{timing_lines}
Unique offers : {rows:,}
Workbook      : {excel_path.name}
Columns       : {len(CI_EXCEL_COLUMNS)} ({columns})

What is included
----------------
- Only currently active offers.
- Expired offers are removed.
- Offers without an expiry are kept and marked as "{NO_EXPIRY_TEXT}".
- The same offer found on more than one site appears once (offer-level dedupe).
{coverage_block}{skipped_block}{quality_block}
The workbook contains a single sheet: Master Catalog.

Regards,
FlyerPulse
"""
