"""WowDeals collector tests. Fixture: the real Abu Dhabi listing, saved 6 Dec 2026."""

import datetime as dt
from pathlib import Path

from src.sites import wowdeals as w

TODAY = dt.date(2026, 12, 6)
LISTING = (Path(__file__).parent / "fixtures" / "wowdeals_listing.html").read_text(encoding="utf-8")

# Shape of a real catalog page: cover image + flipbook script (9 Dec 2026)
CATALOG_PAGE = """<html><head>
<meta property="og:image" content="https://cdn.wowdeals.me/uploads/catalogues/issues/246/273104/cover/551x752/cover.png">
</head><body>
<img class="browse_catalog" src="https://cdn.wowdeals.me/uploads/catalogues/issues/246/273104/cover/551x752/cover.png">
<script type="text/javascript"> $(document).ready(function () { $(".browse_catalog, .expired_catalog").flipBook({ pages:[
 {src:"https://cdn.wowdeals.me/uploads/catalogues/issues/246/273104/1800x1800/1.png", thumb:"https://cdn.wowdeals.me/uploads/catalogues/issues/246/273104/1800x1800/1.png", title:"1.png"},
 {src:"https://cdn.wowdeals.me/uploads/catalogues/issues/246/273104/1800x1800/2.png", thumb:"https://cdn.wowdeals.me/uploads/catalogues/issues/246/273104/1800x1800/2.png", title:"2.png"},
 {src:"https://cdn.wowdeals.me/uploads/catalogues/issues/246/273104/1800x1800/3.jpg", thumb:"x", title:"3.jpg"}
]}); });</script>
<!-- related catalogs further down the page must be ignored -->
<a class="product-img" href="https://www.wowdeals.me/ae/nesto/catalogs/other"><img src="https://cdn.wowdeals.me/uploads/catalogues/issues/39/273049/cover/300x406/x.jpg"></a>
</body></html>"""


def test_listing_reads_all_24_real_cards():
    cards = w.parse_listing(LISTING, w.LISTING_URL, TODAY)
    assert len(cards) == 24
    assert all("/catalogs/" in c.url for c in cards)
    assert all(c.date_text and c.validity[1] is not None for c in cards)
    assert all(c.store and c.name for c in cards)


def test_listing_card_fields():
    cards = {c.url.rsplit("/", 1)[1]: c for c in w.parse_listing(LISTING, w.LISTING_URL, TODAY)}
    fresh = cards["fresh-deal-2"]
    assert fresh.store == "Select Market"
    assert fresh.name == "Fresh Deal"
    assert fresh.date_text == "5 - 6 Dec"
    assert fresh.validity[1] == dt.date(2026, 12, 6)


def test_page_images_come_from_flipbook_in_order_without_cover_or_related():
    assert w.parse_page_images(CATALOG_PAGE) == [
        "https://cdn.wowdeals.me/uploads/catalogues/issues/246/273104/1800x1800/1.png",
        "https://cdn.wowdeals.me/uploads/catalogues/issues/246/273104/1800x1800/2.png",
        "https://cdn.wowdeals.me/uploads/catalogues/issues/246/273104/1800x1800/3.jpg",
    ]


def test_no_flipbook_means_no_pages():
    assert w.parse_page_images("<html><img src='a.jpg'></html>") == []


class FakeScraper:
    """Stands in for WebScraper: serves saved HTML and records OCR calls."""

    def __init__(self, pages):
        self.pages = pages
        self.ocr_calls = []

    def fetch(self, url):
        if url not in self.pages:
            raise RuntimeError(f"HTTP 404 for {url}")
        return self.pages[url], "web_scraper_requests"

    def _process_images(self, images, site, catalog_url, method, today, records, stats, site_name,
                        catalog_validity=None):
        self.ocr_calls.append((catalog_url, images, catalog_validity))
        stats["images"] += len(images)
        records.append({"Product Name": "Basmati Rice5kg", "Price": 27.99, "Link": catalog_url})
        records.append({"Product Name": "pllalacqoao", "Price": 7.0, "Link": catalog_url})


def test_collect_skips_expired_and_sends_pages_to_ocr():
    cards = w.parse_listing(LISTING, w.LISTING_URL, TODAY)
    live = [c for c in cards if c.validity[1] >= TODAY]
    expired = [c for c in cards if c.validity[1] < TODAY]
    pages = {w.LISTING_URL: LISTING, f"{w.LISTING_URL}?page=2": "<html></html>"}
    for c in live[:2]:
        pages[c.url] = CATALOG_PAGE

    scraper = FakeScraper(pages)
    records, stats, results, removed = w.collect(scraper, {"name": "WowDeals"}, today=TODAY,
                                                 max_catalogs=2, log=lambda _: None)

    assert stats["listing_pages"] == 2
    assert stats["expired_catalogs_skipped"] == len(expired)
    assert [call[0] for call in scraper.ocr_calls] == [c.url for c in live[:2]]
    assert all(len(call[1]) == 3 for call in scraper.ocr_calls)
    assert scraper.ocr_calls[0][2] == live[0].validity  # listing date goes to every row
    assert stats["images"] == 6
    # cleaning: weight to its own column, gibberish set aside with a reason,
    # and the same product/pack/price from two catalogs kept once
    assert len(records) == 1 and records[0]["Product Name"] == "Basmati Rice"
    assert stats["duplicate_rows"] == 1
    assert {r["Pack Size / Unit"] for r in records} == {"5kg"}
    assert len(removed) == 2 and stats["removed_rows"] == 2
    assert {r.status for r in results if r.url in {c.url for c in live[:2]}} == {"ok"}
    assert [r.ocr_rows for r in results if r.status == "ok"] == [2, 2]
