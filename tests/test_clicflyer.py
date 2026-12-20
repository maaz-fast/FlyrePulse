"""ClicFlyer collector tests. Markup copied from the live site (20 Dec 2026)."""

import datetime as dt
import json

from src.sites import clicflyer as c

TODAY = dt.date(2026, 12, 20)

RETAILERS_PAGE = """<html><body>
<a href="https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/retailers/lulu-1047">Lulu</a>
<a href="https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/retailers/adcoop-1059">Adcoop</a>
<a href="https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/retailers/lulu-1047"><img></a>
<a href="https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/retailers">All retailers</a>
<a href="https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/category/dairy-12">Dairy</a>
</body></html>"""

RETAILER_PAGE = """<html><body><input name="__RequestVerificationToken" type="hidden" value="tok-123">
<input type="hidden" id="hdnRetailerId" value="1047"></body></html>"""


def flyer_item(slug, name, valid):
    url = f"https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/flyers/{slug}"
    return f"""<li class="item col-md-2 col-sm-6 col-xs-6"><div class="item-inner item-inner-view-flyer">
      <div class="item-img"><div class="mgk-pro-hover"><a href="{url}" id="1" class="product-image">
        <div class="most-common-tiled-img flyerNewDesg"><img class="img-responsive" src="x_495x679.webp"></div></a>
        <div class="spacialOffer"><span class="offer-name" title="{name}"> {name} </span>
          <span class="validTill"> {valid}</span></div></div></div>
      <div class="see-details"><a href="{url}" class="see-dtls-common-btn">View Flyer</a></div></div></li>"""


FLYERS = "".join([
    flyer_item("lulu-seasonal-delights-offers--507044", "Lulu Seasonal Delights Offers",
               "Lulu Offers Valid Till Dec 25, 2026"),
    flyer_item("lulu-baby-wonders-offers-506435", "Lulu Baby Wonders Offers", "Lulu Offers Valid Till Jan 03, 2027"),
    flyer_item("lulu-old-offers-500001", "Lulu Old Offers", "Lulu Offers Valid Till Dec 18, 2026"),
])
FLYER_PAGE = """<html><body><div class="slider-main-flyers" id="showing-popup"><ul class="bxslider" id="slider1">
<li class="text-center"><a><img class="zoom" src="https://cdn.clicflyer.net/appimages/flyerpages/2026/p1_compressed.webp"></a></li>
<li class="text-center"><a><img class="zoom" src="https://cdn.clicflyer.net/appimages/flyerpages/2026/p2_compressed.webp"></a></li>
</ul></div>
<img src="https://cdn.clicflyer.net/appimages/flyerpages/2026/other_495x679.webp"></body></html>"""


def test_retailers_are_read_once_with_ids():
    assert c.parse_retailers(RETAILERS_PAGE) == [
        ("1047", "Lulu", "https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/retailers/lulu-1047"),
        ("1059", "Adcoop", "https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/retailers/adcoop-1059"),
    ]


def test_token_and_flyer_cards():
    assert c.parse_token(RETAILER_PAGE) == "tok-123"
    cards = c.parse_flyers(FLYERS, "Lulu", TODAY)
    assert [x.name for x in cards] == ["Lulu Seasonal Delights Offers", "Lulu Baby Wonders Offers", "Lulu Old Offers"]
    assert [x.validity[1] for x in cards] == [dt.date(2026, 12, 25), dt.date(2027, 1, 3), dt.date(2026, 12, 18)]
    assert all(x.store == "Lulu" for x in cards)
    assert c.flyer_id(cards[0].url) == "507044"


def test_page_images_only_from_this_flyers_slider():
    assert c.parse_page_images(FLYER_PAGE) == [
        "https://cdn.clicflyer.net/appimages/flyerpages/2026/p1_compressed.webp",
        "https://cdn.clicflyer.net/appimages/flyerpages/2026/p2_compressed.webp",
    ]


class Response:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class Session:
    def __init__(self):
        self.posts = []

    def get(self, url, timeout=30):
        if url == c.RETAILERS_URL:
            return Response(RETAILERS_PAGE)
        if "/retailers/" in url:
            return Response(RETAILER_PAGE)
        return Response("", 404)

    def post(self, url, data=None, headers=None, timeout=30):
        self.posts.append((url, json.loads(data), headers))
        return Response(FLYERS if "retailerid=1047" in url else "")


class FakeScraper:
    def __init__(self):
        self.session = Session()
        self.timeout = 30
        self.ocr_calls = []

    def fetch(self, url):
        return FLYER_PAGE, "web_scraper_requests"

    def _process_images(self, images, site, catalog_url, method, today, records, stats, site_name,
                        catalog_validity=None):
        self.ocr_calls.append((catalog_url, images, catalog_validity))
        stats["images"] += len(images)
        records.append({"Product Name": "Almarai Fresh Milk2L", "Price": 9.5, "Link": catalog_url})


def test_collect_posts_like_the_site_and_skips_expired(monkeypatch):
    monkeypatch.setattr(c, "REQUEST_DELAY", 0)
    scraper = FakeScraper()
    rows, stats, results, removed = c.collect(scraper, {}, today=TODAY, log=lambda _: None)

    url, body, headers = scraper.session.posts[0]
    assert "retailerid=1047" in url and body == {"pageno": 1, "retailerid": 1047}
    assert headers["RequestVerificationToken"] == "tok-123"
    assert stats["expired_catalogs_skipped"] == 1
    assert len(scraper.ocr_calls) == 2 and all(len(call[1]) == 2 for call in scraper.ocr_calls)
    assert rows[0]["Product Name"] == "Almarai Fresh Milk" and rows[0]["Pack Size / Unit"] == "2L"


class _Resp:
    def __init__(self, status, text="", headers=None):
        self.status_code = status
        self.text = text
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"{self.status_code} error")


class _BusySession:
    """Answers 429 to everything except the retailers page."""

    def __init__(self, retailers_html):
        self.retailers_html = retailers_html
        self.calls = 0

    def get(self, url, timeout=30):
        if url == c.RETAILERS_URL:
            return _Resp(200, self.retailers_html)
        self.calls += 1
        return _Resp(429, headers={"Retry-After": "1"})

    def post(self, *a, **k):
        self.calls += 1
        return _Resp(429, headers={"Retry-After": "1"})


def test_rate_limit_stops_scan_instead_of_hammering(monkeypatch):
    monkeypatch.setattr(c.time, "sleep", lambda s: None)
    links = "".join(
        f'<a href="https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/retailers/shop-{i}">Shop {i}</a>'
        for i in range(1, 30)
    )
    session = _BusySession(f"<html><body>{links}</body></html>")

    class Scraper:
        pass

    scraper = Scraper()
    scraper.session = session
    rows, stats, catalogs, removed = c.collect(scraper, {}, today=dt.date(2026, 12, 20), log=lambda m: None)
    assert rows == [] and catalogs == []
    assert session.calls <= 6  # gave up after a few 429s, not 29 retailers x 2
    assert any("stopped after" in e for e in stats["errors"])
