"""ClicFlyer collector: site-specific discovery, shared fetch + OCR + cleaning.

How ClicFlyer is laid out (checked 20 Dec 2026):

    Retailers  https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/retailers
               ~65 links like .../abu-dhabi/retailers/lulu-1047  (slug-<retailer id>)

    Flyers     A retailer page loads its flyer list with a POST the page's own
               script makes:
                 POST .../abu-dhabi/Retailers/GetFlyers?retailerid=1047&pageno=1
                 body {"pageno": 1, "retailerid": 1047}, JSON
                 header RequestVerificationToken: <value of the page's hidden
                        input __RequestVerificationToken>  (normal ASP.NET form token)
               The answer is HTML:
                 <li class="item"> <a class="product-image" href=".../flyers/<slug>-<flyer id>">
                   <span class="offer-name">Lulu Seasonal Delights Offers</span>
                   <span class="validTill">Lulu Offers Valid Till Dec 25, 2026</span>

    Pages      The flyer page lists every page image in its slider:
                 <ul id="slider1" class="bxslider"> <li><a><img class="zoom"
                    src="https://cdn.clicflyer.net/appimages/flyerpages/2026/<hash>_compressed.webp">

    The home page (the old config URL) has no flyer list, which is why the
    generic scraper found almost nothing here.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from lxml import html as lxml_html

from src.sites.common import CatalogCard, CatalogResult, run_catalogs
from src.validity import format_validity, is_expired, parse_validity_text, today_gst

SITE_ID = "clicflyer"
SITE_NAME = "ClicFlyer"
FILE_TAG = "ClicFlyer"
BASE = "https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/"
RETAILERS_URL = BASE + "retailers"
FLYERS_URL = BASE + "Retailers/GetFlyers?retailerid={id}&pageno=1"
REQUEST_DELAY = 2.0  # seconds between retailer requests, to stay polite
RATE_LIMIT_WAIT = 60  # seconds to wait when the site answers 429 (unless it says otherwise)
MAX_RATE_LIMITS = 3  # after this many 429s in a row, stop asking for more retailers


def _text(node) -> str:
    return " ".join(node.text_content().split()) if node is not None else ""


def _class(name: str) -> str:
    return f"contains(concat(' ', normalize-space(@class), ' '), ' {name} ')"


def parse_retailers(page_html: str) -> List[Tuple[str, str, str]]:
    """(retailer id, display name, retailer page URL), in page order, no repeats."""
    doc = lxml_html.fromstring(page_html)
    found: Dict[str, Tuple[str, str, str]] = {}
    for a in doc.xpath("//a[contains(@href, '/abu-dhabi/retailers/')]"):
        url = urljoin(BASE, a.get("href") or "").split("?")[0].split("#")[0]
        m = re.search(r"/retailers/([a-z0-9-]+?)-(\d+)/?$", url)
        if not m:
            continue
        rid = m.group(2)
        name = _text(a) or m.group(1).replace("-", " ").title()
        if rid not in found or (not found[rid][1] and name):
            found[rid] = (rid, name, url)
    return list(found.values())


def parse_token(retailer_html: str) -> str:
    doc = lxml_html.fromstring(retailer_html)
    values = doc.xpath("//input[@name='__RequestVerificationToken']/@value")
    return str(values[0]) if values else ""


def parse_flyers(fragment_html: str, store: str, today: dt.date) -> List[CatalogCard]:
    """Flyer cards from a GetFlyers answer."""
    if not fragment_html.strip():
        return []
    doc = lxml_html.fromstring(f"<div>{fragment_html}</div>")
    cards: List[CatalogCard] = []
    seen = set()
    for li in doc.xpath(f"//li[{_class('item')}]"):
        links = li.xpath(".//a[contains(@href, '/flyers/')]/@href")
        if not links:
            continue
        url = urljoin(BASE, links[0]).split("#")[0]
        if url in seen:
            continue
        seen.add(url)
        name = li.xpath(f".//*[{_class('offer-name')}]")
        valid = li.xpath(f".//*[{_class('validTill')}]")
        valid_text = _text(valid[0]) if valid else _text(li)
        validity = parse_validity_text(valid_text, today)
        cards.append(CatalogCard(
            url=url,
            name=_text(name[0]) if name else "",
            store=store,
            date_text=format_validity(validity[1]) if validity[1] else validity[0],
            validity=validity,
        ))
    return cards


def flyer_id(url: str) -> str:
    m = re.search(r"-(\d+)/?$", url)
    return m.group(1) if m else url


def parse_page_images(flyer_html: str, flyer_url: str = "") -> List[str]:
    """Page images from the flyer's slider, in order."""
    doc = lxml_html.fromstring(flyer_html)
    urls: List[str] = []
    for img in doc.xpath("//ul[@id='slider1']//img"):
        src = img.get("src") or img.get("data-src") or ""
        if "/flyerpages/" in src and src not in urls:
            urls.append(src)
    return urls


class RateLimited(Exception):
    """The site answered 429 Too Many Requests."""

    def __init__(self, wait: int):
        super().__init__(f"429 Too Many Requests (asked to wait {wait}s)")
        self.wait = wait


def _check(response: Any) -> None:
    if response.status_code == 429:
        try:
            wait = int(response.headers.get("Retry-After", RATE_LIMIT_WAIT))
        except ValueError:
            wait = RATE_LIMIT_WAIT
        raise RateLimited(max(1, min(wait, 300)))
    response.raise_for_status()


def fetch_flyers(session: Any, retailer_url: str, retailer_id: str, timeout: int = 30) -> str:
    """Load a retailer's flyer list the same way the retailer page does."""
    page = session.get(retailer_url, timeout=timeout)
    _check(page)
    token = parse_token(page.text)
    answer = session.post(
        FLYERS_URL.format(id=retailer_id),
        data=json.dumps({"pageno": 1, "retailerid": int(retailer_id)}),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "RequestVerificationToken": token,
            "Referer": retailer_url,
        },
        timeout=timeout,
    )
    _check(answer)
    return answer.text


def collect(
    scraper: Any,
    site: Dict[str, Any],
    today: Optional[dt.date] = None,
    max_catalogs: int = 0,
    log: Callable[[str], None] = print,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[CatalogResult], List[Dict[str, Any]]]:
    """Scrape ClicFlyer Abu Dhabi. Returns (clean records, stats, per-catalog results, removed rows)."""
    today = today or today_gst()
    stats: Dict[str, Any] = {"site": SITE_NAME, "listing_pages": 0, "errors": [], "method": "web_scraper_requests"}
    session = scraper.session
    timeout = getattr(scraper, "timeout", 30)
    try:
        listing = session.get(RETAILERS_URL, timeout=timeout)
        listing.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        stats["errors"].append(f"retailers page: {exc}")
        return run_catalogs(scraper, site, SITE_NAME, [], parse_page_images, today, 0, stats, log)
    retailers = parse_retailers(listing.text)
    stats["listing_pages"] = 1
    log(f"[{SITE_NAME}] {len(retailers)} retailer(s) in Abu Dhabi")

    cards: List[CatalogCard] = []
    seen_ids = set()
    limited_in_a_row = 0
    for rid, name, url in retailers:
        if max_catalogs and sum(not is_expired(c.validity, today) for c in cards) >= max_catalogs:
            log(f"[{SITE_NAME}] enough flyers for this run ({max_catalogs}), not asking for more retailers")
            break
        time.sleep(REQUEST_DELAY)
        fragment = None
        for attempt in (1, 2):
            try:
                fragment = fetch_flyers(session, url, rid, timeout)
                limited_in_a_row = 0
                break
            except RateLimited as exc:
                limited_in_a_row += 1
                if attempt == 1 and limited_in_a_row <= MAX_RATE_LIMITS:
                    log(f"[{SITE_NAME}] site asked us to slow down, waiting {exc.wait}s")
                    time.sleep(exc.wait)
                    continue
                stats["errors"].append(f"{name}: flyer list failed ({exc})")
            except Exception as exc:  # noqa: BLE001
                stats["errors"].append(f"{name}: flyer list failed ({str(exc).splitlines()[0][:100]})")
            break
        if limited_in_a_row >= MAX_RATE_LIMITS:
            stats["errors"].append(f"stopped after {limited_in_a_row} '429 Too Many Requests' answers in a row; "
                                   "the run continues with the flyers found so far")
            log(f"[{SITE_NAME}] site keeps saying 'too many requests', stopping the retailer scan")
            break
        if fragment is None:
            continue
        stats["listing_pages"] += 1
        found = [c for c in parse_flyers(fragment, name, today) if flyer_id(c.url) not in seen_ids]
        seen_ids.update(flyer_id(c.url) for c in found)
        if found:
            log(f"[{SITE_NAME}] {name}: {len(found)} flyer(s)")
        cards.extend(found)

    return run_catalogs(scraper, site, SITE_NAME, cards, parse_page_images, today, max_catalogs, stats, log)
