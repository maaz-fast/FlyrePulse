"""
Scheduled Execution Pipeline
100% Local & Offline Extraction - Zero API Keys
Flow:
  1. Load enabled target websites from config/target_websites.xlsx (or .txt/.json)
  2. Download new flyers (skipping already-processed flyers) into data/raw/
  3. Extract product + price records locally in parallel (PyMuPDF / RapidOCR)
  4. Append & deduplicate into data/processed/Master_Catalog.xlsx (with Sample PDF & Today tabs)
  5. Archive downloaded flyers to data/archive/<YYYY-MM-DD_HHMM>/<store>/
"""

import datetime
import hashlib
import json
import os
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, Any, List, Set, Optional, Tuple

# Add project root to path
sys.path.append(str(Path(__file__).resolve().parent.parent))

from config.settings import (
    RAW_PDF_DIR,
    ARCHIVE_DIR,
    MASTER_EXCEL_PATH,
    PROCESSED_HISTORY_PATH,
)
from src.site_loader import load_target_sites
from src.downloader import TargetSiteDownloader, slugify
from src.extractor import LocalDynamicPDFExtractor
from src.excel_exporter import MasterExcelExporter


_WORKER_EXTRACTOR: Optional[LocalDynamicPDFExtractor] = None


def _init_worker() -> None:
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    os.environ.setdefault("MKL_NUM_THREADS", "2")
    global _WORKER_EXTRACTOR
    _WORKER_EXTRACTOR = LocalDynamicPDFExtractor()


def _extract_pdf_worker(pdf_path_str: str) -> Tuple[str, List[Dict[str, Any]]]:
    global _WORKER_EXTRACTOR
    if _WORKER_EXTRACTOR is None:
        _WORKER_EXTRACTOR = LocalDynamicPDFExtractor()
    records = _WORKER_EXTRACTOR.process_file(pdf_path_str)
    return pdf_path_str, records


def _load_processed_history(history_path: Path = PROCESSED_HISTORY_PATH) -> Dict[str, Any]:
    if history_path.exists():
        try:
            return json.loads(history_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"processed": {}}


def _save_processed_history(history: Dict[str, Any], history_path: Path = PROCESSED_HISTORY_PATH) -> None:
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(json.dumps(history, indent=2), encoding="utf-8")


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _archive_file(pdf_path: Path, archive_root: Path, timestamp_tag: str, store_name: str) -> None:
    dest_dir = archive_root / timestamp_tag / slugify(store_name, 30)
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(str(pdf_path), str(dest_dir / pdf_path.name))
    meta_path = pdf_path.with_suffix(".meta.json")
    if meta_path.exists():
        shutil.move(str(meta_path), str(dest_dir / meta_path.name))


def _read_meta(pdf_path: Path) -> Dict[str, Any]:
    meta_path = pdf_path.with_suffix(".meta.json")
    if meta_path.exists():
        try:
            return json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def run_pipeline(
    session_name: Optional[str] = None,
    download: bool = True,
    archive_downloaded: bool = True,
    max_workers: Optional[int] = None,
):
    now = datetime.datetime.now()
    if session_name is None:
        session_name = "Morning Run" if now.hour < 14 else "Evening Run"

    timestamp_tag = now.strftime("%Y-%m-%d_%H%M")
    print("=" * 65)
    print(" FLYERPULSE - AUTOMATED FLYER DATA EXTRACTION (100% LOCAL OCR)")
    print(f" Run Session : {session_name} ({timestamp_tag})")
    print("=" * 65)

    history = _load_processed_history()
    processed_map: Dict[str, Any] = history.setdefault("processed", {})
    processed_keys: Set[str] = set(processed_map.keys())

    # 1. Download new flyers from configured Excel/TXT sites
    if download:
        sites = load_target_sites()
        print(f"[*] Loaded {len(sites)} active site(s) from configuration.")
        if sites:
            downloader = TargetSiteDownloader(RAW_PDF_DIR, ARCHIVE_DIR)
            downloader.download_all(sites, timestamp_tag, processed_keys=processed_keys)

    # 2. Discover local PDFs in data/raw/
    candidates = sorted(RAW_PDF_DIR.glob("*.pdf"))
    if not candidates:
        print("[!] No PDF files found in data/raw/.")
        # Still refresh workbook tabs if Master Catalog already exists
        if MASTER_EXCEL_PATH.exists():
            MasterExcelExporter(MASTER_EXCEL_PATH).export_records([], session_label=session_name)
        return

    exporter = MasterExcelExporter(MASTER_EXCEL_PATH)
    to_process: List[Tuple[Path, str, Dict[str, Any]]] = []

    for pdf_path in candidates:
        meta = _read_meta(pdf_path)
        flyer_key = meta.get("flyer_key") or f"sha256:{_file_sha256(pdf_path)}"
        if flyer_key in processed_keys:
            print(f"[skip] '{pdf_path.name}' already extracted earlier ({flyer_key}).")
            if archive_downloaded and pdf_path.with_suffix(".meta.json").exists():
                _archive_file(pdf_path, ARCHIVE_DIR, timestamp_tag, meta.get("store_name", "site"))
            continue
        to_process.append((pdf_path, flyer_key, meta))

    if not to_process:
        print("[!] No new PDFs to extract.")
        if MASTER_EXCEL_PATH.exists():
            exporter.export_records([], session_label=session_name)
        return

    # Process smallest PDFs first so quick flyers finish and persist early
    to_process.sort(key=lambda item: item[0].stat().st_size)

    # 3. Extract in parallel across CPU cores and flush in batches
    workers = max_workers or min(3, max(1, (os.cpu_count() or 4) // 4), len(to_process))
    print(f"\n[*] Extracting {len(to_process)} PDF(s) using {workers} local worker(s)...", flush=True)

    lookup = {str(p): (p, key, meta) for p, key, meta in to_process}
    batch_records: List[Dict[str, Any]] = []
    batch_done: List[Tuple[Path, str, Dict[str, Any], int]] = []
    total_extracted = 0
    completed_count = 0

    def _flush_batch(final: bool = False) -> None:
        nonlocal batch_records, batch_done
        if batch_records or final:
            exporter.export_records(
                batch_records,
                session_label=session_name,
                deduplicate=True,
                apply_style=final,
            )
        for p_file, f_key, f_meta, cnt in batch_done:
            processed_map[f_key] = {
                "file": p_file.name,
                "store_name": f_meta.get("store_name", "BIG mart"),
                "source_url": f_meta.get("source_url", ""),
                "records": cnt,
                "processed_at": datetime.datetime.now().isoformat(timespec="seconds"),
            }
            if archive_downloaded and p_file.with_suffix(".meta.json").exists():
                _archive_file(p_file, ARCHIVE_DIR, timestamp_tag, f_meta.get("store_name", "site"))
        if batch_done:
            _save_processed_history(history)
        batch_records = []
        batch_done = []

    if workers == 1:
        _init_worker()
        for pdf_str in lookup:
            _, recs = _extract_pdf_worker(pdf_str)
            p_file, f_key, f_meta = lookup[pdf_str]
            batch_records.extend(recs)
            batch_done.append((p_file, f_key, f_meta, len(recs)))
            total_extracted += len(recs)
            completed_count += 1
            print(f"  [{completed_count}/{len(to_process)}] {p_file.name} -> {len(recs)} record(s)", flush=True)
            if len(batch_done) >= 5:
                _flush_batch(final=False)
    else:
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker) as pool:
            futures = {pool.submit(_extract_pdf_worker, pdf_str): pdf_str for pdf_str in lookup}
            for fut in as_completed(futures):
                pdf_str = futures[fut]
                p_file, f_key, f_meta = lookup[pdf_str]
                completed_count += 1
                try:
                    _, recs = fut.result()
                    batch_records.extend(recs)
                    batch_done.append((p_file, f_key, f_meta, len(recs)))
                    total_extracted += len(recs)
                    print(f"  [{completed_count}/{len(to_process)}] {p_file.name} -> {len(recs)} record(s)", flush=True)
                except Exception as exc:
                    print(f"  [{completed_count}/{len(to_process)}] [!] Worker failed on {p_file.name}: {exc}", flush=True)
                if len(batch_done) >= 5:
                    _flush_batch(final=False)

    _flush_batch(final=True)

    print("\n" + "=" * 65)
    if total_extracted > 0:
        print(" Pipeline execution completed successfully (100% Local).")
        print(f" New Records Extracted: {total_extracted}")
        print(f" Master File: {MASTER_EXCEL_PATH}")
    else:
        print("[!] No new records extracted.")
    print("=" * 65)


if __name__ == "__main__":
    session_arg = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] != "--no-download" else None
    no_dl = "--no-download" in sys.argv
    run_pipeline(session_arg, download=not no_dl)
