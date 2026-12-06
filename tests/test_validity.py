"""Promo-validity tests. Run: python -m pytest tests -q"""

import datetime as dt

import pytest

from src.validity import NO_EXPIRY_TEXT, parse_validity_text
from src.web_scraper import WebScraper

TODAY = dt.date(2026, 12, 6)


# ---------------------------------------------------------------------------
# Text formats seen on the six sites and in flyer OCR
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text, end", [
    # ClicFlyer listing / detail page
    ("Carrefour Offers Valid Till Dec 03, 2026", dt.date(2026, 12, 3)),
    # D4D: ISO timestamp in the link title (UTC -> Dubai date), relative text
    ("Lulu Savers 2026-12-14T19:59:00Z", dt.date(2026, 12, 14)),
    ("Winter Sale 2027-01-03T20:59:00Z", dt.date(2027, 1, 4)),  # 00:59 on 4 Jan in Dubai
    ("+8 Days left", dt.date(2026, 12, 14)),
    ("Ends today", dt.date(2026, 12, 6)),
    ("Ends tomorrow", dt.date(2026, 12, 7)),
    # WowDeals (no year)
    ("5 - 10 Dec", dt.date(2026, 12, 10)),
    # ShoppingInformer
    ("From   14 Nov 2026   Till   25 Dec 2026  ", dt.date(2026, 12, 25)),
    ("From 27 Nov 2026 Till 03 Dec 2026 EXPIRED", dt.date(2026, 12, 3)),
    ("Valid until 25th December.", dt.date(2026, 12, 25)),
    # Promotions.ae (day-month)
    ("View the Ramez (valid until 8-12)", dt.date(2026, 12, 8)),
    ("View the Sharaf DG (valid until 17-01)", dt.date(2027, 1, 17)),
    ("Still valid for 23 hours", dt.date(2026, 12, 7)),
    ("Valid for 8 days", dt.date(2026, 12, 14)),
    # Flyer OCR
    ("Valid from 01 Dec 2026 to 15 Dec 2026", dt.date(2026, 12, 15)),  # was 1 Dec (start date)
    ("Valid till 05 Jan", dt.date(2027, 1, 5)),                        # was 5 Jan 2026
    ("28 Dec - 3 Jan", dt.date(2027, 1, 3)),                           # was not recognised
    ("11-13December", dt.date(2026, 12, 13)),                          # glued OCR
    ("2-6DECEMBER", dt.date(2026, 12, 6)),
    ("01 - 15 December 2026", dt.date(2026, 12, 15)),
    ("Valid Till 31.12.2026", dt.date(2026, 12, 31)),
    ("04/12/2026 - 10/12/2026", dt.date(2026, 12, 10)),
    ("Dec 1-20", dt.date(2026, 12, 20)),
    # A recent past date stays in the past -> correctly expired
    ("Valid till 20 Nov", dt.date(2026, 11, 20)),
])
def test_end_dates(text, end):
    assert parse_validity_text(text, TODAY)[1] == end


@pytest.mark.parametrize("text", [
    "Valid from 01 Dec 2026",          # start date only, never an expiry
    "Published on December 4, 2026",   # LeafletStore publish date
    "Save up to 10-12 items",          # numbers that only look like a date
    "Milk 2 Ltr 5.50",
    "",
])
def test_no_end_date(text):
    assert parse_validity_text(text, TODAY) == (NO_EXPIRY_TEXT, None)


def test_limited_period_has_no_end_date():
    assert parse_validity_text("From 11 Oct 2026 Till Limited Period", TODAY) == ("Limited Period", None)


def test_year_rollover_in_january():
    jan = dt.date(2027, 1, 2)
    assert parse_validity_text("Valid till 28 Dec", jan)[1] == dt.date(2026, 12, 28)
    assert parse_validity_text("Valid till 05 Jan", jan)[1] == dt.date(2027, 1, 5)


# ---------------------------------------------------------------------------
# Listing cards: each catalog gets its own card's date, never a neighbour's
# ---------------------------------------------------------------------------
def scraper():
    return WebScraper(max_catalogs=0, use_cache=False)


def test_clicflyer_cards(monkeypatch):
    monkeypatch.setattr("src.web_scraper.today_gst", lambda: TODAY)
    html = """<html><body><ul>
      <li><div><a href="/shoppers/en/united-arab-emirates/abu-dhabi/flyers/carrefour-1">
            <img src="a.jpg"></a></div>
          <div><span>Carrefour Hyper National Day Offers</span>
               <span>Carrefour Offers Valid Till Dec 03, 2026</span></div></li>
      <li><div><a href="/shoppers/en/united-arab-emirates/abu-dhabi/flyers/carrefour-2">
            <img src="b.jpg"></a></div>
          <div><span>Carrefour Offers Valid Till Dec 25, 2026</span></div></li>
    </ul></body></html>"""
    s = scraper()
    base = "https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/home"
    links = s.discover_catalog_links(html, base, limit=0)
    assert len(links) == 2
    assert s.catalog_validity[links[0]][1] == dt.date(2026, 12, 3)
    assert s.catalog_validity[links[1]][1] == dt.date(2026, 12, 25)


def test_d4d_title_timestamp(monkeypatch):
    monkeypatch.setattr("src.web_scraper.today_gst", lambda: TODAY)
    html = """<html><body><div class="grid">
      <div class="card"><a href="/en/uae/abu-dhabi/offers/lulu-267/812504/lulu-savers"
         title="2026-12-14T19:59:00Z">Lulu Savers</a><span>+8 Days left</span></div>
      <div class="card"><a href="/en/uae/abu-dhabi/offers/bigmart-1/812600/mussaffah"
         title="2026-12-06T19:59:00Z">Mussaffah</a><span>Ends today</span></div>
    </div></body></html>"""
    s = scraper()
    links = s.discover_catalog_links(html, "https://d4donline.com/en/uae/abu-dhabi/offers", limit=0)
    dates = {url.rsplit("/", 1)[1]: s.catalog_validity[url][1] for url in links}
    assert dates == {"lulu-savers": dt.date(2026, 12, 14), "mussaffah": dt.date(2026, 12, 6)}


def test_shoppinginformer_catview_and_expired(monkeypatch):
    monkeypatch.setattr("src.web_scraper.today_gst", lambda: TODAY)
    html = """<html><body>
      <div class="item"><div onclick="catview('https://www.shoppinginformer.com/catalogs/Lulu%20Hypermarket/22956')">
          <img src="c1.jpg"></div>
        <p>From 27 Nov 2026 Till 03 Dec 2026 EXPIRED</p></div>
      <div class="item"><div onclick="catview('https://www.shoppinginformer.com/catalogs/Carrefour/23000')">
          <img src="c2.jpg"></div>
        <p>From 14 Nov 2026 Till 25 Dec 2026</p></div>
    </body></html>"""
    s = scraper()
    links = s.discover_catalog_links(html, "https://www.shoppinginformer.com/abudhabi/sale-offers/dept", limit=0)
    by_id = {url.rsplit("/", 1)[1]: s.catalog_validity.get(url) for url in links}
    assert by_id["22956"][1] == dt.date(2026, 12, 3)
    assert by_id["23000"][1] == dt.date(2026, 12, 25)


def test_wowdeals_card_with_store_link(monkeypatch):
    """Real WowDeals markup: the card also links to the store page."""
    monkeypatch.setattr("src.web_scraper.today_gst", lambda: TODAY)
    card = """<div class="col-xs-6 catalogs-page"><div class="product-container">
      <div class="product-left"><div class="product-thumb">
        <a class="product-img" href="https://www.wowdeals.me/ae/{store}/catalogs/{slug}"><img src="c.jpg"></a>
      </div></div>
      <div class="product-right">
        <div class="product-name"><a href="https://www.wowdeals.me/ae/{store}/catalogs/{slug}">Deal</a></div>
        <div class="price-box"><span class="catalog-date"> {dates} </span><br>
          By <span class="product-price"><a href="https://www.wowdeals.me/ae/{store}">Store offers</a></span>
        </div></div></div></div>"""
    html = "<html><body><div class='row'>" + "".join([
        card.format(store="select-market", slug="fresh-deal-2", dates="5 - 6 Dec"),
        card.format(store="al-adil", slug="ultimate-saving", dates="5 - 10 Dec"),
    ]) + "</div></body></html>"
    s = scraper()
    links = s.discover_catalog_links(html, "https://www.wowdeals.me/ae/abu-dhabi/catalogs", limit=0)
    got = {u.rsplit("/", 1)[1]: s.catalog_validity.get(u, (None, None))[1] for u in links if "/catalogs/" in u}
    assert got == {"fresh-deal-2": dt.date(2026, 12, 6), "ultimate-saving": dt.date(2026, 12, 10)}


def test_card_without_date_does_not_borrow_neighbours_date(monkeypatch):
    monkeypatch.setattr("src.web_scraper.today_gst", lambda: TODAY)
    html = """<html><body><section>
      <article><a href="/leaflet/km-trading-offers/">KM Trading offers</a>
               <span>Published on December 4, 2026</span></article>
      <article><a href="/leaflet/nesto-offers/">Nesto offers</a>
               <span>Valid Till Dec 20, 2026</span></article>
    </section></body></html>"""
    s = scraper()
    links = s.discover_catalog_links(html, "https://leafletstore.com/location/abu-dhabi/", limit=0)
    km = next(u for u in links if "km-trading" in u)
    nesto = next(u for u in links if "nesto" in u)
    assert km not in s.catalog_validity
    assert s.catalog_validity[nesto][1] == dt.date(2026, 12, 20)


# ---------------------------------------------------------------------------
# Rows use the catalog's validity; expired catalogs produce no rows
# ---------------------------------------------------------------------------
LINES = [
    {"text": "Almarai Fresh Milk 2L", "x": 100.0, "y": 100.0, "score": 0.97},
    {"text": "9.50", "x": 110.0, "y": 140.0, "score": 0.97},
    {"text": "Valid till 05 Jan", "x": 400.0, "y": 900.0, "score": 0.95},
]
SITE = {"name": "Test", "emirate": "Abu Dhabi"}


def rows(**kwargs):
    return WebScraper(use_cache=False).records_from_ocr(
        LINES, SITE, "https://x/catalog", "https://x/1.jpg", "test", 1, TODAY, **kwargs
    )


def test_ocr_fallback_keeps_january_offers_in_december():
    out = rows()
    assert out, "page with 'Valid till 05 Jan' must not be dropped in December"
    assert {r["Promo Validity"] for r in out} == {"Valid till 05 Jan 2027"}


def test_listing_validity_wins_over_page_text():
    out = rows(catalog_validity=("5 - 10 Dec", dt.date(2026, 12, 10)))
    assert {r["Promo Validity"] for r in out} == {"Valid till 10 Dec 2026"}


def test_expired_catalog_gives_no_rows():
    assert rows(catalog_validity=("Valid Till Dec 03, 2026", dt.date(2026, 12, 3))) == []
