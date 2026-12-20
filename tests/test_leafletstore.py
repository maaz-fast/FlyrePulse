"""LeafletStore collector tests, built from markup seen on leafletstore.com (20 Dec 2026)."""

import datetime as dt

from src.sites import leafletstore as ls

TODAY = dt.date(2026, 12, 20)


def _card(slug, title, published):
    return f"""
<article class="entry content-bg loop-entry post-1 publication type-publication">
  <a class="post-thumbnail" href="https://leafletstore.com/leaflet/{slug}/"><img src="x.jpg"></a>
  <div class="entry-content-wrap"><header class="entry-header">
    <h2 class="entry-title"><a href="https://leafletstore.com/leaflet/{slug}/" rel="bookmark">{title}</a></h2>
    <div class="entry-meta"><span class="posted-on">
      <time class="entry-date published" datetime="{published}T05:57:00+04:00">x</time>
    </span></div></header></div>
</article>"""


LISTING = "<html><body>" + _card("bigmart-abu-dhabi-offers", "BIGmart Abu Dhabi Merry X’mas Sale", "2026-12-18") \
    + _card("old-offers", "Old Sale", "2026-12-01") + "</body></html>"


def _leaflet(og, validity, cover):
    return f"""<html><head><meta property="og:title" content="{og}"></head><body>
<header><a href="https://leafletstore.com/store/carrefour-uae/">Carrefour</a>
<img class="custom-logo" data-src="https://leafletstore.com/wp-content/uploads/2025/10/logo.png"></header>
<h1>BIGmart Abu Dhabi Merry X’mas Sale</h1>
<div class="publication-dates" style="margin-bottom:20px;"><strong>Validity:</strong> {validity}</div>
<div class="publication-content"><p>View the latest offers.</p>
  <a href="https://online.fliphtml5.com/oufpz/torx/"><picture>
  <img src="data:image/gif;base64,R0lGOD" data-src="{cover}" alt="Offers Catalog cover page"></picture></a>
  <section class="similar-leaflets-section"><div class="leaflet-card">
    <a href="https://leafletstore.com/uae/lulu-abu-dhabi-catalog/">
    <img data-src="https://leafletstore.com/wp-content/uploads/2025/12/lulu-logo.jpg"></a></div></section>
</div></body></html>"""


LIVE = _leaflet("BigMart Abu Dhabi Offers » Merry X'mas Sale » Leaflet Store", "18 Dec 2026 – 20 Dec 2026",
                "https://leafletstore.com/wp-content/uploads/2026/12/18122026BIGmart-AUH.jpg")
OLD = _leaflet("Old Shop Offers » Old Sale » Leaflet Store", "01 Dec 2026 – 05 Dec 2026",
               "https://leafletstore.com/wp-content/uploads/2026/12/old.jpg")


def test_listing():
    found = ls.parse_listing(LISTING)
    assert [u for u, _, _ in found] == [
        "https://leafletstore.com/leaflet/bigmart-abu-dhabi-offers/",
        "https://leafletstore.com/leaflet/old-offers/",
    ]
    assert found[0][2] == dt.date(2026, 12, 18)


def test_leaflet_page_gives_store_validity_and_only_the_cover():
    info = ls.parse_leaflet(LIVE)
    assert info["store"] == "BigMart Abu Dhabi"
    assert info["validity_text"] == "18 Dec 2026 – 20 Dec 2026"
    assert ls.parse_page_images(LIVE) == ["https://leafletstore.com/wp-content/uploads/2026/12/18122026BIGmart-AUH.jpg"]


class _Resp:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(str(self.status_code))


class _Session:
    pages = {
        ls.LISTING_URL: LISTING,
        "https://leafletstore.com/leaflet/bigmart-abu-dhabi-offers/": LIVE,
        "https://leafletstore.com/leaflet/old-offers/": OLD,
    }

    def get(self, url, timeout=30):
        return _Resp(200, self.pages[url]) if url in self.pages else _Resp(404)


class _Scraper:
    session = _Session()

    def __init__(self):
        self.ocr = []

    def fetch(self, url):
        return self.session.pages[url], "requests"

    def _process_images(self, images, site, url, method, today, records, stats, site_name, catalog_validity=None):
        self.ocr.append((url, images, catalog_validity))


def test_collect_reads_cover_of_live_leaflets_and_skips_expired(monkeypatch):
    monkeypatch.setattr(ls.time, "sleep", lambda s: None)
    scraper = _Scraper()
    rows, stats, catalogs, removed = ls.collect(scraper, {}, today=TODAY, log=lambda m: None)
    assert [(u, imgs) for u, imgs, _ in scraper.ocr] == [
        ("https://leafletstore.com/leaflet/bigmart-abu-dhabi-offers/",
         ["https://leafletstore.com/wp-content/uploads/2026/12/18122026BIGmart-AUH.jpg"]),
    ]
    assert scraper.ocr[0][2][1] == dt.date(2026, 12, 20)
    assert stats["expired_catalogs_skipped"] == 1
    assert all("cover page only" in c.catalog for c in catalogs)
    assert stats["note"] == "cover page only"
