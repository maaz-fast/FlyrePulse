"""ShoppingInformer collector: site-specific discovery, shared fetch + OCR + cleaning.

How ShoppingInformer is laid out (checked 20 Dec 2026):

    Listing   One page per category, e.g.
              https://www.shoppinginformer.com/abudhabi/sale-offers/dept
              Categories overlap; across the 8 below there were 18 different catalogs.
              <div class="ListBlock" id="LB23089">
                <h3 class="ListH"> Discover Great Savings at Safeer Market - Catalog </h3>
                <p class="ListDuration"> From 17 Dec 2026 Till 23 Dec 2026 </p>   (or "... EXPIRED")
                <a onclick="catview('https://www.shoppinginformer.com/catalogs/Safeer/23089')">

    Pages     The catalog page lists every page, lazy loaded:
              <div class="catalog-page"><img class="lazy"
                   data-src="/images/si-catalogs/<folder>/page-01.jpg"></div>
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin

from lxml import html as lxml_html

from src.sites.common import CatalogCard, CatalogResult, run_catalogs
from src.validity import format_validity, parse_validity_text, today_gst

SITE_ID = "shoppinginformer"
SITE_NAME = "ShoppingInformer"
FILE_TAG = "ShoppingInformer"
BASE = "https://www.shoppinginformer.com/"
CATEGORIES = ["dept", "electronics", "health", "home-decor", "leisure", "fashion", "kids", "cars"]
CATEGORY_URL = BASE + "abudhabi/sale-offers/{}"

_CATVIEW = re.compile(r"""catview\(\s*['"]([^'"]+)['"]""", re.I)


def _text(node) -> str:
    return " ".join(node.text_content().split()) if node is not None else ""


def _class(name: str) -> str:
    return f"contains(concat(' ', normalize-space(@class), ' '), ' {name} ')"


def catalog_id(url: str) -> str:
    m = re.search(r"/catalogs/[^/]+/(\d+)", url)
    return m.group(1) if m else url


def store_from_url(url: str) -> str:
    m = re.search(r"/catalogs/([^/]+)/\d+", url)
    return unquote(m.group(1)).replace("-", " ").strip() if m else ""


def parse_listing(page_html: str, today: dt.date) -> List[CatalogCard]:
    """Catalog blocks on one category page."""
    doc = lxml_html.fromstring(page_html)
    cards: List[CatalogCard] = []
    seen = set()
    for block in doc.xpath(f"//div[{_class('ListBlock')}]"):
        url = ""
        for onclick in block.xpath(".//@onclick"):
            m = _CATVIEW.search(str(onclick))
            if m:
                url = urljoin(BASE, m.group(1).strip())
                break
        if not url or catalog_id(url) in seen:
            continue
        seen.add(catalog_id(url))
        title = block.xpath(f".//*[{_class('ListH')}]")
        duration = block.xpath(f".//*[{_class('ListDuration')}]")
        duration_text = _text(duration[0]) if duration else ""
        validity = parse_validity_text(duration_text, today)
        cards.append(CatalogCard(
            url=url,
            name=_text(title[0]) if title else "",
            store=store_from_url(url),
            date_text=format_validity(validity[1]) if validity[1] else validity[0],
            validity=validity,
        ))
    return cards


def parse_page_images(catalog_html: str, catalog_url: str = "") -> List[str]:
    """Catalog page images (page-01.jpg, page-02.jpg, ...) in order."""
    doc = lxml_html.fromstring(catalog_html)
    urls: List[str] = []
    for img in doc.xpath(f"//*[{_class('catalog-page')}]//img"):
        src = img.get("data-src") or img.get("src") or ""
        if "/si-catalogs/" in src:
            full = urljoin(BASE, src)
            if full not in urls:
                urls.append(full)
    return urls


def collect(
    scraper: Any,
    site: Dict[str, Any],
    today: Optional[dt.date] = None,
    max_catalogs: int = 0,
    log: Callable[[str], None] = print,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[CatalogResult], List[Dict[str, Any]]]:
    """Scrape ShoppingInformer Abu Dhabi. Returns (clean records, stats, per-catalog results, removed rows)."""
    today = today or today_gst()
    stats: Dict[str, Any] = {"site": SITE_NAME, "listing_pages": 0, "errors": [], "method": ""}
    cards: List[CatalogCard] = []
    seen = set()
    for category in CATEGORIES:
        url = CATEGORY_URL.format(category)
        try:
            page_html, method = scraper.fetch(url)
        except Exception as exc:  # noqa: BLE001
            stats["errors"].append(f"category {category}: {str(exc).splitlines()[0][:120]}")
            continue
        stats["listing_pages"] += 1
        stats["method"] = method
        found = [c for c in parse_listing(page_html, today) if catalog_id(c.url) not in seen]
        seen.update(catalog_id(c.url) for c in found)
        log(f"[{SITE_NAME}] {category}: {len(found)} new catalog(s)")
        cards.extend(found)
    return run_catalogs(scraper, site, SITE_NAME, cards, parse_page_images, today, max_catalogs, stats, log)
