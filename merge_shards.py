"""Merge parallel FlyerPulse shard workbooks into one clean final Excel file."""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

from config.settings import CI_OUTPUT_DIR
from src.excel_exporter_ci import CIExcelExporter

GST = dt.timezone(dt.timedelta(hours=4))

_STATUS_RANK = {
    "FAILED": 60,
    "TIMEOUT": 50,
    "INTERRUPTED": 40,
    "DEGRADED": 30,
    "UNKNOWN": 20,
    "OK": 10,
    "COMPLETED": 10,
    "SUCCESS": 10,
    "DONE": 10,
}


def _status_rank(status: str) -> int:
    return _STATUS_RANK.get(status.upper(), 20)


def load_site_stats(input_dir: Path) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Combine per-shard site-status JSON files into one site summary and run metadata."""
    aggregated: Dict[str, Dict[str, Any]] = {}
    run_starts: List[dt.datetime] = []
    run_ends: List[dt.datetime] = []
    shard_durations: List[float] = []

    for path in sorted(input_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] Could not read {path.name}: {exc}", flush=True)
            continue

        if isinstance(payload, dict):
            for stamp, bucket in (("started_at", run_starts), ("ended_at", run_ends)):
                raw_ts = payload.get(stamp)
                if raw_ts:
                    try:
                        bucket.append(dt.datetime.fromisoformat(str(raw_ts)))
                    except ValueError:
                        pass
            if payload.get("duration_seconds") is not None:
                try:
                    shard_durations.append(float(payload["duration_seconds"]))
                except (TypeError, ValueError):
                    pass

        entries = payload.get("sites", []) if isinstance(payload, dict) else payload
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("site") or entry.get("site_id") or "Unknown site")
            item = aggregated.setdefault(name, {
                "site": name,
                "status": "",
                "shards": 0,
                "duration_seconds": 0.0,
                "shard_seconds_total": 0.0,
                "records": 0,
                "catalogs": 0,
                "images": 0,
                "cached_images": 0,
                "duplicate_images": 0,
                "prices_detected": 0,
                "names_built": 0,
                "skipped_no_name": 0,
                "stacked_prices_skipped": 0,
                "expired_images": 0,
                "expired_catalogs_skipped": 0,
                "validity_from_listing": 0,
                "errors": [],
            })
            item["shards"] += 1
            try:
                dur = float(entry.get("duration_seconds", 0) or 0)
                item["duration_seconds"] = round(max(item["duration_seconds"], dur), 1)
                item["shard_seconds_total"] = round(item["shard_seconds_total"] + dur, 1)
            except (TypeError, ValueError):
                pass
            for key in (
                "records", "catalogs", "images", "cached_images",
                "duplicate_images", "prices_detected", "names_built",
                "skipped_no_name", "stacked_prices_skipped", "expired_images",
                "expired_catalogs_skipped", "validity_from_listing",
            ):
                try:
                    item[key] += int(entry.get(key, 0) or 0)
                except (TypeError, ValueError):
                    pass
            for error in entry.get("errors") or []:
                text = " ".join(str(error).split())
                if text and text not in item["errors"]:
                    item["errors"].append(text)
            status = str(entry.get("status") or "UNKNOWN").upper()
            if not item["status"] or _status_rank(status) > _status_rank(item["status"]):
                item["status"] = status

    for item in aggregated.values():
        if not item["status"]:
            item["status"] = "UNKNOWN"

    run_meta: Dict[str, Any] = {}
    if run_starts:
        run_meta["started_at"] = min(run_starts).isoformat()
    if run_ends:
        run_meta["ended_at"] = max(run_ends).isoformat()
    if run_starts and run_ends:
        run_meta["duration_seconds"] = round(
            max(0.0, (max(run_ends) - min(run_starts)).total_seconds()), 1
        )
    elif shard_durations:
        run_meta["duration_seconds"] = round(max(shard_durations), 1)

    return sorted(aggregated.values(), key=lambda item: item["site"].lower()), run_meta


def _select_workbooks(input_dir: Path) -> List[Path]:
    """Skip *_PARTIAL.xlsx when the shard also produced its final workbook."""
    all_files = sorted(input_dir.glob("*.xlsx"))
    selected: List[Path] = []
    for path in all_files:
        if path.stem.endswith("_PARTIAL"):
            final_sibling = path.with_name(path.stem[:-8] + ".xlsx")
            if final_sibling.exists():
                continue
        selected.append(path)
    return selected


def merge(input_dir: Path, output_path: Path, session_label: str) -> tuple[Path, int]:
    files = _select_workbooks(input_dir)
    if not files:
        raise FileNotFoundError(f"No shard workbooks found in {input_dir}")

    records: List[Dict[str, Any]] = []
    for path in files:
        master = pd.read_excel(path, sheet_name="Master Catalog")
        records.extend(master.to_dict("records"))

    print(f"[merge] {len(files)} shard workbook(s), {len(records)} raw record(s)", flush=True)
    final_path, rows = CIExcelExporter().export(records, [], output_path, session_label)
    print(f"[merge] wrote {final_path.name}: {rows} unique offer(s)", flush=True)

    site_stats, run_meta = load_site_stats(input_dir)
    if site_stats:
        stats_path = final_path.with_name(final_path.stem + "_SITE_STATS.json")
        stats_payload: Dict[str, Any] = {
            "generated_at": dt.datetime.now(GST).isoformat(),
            "session_label": session_label,
            **run_meta,
            "sites": site_stats,
        }
        stats_path.write_text(
            json.dumps(
                stats_payload,
                indent=2,
                ensure_ascii=False,
                default=str,
            ),
            encoding="utf-8",
        )
        print(f"[merge] site stats: {stats_path.name}", flush=True)

    return final_path, rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", default="data/shards")
    parser.add_argument("--output", default=None)
    parser.add_argument("--session-label", default=None)
    args = parser.parse_args()

    now = dt.datetime.now(GST)
    label = args.session_label or ("Morning Run" if now.hour < 12 else "Evening Run")
    output = Path(args.output) if args.output else (
        Path(CI_OUTPUT_DIR) / f"FlyerPulse_{now:%Y-%m-%d}_{now:%H%M}_FULL.xlsx"
    )
    merge(Path(args.input_dir), output, label)


if __name__ == "__main__":
    main()
