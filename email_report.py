"""Send the final FlyerPulse Excel with the clean summary template."""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

import pandas as pd

from src.email_template import build_body, build_subject
from src.notifier import send_email

GST = dt.timezone(dt.timedelta(hours=4))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--excel", required=True)
    parser.add_argument("--stats", default=None, help="Optional site-status JSON from merge_shards.py")
    parser.add_argument("--session-label", default=None)
    args = parser.parse_args()

    path = Path(args.excel)
    if not path.exists():
        raise FileNotFoundError(path)

    stats_path = Path(args.stats) if args.stats else path.with_name(
        path.stem + "_SITE_STATS.json"
    )
    site_stats = []
    run_meta = {}
    if stats_path.exists():
        try:
            payload = json.loads(stats_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                site_stats = payload.get("sites", [])
                run_meta = {
                    k: payload[k]
                    for k in ("started_at", "ended_at", "duration_seconds")
                    if payload.get(k) is not None
                }
            else:
                site_stats = payload
            if not isinstance(site_stats, list):
                site_stats = []
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] Could not read site stats {stats_path.name}: {exc}", flush=True)
    else:
        print(f"[warn] Site stats not found: {stats_path.name}", flush=True)

    book = pd.ExcelFile(path)
    sheet = "Master Catalog" if "Master Catalog" in book.sheet_names else book.sheet_names[0]
    frame = pd.read_excel(path, sheet_name=sheet)
    rows = len(frame)
    site_counts = {}
    if "Source Site" in frame.columns:
        site_counts = {
            str(site): int(count)
            for site, count in frame["Source Site"].fillna("Unknown").astype(str).value_counts().items()
        }

    now = dt.datetime.now(GST)
    label = args.session_label or ("Morning Run" if now.hour < 12 else "Evening Run")

    send_email(
        subject=build_subject(now, label, rows),
        body=build_body(
            path, rows, now, label,
            site_stats=site_stats,
            site_counts=site_counts,
            run_meta=run_meta,
        ),
        attachment_path=path,
    )
    print(f"Email sent: {path.name} ({rows} offers)", flush=True)


if __name__ == "__main__":
    main()
