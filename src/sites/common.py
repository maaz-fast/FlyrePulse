"""Shared steps for the per-site collectors.

A site module only has to know its own layout: how to read catalog cards from
its listing and where a catalog keeps its page images. Everything after that
is the same for every site and lives here:

    skip expired catalogs -> fetch each catalog -> page images -> OCR
    -> clean rows (src/sites/clean.py) -> dedupe
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple

from src.sites.clean import clean_rows
from src.sites import packs
from src.validity import Validity, format_validity, is_expired


@dataclass
class CatalogCard:
    url: str
    name: str
    store: str
    date_text: str
    validity: Validity


@dataclass
class CatalogResult:
    store: str
    catalog: str
    validity: str
    url: str
    status: str = ""
    pages: int = 0
    ocr_rows: int = 0
    rows: int = 0
    note: str = ""


def dedupe(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Same product, pack and price from overlapping catalogs appears once."""
    seen = set()
    unique: List[Dict[str, Any]] = []
    for row in rows:
        key = (
            re.sub(r"[^a-z0-9]", "", str(row.get("Product Name", "")).lower()),
            str(row.get("Pack Size / Unit", "")).lower().replace(" ", ""),
            str(row.get("Price", "")),
        )
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def run_catalogs(
    scraper: Any,
    site: Dict[str, Any],
    site_name: str,
    cards: List[CatalogCard],
    page_images: Callable[[str, str], List[str]],
    today: dt.date,
    max_catalogs: int,
    stats: Dict[str, Any],
    log: Callable[[str], None] = print,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[CatalogResult], List[Dict[str, Any]]]:
    """OCR every live catalog and clean the rows. Returns (rows, stats, catalogs, removed)."""
    for key, value in {
        "status": "OK", "catalogs": 0, "images": 0, "cached_images": 0, "duplicate_images": 0,
        "records": 0, "prices_detected": 0, "names_built": 0, "skipped_no_name": 0,
        "stacked_prices_skipped": 0, "expired_images": 0, "expired_catalogs_skipped": 0,
        "validity_from_listing": 0, "errors": [], "method": "",
    }.items():
        stats.setdefault(key, value)
    records: List[Dict[str, Any]] = []
    results: List[CatalogResult] = []
    packs.install(scraper, stats)

    live: List[CatalogCard] = []
    for card in cards:
        if is_expired(card.validity, today):
            stats["expired_catalogs_skipped"] += 1
            results.append(CatalogResult(card.store, card.name, card.date_text, card.url, "expired"))
        else:
            live.append(card)
    if max_catalogs:
        live = live[:max_catalogs]
    log(f"[{site_name}] {len(cards)} catalog(s): {len(live)} to scrape, "
        f"{stats['expired_catalogs_skipped']} expired")

    for index, card in enumerate(live, start=1):
        result = CatalogResult(card.store, card.name, card.date_text, card.url)
        results.append(result)
        try:
            catalog_html, method = scraper.fetch(card.url)
        except Exception as exc:  # noqa: BLE001
            result.status, result.note = "error", str(exc).splitlines()[0][:150]
            stats["errors"].append(f"{card.url}: {result.note}")
            continue
        images = page_images(catalog_html, card.url)
        result.pages = len(images)
        if not images:
            result.status, result.note = "no pages", "page images not found"
            continue
        stats["catalogs"] += 1
        if card.validity[1] is not None:
            stats["validity_from_listing"] += 1
        before = len(records)
        label = format_validity(card.validity[1]) if card.validity[1] else card.validity[0]
        log(f"[{site_name}] catalog {index}/{len(live)}: {card.store} - {card.name}: "
            f"{len(images)} page(s), {label}")
        scraper._process_images(
            images, site, card.url, method, today, records, stats, site_name,
            catalog_validity=card.validity if card.validity[1] is not None else None,
        )
        result.ocr_rows = len(records) - before
        result.status = "ok"

    kept, removed = clean_rows(records)
    unique = dedupe(kept)
    stats["ocr_rows"] = len(records)
    stats["removed_rows"] = len(removed)
    stats["duplicate_rows"] = len(kept) - len(unique)
    stats["records"] = len(unique)
    per_catalog: Dict[str, int] = {}
    for row in unique:
        per_catalog[str(row.get("Link", ""))] = per_catalog.get(str(row.get("Link", "")), 0) + 1
    for result in results:
        result.rows = per_catalog.get(result.url, 0)
    if stats["errors"]:
        stats["status"] = "DEGRADED"
    return unique, stats, results, removed
