"""ShoppingInformer collector tests. Markup copied from the live site (20 Dec 2026)."""

import datetime as dt

from src.sites import shoppinginformer as si

TODAY = dt.date(2026, 12, 20)


def block(cid, store, title, duration):
    return f"""<div class="ListBlock" id="LB{cid}" itemprop="itemListElement">
      <div class="listdisp-row"><div class="listheader-row">
        <div class="lstLogo listheader-row-col"><a href="stores/{store}/945"><img class="imgLogo lazy"></a></div>
        <div class="listheader-row-col"><h3 class="ListH"><meta itemprop="position" content="1"> {title} </h3></div></div>
      <div class="listdetail-row"><p class="ListDuration"> {duration} </p></div></div>
      <div class="ListMore"><div class="saleimage-div">
        <a href="javascript:;" onclick="javascript:catview('https://www.shoppinginformer.com/catalogs/{store}/{cid}');">
        <img class="lazy" data-src="images/x.jpg"></a></div></div></div>"""


DEPT = "<html><body>" + "".join([
    block(23089, "Safeer", "Discover Great Savings at Safeer Market - Catalog",
          "From &nbsp; 17 Dec 2026 &nbsp; Till &nbsp; 23 Dec 2026 &nbsp;"),
    block(23086, "Carrefour", "Celebrate the Festive Season with Carrefour - Catalog",
          "From &nbsp; 18 Dec 2026 &nbsp; Till &nbsp; 31 Dec 2026"),
    block(22956, "Lulu%20Hypermarket", "Lulu Weekend Deals",
          "From 11 Dec 2026 Till 14 Dec 2026 <span style='color:Maroon;'>EXPIRED</span>"),
    block(22001, "Viva", "Viva offers", "From 11 Oct 2026 Till Limited Period"),
]) + "</body></html>"
ELECTRONICS = "<html><body>" + block(23086, "Carrefour", "same catalog again", "From 18 Dec 2026 Till 31 Dec 2026") + "</body></html>"

CATALOG_PAGE = """<html><body>
<div class="catalog-page"><img class="lazy" data-src="/images/si-catalogs/carrefour-2-181226-1714-e444/page-01.jpg"></div>
<div class="catalog-page"><img class="lazy" data-src="/images/si-catalogs/carrefour-2-181226-1714-e444/page-02.jpg"></div>
<img src="images/Retailerlogos/Carrefour-logo.jpg"></body></html>"""


def test_listing_blocks():
    cards = si.parse_listing(DEPT, TODAY)
    assert [si.catalog_id(x.url) for x in cards] == ["23089", "23086", "22956", "22001"]
    assert [x.store for x in cards] == ["Safeer", "Carrefour", "Lulu Hypermarket", "Viva"]
    assert [x.validity[1] for x in cards[:3]] == [dt.date(2026, 12, 23), dt.date(2026, 12, 31), dt.date(2026, 12, 14)]
    assert cards[3].validity == ("Limited Period", None)          # kept, no end date
    assert cards[0].name == "Discover Great Savings at Safeer Market - Catalog"


def test_page_images_are_absolute_and_ordered():
    assert si.parse_page_images(CATALOG_PAGE) == [
        "https://www.shoppinginformer.com/images/si-catalogs/carrefour-2-181226-1714-e444/page-01.jpg",
        "https://www.shoppinginformer.com/images/si-catalogs/carrefour-2-181226-1714-e444/page-02.jpg",
    ]


class FakeScraper:
    def __init__(self):
        self.ocr_calls = []

    def fetch(self, url):
        if url.endswith("/dept"):
            return DEPT, "web_scraper_requests"
        if url.endswith("/electronics"):
            return ELECTRONICS, "web_scraper_requests"
        if "/catalogs/" in url:
            return CATALOG_PAGE, "web_scraper_requests"
        raise RuntimeError("HTTP 404")

    def _process_images(self, images, site, catalog_url, method, today, records, stats, site_name,
                        catalog_validity=None):
        self.ocr_calls.append(catalog_url)
        stats["images"] += len(images)


def test_collect_dedupes_categories_and_skips_expired():
    scraper = FakeScraper()
    rows, stats, results, removed = si.collect(scraper, {}, today=TODAY, log=lambda _: None)
    assert stats["expired_catalogs_skipped"] == 1                 # the EXPIRED Lulu catalog
    assert sorted(si.catalog_id(u) for u in scraper.ocr_calls) == ["22001", "23086", "23089"]
    assert stats["images"] == 6
    assert any("category home-decor" in e for e in stats["errors"])  # missing categories are reported
