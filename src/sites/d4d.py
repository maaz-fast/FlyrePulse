"""D4D Online collector: site-specific discovery, shared fetch + OCR + cleaning.

Same method as the WowDeals collector: WebScraper.fetch (plain requests),
RapidOCR via WebScraper._process_images, then src/sites/clean.py.

How D4D is laid out (checked 20 Dec 2026):

    Listing   https://d4donline.com/en/uae/abu-dhabi/offers
              One page, all ~75 catalogs, no pagination or "load more".
              <a class="book-cover" href=".../offers/<store>-<id>/<catalog id>/<slug>"
                 title="... 2026-12-24T19:59:00Z">          <- end date (UTC)
                <h2 class="client-name">Carrefour UAE</h2>
                <p class="book-name">Merry Prices@Carrefour Hypermarket</p>
                <div class="page-count"><span>+42</span> Pages</div>
                <div class="book-date"><span>+4</span> Days left</div>

    Catalog   Page images, in order, in the JSON-LD block:
              {"@type": "CreativeWork", "image": [".../u/d/26/12/20/<hash>.webp", ...]}
              The same images are in <picture class="offer-page" data-page="<catalog id>">
              (first <img src>, the rest lazy in data-page-src), but each page is listed twice.

    Products  Hotspot links (/products/...) open "Flyer Not Available", so there
              is no product text to read: names and prices come from OCR.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from lxml import html as lxml_html

from src.sites.common import CatalogCard, CatalogResult, run_catalogs
from src.validity import format_validity, parse_validity_text, today_gst

SITE_ID = "d4donline"          # id in config/website_links.json
SITE_NAME = "D4D Online"       # "Source Site" column and sheet name
FILE_TAG = "D4D"               # FlyerPulse_D4D_<date>.xlsx
LISTING_URL = "https://d4donline.com/en/uae/abu-dhabi/offers"

_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?Z?")


def _text(node) -> str:
    return " ".join(node.text_content().split()) if node is not None else ""


def _class(name: str) -> str:
    return f"contains(concat(' ', normalize-space(@class), ' '), ' {name} ')"


def parse_listing(page_html: str, base_url: str, today: dt.date) -> List[CatalogCard]:
    """Catalog cards on the Abu Dhabi listing, in page order."""
    doc = lxml_html.fromstring(page_html)
    cards: List[CatalogCard] = []
    seen = set()
    for a in doc.xpath(f"//a[{_class('book-cover')}]"):
        url = urljoin(base_url, a.get("href") or "").split("#")[0]
        if "/offers/" not in url or url in seen:
            continue
        seen.add(url)
        store = a.xpath(f".//*[{_class('client-name')}]")
        name = a.xpath(f".//*[{_class('book-name')}]")
        left = a.xpath(f".//*[{_class('book-date')}]")
        stamp = _ISO.search(a.get("title") or "")
        # The ISO time in the title is exact; "+4 Days left" is the fallback.
        date_text = stamp.group(0) if stamp else _text(left[0]) if left else ""
        validity = parse_validity_text(date_text, today)
        cards.append(CatalogCard(
            url=url,
            name=_text(name[0]) if name else "",
            store=_text(store[0]) if store else "",
            # a fixed date, not "+4 Days left", so the sheet still reads right tomorrow
            date_text=format_validity(validity[1]) if validity[1] else date_text,
            validity=validity,
        ))
    return cards


def catalog_id(url: str) -> str:
    m = re.search(r"/offers/[^/]+/(\d+)/", url)
    return m.group(1) if m else ""


def parse_page_images(catalog_html: str, catalog_url: str = "") -> List[str]:
    """Flyer page images in order: JSON-LD first, <picture class="offer-page"> as fallback."""
    doc = lxml_html.fromstring(catalog_html)
    for script in doc.xpath("//script[@type='application/ld+json']/text()"):
        try:
            data = json.loads(script)
        except ValueError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "CreativeWork":
                images = item.get("image") or []
                if isinstance(images, str):
                    images = [images]
                urls = list(dict.fromkeys(str(u) for u in images if "/u/d/" in str(u)))
                if urls:
                    return urls

    cid = catalog_id(catalog_url)
    selector = f"//picture[{_class('offer-page')}" + (f" and @data-page='{cid}'" if cid else "") + "]//img"
    urls: List[str] = []
    for img in doc.xpath(selector):
        src = img.get("data-page-src") or img.get("src") or ""
        if "/u/d/" in src and src not in urls:
            urls.append(src)
    return urls


def collect(
    scraper: Any,
    site: Dict[str, Any],
    today: Optional[dt.date] = None,
    max_catalogs: int = 0,
    log: Callable[[str], None] = print,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[CatalogResult], List[Dict[str, Any]]]:
    """Scrape D4D Abu Dhabi. Returns (clean records, stats, per-catalog results, removed rows)."""
    today = today or today_gst()
    stats: Dict[str, Any] = {"site": SITE_NAME, "listing_pages": 0, "errors": [], "method": ""}
    try:
        listing_html, method = scraper.fetch(LISTING_URL)
    except Exception as exc:  # noqa: BLE001
        stats["errors"].append(f"listing page: {exc}")
        return run_catalogs(scraper, site, SITE_NAME, [], parse_page_images, today, 0, stats, log)
    stats["listing_pages"] = 1
    stats["method"] = method
    cards = parse_listing(listing_html, LISTING_URL, today)
    log(f"[{SITE_NAME}] listing: {len(cards)} catalog(s)")
    return run_catalogs(scraper, site, SITE_NAME, cards, parse_page_images, today, max_catalogs, stats, log)
