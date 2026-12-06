"""
Direct website extraction for FlyerPulse CI.

PM rule: publication download is not required. This module discovers catalog/offer
pages from the Website Links, reads their online page images in memory, and uses
local RapidOCR to extract product rows. No PDF is downloaded or archived.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import re
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

# ONNX Runtime defaults to one thread per core. With multiple OCR worker
# processes this oversubscribes the CPU and slows the whole run down.
# One BLAS/OMP thread per process is lossless and keeps OCR deterministic.
_OCR_THREADS = os.environ.setdefault("OCR_THREADS", "1")
for _thread_var in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(_thread_var, _OCR_THREADS)

import numpy as np
import requests
from lxml import html
from PIL import Image
from rapidocr_onnxruntime import RapidOCR

from config.settings import (
    CI_CACHE_PATH,
    CI_EXCEL_COLUMNS,
    DEFAULT_CURRENCY,
    DEFAULT_EMIRATE,
    DEFAULT_MAX_LISTING_PAGES,
    DEFAULT_PAGE,
    WEBSITE_LINKS_PATH,
)
from src.validity import (
    Validity,
    format_validity,
    is_expired,
    parse_validity_lines,
    today_gst,
    validity_near,
)


GST = dt.timezone(dt.timedelta(hours=4))

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

CATALOG_KEYWORDS = ("catalog", "offer", "flyer", "promotion", "promo", "deal", "browse")
IMAGE_SKIP_WORDS = (
    "logo", "icon", "flag", "arrow", "avatar", "button", "spinner",
    "placeholder", "blank", "social", "facebook", "twitter", "instagram",
    "banner", "badge", "sprite", "google-play", "app-store",
)

# OCR confidence is not a reliable junk filter on its own, but lines below
# OCR_MIN_ANCHOR are mostly Arabic-script misreads or cover-thumbnail noise, and
# a low-confidence line should lose to a clean line anywhere in the same block.
OCR_MIN_ANCHOR = 0.62
OCR_LOW_CONFIDENCE = 0.72
OCR_CONFIDENCE_PENALTY = 250.0
OCR_MIN_CONTINUATION = 0.62

# ---------------------------------------------------------------------------
# Product-name quality filters
# ---------------------------------------------------------------------------
# Marketing / UI tokens. They never identify a product on their own, but a
# multi-word title that merely contains one (e.g. "Best Foods") is still valid.
BADGE_TOKENS = frozenset({
    "aed", "dhs", "sar", "usd", "save", "saving", "savings", "deal", "deals",
    "superdeal", "superdeals", "offer", "offers", "sale", "sales", "promo",
    "promotion", "promotions", "discount", "discounts", "only", "day", "days",
    "best", "price", "prices", "free", "gift", "gifts", "win", "winner",
    "lowest", "bundle", "special", "limited", "today", "tomorrow", "weekend",
    "weekly", "tabby", "tamara", "emi", "cashback", "coupon", "voucher",
    "shop", "buy", "buys", "get", "more", "less", "off", "incl", "vat",
    "label", "points", "bonus", "extra", "huge", "mega", "giant", "crazy",
    "must", "grab", "order", "now", "click", "visit", "instore", "online",
    "delivery", "clearance", "down", "money", "margin", "hurry", "while",
    "stocks", "stock", "available", "exclusive", "hot", "trending", "viral",
    "everyday", "dropped", "drop", "new", "loyalty", "rewards", "membership",
    "subscribe", "whatsapp", "instagram", "facebook", "tiktok", "twitter",
    "website", "store", "stores", "branch", "branches", "plusprice",
    "freshdeal", "reward", "instant", "amazing", "available", "from", "to",
    "at", "city", "break", "saver", "savers", "super", "celebrate", "etihad",
    "lulu", "with", "was", "instead", "display", "camera", "battery", "ram",
    "rom", "storage", "processor", "screen", "model", "weight", "net",
    "plus", "prics", "one", "big", "of", "brand", "category", "on", "per",
    "perkg", "pkt", "ffer", "spegial", "rear", "front", "wifi", "bluetooth",
    "saturday", "sunday", "monday", "tuesday", "wednesday", "thursday",
    "friday", "getfree", "getifree", "homedelivery", "pick", "weekdays",
    "mah", "lte", "network", "memory", "5g", "4g", "3g", "amoled", "oled",
    "fhd", "uhd", "hz", "inch", "inches", "megapixel", "mp", "dual", "sim",
    "snapdragon", "mediatek", "helio", "dimensity", "refresh", "rate",
    "fast", "charging", "charger", "watt", "watts", "choice", "your",
})

# Generic nouns. A lone generic word ("MILK", "RICE") is not a usable product
# identity; with a brand/modifier ("Al Ain Milk") it is kept.
GENERIC_TERMS = frozenset({
    "milk", "rice", "atta", "flour", "oil", "olive", "water", "bread", "egg",
    "eggs", "sugar", "salt", "tea", "coffee", "cheese", "butter", "yogurt",
    "curd", "soap", "shampoo", "detergent", "tissue", "tissues", "juice",
    "drink", "drinks", "snack", "snacks", "chocolate", "chocolates", "biscuit",
    "biscuits", "chips", "cereal", "pasta", "noodles", "sauce", "ketchup",
    "honey", "jam", "ghee", "lentils", "lentil", "beans", "spices", "masala",
    "fresh", "frozen", "organic", "natural", "plain", "white", "brown",
    "red", "green", "black", "large", "small", "medium", "family", "value",
    "pack", "offer", "new", "premium", "original", "classic", "mini",
})

# Pack-size tokens. They are stripped before deciding whether a title is real.
UNIT_WORDS = frozenset({
    "l", "ml", "mls", "g", "gm", "gms", "gram", "grams", "kg", "kgs", "mg",
    "ltr", "ltrs", "litre", "litres", "liter", "liters", "pcs", "pc", "piece",
    "pieces", "pack", "packs", "tin", "tins", "can", "cans", "bottle",
    "bottles", "btl", "box", "boxes", "jar", "jars", "sachet", "sachets",
    "pouch", "pouches", "tray", "trays", "roll", "rolls", "tablet", "tablets",
    "tab", "tabs", "caps", "capsule", "capsules", "sheet", "sheets", "count",
    "ct", "gb", "tb", "wipes", "diaper", "diapers", "nappy", "nappies", "x",
})

NOISE_WORDS = frozenset({
    "www", "http", "https", "terms", "valid", "voucher", "discount", "app",
    "download", "follow", "like", "share", "page", "offer", "offers", "sale",
    "sales", "promo", "promotion", "aed", "dhs", "free", "gift", "win",
    "off", "hyper", "market", "supermarket", "centre", "center", "pay",
    "coop", "celebrat", "eid", "opening", "grand", "browse", "view",
    "details", "days", "price", "prices", "alus", "spar", "loyalty",
    "rewards", "membership", "subscribe", "social", "media", "store",
    "stores", "branch", "branches", "website",
})
NOISE_PHRASES = (
    "www.", "http", ".com", ".ae", "terms", "t&c", "valid", "national day",
    "view details", "days only", "aed price", "new price", "co-operative",
    "supermarket", "hypermarket", "select market", "all prices",
    "inclusive vat", "free home", "enjoy free", "eid al", "of your choice",
    "of your cholce",
)

_MONTH_TOKEN = r"(?:" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")"
DATE_ONLY_RE = re.compile(
    rf"^(?:\d{{1,2}}\s*[-–]\s*\d{{1,2}}\s*{_MONTH_TOKEN}(?:\s*\d{{4}})?"
    rf"|\d{{1,2}}\s+{_MONTH_TOKEN}(?:\s*\d{{4}})?"
    rf"|{_MONTH_TOKEN}\s+\d{{1,2}}(?:\s*[-–]\s*\d{{1,2}})?(?:,?\s*\d{{4}})?"
    rf"|{_MONTH_TOKEN}\s*\d{{4}})$",
    re.IGNORECASE,
)

_PACK_UNITS = (
    r"kg|kgs|g|gm|gms|gram|grams|mg|ml|mls|l|ltr|ltrs|litre|litres|"
    r"liter|liters|pcs|pc|piece|pieces|pack|packs|tin|tins|can|cans|bottle|"
    r"bottles|btl|box|boxes|jar|jars|sachet|sachets|pouch|pouches|tray|"
    r"trays|roll|rolls|tablet|tablets|tab|tabs|caps|capsule|capsules|sheet|"
    r"sheets|count|ct|gb|tb|wipes|diaper|diapers|nappy|nappies"
)
PACK_RE = re.compile(
    rf"(?:\d+(?:\.\d+)?\s*(?:[xX*×]\s*\d+(?:\.\d+)?\s*)?"
    rf"(?:{_PACK_UNITS})(?:\s*[xX*×]\s*\d+)?(?![A-Za-z])"
    rf"|pack\s+of\s+\d+(?![A-Za-z]))",
    re.IGNORECASE,
)
PER_UNIT_PACK_RE = re.compile(
    r"(?:(?:/|\bper\s+)(kg|kilo|pkt|pack|pc|pcs|piece|ltr|liter|litre|tray|box|bag|bunch)\b"
    r"|(?<![A-Za-z])perkg\b"
    r"|(?:(?<=[^I\s])|\b)IKG\b"
    r"|(?<=[A-Z])PKT\b)",
    re.IGNORECASE,
)


def load_sites(path: Path = WEBSITE_LINKS_PATH) -> List[Dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("sites", [])


def _clean_text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _ocr_lines_from_image(image_bytes: bytes, engine: RapidOCR) -> List[Dict[str, Any]]:
    """Shared OCR implementation used by both inline and worker-process OCR."""
    im = Image.open(io.BytesIO(image_bytes))
    if im.mode in {"P", "LA"} or im.info.get("transparency") is not None:
        im = im.convert("RGBA")
    else:
        im = im.convert("RGB")
    if im.width > 1800:
        ratio = 1800 / im.width
        im = im.resize((1800, int(im.height * ratio)), Image.Resampling.LANCZOS)

    result, _ = engine(np.array(im))
    lines: List[Dict[str, Any]] = []
    for item in result or []:
        if isinstance(item, dict):
            text = _clean_text(item.get("text"))
            box = item.get("box") or [[0, 0], [0, 0]]
            score = item.get("score", 1.0)
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            text = _clean_text(item[1])
            box = item[0] if item[0] is not None else [[0, 0], [0, 0]]
            score = item[2] if len(item) > 2 else 1.0
        else:
            continue
        if not text:
            continue
        try:
            y = float(box[0][1])
            x = float(box[0][0])
        except Exception:
            y, x = 0.0, 0.0
        lines.append({"text": text, "x": x, "y": y, "score": float(score)})

    lines.sort(key=lambda d: (round(d["y"], 1), d["x"]))
    return lines


_OCR_ENGINE: Optional[RapidOCR] = None


def _ocr_worker(image_bytes: bytes) -> List[Dict[str, Any]]:
    """Top-level worker so ProcessPoolExecutor can pickle it on Windows."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        _OCR_ENGINE = RapidOCR()
    return _ocr_lines_from_image(image_bytes, _OCR_ENGINE)


class WebScraper:
    def __init__(
        self,
        timeout: int = 30,
        max_catalogs: int = 3,
        max_pages_per_catalog: int = 5,
        max_listing_pages: int = 1,
        cache_path: Path = CI_CACHE_PATH,
        use_cache: bool = True,
        ocr_workers: int = 4,
        fetch_workers: int = 8,
        checkpoint_callback: Optional[Callable[[List[Dict[str, Any]], Dict[str, Any]], None]] = None,
        shard_index: int = 0,
        shard_total: int = 1,
    ):
        self.timeout = timeout
        self.ocr_workers = max(1, ocr_workers)
        self.fetch_workers = max(1, fetch_workers)
        self._lock = threading.RLock()
        self._ocr_pool: Optional[ProcessPoolExecutor] = None
        # A value of 0 means unlimited (full mode).
        self.max_catalogs = max_catalogs
        self.max_pages_per_catalog = max_pages_per_catalog
        # 0 means no listing-page limit (complete crawl).
        self.max_listing_pages = max(0, max_listing_pages)
        self.cache_path = Path(cache_path)
        self.cache: Dict[str, List[Dict[str, Any]]] = {}
        self.seen_image_urls: set = set()
        # Catalog URL -> (validity text, end date) read from its listing card.
        self.catalog_validity: Dict[str, Validity] = {}
        self._cache_new_count = 0
        if use_cache and self.cache_path.exists():
            try:
                self.cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
            except Exception:
                self.cache = {}
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        })
        self._ocr: Optional[RapidOCR] = None
        self.checkpoint_callback = checkpoint_callback
        self.shard_total = max(1, shard_total)
        self.shard_index = (
            min(max(0, shard_index), self.shard_total - 1) if self.shard_total > 1 else 0
        )

    @property
    def ocr(self) -> RapidOCR:
        if self._ocr is None:
            self._ocr = RapidOCR()
        return self._ocr

    @property
    def ocr_pool(self) -> ProcessPoolExecutor:
        with self._lock:
            if self._ocr_pool is None:
                self._ocr_pool = ProcessPoolExecutor(max_workers=self.ocr_workers)
            return self._ocr_pool

    def close(self) -> None:
        with self._lock:
            if self._ocr_pool is not None:
                self._ocr_pool.shutdown(wait=True, cancel_futures=False)
                self._ocr_pool = None

    def save_cache(self) -> None:
        try:
            with self._lock:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(
                    json.dumps(self.cache, ensure_ascii=False), encoding="utf-8"
                )
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] Could not save OCR cache: {exc}", flush=True)

    def _checkpoint(self, records: List[Dict[str, Any]], stats: Dict[str, Any]) -> None:
        if self.checkpoint_callback is None:
            return
        try:
            self.checkpoint_callback(records, stats)
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] Checkpoint callback failed: {exc}", flush=True)

    def _in_shard(self, url: str) -> bool:
        """Stable URL-based split so parallel jobs never overlap or miss a catalog."""
        if self.shard_total <= 1:
            return True
        digest = int.from_bytes(hashlib.sha256(url.encode("utf-8")).digest()[:4], "big")
        return digest % self.shard_total == self.shard_index

    @staticmethod
    def _dedupe_urls(urls: Iterable[str]) -> List[str]:
        seen = set()
        ordered = []
        for url in urls:
            key = url.split("#", 1)[0]
            if key in seen:
                continue
            seen.add(key)
            ordered.append(key)
        return ordered

    @staticmethod
    def _cap(items: List[str], limit: int) -> List[str]:
        return items if limit <= 0 else items[:limit]

    # ------------------------------------------------------------------
    # Fetching
    # ------------------------------------------------------------------
    def fetch(self, url: str) -> Tuple[str, str]:
        """Return (html, method). Falls back to Playwright when requests is blocked/empty."""
        last_error: Optional[Exception] = None
        try:
            resp = self.session.get(url, timeout=self.timeout, allow_redirects=True)
            if resp.status_code == 200 and len(resp.text.strip()) > 1000:
                return resp.text, "web_scraper_requests"
            last_error = RuntimeError(f"HTTP {resp.status_code}, body length {len(resp.text)}")
        except Exception as exc:  # noqa: BLE001
            last_error = exc

        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True, timeout=self.timeout * 1000
                )
                try:
                    page = browser.new_page(
                        user_agent=self.session.headers["User-Agent"],
                        locale="en-US",
                    )
                    page.goto(
                        url,
                        wait_until="domcontentloaded",
                        timeout=self.timeout * 1000,
                    )
                    page.wait_for_timeout(1500)
                    content = page.content()
                finally:
                    browser.close()
            if len(content.strip()) > 1000:
                return content, "web_scraper_playwright"
        except Exception as exc:  # noqa: BLE001
            last_error = exc

        raise RuntimeError(f"Failed to fetch {url}: {last_error}")

    def fetch_bytes(self, url: str) -> bytes:
        resp = self.session.get(url, timeout=self.timeout, allow_redirects=True)
        resp.raise_for_status()
        return resp.content

    # ------------------------------------------------------------------
    # Discovery
    # ------------------------------------------------------------------
    @staticmethod
    def _base_url(doc, page_url: str) -> str:
        """Honour HTML <base href> when resolving relative links."""
        base_hrefs = doc.xpath("//base[@href]")
        if base_hrefs:
            href = _clean_text(base_hrefs[0].get("href"))
            if href:
                return urljoin(page_url, href)
        return page_url

    @staticmethod
    def _normalize_url(url: str) -> str:
        return url.replace(" ", "%20")

    def discover_catalog_links(self, page_html: str, base_url: str, limit: Optional[int] = None) -> List[str]:
        try:
            doc = html.fromstring(page_html)
        except Exception:
            return []

        resolved_base = self._base_url(doc, base_url)
        base_parsed = urlparse(base_url)
        base_host = re.sub(r"^www\.", "", base_parsed.netloc.lower())
        base_path = base_parsed.path.rstrip("/").lower()
        detail_re = re.compile(
            r"/(?:catalogs?|flyers?|brochures?|offers?|promotions?|deals?)/[^/?#]+",
            re.IGNORECASE,
        )
        category_hub_re = re.compile(
            r"^/(?:abudhabi|dubai|sharjah|ajman|rak|fujairah|uaq|uae)/sale-offers(?:/[a-z-]+)?$",
            re.IGNORECASE,
        )

        # Score links so real catalog detail pages sort ahead of navigation
        # links and pagination. The listing page itself is never a catalog.
        scored: List[Tuple[int, int, str]] = []
        order = 0
        # URL -> elements that link to it, used to read each card's validity.
        link_elements: Dict[str, List[Any]] = {}

        # Some sites (e.g. ShoppingInformer) launch the multi-page catalog
        # viewer via onclick="catview('https://.../catalogs/...')".
        for match in re.finditer(
            r"""catview\(\s*['"]([^'"]+)['"]\s*\)""", page_html, re.IGNORECASE
        ):
            raw_target = _clean_text(match.group(1))
            if not raw_target:
                continue
            full = self._normalize_url(urljoin(resolved_base, raw_target))
            parsed = urlparse(full)
            if parsed.scheme not in {"http", "https"}:
                continue
            if re.sub(r"^www\.", "", parsed.netloc.lower()) != base_host:
                continue
            path = parsed.path.rstrip("/").lower()
            is_image = path.endswith((".jpg", ".jpeg", ".png", ".webp"))
            score = 6 if "/catalogs/" in path else (2 if is_image else 4)
            scored.append((score, order, full))
            order += 1

        for element in doc.xpath("//*[@onclick]"):
            target = re.search(
                r"""catview\(\s*['"]([^'"]+)['"]\s*\)""", element.get("onclick") or "", re.IGNORECASE
            )
            if target:
                full = self._normalize_url(urljoin(resolved_base, _clean_text(target.group(1))))
                link_elements.setdefault(full, []).append(element)

        for anchor in doc.xpath("//a[@href]"):
            href = _clean_text(anchor.get("href"))
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            anchor_text = _clean_text(anchor.text_content()).lower()
            href_lower = href.lower()
            keyword_match = any(k in href_lower for k in CATALOG_KEYWORDS)
            text_match = any(
                k in anchor_text
                for k in ("view details", "browse", "catalog", "offer", "flyer")
            )
            if not (keyword_match or text_match):
                continue

            full = self._normalize_url(urljoin(resolved_base, href))
            parsed = urlparse(full)
            if parsed.scheme not in {"http", "https"}:
                continue
            # Stay on the same site; app-store/social links are not catalogs.
            if re.sub(r"^www\.", "", parsed.netloc.lower()) != base_host:
                continue

            path = parsed.path.rstrip("/").lower()
            if path == base_path or path.endswith("/go") or category_hub_re.match(path):
                continue
            if any(
                part in path
                for part in (
                    "/corporate/", "/mobileapp", "/privacy", "/terms",
                    "/contact", "/about", "/login", "/signup",
                )
            ):
                continue

            score = 3 if detail_re.search(parsed.path) else 0
            if text_match:
                score += 2
            if any(k in path for k in CATALOG_KEYWORDS):
                score += 1
            scored.append((score, order, full))
            link_elements.setdefault(full, []).append(anchor)
            order += 1

        scored.sort(key=lambda item: (-item[0], item[1]))
        ordered = [url for _, _, url in scored]
        # Detail links (/catalogs/<x>, /offers/<id>) mark card boundaries; a
        # store link inside the same card must not.
        card_links = {url for score, _, url in scored if score >= 3} or set(link_elements)
        self._record_listing_validity(link_elements, resolved_base, card_links)
        return self._cap(self._dedupe_urls(ordered), self.max_catalogs if limit is None else limit)

    def _record_listing_validity(
        self,
        link_elements: Dict[str, List[Any]],
        resolved_base: str,
        card_links: set,
    ) -> None:
        """Read each catalog's validity from its own listing card.

        Every site except LeafletStore prints the validity next to the catalog
        link ("Valid Till Dec 03, 2026", "+8 Days left", "5 - 10 Dec", ...).
        This is far more reliable than finding a date inside the flyer image.
        """
        if not link_elements:
            return
        candidates = set(card_links)
        today = today_gst()

        def catalog_urls_in(node: Any) -> set:
            found = set()
            for href in node.xpath(".//@href | ./@href"):
                found.add(self._normalize_url(urljoin(resolved_base, _clean_text(href))))
            for onclick in node.xpath(".//@onclick | ./@onclick"):
                target = re.search(r"""catview\(\s*['"]([^'"]+)['"]""", str(onclick), re.IGNORECASE)
                if target:
                    found.add(self._normalize_url(urljoin(resolved_base, _clean_text(target.group(1)))))
            return found & candidates

        for url, elements in link_elements.items():
            with self._lock:
                if url in self.catalog_validity:
                    continue
            for element in elements:
                found = validity_near(
                    element,
                    today,
                    belongs_to_other_catalog=lambda node, url=url: bool(catalog_urls_in(node) - {url}),
                )
                if found is not None:
                    with self._lock:
                        self.catalog_validity.setdefault(url, found)
                    break

    def discover_pagination_links(self, page_html: str, base_url: str) -> List[str]:
        """Find listing-page links (page=2, /page/2, rel=next, numeric page links)."""
        try:
            doc = html.fromstring(page_html)
        except Exception:
            return []

        resolved_base = self._base_url(doc, base_url)
        base_host = urlparse(base_url).netloc
        candidates: List[str] = []
        for anchor in doc.xpath("//a[@href]"):
            href = _clean_text(anchor.get("href"))
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            full = self._normalize_url(urljoin(resolved_base, href))
            if urlparse(full).netloc != base_host:
                continue
            text = _clean_text(anchor.text_content()).lower()
            rel = _clean_text(anchor.get("rel")).lower()
            href_lower = full.lower()
            if (
                "next" in rel
                or text in {"next", "»", "›"}
                or "next page" in text
                or re.search(r"(?:[?&](?:page|p|pg)=\d+)", href_lower)
                or re.search(r"/page/\d+", href_lower)
                or re.fullmatch(r"\d{1,3}", text)
            ):
                candidates.append(full)

        return self._cap(self._dedupe_urls(candidates), self.max_listing_pages)

    def extract_image_urls(self, page_html: str, page_url: str) -> List[str]:
        try:
            doc = html.fromstring(page_html)
        except Exception:
            return []

        resolved_base = self._base_url(doc, page_url)

        # Flipbook/lightbox viewers list the full-resolution pages in JS rather
        # than in <img> tags. Prefer those: on such pages every <img> is a
        # small cover thumbnail that OCR cannot read.
        full_pages: List[str] = []
        for block in re.findall(
            r"pages\s*:\s*\[(.*?)\]", page_html, re.IGNORECASE | re.DOTALL
        ):
            for src in re.findall(
                r"""["']?(?:src|image|url)["']?\s*:\s*["']([^"']+)["']""",
                block,
                re.IGNORECASE,
            ):
                candidate = self._normalize_url(
                    urljoin(resolved_base, src.replace("\\/", "/"))
                )
                if candidate.lower().split("?", 1)[0].endswith(
                    (".jpg", ".jpeg", ".png", ".webp")
                ):
                    full_pages.append(candidate)
        if full_pages:
            return self._cap(self._dedupe_urls(full_pages), self.max_pages_per_catalog)

        raw: List[Tuple[str, bool]] = []

        def pick_srcset(value: str) -> str:
            best_url = ""
            best_weight = -1.0
            for part in value.split(","):
                bits = part.strip().split()
                if not bits:
                    continue
                weight = 1.0
                if len(bits) > 1:
                    match = re.fullmatch(r"(\d+(?:\.\d+)?)([wx])", bits[1])
                    if match:
                        weight = float(match.group(1))
                        if match.group(2) == "x":
                            weight *= 1000
                if weight > best_weight:
                    best_weight = weight
                    best_url = bits[0]
            return best_url

        def is_thumbnail(element) -> bool:
            width = height = None
            try:
                width = int(float(element.get("width"))) if element.get("width") else None
            except (TypeError, ValueError):
                width = None
            try:
                height = int(float(element.get("height"))) if element.get("height") else None
            except (TypeError, ValueError):
                height = None
            if (
                (width is not None and width < 200)
                or (height is not None and height < 200)
                or (
                    width is not None and height is not None
                    and width * height < 120_000
                )
            ):
                return True
            hint = f"{element.get('class') or ''} {element.get('alt') or ''}".lower()
            return any(word in hint for word in IMAGE_SKIP_WORDS)

        def is_real_url(value: str) -> bool:
            return (
                bool(value)
                and not value.startswith("data:")
                and not any(word in value.lower() for word in IMAGE_SKIP_WORDS)
            )

        for element in doc.xpath("//img | //source"):
            attributes = ("srcset", "data-srcset")
            size_element = element
            if element.tag == "img":
                src_value = str(element.get("src") or "").strip()
                src_is_real = is_real_url(src_value)
                # A real src is usually the full-size page; data-src on the same
                # element is often a smaller "medium" variant. Only fall back to
                # lazy attributes when src is a placeholder.
                attributes = (
                    ("srcset", "data-srcset", "src")
                    if src_is_real
                    else (
                        "data-src", "data-original", "data-lazy-src",
                        "srcset", "data-srcset", "src",
                    )
                )
            else:
                # <source> inside <picture> shares the <img> fallback's size
                # and alt text; without this the picture's logo slips through.
                picture = element.getparent()
                if picture is not None:
                    fallbacks = picture.xpath(".//img")
                    if fallbacks:
                        size_element = fallbacks[0]
                        # The <img> is the real page. A <source> here is a
                        # same-image preview in another format, not page 2.
                        if any(
                            is_real_url(str(size_element.get(attr) or "").strip())
                            for attr in ("src", "data-src", "data-original", "data-lazy-src")
                        ):
                            continue
            is_small = is_thumbnail(size_element)
            for attr in attributes:
                text = str(element.get(attr) or "").strip()
                if not text:
                    continue
                if attr.endswith("srcset"):
                    candidate = pick_srcset(text)
                else:
                    candidate = text.split(" ")[0]
                if candidate:
                    raw.append((candidate, is_small))

        urls: List[str] = []
        seen = set()
        for value, is_small in raw:
            if is_small or value.startswith("data:"):
                continue
            full = self._normalize_url(urljoin(resolved_base, value))
            lower = full.lower()
            path = lower.split("?", 1)[0]
            # AVIF duplicates are the same page as the JPEG variant, and not
            # every Pillow build can decode them.
            if path.endswith((".avif", ".svg")):
                continue
            # Explicit /cover/ and /thumb/ paths are cards, not flyer pages.
            if any(part in lower for part in ("/cover/", "/covers/", "/thumb/", "/thumbnail/")):
                continue
            # Size embedded in the filename, e.g. cover_300x406 or logo_82x82.
            dims = re.search(r"(\d{2,4})x(\d{2,4})(?=[./_-])", path)
            if dims and (int(dims.group(1)) < 200 or int(dims.group(2)) < 200):
                continue
            if any(skip in lower for skip in IMAGE_SKIP_WORDS):
                continue
            looks_like_catalog_image = any(
                key in lower for key in ("upload", "catalog", "page", "flyer", "offer")
            ) or path.endswith((".jpg", ".jpeg", ".png", ".webp"))
            if not looks_like_catalog_image:
                continue
            if full in seen:
                continue
            seen.add(full)
            urls.append(full)

        return self._cap(urls, self.max_pages_per_catalog)

    # ------------------------------------------------------------------
    # OCR and parsing
    # ------------------------------------------------------------------
    @staticmethod
    def _url_cache_key(url: str) -> str:
        return "url:" + hashlib.sha1(url.encode("utf-8")).hexdigest()

    def ocr_image(self, image_bytes: bytes) -> List[Dict[str, Any]]:
        """OCR an image, reusing cached results for identical image bytes."""
        key = hashlib.sha256(image_bytes).hexdigest()
        with self._lock:
            cached = self.cache.get(key)
        if cached is not None:
            return cached
        lines = self._ocr_image_uncached(image_bytes)
        with self._lock:
            self.cache[key] = lines
            self._cache_new_count += 1
            should_save = self._cache_new_count % 25 == 0
        if should_save:
            self.save_cache()
        return lines

    def _ocr_image_uncached(self, image_bytes: bytes) -> List[Dict[str, Any]]:
        return _ocr_lines_from_image(image_bytes, self.ocr)

    @staticmethod
    def parse_price(text: str) -> Optional[float]:
        clean = _clean_text(text).replace(",", "")
        if not clean:
            return None
        lower = clean.lower()
        # Whole-word matching: "Coffee" must not be treated as "off" and
        # "Premium" must not be treated as an EMI instalment line.
        if "%" in lower or re.search(r"\b(?:tabby|tamara|points|emi|valid)\b", lower):
            return None
        if re.search(r"\boff\b", lower):
            return None
        has_marker = bool(re.search(
            r"(?:(?:AED|DHS|SAR|USD)(?![A-Za-z])|(?<![A-Za-z])[DĐ](?=\s*\d)|\$|#)",
            clean,
            re.IGNORECASE,
        ))
        if not has_marker and (
            re.search(
                r"(?<![a-z])(kg|kgs|g|gm|gms|mg|ml|ltr|ltrs|l|pcs|pc|gb|tb|mah|hz|mp|inch|inches)\b",
                lower,
            )
            or re.search(r"\d+(?:\.\d+)?\s*(?:\"|''|”)", clean)
        ):
            return None
        match = re.search(
            r"(?:(?:AED|DHS|SAR|USD|\$|D|Đ|#)\s*)?(\d{1,5}(?:\.\d{1,2})?)",
            clean,
            re.IGNORECASE,
        )
        if not match:
            return None

        number_text = match.group(1)
        has_decimal = "." in number_text
        # Page numbers, years and OCR codes should not become prices unless they
        # carry a currency marker or a decimal badge.
        if not has_decimal and not has_marker:
            return None

        try:
            value = float(number_text)
        except ValueError:
            return None
        if not has_decimal and value < 5:
            return None
        if 0.5 <= value <= 99999:
            return value
        return None

    @classmethod
    def _is_price_line(cls, text: str) -> bool:
        """True when a line is a price, not a title that merely contains a number.

        "Milk 1.5L" parses as a decimal, but it is a product title. A real price
        line has no meaningful product word left after badge/unit tokens.
        """
        if cls.parse_price(text) is None:
            return False
        words = re.findall(r"[a-z]+", text.lower())
        meaningful = [
            word for word in words
            if len(word) > 1
            and word not in BADGE_TOKENS
            and word not in UNIT_WORDS
        ]
        return not meaningful

    @staticmethod
    def parse_pack(text: str) -> str:
        total_match = re.search(rf"=\s*({PACK_RE.pattern})", text, re.IGNORECASE)
        if total_match:
            return _clean_text(total_match.group(1))
        match = PACK_RE.search(text)
        if match:
            return _clean_text(match.group(0))
        per_unit = PER_UNIT_PACK_RE.search(text)
        if per_unit:
            token = per_unit.group(0).strip().upper()
            if token == "IKG":
                return "1 kg"
            if token == "PKT":
                return "Per Pkt"
            unit = (per_unit.group(1) or "kg").lower()
            return f"Per {unit.capitalize()}"
        return ""

    @staticmethod
    def parse_validity(lines: Iterable[Dict[str, Any]], today: dt.date) -> Tuple[str, Optional[dt.date]]:
        """OCR fallback: validity printed on the flyer page itself (see src/validity.py)."""
        return parse_validity_lines(lines, today)

    @classmethod
    def _is_noise(cls, text: str) -> bool:
        """True only when a line is entirely UI / marketing text.

        The old implementation used substring checks, so "Coffee" matched "off",
        "Apple" matched "app" and "Premium" matched "emi". Whole-word checks keep
        real product words and only drop genuine badge / UI lines.
        """
        lowered = text.lower()
        if any(phrase in lowered for phrase in NOISE_PHRASES):
            return True
        # Reject percentage marketing patterns: "100%PURE", "0%LEAKS", etc.
        if re.match(r"^\d+%[a-z]{2,}$", lowered):
            return True
        words = re.findall(r"[a-z]+", lowered)
        if not words:
            return True
        return not any(
            word not in NOISE_WORDS and word not in BADGE_TOKENS
            for word in words
        )

    @classmethod
    def _tidy_title(cls, text: str) -> str:
        cleaned = _clean_text(text).strip(" -–—•·|,;:/")
        cleaned = re.sub(r"^(?:[•·*\-–—|]+\s*)+", "", cleaned)
        # Strip a leading date range that OCR glued to a real product name.
        cleaned = re.sub(
            r"^\d{1,2}(?:st|nd|rd|th)?\s*(?:[-–/]|to)\s*\d{1,2}(?:st|nd|rd|th)?\s+",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        words: List[str] = []
        for token in cleaned.split():
            # OCR often drops spaces in long glued titles. Split CamelCase only
            # for long tokens so short brands such as "iPhone" stay untouched.
            if len(token) > 14 and sum(ch.isupper() for ch in token) >= 3:
                token = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", token)
            words.append(token)
        cleaned = _clean_text(" ".join(words))
        cleaned = cleaned.strip(" -–—•·|,;:/")
        collapsed: List[str] = []
        for token in cleaned.split():
            if not collapsed or token.lower() != collapsed[-1].lower():
                collapsed.append(token)
        return " ".join(collapsed)

    @classmethod
    def _is_banner_text(cls, text: str) -> bool:
        """Reject OCR-glued banners such as OFFERSAVAILABLEAT...29NOVEMBER."""
        lowered = text.lower()
        # Use word boundaries to avoid substring matches like "mp" in "pampers"
        banner_pattern = re.compile(r"\b(?:" + "|".join([
            "offer", "discount", "available", "branch", "valid", "shop",
            "save", "deal", "promo", "reward", "rear", "front",
            "camera", "display", "battery", "ram", "storage", "processor",
            "screen", "model", "weight", "wifi", "bluetooth",
        ]) + r")\b")
        if re.search(r"\d", lowered) and banner_pattern.search(lowered):
            return True
        if " " not in text:
            alpha = re.findall(r"[A-Za-z]", text)
            banner_keys = (
                "save", "deal", "offer", "price", "discount", "purchase",
                "aed", "free", "delivery", "download", "shop", "valid",
                "promo", "reward", "cashback", "vat", "inclusive", "selectmarket",
            )
            if len(alpha) >= 8 and any(re.search(rf"\b{re.escape(key)}\b", lowered) for key in banner_keys):
                return True
        words = re.findall(r"[a-z]+", lowered)
        if len(words) >= 6:
            ui_words = sum(
                1 for word in words
                if word in NOISE_WORDS or word in BADGE_TOKENS
            )
            if ui_words >= 3:
                return True
        return False

    @classmethod
    def _is_product_name(cls, text: str) -> bool:
        cleaned = _clean_text(text)
        if not 4 <= len(cleaned) <= 250:
            return False
        if cleaned.startswith((".", ",", ";", ":")):
            return False
        if cls._is_price_line(cleaned):
            return False
        if DATE_ONLY_RE.match(cleaned):
            return False
        if sum(ch.isalpha() for ch in cleaned) < 3:
            return False
        # Stray symbols and lower-case word.word glitches are reliable signs of
        # OCR garbage. "Dr. Oetker" and "S.Pellegrino" still pass.
        if re.search(r"[*#~|]|\.\.|(?<=[a-z])\.(?=[a-z])", cleaned):
            return False
        if cls._is_noise(cleaned) or cls._is_banner_text(cleaned):
            return False

        # Reject measurement-only lines (e.g., "100G", "1.5L", "500ml", "180ml")
        if re.fullmatch(rf"[\d\s.,/xX*×\-–]+{_PACK_UNITS}[\s.,/xX*×\-–]*", cleaned, re.IGNORECASE):
            return False

        # Reject percentage marketing patterns anywhere: "100%PURE", "0%LEAKS", "100%COMFORT", "%100 juice"
        if re.search(r"\d+%\s*[A-Za-z]{2,}|%\d+\s*[A-Za-z]{2,}", cleaned):
            return False

        # Reject lines starting with number + parenthetical garbage: "2 (AssortedFlavours cgiiolo)"
        if re.match(r"^\d+\s*\([^)]+\)", cleaned):
            return False

        # Reject lines starting with number followed by garbage/symbols: "10 &comfort", "20 100SOFT", "20 +Mic PORODO"
        if re.match(r"^\d+\s*[&+#@]", cleaned):
            return False

        # Reject lines starting with number + measurement-like text: "20 100SOFT", "8 100MLGlassOil", "12 1.5L&500ml"
        if re.match(rf"^\d+\s*(?:\d+{_PACK_UNITS}|\d+[A-Z][a-z]+)", cleaned, re.IGNORECASE):
            return False

        # Reject fragmented parenthetical garbage: "(gis) b", "(g5) gud aigilow", "(Kimball) EProx"
        if re.match(r"^\([A-Za-z0-9]{1,6}\)\s*\w*$", cleaned) and len(cleaned) < 20:
            return False

        # Reject high symbol/digit ratio garbage: "1.5TPHEV1.6T", "1.5x6/0500x2iolo"
        alpha = sum(ch.isalpha() for ch in cleaned)
        digit = sum(ch.isdigit() for ch in cleaned)
        symbol = len(cleaned) - alpha - digit
        if len(cleaned) > 0 and (symbol / len(cleaned) > 0.35 or digit / len(cleaned) >= 0.5):
            return False

        # Reject camelCase/OCR-glued fragments: "BPAJar", "TPHEV", "aiLL", "GlassOil" (when mixed with measurements)
        # These are typically OCR artifacts where words are glued without spaces
        # Pattern 1: lowercase + 2+ uppercase (e.g., "aiLL")
        # Pattern 2: 2+ uppercase + lowercase (e.g., "BPAJar")
        mixed_fragments = re.findall(r"[a-z][A-Z]{2,}|[A-Z]{2,}[a-z]", cleaned)
        if mixed_fragments and (digit > 0 or symbol > 2 or re.search(rf"\d{_PACK_UNITS}", cleaned, re.IGNORECASE)):
            return False

        # Reject all-caps fragments (OCR glue): "BPA", "TPHEV", "AI" when mixed with measurements/numbers
        # Use lookbehind/lookahead since \b doesn't work between letters and digits
        caps_fragments = re.findall(r"(?<![A-Za-z])[A-Z]{3,}(?![A-Za-z])", cleaned)
        known_acronyms = {"UAE", "USA", "UK", "EU", "KG", "PCS", "ML", "GM", "LTR", "BTL", "PKT", "CAP", "TAB", "SHT", "ROL", "CTN", "BOX", "JAR", "TIN", "CAN", "BAG", "PACK", "PC", "CT", "GB", "TB", "MHZ", "GHZ", "WATT", "VOLT", "AMP", "HP", "KW", "PSI", "BAR", "LBS", "OZ", "IN", "FT", "CM", "MM", "KM", "MPH", "KPH", "RPM", "FPS", "DPI", "PPI", "HD", "UHD", "FHD", "QHD", "LED", "OLED", "LCD", "RAM", "SSD", "HDD", "CPU", "GPU", "OS", "UI", "API", "SDK", "AI", "ML", "IOT", "WIFI", "BT", "NFC", "GPS", "LTE", "5G", "4G", "3G", "SIM", "SD", "USB", "HDMI", "VGA", "DVI", "DP", "RGB", "CMYK", "HDR", "FPS", "HZ", "KHZ", "MHZ", "GHZ"}
        if caps_fragments and (digit > 0 or symbol > 2 or re.search(rf"\d{_PACK_UNITS}", cleaned, re.IGNORECASE)):
            # Check if any caps fragment is not a known acronym
            for frag in caps_fragments:
                if frag not in known_acronyms and not re.match(r"^[A-Z]{1,2}\d+$", frag):
                    return False

        # Reject lines starting with single digit + short word (likely page/line numbers): "5 Ipnes"
        if re.match(r"^[1-9]\s+[A-Za-z]{1,6}$", cleaned):
            return False

        # Reject measurement-heavy lines without real product names: "2 100G, Netherlands (100G)", "8 100MLGlassOil Spray Bottle X96"
        # If after removing numbers, units, and common countries, very little alpha remains
        alpha_only = re.sub(r"[\d\s.,/xX*×\-–()%]+|" + _PACK_UNITS + r"|\b(?:netherlands|uae|usa|australia|canada|uk|ua|uk)\b", " ", cleaned, flags=re.IGNORECASE)
        alpha_only = " ".join(alpha_only.split())
        if len(alpha_only) < 4 and len(cleaned) > 10:
            return False

        # Reject lines with too many short/fragmented words (OCR artifacts)
        # Exclude common brand prefixes that are naturally short
        BRAND_PREFIXES = frozenset({
            "al", "el", "de", "la", "van", "von", "di", "da", "du", "le", "lo",
            "mc", "mac", "st", "ste", "san", "santa", "del", "della", "delle",
            "dos", "das", "do", "o", "y", "e", "et", "in", "of", "the", "and",
        })
        words = re.findall(r"[A-Za-z][A-Za-z&'.-]*", cleaned)
        short_words = [w for w in words if len(w) <= 3 and w.lower() not in BRAND_PREFIXES]
        # Only apply when there are enough words to be meaningful
        if len(words) >= 5 and len(short_words) / len(words) > 0.7:
            return False

        # Reject single short "words" that are likely OCR fragments: "Ipnes", "plb", "cgiiolo"
        if len(words) == 1 and len(words[0]) <= 6 and words[0].lower() not in BRAND_PREFIXES:
            # Allow known brands/products but reject random fragments
            # Check for vowel presence (real words have vowels)
            word = words[0]
            has_vowel = any(v in word.lower() for v in "aeiou")
            if not has_vowel or not re.match(r"^[A-Z][a-z]+$", word):
                return False

        # Reject lines that are mostly parenthetical content
        paren_content = re.findall(r"\([^)]+\)", cleaned)
        if paren_content:
            paren_chars = sum(len(p) for p in paren_content)
            if paren_chars / len(cleaned) > 0.6:
                return False

        pack = cls.parse_pack(cleaned)
        if pack and pack.lower() == cleaned.lower():
            return False
        without_pack = PACK_RE.sub(" ", cleaned)
        without_pack = PER_UNIT_PACK_RE.sub(" ", without_pack)
        without_pack = re.sub(r"\d+", " ", without_pack)
        if sum(ch.isalpha() for ch in without_pack) < 3:
            return False
        words = re.findall(r"[A-Za-z][A-Za-z&'.-]*", cleaned)
        if len(words) == 1 and cleaned.endswith("."):
            return False
        meaningful = [
            word for word in words
            if len(word) > 1
            and word.lower() not in BADGE_TOKENS
            and word.lower() not in UNIT_WORDS
        ]
        if not meaningful:
            return False
        if len(words) == 1 and meaningful[0].lower() in GENERIC_TERMS:
            return False
        return True

    @staticmethod
    def _geometry(x_range: float, median_gap: float) -> Tuple[float, float, float, float]:
        x_tol = max(100.0, min(260.0, 0.15 * max(x_range, 700.0)))
        max_gap = min(420.0, max(90.0, 10.0 * max(median_gap, 8.0)))
        merge_gap = max(24.0, min(95.0, 3.0 * max(median_gap, 8.0)))
        stacked_gap = max(merge_gap, 2.5 * max(median_gap, 8.0))
        return x_tol, max_gap, merge_gap, stacked_gap

    def _name_anchor_above(
        self,
        lines: List[Dict[str, Any]],
        index: int,
        x_tol: float,
        max_gap: float,
        stacked_gap: float,
    ) -> Optional[Tuple[int, float]]:
        """Nearest valid title line above a price in the same column."""
        price_line = lines[index]
        xp = float(price_line.get("x", 0.0) or 0.0)
        yp = float(price_line.get("y", 0.0) or 0.0)
        current_price = self.parse_price(_clean_text(price_line.get("text"))) or 0.0
        fallback: Optional[Tuple[int, float]] = None
        for back in range(1, min(10, index + 1)):
            candidate = lines[index - back]
            cy = float(candidate.get("y", 0.0) or 0.0)
            cx = float(candidate.get("x", 0.0) or 0.0)
            text = _clean_text(candidate.get("text"))
            if not text:
                continue
            if yp - cy > max_gap:
                break
            if abs(cx - xp) > x_tol:
                continue
            if self._is_price_line(text):
                above_price = self.parse_price(text) or 0.0
                if yp - cy <= stacked_gap and above_price >= current_price:
                    # Stacked "was" price: keep scanning for the title.
                    continue
                break
            score = float(candidate.get("score", 1.0) or 1.0)
            if score < OCR_MIN_ANCHOR:
                continue
            if self._is_product_name(text):
                if score >= OCR_LOW_CONFIDENCE:
                    return index - back, yp - cy
                if fallback is None:
                    fallback = (index - back, yp - cy)
        return fallback

    def _name_anchor_below(
        self,
        lines: List[Dict[str, Any]],
        index: int,
        x_tol: float,
        max_gap: float,
    ) -> Optional[Tuple[int, float]]:
        """Nearest valid title line below a price (name-under-price layouts)."""
        price_line = lines[index]
        xp = float(price_line.get("x", 0.0) or 0.0)
        yp = float(price_line.get("y", 0.0) or 0.0)
        fallback: Optional[Tuple[int, float]] = None
        for forward in range(1, min(9, len(lines) - index)):
            candidate = lines[index + forward]
            cy = float(candidate.get("y", 0.0) or 0.0)
            cx = float(candidate.get("x", 0.0) or 0.0)
            text = _clean_text(candidate.get("text"))
            if not text:
                continue
            if cy - yp > max_gap:
                break
            if abs(cx - xp) > x_tol:
                continue
            if self._is_price_line(text):
                break
            score = float(candidate.get("score", 1.0) or 1.0)
            if score < OCR_MIN_ANCHOR:
                continue
            if self._is_product_name(text):
                if score >= OCR_LOW_CONFIDENCE:
                    return index + forward, cy - yp
                if fallback is None:
                    fallback = (index + forward, cy - yp)
        return fallback

    def _has_price_below(
        self,
        lines: List[Dict[str, Any]],
        index: int,
        price: float,
        x_tol: float,
        stacked_gap: float,
    ) -> bool:
        """True for the struck-through "was" price of a stacked pair.

        Only a *higher* price below the current one is treated as the old price;
        a lower price is the current offer and must keep its title.
        """
        price_line = lines[index]
        xp = float(price_line.get("x", 0.0) or 0.0)
        yp = float(price_line.get("y", 0.0) or 0.0)
        for forward in range(1, min(5, len(lines) - index)):
            candidate = lines[index + forward]
            cy = float(candidate.get("y", 0.0) or 0.0)
            cx = float(candidate.get("x", 0.0) or 0.0)
            if cy - yp > stacked_gap:
                break
            if abs(cx - xp) > x_tol:
                continue
            text = _clean_text(candidate.get("text"))
            below = self.parse_price(text)
            if below is not None and self._is_price_line(text):
                return below < price
        return False

    def _build_name_from_anchor(
        self,
        lines: List[Dict[str, Any]],
        anchor: int,
        direction: str,
        used_anchors: set,
        x_tol: float,
        merge_gap: float,
    ) -> str:
        """Join the anchor title with adjacent title lines in reading order."""
        anchor_text = self._tidy_title(lines[anchor].get("text"))
        chosen: List[Tuple[float, float, str]] = [
            (
                float(lines[anchor].get("y", 0.0) or 0.0),
                float(lines[anchor].get("x", 0.0) or 0.0),
                anchor_text,
            )
        ]
        step = -1 if direction == "above" else 1
        position = anchor + step
        while 0 <= position < len(lines) and len(chosen) < 3:
            if position in used_anchors:
                break
            line = lines[position]
            text = _clean_text(line.get("text"))
            if not text:
                position += step
                continue
            if float(line.get("score", 1.0) or 1.0) < OCR_MIN_CONTINUATION:
                position += step
                continue
            if self._is_price_line(text):
                break
            if not self._is_product_name(text):
                position += step
                continue
            cy = float(line.get("y", 0.0) or 0.0)
            cx = float(line.get("x", 0.0) or 0.0)
            if abs(chosen[-1][0] - cy) > merge_gap:
                break
            if abs(chosen[-1][1] - cx) > x_tol:
                break
            chosen.append((cy, cx, self._tidy_title(text)))
            position += step

        chosen.sort(key=lambda item: (item[0], item[1]))
        merged = self._tidy_title(" ".join(item[2] for item in chosen))
        if self._is_product_name(merged):
            return merged[:250]
        return anchor_text[:250] if self._is_product_name(anchor_text) else ""

    def records_from_ocr(
        self,
        lines: List[Dict[str, Any]],
        site: Dict[str, Any],
        catalog_url: str,
        image_url: str,
        method: str,
        page_no: int,
        today: dt.date,
        stats: Optional[Dict[str, Any]] = None,
        catalog_validity: Optional[Validity] = None,
    ) -> List[Dict[str, Any]]:
        # Prefer the validity printed on the catalog's listing card; it covers
        # every page of the catalog. Fall back to a date printed on this page.
        if catalog_validity is not None:
            validity_text, validity_end = catalog_validity
        else:
            validity_text, validity_end = self.parse_validity(lines, today)
        if validity_end and validity_end < today:
            if stats is not None:
                stats["expired_images"] = stats.get("expired_images", 0) + 1
            return []
        if validity_end is not None:
            validity_text = format_validity(validity_end)

        if not lines:
            return []

        xs = [float(line.get("x", 0.0) or 0.0) for line in lines]
        ordered_y = sorted(float(line.get("y", 0.0) or 0.0) for line in lines)
        x_range = (max(xs) - min(xs)) if xs else 0.0
        gaps = [b - a for a, b in zip(ordered_y, ordered_y[1:]) if b - a > 1.0]
        median_gap = sorted(gaps)[len(gaps) // 2] if gaps else 12.0

        raw_prices: List[Tuple[int, float]] = []
        for index, line in enumerate(lines):
            text = _clean_text(line.get("text"))
            price = self.parse_price(text)
            if price is None or not self._is_price_line(text):
                continue
            raw_prices.append((index, price))
            if stats is not None:
                stats["prices_detected"] = stats.get("prices_detected", 0) + 1

        x_tol, max_gap, merge_gap, stacked_gap = self._geometry(x_range, median_gap)

        # Drop the upper "was" price of a stacked pair so the current, lower
        # price keeps the title.
        price_entries: List[Tuple[int, float]] = []
        for index, price in raw_prices:
            if self._has_price_below(lines, index, price, x_tol, stacked_gap):
                if stats is not None:
                    stats["stacked_prices_skipped"] = stats.get(
                        "stacked_prices_skipped", 0
                    ) + 1
                continue
            price_entries.append((index, price))

        # Pair each price with the nearest unused title line. This prevents one
        # title line being reused for two neighbouring prices. A clean title
        # slightly farther away outranks a close OCR-garbage line.
        def anchor_rank(anchor_index: int, distance: float) -> float:
            score = float(lines[anchor_index].get("score", 1.0) or 1.0)
            if score >= OCR_LOW_CONFIDENCE:
                return distance
            return distance + OCR_CONFIDENCE_PENALTY

        anchor_options: List[Tuple[float, int, int, str]] = []
        for index, _ in price_entries:
            above = self._name_anchor_above(lines, index, x_tol, max_gap, stacked_gap)
            if above:
                anchor_options.append(
                    (anchor_rank(above[0], above[1]), index, above[0], "above")
                )
            below = self._name_anchor_below(lines, index, x_tol, max_gap)
            if below:
                anchor_options.append(
                    (anchor_rank(below[0], below[1]), index, below[0], "below")
                )

        anchor_options.sort(key=lambda item: (item[0], item[1]))
        assignment: Dict[int, Tuple[int, str]] = {}
        used_anchors: set = set()
        for _, price_index, anchor_index, direction in anchor_options:
            if price_index in assignment or anchor_index in used_anchors:
                continue
            assignment[price_index] = (anchor_index, direction)
            used_anchors.add(anchor_index)

        records: List[Dict[str, Any]] = []
        for index, price in price_entries:
            chosen = assignment.get(index)
            product_name = ""
            if chosen is not None:
                product_name = self._build_name_from_anchor(
                    lines, chosen[0], chosen[1], used_anchors, x_tol, merge_gap
                )
            if not product_name:
                if stats is not None:
                    stats["skipped_no_name"] = stats.get("skipped_no_name", 0) + 1
                continue

            pack = self.parse_pack(product_name)
            if not pack:
                xp = float(lines[index].get("x", 0.0) or 0.0)
                for offset in range(1, 4):
                    for position in (index - offset, index + offset):
                        if not 0 <= position < len(lines):
                            continue
                        candidate = lines[position]
                        cx = float(candidate.get("x", 0.0) or 0.0)
                        if abs(cx - xp) > x_tol:
                            continue
                        text = _clean_text(candidate.get("text"))
                        if self._is_price_line(text):
                            continue
                        pack = self.parse_pack(text)
                        if pack:
                            break
                    if pack:
                        break

            records.append({
                "Page": str(page_no),
                "Product Name": product_name,
                "Pack Size / Unit": pack,
                "Price": price,
                "Currency": DEFAULT_CURRENCY,
                "Promo Validity": validity_text,
                "Extraction Method": f"{method}_ocr",
                "Source Site": site.get("name", "Unknown"),
                "Extracted At": dt.datetime.now(GST).strftime("%Y-%m-%d %H:%M:%S"),
                "Emirates": site.get("emirate") or DEFAULT_EMIRATE,
                "Link": catalog_url,
                "_debug_image": image_url,
            })
            if stats is not None:
                stats["names_built"] = stats.get("names_built", 0) + 1

        return [r for r in records if any(r.get(col) not in (None, "") for col in CI_EXCEL_COLUMNS)]

    # ------------------------------------------------------------------
    # Orchestration
    # ------------------------------------------------------------------
    def _process_images(
        self,
        image_urls: List[str],
        site: Dict[str, Any],
        catalog_url: str,
        page_method: str,
        today: dt.date,
        records: List[Dict[str, Any]],
        stats: Dict[str, Any],
        site_name: str,
        catalog_validity: Optional[Validity] = None,
    ) -> None:
        """Dedupe, cache-check, fetch and OCR page images in parallel."""
        pending: List[Tuple[int, str, str]] = []

        for page_no, image_url in enumerate(image_urls, start=1):
            with self._lock:
                if image_url in self.seen_image_urls:
                    stats["duplicate_images"] += 1
                    continue
                self.seen_image_urls.add(image_url)
            url_key = self._url_cache_key(image_url)
            with self._lock:
                cached_lines = self.cache.get(url_key)
            if cached_lines is not None:
                stats["cached_images"] += 1
                stats["images"] += 1
                records.extend(self.records_from_ocr(
                    cached_lines, site, catalog_url, image_url, page_method, page_no,
                    today, stats=stats, catalog_validity=catalog_validity,
                ))
                continue
            pending.append((page_no, image_url, url_key))

        if not pending:
            return

        fetched: Dict[str, bytes] = {}
        fetch_pool = ThreadPoolExecutor(max_workers=self.fetch_workers)
        try:
            fetch_futures = {
                fetch_pool.submit(self.fetch_bytes, image_url): image_url
                for _, image_url, _ in pending
            }
            for future in as_completed(fetch_futures):
                image_url = fetch_futures[future]
                try:
                    fetched[image_url] = future.result()
                except Exception as exc:  # noqa: BLE001
                    stats["errors"].append(f"image {image_url}: {exc}")
        except KeyboardInterrupt:
            fetch_pool.shutdown(wait=False, cancel_futures=True)
            raise
        finally:
            fetch_pool.shutdown(wait=False, cancel_futures=True)

        ocr_items = [item for item in pending if item[1] in fetched]
        results: Dict[str, List[Dict[str, Any]]] = {}
        if ocr_items:
            ocr_futures = {}
            for item in ocr_items:
                _, image_url, _ = item
                future = self.ocr_pool.submit(_ocr_worker, fetched[image_url])
                ocr_futures[future] = item
            try:
                for future in as_completed(ocr_futures):
                    page_no, image_url, url_key = ocr_futures[future]
                    try:
                        lines = future.result()
                        results[image_url] = lines
                        with self._lock:
                            content_key = hashlib.sha256(fetched[image_url]).hexdigest()
                            self.cache[content_key] = lines
                            self.cache[url_key] = lines
                            self._cache_new_count += 1
                            should_save = self._cache_new_count % 10 == 0
                        if should_save:
                            self.save_cache()
                    except Exception as exc:  # noqa: BLE001
                        stats["errors"].append(f"ocr {image_url}: {exc}")
            except KeyboardInterrupt:
                for future in ocr_futures:
                    future.cancel()
                raise

        for page_no, image_url, _ in ocr_items:
            if image_url not in results:
                continue
            records.extend(self.records_from_ocr(
                results[image_url], site, catalog_url, image_url, page_method, page_no,
                today, stats=stats, catalog_validity=catalog_validity,
            ))
            stats["images"] += 1
            if stats["images"] % 100 == 0:
                print(
                    f"[{site_name}] progress: {stats['images']} image(s), "
                    f"{stats['records']} record(s), "
                    f"{stats['cached_images']} cached, "
                    f"{stats['duplicate_images']} duplicate skipped",
                    flush=True,
                )
                if stats["images"] % 500 == 0:
                    self._checkpoint(records, stats)
        time.sleep(0.05)

    def scrape_site(self, site: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        site_name = site.get("name") or site.get("site_id") or "site"
        started_dt = dt.datetime.now(GST)
        started_mono = time.monotonic()
        stats: Dict[str, Any] = {
            "site": site_name,
            "shard": f"{self.shard_index + 1}/{self.shard_total}",
            "status": "OK",
            "started_at": started_dt.isoformat(),
            "ended_at": "",
            "duration_seconds": 0.0,
            "listing_pages": 0,
            "catalogs": 0,
            "images": 0,
            "cached_images": 0,
            "duplicate_images": 0,
            "records": 0,
            "prices_detected": 0,
            "names_built": 0,
            "skipped_no_name": 0,
            "stacked_prices_skipped": 0,
            "expired_images": 0,
            "expired_catalogs_skipped": 0,
            "validity_from_listing": 0,
            "method": "",
            "errors": [],
        }
        records: List[Dict[str, Any]] = []
        # Dubai date, not the runner's clock (GitHub runners are on UTC).
        today = today_gst()
        fetched_pages: Dict[str, Tuple[str, str]] = {}
        interrupted = False

        print(f"[{site_name}] start: {site.get('url')}", flush=True)

        try:
            pending = [site["url"]]
            visited = set()
            catalog_links: List[str] = []

            while pending and (
                self.max_listing_pages == 0 or len(visited) < self.max_listing_pages
            ):
                page_url = pending.pop(0)
                if page_url in visited:
                    continue
                visited.add(page_url)
                page_html, page_method = self.fetch(page_url)
                fetched_pages[page_url] = (page_html, page_method)
                if not stats["method"]:
                    stats["method"] = page_method
                stats["listing_pages"] += 1
                print(
                    f"[{site_name}] listing page {stats['listing_pages']}: {page_url}",
                    flush=True,
                )

                catalog_links.extend(self.discover_catalog_links(page_html, page_url, limit=0))
                if self.max_listing_pages == 0 or self.max_listing_pages > 1:
                    for next_url in self.discover_pagination_links(page_html, page_url):
                        if next_url not in visited and next_url not in pending:
                            pending.append(next_url)

            catalog_links = self._dedupe_urls(catalog_links)
            if not catalog_links:
                catalog_links = [site["url"]]
            # Skip catalogs whose listing card already says they have expired,
            # before the cap, so quick runs also pick live catalogs.
            live_links: List[str] = []
            for url in catalog_links:
                with self._lock:
                    listing_validity = self.catalog_validity.get(url)
                if listing_validity is not None and is_expired(listing_validity, today):
                    # Count only this shard's catalogs so merged totals add up.
                    if self._in_shard(url):
                        stats["expired_catalogs_skipped"] += 1
                    continue
                live_links.append(url)
            catalog_links = live_links
            catalog_links = self._cap(catalog_links, self.max_catalogs)
            all_catalog_count = len(catalog_links)
            if self.shard_total > 1:
                catalog_links = [url for url in catalog_links if self._in_shard(url)]
            total_catalogs = len(catalog_links)
            shard_note = (
                f" [shard {self.shard_index + 1}/{self.shard_total}]"
                if self.shard_total > 1 else ""
            )
            print(
                f"[{site_name}] catalogs found: {total_catalogs}"
                f" (from {all_catalog_count}){shard_note}",
                flush=True,
            )

            for catalog_index, catalog_url in enumerate(catalog_links, start=1):
                try:
                    if catalog_url.lower().split("?", 1)[0].endswith(
                        (".jpg", ".jpeg", ".png", ".webp")
                    ):
                        image_urls = [catalog_url]
                        page_method = stats["method"] or "web_scraper_requests"
                    else:
                        if catalog_url in fetched_pages:
                            page_html, page_method = fetched_pages[catalog_url]
                        else:
                            page_html, page_method = self.fetch(catalog_url)
                            fetched_pages[catalog_url] = (page_html, page_method)

                        image_urls = self.extract_image_urls(page_html, catalog_url)
                    stats["catalogs"] += 1
                    with self._lock:
                        listing_validity = self.catalog_validity.get(catalog_url)
                    if listing_validity is not None:
                        stats["validity_from_listing"] += 1
                    print(
                        f"[{site_name}] catalog {catalog_index}/{total_catalogs}: "
                        f"{len(image_urls)} image(s), validity: "
                        f"{listing_validity[0] if listing_validity else 'from flyer pages'}",
                        flush=True,
                    )
                    self._process_images(
                        image_urls, site, catalog_url, page_method, today,
                        records, stats, site_name,
                        catalog_validity=listing_validity,
                    )
                    self._checkpoint(records, stats)
                except Exception as exc:  # noqa: BLE001
                    stats["errors"].append(f"catalog {catalog_url}: {exc}")
        except KeyboardInterrupt:
            interrupted = True
            stats["errors"].append("interrupted by user")
            print(f"[{site_name}] interrupted; keeping partial results", flush=True)
        except Exception as exc:  # noqa: BLE001
            stats["errors"].append(f"site: {exc}")
        finally:
            stats["records"] = len(records)
            stats["ended_at"] = dt.datetime.now(GST).isoformat()
            stats["duration_seconds"] = round(time.monotonic() - started_mono, 1)
            if interrupted:
                stats["status"] = "INTERRUPTED"
            elif stats["errors"]:
                stats["status"] = "DEGRADED"
            self._checkpoint(records, stats)
            self.save_cache()
            print(
                f"[{site_name}] done: status={stats['status']}, "
                f"records={stats['records']}, images={stats['images']}, "
                f"cached={stats['cached_images']}, "
                f"duplicates={stats['duplicate_images']}, "
                f"duration={stats['duration_seconds']}s, "
                f"errors={len(stats['errors'])}",
                flush=True,
            )

        return records, stats
