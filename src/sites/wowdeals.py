"""WowDeals collector: site-specific discovery, shared fetch + OCR.

Same method as the main pipeline (WebScraper.fetch with requests, RapidOCR,
records_from_ocr). The only difference is that WowDeals' own page layout
decides where catalogs, dates and page images are, instead of the generic
link-guessing in WebScraper.discover_catalog_links.

How WowDeals is laid out (checked 9 Dec 2026):

    Listing   https://www.wowdeals.me/ae/abu-dhabi/catalogs?page=N   (24 cards per page)
              <div class="catalogs-page">
                <a class="product-img" href=".../ae/<store>/catalogs/<slug>">
                <div class="product-name"><a>Fresh Deal</a></div>
                <span class="catalog-date"> 5 - 6 Dec </span>
                By <span class="product-price"><a>Select Market</a></span>

    Catalog   the page images are only listed inside the flipbook script:
              $(".browse_catalog").flipBook({ pages:[ {src:".../1800x1800/1.png"}, ... ] })
              (so the generic <img> scan found 0 images here)

After OCR every row goes through src/sites/clean.py (glued words, weight to
its own column, unreadable OCR removed). Removed rows are returned too, so the
workbook can show them with the reason instead of dropping them silently.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from lxml import html as lxml_html

from src.sites.clean import clean_rows
from src.validity import Validity, format_validity, is_expired, parse_validity_text, today_gst

SITE_ID = "wowdeals"
SITE_NAME = "WowDeals"
LISTING_URL = "https://www.wowdeals.me/ae/abu-dhabi/catalogs"
MAX_LISTING_PAGES = 10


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


def _text(node) -> str:
    return " ".join(node.text_content().split()) if node is not None else ""


def _class(name: str) -> str:
    return f"contains(concat(' ', normalize-space(@class), ' '), ' {name} ')"


def parse_listing(page_html: str, base_url: str, today: dt.date) -> List[CatalogCard]:
    """Catalog cards on one listing page, in page order."""
    doc = lxml_html.fromstring(page_html)
    cards: List[CatalogCard] = []
    seen = set()
    for card in doc.xpath(f"//div[{_class('catalogs-page')}]"):
        links = card.xpath(".//a[contains(@href, '/catalogs/')]/@href")
        if not links:
            continue
        url = urljoin(base_url, links[0]).split("#")[0]
        if url in seen:
            continue
        seen.add(url)
        name_node = card.xpath(f".//*[{_class('product-name')}]")
        store_node = card.xpath(f".//*[{_class('product-price')}]")
        date_node = card.xpath(f".//*[{_class('catalog-date')}]")
        date_text = _text(date_node[0]) if date_node else ""
        cards.append(CatalogCard(
            url=url,
            name=_text(name_node[0]) if name_node else "",
            store=_text(store_node[0]) if store_node else "",
            date_text=date_text,
            validity=parse_validity_text(date_text, today),
        ))
    return cards


def parse_page_images(catalog_html: str) -> List[str]:
    """Page image URLs from the catalog's flipbook script, in page order."""
    block = re.search(r"flipBook\(\s*\{\s*pages\s*:\s*\[(.*?)\]", catalog_html, re.S)
    source = block.group(1) if block else catalog_html
    urls: List[str] = []
    for url in re.findall(r"""\bsrc\s*:\s*["']([^"']+)["']""", source):
        if "/cover/" not in url and url not in urls:
            urls.append(url)
    return urls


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


def collect(
    scraper: Any,
    site: Dict[str, Any],
    today: Optional[dt.date] = None,
    max_catalogs: int = 0,
    max_listing_pages: int = MAX_LISTING_PAGES,
    log: Callable[[str], None] = print,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[CatalogResult], List[Dict[str, Any]]]:
    """Scrape WowDeals with the given WebScraper.

    Returns (clean records, stats, per-catalog results, removed rows).
    """
    today = today or today_gst()
    stats: Dict[str, Any] = {
        "site": SITE_NAME, "status": "OK", "listing_pages": 0, "catalogs": 0, "images": 0,
        "cached_images": 0, "duplicate_images": 0, "records": 0, "prices_detected": 0,
        "names_built": 0, "skipped_no_name": 0, "stacked_prices_skipped": 0,
        "expired_images": 0, "expired_catalogs_skipped": 0, "validity_from_listing": 0,
        "method": "", "errors": [],
    }
    records: List[Dict[str, Any]] = []
    results: List[CatalogResult] = []

    # 1) Listing pages -> catalog cards
    cards: List[CatalogCard] = []
    for page_no in range(1, max_listing_pages + 1):
        url = LISTING_URL if page_no == 1 else f"{LISTING_URL}?page={page_no}"
        try:
            page_html, method = scraper.fetch(url)
        except Exception as exc:  # noqa: BLE001
            stats["errors"].append(f"listing page {page_no}: {exc}")
            break
        stats["listing_pages"] += 1
        stats["method"] = method
        found = [c for c in parse_listing(page_html, url, today) if c.url not in {x.url for x in cards}]
        log(f"[{SITE_NAME}] listing page {page_no}: {len(found)} new catalog(s)")
        if not found:
            break
        cards.extend(found)

    # 2) Skip expired catalogs, cap for quick runs
    live: List[CatalogCard] = []
    for card in cards:
        if is_expired(card.validity, today):
            stats["expired_catalogs_skipped"] += 1
            results.append(CatalogResult(card.store, card.name, card.date_text, card.url, "expired"))
        else:
            live.append(card)
    if max_catalogs:
        live = live[:max_catalogs]
    log(f"[{SITE_NAME}] {len(cards)} catalog(s): {len(live)} to scrape, "
        f"{stats['expired_catalogs_skipped']} expired")

    # 3) Each catalog -> flipbook page images -> shared OCR pipeline
    for index, card in enumerate(live, start=1):
        result = CatalogResult(card.store, card.name, card.date_text, card.url)
        results.append(result)
        try:
            catalog_html, method = scraper.fetch(card.url)
        except Exception as exc:  # noqa: BLE001
            result.status, result.note = "error", str(exc).splitlines()[0][:150]
            stats["errors"].append(f"{card.url}: {result.note}")
            continue
        images = parse_page_images(catalog_html)
        result.pages = len(images)
        if not images:
            result.status, result.note = "no pages", "flipbook script not found"
            continue
        stats["catalogs"] += 1
        if card.validity[1] is not None:
            stats["validity_from_listing"] += 1
        before = len(records)
        validity_label = format_validity(card.validity[1]) if card.validity[1] else card.validity[0]
        log(f"[{SITE_NAME}] catalog {index}/{len(live)}: {card.store} - {card.name}: "
            f"{len(images)} page(s), {validity_label}")
        scraper._process_images(
            images, site, card.url, method, today, records, stats, SITE_NAME,
            catalog_validity=card.validity if card.validity[1] is not None else None,
        )
        result.ocr_rows = len(records) - before
        result.status = "ok"

    # 4) Clean names, move weight to its own column, set aside unreadable rows
    kept, removed = clean_rows(records)
    unique = dedupe(kept)
    stats["ocr_rows"] = len(records)
    stats["removed_rows"] = len(removed)
    stats["duplicate_rows"] = len(kept) - len(unique)
    stats["records"] = len(unique)
    by_catalog: Dict[str, int] = {}
    for row in unique:
        by_catalog[str(row.get("Link", ""))] = by_catalog.get(str(row.get("Link", "")), 0) + 1
    for result in results:
        result.rows = by_catalog.get(result.url, 0)
    if stats["errors"]:
        stats["status"] = "DEGRADED"
    return unique, stats, results, removed
