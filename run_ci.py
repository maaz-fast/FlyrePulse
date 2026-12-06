"""
FlyerPulse CI entry point.

Used by .github/workflows/flyerpulse.yml for the 06:00 / 18:00 Asia/Dubai runs.
Flow: scrape configured websites -> eliminate expired records -> write fresh Excel
-> email the workbook via Gmail SMTP.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

from config.settings import CI_OUTPUT_DIR, DEFAULT_MAX_LISTING_PAGES
from src.excel_exporter_ci import CIExcelExporter
from src.notifier import send_email
from src.web_scraper import WebScraper, load_sites


GST = dt.timezone(dt.timedelta(hours=4))


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _format_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def build_summary(
    session_label: str,
    started_gst: dt.datetime,
    ended_gst: dt.datetime,
    duration_seconds: float,
    records: List[Dict[str, Any]],
    stats: List[Dict[str, Any]],
    output_path: Path,
    mode: str,
    rows_written: int,
    interrupted: bool = False,
) -> str:
    total_errors = sum(len(s.get("errors", [])) for s in stats)
    prices_seen = sum(int(s.get("prices_detected", 0) or 0) for s in stats)
    names_built = sum(int(s.get("names_built", 0) or 0) for s in stats)
    skipped_names = sum(int(s.get("skipped_no_name", 0) or 0) for s in stats)
    stacked_prices = sum(int(s.get("stacked_prices_skipped", 0) or 0) for s in stats)
    expired_images = sum(int(s.get("expired_images", 0) or 0) for s in stats)
    expired_catalogs = sum(int(s.get("expired_catalogs_skipped", 0) or 0) for s in stats)
    dated_catalogs = sum(int(s.get("validity_from_listing", 0) or 0) for s in stats)
    title = "FlyerPulse run stopped by user" if interrupted else "FlyerPulse run completed"
    lines = [
        f"{title}: {session_label}",
        f"Mode: {mode}",
        f"Shard: {stats[0].get('shard', '1/1') if stats else '1/1'}",
        f"Started (Asia/Dubai): {started_gst:%Y-%m-%d %H:%M:%S}",
        f"Ended (Asia/Dubai): {ended_gst:%Y-%m-%d %H:%M:%S}",
        f"Duration: {_format_duration(duration_seconds)} ({duration_seconds:.1f}s)",
        f"Records extracted: {len(records)}",
        f"Rows written to Excel: {rows_written}",
        f"Excel file: {output_path.name}",
        "",
        "Site summary:",
    ]
    for s in stats:
        dur = float(s.get("duration_seconds", 0) or 0)
        lines.append(
            f"- {s.get('site')} [{s.get('status', 'OK')}]: "
            f"{s.get('records', 0)} record(s), "
            f"{_format_duration(dur)}, "
            f"{s.get('names_built', 0)} name(s) built, "
            f"{s.get('skipped_no_name', 0)} skipped (no valid name), "
            f"{s.get('listing_pages', 0)} listing page(s), "
            f"{s.get('catalogs', 0)} catalog(s), "
            f"{s.get('images', 0)} image(s), "
            f"{s.get('cached_images', 0)} cached, "
            f"{s.get('duplicate_images', 0)} duplicate skipped, "
            f"{len(s.get('errors', []))} error(s)"
        )
    lines.append("")
    lines.append("Product-name QC:")
    lines.append(f"- Price blocks detected: {prices_seen}")
    lines.append(f"- Product names built: {names_built}")
    lines.append(f"- Rows skipped (no valid product name): {skipped_names}")
    lines.append(f"- Stacked old \"was\" prices ignored: {stacked_prices}")
    lines.append(f"- Expired flyer pages skipped: {expired_images}")
    lines.append(f"- Expired catalogs skipped (from listing): {expired_catalogs}")
    lines.append(f"- Catalogs dated from their listing card: {dated_catalogs}")
    lines.append("")
    lines.append(f"Total errors: {total_errors}")
    lines.append("Expired records were eliminated. Records without expiry were kept and marked in Promo Validity.")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-email", action="store_true", help="Skip SMTP email (useful for local testing)")
    parser.add_argument("--full", action="store_true", help="Full active coverage: all pagination, catalogs and page images")
    parser.add_argument("--max-catalogs", type=int, default=None)
    parser.add_argument("--max-pages", type=int, default=None)
    parser.add_argument("--max-listing-pages", type=int, default=None)
    parser.add_argument("--workers", type=int, default=None, help="OCR worker processes")
    parser.add_argument("--fetch-workers", type=int, default=None, help="Image fetch threads per site")
    parser.add_argument("--site-workers", type=int, default=None, help="Sites scraped in parallel")
    parser.add_argument("--site-shard", type=int, default=0, help="Zero-based shard index")
    parser.add_argument("--shard-total", type=int, default=1, help="Number of parallel catalog shards")
    parser.add_argument(
        "--site-timeout-minutes",
        type=int,
        default=None,
        help="Hard timeout per site (prevents one hung site from blocking the run)",
    )
    args = parser.parse_args()

    now_gst = dt.datetime.now(GST)
    run_started_mono = time.monotonic()
    session_label = "Morning Run" if now_gst.hour < 12 else "Evening Run"
    mode = "Full active coverage" if args.full else "Quick sample"
    suffix = "_FULL" if args.full else ""
    shard_total = max(1, args.shard_total)
    shard_index = min(max(0, args.site_shard), shard_total - 1) if shard_total > 1 else 0
    if shard_total > 1:
        suffix += f"_SHARD{shard_index + 1}OF{shard_total}"
    output_name = f"FlyerPulse_{now_gst:%Y-%m-%d}_{now_gst:%H%M}{suffix}.xlsx"
    output_path = Path(CI_OUTPUT_DIR) / output_name

    if args.full:
        max_catalogs = 0
        max_pages = 0
        max_listing_pages = (
            args.max_listing_pages
            if args.max_listing_pages is not None
            else _int_env("MAX_LISTING_PAGES", DEFAULT_MAX_LISTING_PAGES)
        )
    else:
        max_catalogs = args.max_catalogs or _int_env("MAX_CATALOGS", 3)
        max_pages = args.max_pages or _int_env("MAX_PAGES_PER_CATALOG", 5)
        max_listing_pages = 1

    sites = load_sites()
    ocr_workers = args.workers if args.workers is not None else _int_env("OCR_WORKERS", 4)
    fetch_workers = (
        args.fetch_workers
        if args.fetch_workers is not None
        else _int_env("FETCH_WORKERS", 8)
    )
    site_workers = (
        args.site_workers
        if args.site_workers is not None
        else _int_env("SITE_WORKERS", 6)
    )
    site_workers = max(1, min(site_workers, len(sites) or 1))
    site_timeout = (
        (args.site_timeout_minutes * 60)
        if args.site_timeout_minutes is not None
        else _int_env("SITE_TIMEOUT_MINUTES", 75) * 60
    )
    print(
        f"[main] parallel: sites={site_workers}, ocr_workers={ocr_workers}, "
        f"fetch_workers={fetch_workers}, shard={shard_index + 1}/{shard_total}, "
        f"site_timeout_min={site_timeout // 60}",
        flush=True,
    )

    exporter = CIExcelExporter()
    partial_path = output_path.with_name(output_path.stem + "_PARTIAL.xlsx")
    checkpoint_lock = threading.RLock()
    last_checkpoint = [0.0]
    records_by_site: Dict[str, List[Dict[str, Any]]] = {}
    stats_by_site: Dict[str, Dict[str, Any]] = {}

    def update_site(site_name: str, site_records: List[Dict[str, Any]], site_stats: Dict[str, Any]) -> None:
        with checkpoint_lock:
            records_by_site[site_name] = list(site_records)
            stats_by_site[site_name] = dict(site_stats)

    def write_checkpoint(force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - last_checkpoint[0] < 60:
            return
        last_checkpoint[0] = now
        with checkpoint_lock:
            combined_records = [
                record
                for site_records in records_by_site.values()
                for record in site_records
            ]
            combined_stats = list(stats_by_site.values())
            if not combined_records and not combined_stats:
                return
            try:
                exporter.export(
                    combined_records, combined_stats, partial_path, session_label
                )
                print(
                    f"[checkpoint] {partial_path.name}: {len(combined_records)} record(s)",
                    flush=True,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] Checkpoint write failed: {exc}", flush=True)

    def checkpoint_callback(site_records: List[Dict[str, Any]], site_stats: Dict[str, Any]) -> None:
        update_site(str(site_stats.get("site", "unknown")), site_records, site_stats)
        write_checkpoint(force=False)

    scraper = WebScraper(
        max_catalogs=max_catalogs,
        max_pages_per_catalog=max_pages,
        max_listing_pages=max_listing_pages,
        ocr_workers=ocr_workers,
        fetch_workers=fetch_workers,
        checkpoint_callback=checkpoint_callback,
        shard_index=shard_index,
        shard_total=shard_total,
    )

    all_records: List[Dict[str, Any]] = []
    all_stats: List[Dict[str, Any]] = []
    interrupted = False
    site_results: "queue.Queue[tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]]" = queue.Queue()
    completed_sites: set[str] = set()
    site_slots = threading.Semaphore(site_workers)

    def run_site(site: Dict[str, Any]) -> None:
        name = str(site.get("name") or site.get("site_id") or "site")
        with site_slots:
            try:
                records, stats = scraper.scrape_site(site)
            except Exception as exc:  # noqa: BLE001
                records, stats = [], {
                    "site": name,
                    "status": "FAILED",
                    "errors": [str(exc)],
                }
        site_results.put((site, records, stats))

    # Daemon workers + polling: one stuck site can never block the whole run.
    for site in sites:
        threading.Thread(target=run_site, args=(site,), daemon=True).start()

    deadline = time.monotonic() + site_timeout
    remaining = len(sites)
    try:
        while remaining > 0:
            wait = deadline - time.monotonic()
            if wait <= 0:
                break
            try:
                site, records, stats = site_results.get(timeout=min(2.0, wait))
            except queue.Empty:
                continue

            name = str(site.get("name"))
            completed_sites.add(name)
            all_records.extend(records)
            all_stats.append(stats)
            update_site(name, records, stats)
            write_checkpoint(force=True)
            remaining -= 1
            if stats.get("status") == "INTERRUPTED":
                interrupted = True

        if remaining > 0:
            print(
                f"[main] site timeout after {site_timeout // 60} min; "
                f"finalising with {remaining} site(s) unfinished",
                flush=True,
            )
            for site in sites:
                name = str(site.get("name"))
                if name in completed_sites:
                    continue
                stats = {
                    "site": name,
                    "shard": f"{shard_index + 1}/{shard_total}",
                    "status": "TIMEOUT",
                    "started_at": now_gst.isoformat(),
                    "ended_at": dt.datetime.now(GST).isoformat(),
                    "duration_seconds": round(time.monotonic() - run_started_mono, 1),
                    "errors": [f"site exceeded {site_timeout // 60} min hard limit"],
                }
                all_stats.append(stats)
                update_site(name, [], stats)
            write_checkpoint(force=True)
    except KeyboardInterrupt:  # pragma: no cover - main-thread Ctrl+C
        interrupted = True
        print("[main] interrupted; finalising partial results", flush=True)
    finally:
        scraper.save_cache()
        scraper.close()

    try:
        output_path, rows_written = exporter.export(
            all_records, all_stats, output_path, session_label
        )
    except KeyboardInterrupt:  # pragma: no cover - second Ctrl+C
        print(
            "[warn] Interrupted during Excel write; keeping any file already created.",
            flush=True,
        )
        output_path, rows_written = output_path, 0

    ended_gst = dt.datetime.now(GST)
    duration_seconds = round(time.monotonic() - run_started_mono, 1)
    effective_mode = f"{mode} (interrupted)" if interrupted else mode
    summary = build_summary(
        session_label, now_gst, ended_gst, duration_seconds, all_records, all_stats,
        output_path, effective_mode, rows_written, interrupted,
    )
    print(summary, flush=True)

    stats_path = output_path.with_name(output_path.stem + "_SITE_STATS.json")
    try:
        stats_path.write_text(
            json.dumps(
                {
                    "generated_at": ended_gst.isoformat(),
                    "started_at": now_gst.isoformat(),
                    "ended_at": ended_gst.isoformat(),
                    "duration_seconds": duration_seconds,
                    "session_label": session_label,
                    "mode": effective_mode,
                    "shard": f"{shard_index + 1}/{shard_total}",
                    "records": len(all_records),
                    "rows_written": rows_written,
                    "interrupted": interrupted,
                    "sites": all_stats,
                },
                indent=2,
                ensure_ascii=False,
                default=str,
            ),
            encoding="utf-8",
        )
        print(f"[stats] {stats_path.name}", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] Could not write site stats: {exc}", flush=True)

    print(
        "SUMMARY_JSON=" + json.dumps({
            "records": len(all_records),
            "rows_written": rows_written,
            "sites": len(all_stats),
            "errors": sum(len(s.get("errors", [])) for s in all_stats),
            "duration_seconds": duration_seconds,
            "mode": effective_mode,
            "interrupted": interrupted,
            "excel": str(output_path),
            "partial_excel": str(partial_path),
            "shard": f"{shard_index + 1}/{shard_total}",
        }),
        flush=True,
    )

    if not args.no_email and os.environ.get("SKIP_EMAIL_IN_PYTHON") != "1":
        try:
            send_email(
                subject=(
                    f"FlyerPulse {session_label} ({effective_mode}) - "
                    f"{now_gst:%Y-%m-%d %H:%M} GST"
                ),
                body=summary,
                attachment_path=output_path,
            )
            print("Email sent successfully.", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] Email failed but Excel was written: {exc}", flush=True)


if __name__ == "__main__":
    main()
