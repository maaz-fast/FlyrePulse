"""D4D Online collector tests. Fixture: the real Abu Dhabi listing, saved 6 Dec 2026."""

import datetime as dt
import json
from pathlib import Path

from src.sites import d4d

TODAY = dt.date(2026, 12, 6)
LISTING = (Path(__file__).parent / "fixtures" / "d4d_listing.html").read_text(encoding="utf-8")
CATALOG_URL = ("https://d4donline.com/en/uae/abu-dhabi/offers/spar-hyper-market-767/819284/"
               "abu-dhabi-uae-spar-hyper-market-offers-season-s-greetings")
PAGES = [f"https://cdn.d4donline.com/u/d/26/12/20/page{n}.webp" for n in range(1, 4)]


def catalog_page(with_json_ld=True):
    """Shape of a real catalog page (20 Dec 2026): JSON-LD + each page listed twice."""
    ld = json.dumps({"@context": "https://schema.org", "@type": "CreativeWork",
                     "name": "Season's Greetings", "image": PAGES})
    pictures = "".join(
        f'<picture class="offer-page" data-page="819284" data-page-no="{n}">'
        f'<img class="flyer-img" {"src" if n == 1 else "data-page-src"}="{url}"></picture>'
        for n, url in enumerate(PAGES, start=1)
    )
    repeat = "".join(f'<picture class="offer-page"><img class="flyer-img" src="{u}"></picture>' for u in PAGES)
    related = '<picture class="offer-page" data-page="999"><img src="https://cdn.d4donline.com/u/d/x/other.webp"></picture>'
    head = f'<script type="application/ld+json">{ld}</script>' if with_json_ld else ""
    return (f"<html><head>{head}</head><body><p>Till 31st December</p>{pictures}{repeat}{related}"
            "<img class='client-logo' src='https://cdn.d4donline.com/u/c/logo.jpg'></body></html>")


def test_listing_reads_all_real_cards_with_dates():
    cards = d4d.parse_listing(LISTING, d4d.LISTING_URL, TODAY)
    assert len(cards) == 30
    assert all("/abu-dhabi/offers/" in c.url for c in cards)
    assert all(c.validity[1] is not None for c in cards)   # every card has an ISO end date
    assert all(c.store and c.name for c in cards)


def test_listing_card_fields():
    first = d4d.parse_listing(LISTING, d4d.LISTING_URL, TODAY)[0]
    assert first.url.endswith("/lulu-hypermarket-267/812504/abu-dhabi-uae-lulu-hypermarket-offers-lulu-savers")
    assert first.store == "Lulu Hypermarket"
    assert first.validity[1] == dt.date(2026, 12, 14)       # 2026-12-14T19:59Z = 23:59 Dubai


def test_utc_end_time_is_read_as_the_dubai_date():
    html = ('<a class="book-cover" href="/en/uae/abu-dhabi/offers/x-1/2/y" '
            'title="Offers. . 2026-12-24T20:30:00Z"><h2 class="client-name">X</h2>'
            '<p class="book-name">Y</p></a>')
    [card] = d4d.parse_listing(html, d4d.LISTING_URL, TODAY)
    assert card.validity[1] == dt.date(2026, 12, 25)        # 00:30 on the 25th in Dubai


def test_page_images_from_json_ld_in_order():
    assert d4d.parse_page_images(catalog_page(), CATALOG_URL) == PAGES


def test_page_images_fallback_uses_this_catalog_only_and_lazy_sources():
    assert d4d.parse_page_images(catalog_page(with_json_ld=False), CATALOG_URL) == PAGES


def test_catalog_id():
    assert d4d.catalog_id(CATALOG_URL) == "819284"


class FakeScraper:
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
        records.append({"Product Name": "Almarai Fresh Milk2L", "Price": 9.5, "Link": catalog_url})
        records.append({"Product Name": "jugiuwolllgj", "Price": 22.99, "Link": catalog_url})


def test_collect_end_to_end():
    cards = d4d.parse_listing(LISTING, d4d.LISTING_URL, TODAY)
    live = [c for c in cards if c.validity[1] >= TODAY]
    expired = [c for c in cards if c.validity[1] < TODAY]
    pages = {d4d.LISTING_URL: LISTING}
    for c in live[:2]:
        pages[c.url] = catalog_page()

    scraper = FakeScraper(pages)
    rows, stats, results, removed = d4d.collect(scraper, {"name": "D4D Online"}, today=TODAY,
                                                max_catalogs=2, log=lambda _: None)

    assert stats["expired_catalogs_skipped"] == len(expired)
    assert [call[0] for call in scraper.ocr_calls] == [c.url for c in live[:2]]
    assert all(call[1] == PAGES for call in scraper.ocr_calls)
    assert scraper.ocr_calls[0][2] == live[0].validity
    assert len(rows) == 1 and rows[0]["Product Name"] == "Almarai Fresh Milk"
    assert rows[0]["Pack Size / Unit"] == "2L"
    assert len(removed) == 2 and stats["duplicate_rows"] == 1
    assert {r.status for r in results if r.status != "expired"} == {"ok"}


def test_listing_failure_is_reported_not_crashed():
    rows, stats, results, removed = d4d.collect(FakeScraper({}), {}, today=TODAY, log=lambda _: None)
    assert rows == [] and stats["status"] == "DEGRADED" and stats["errors"]
