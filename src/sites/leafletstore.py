"""LeafletStore collector (cover page only): site-specific discovery, shared fetch + OCR + cleaning.

How LeafletStore is laid out (checked 20 Dec 2026):

    Listing   https://leafletstore.com/location/abu-dhabi/  (20 leaflets a page, then /page/2/ ...)
              <article class="... loop-entry ...">
                <h2 class="entry-title"><a href=".../leaflet/bigmart-abu-dhabi-offers/">BIGmart ...</a></h2>
                <time class="entry-date published" datetime="2026-12-18T05:57:00+04:00">

    Leaflet   https://leafletstore.com/leaflet/<slug>/
              <div class="publication-dates"><strong>Validity:</strong> 18 Dec 2026 – 20 Dec 2026</div>
              <div class="publication-content"> ... <img data-src=".../uploads/2026/12/<cover>.jpg"
                   alt="... cover page"> inside a link to the flipbook
              <meta property="og:title" content="BigMart Abu Dhabi Offers » Merry X'mas Sale » Leaflet Store">

    Only the cover page is on LeafletStore itself. The other pages sit in a FlipHTML5 flipbook whose
    page list is hidden in an encoded config. We do not decode that, so this collector reads the
    cover page only. Every row and the Catalogs sheet say so.
"""

from __future__ import annotations

import datetime as dt
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from lxml import html as lxml_html

from src.sites.common import CatalogCard, CatalogResult, run_catalogs
from src.validity import format_validity, is_expired, parse_validity_text, today_gst

SITE_ID = "leafletstore"
SITE_NAME = "LeafletStore"
FILE_TAG = "LeafletStore"
BASE = "https://leafletstore.com/"
LISTING_URL = BASE + "location/abu-dhabi/"
PAGE_URL = LISTING_URL + "page/{}/"
MAX_LISTING_PAGES = 5
MAX_AGE_DAYS = 45  # stop paging once a whole listing page was published longer ago than this
REQUEST_DELAY = 1.0
NOTE = "cover page only"


def _text(node) -> str:
    return " ".join(node.text_content().split()) if node is not None else ""


def _class(name: str) -> str:
    return f"contains(concat(' ', normalize-space(@class), ' '), ' {name} ')"


def parse_listing(page_html: str) -> List[Tuple[str, str, Optional[dt.date]]]:
    """(leaflet url, title, published date) for every leaflet on a listing page."""
    doc = lxml_html.fromstring(page_html)
    out: List[Tuple[str, str, Optional[dt.date]]] = []
    seen = set()
    for art in doc.xpath(f"//article[{_class('loop-entry')}]"):
        link = art.xpath(f".//*[{_class('entry-title')}]//a[@href]")
        if not link:
            continue
        url = urljoin(BASE, link[0].get("href"))
        if "/leaflet/" not in url or url in seen:
            continue
        seen.add(url)
        published = None
        stamp = art.xpath(f".//time[{_class('published')}]/@datetime")
        if stamp:
            try:
                published = dt.date.fromisoformat(stamp[0][:10])
            except ValueError:
                published = None
        out.append((url, _text(link[0]), published))
    return out


def parse_leaflet(leaflet_html: str) -> Dict[str, Any]:
    """Store, validity text and cover image of one leaflet page."""
    doc = lxml_html.fromstring(leaflet_html)
    dates = doc.xpath(f"//*[{_class('publication-dates')}]")
    validity_text = re.sub(r"^\s*Validity:?\s*", "", _text(dates[0]), flags=re.I) if dates else ""
    store = ""
    og = doc.xpath("//meta[@property='og:title']/@content")
    if og:
        store = re.sub(r"\s+offers?\s*$", "", og[0].split("»")[0].strip(), flags=re.I).strip()
    if not store:
        store = _text((doc.xpath("//h1") or [None])[0])
    cover = ""
    for img in doc.xpath(f"//*[{_class('publication-content')}]//img"):
        src = img.get("data-src") or img.get("data-lazy-src") or img.get("src") or ""
        if "/wp-content/uploads/" in src:
            cover = urljoin(BASE, src)
            break
    return {"store": store, "validity_text": validity_text, "cover": cover,
            "title": _text((doc.xpath("//h1") or [None])[0])}


def parse_page_images(leaflet_html: str, leaflet_url: str = "") -> List[str]:
    cover = parse_leaflet(leaflet_html)["cover"]
    return [cover] if cover else []


def collect(
    scraper: Any,
    site: Dict[str, Any],
    today: Optional[dt.date] = None,
    max_catalogs: int = 0,
    log: Callable[[str], None] = print,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[CatalogResult], List[Dict[str, Any]]]:
    """Scrape LeafletStore Abu Dhabi covers. Returns (clean records, stats, per-catalog results, removed rows)."""
    today = today or today_gst()
    stats: Dict[str, Any] = {"site": SITE_NAME, "listing_pages": 0, "errors": [],
                             "method": "web_scraper_requests", "note": NOTE}
    session = scraper.session
    timeout = getattr(scraper, "timeout", 30)

    leaflets: List[Tuple[str, str, Optional[dt.date]]] = []
    for page in range(1, MAX_LISTING_PAGES + 1):
        url = LISTING_URL if page == 1 else PAGE_URL.format(page)
        try:
            resp = session.get(url, timeout=timeout)
            if page > 1 and resp.status_code == 404:
                break
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            stats["errors"].append(f"listing page {page}: {str(exc).splitlines()[0][:100]}")
            break
        found = parse_listing(resp.text)
        stats["listing_pages"] += 1
        if not found:
            break
        leaflets.extend(f for f in found if f[0] not in {l[0] for l in leaflets})
        dates = [d for _, _, d in found if d]
        if dates and max(dates) < today - dt.timedelta(days=MAX_AGE_DAYS):
            break
        time.sleep(REQUEST_DELAY)
    log(f"[{SITE_NAME}] {len(leaflets)} leaflet(s) listed")

    cards: List[CatalogCard] = []
    live = 0
    for url, title, _published in leaflets:
        if max_catalogs and live >= max_catalogs:
            break
        time.sleep(REQUEST_DELAY)
        try:
            resp = session.get(url, timeout=timeout)
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            stats["errors"].append(f"{title}: {str(exc).splitlines()[0][:100]}")
            continue
        info = parse_leaflet(resp.text)
        validity = parse_validity_text(info["validity_text"], today) if info["validity_text"] else ("", None)
        card = CatalogCard(url=url, name=f"{title} ({NOTE})", store=info["store"] or title,
                           date_text=format_validity(validity[1]) if validity[1] else info["validity_text"],
                           validity=validity)
        cards.append(card)
        if not is_expired(validity, today):
            live += 1

    return run_catalogs(scraper, site, SITE_NAME, cards, parse_page_images, today, max_catalogs, stats, log)
