"""Pack size from nearby OCR lines. Lines copied from real flyer OCR (Dec 2026)."""

from src.sites import packs


def is_price(text):
    import re
    return bool(re.fullmatch(r"[^\w]*[\dDB:.,\s]+", text.strip())) and any(c.isdigit() for c in text)


def L(x, y, text):
    return {"x": x, "y": y, "text": text, "score": 0.9}


def test_pack_from_line():
    assert packs.pack_from_line("Roasted1kg") == "1kg"
    assert packs.pack_from_line("40g") == "40g"
    assert packs.pack_from_line("PerPack") == "Per Pack"
    assert packs.pack_from_line("Per.Pack") == "Per Pack"
    assert packs.pack_from_line("PerPe") == "Per Pc"
    assert packs.pack_from_line("2x350ml") == "2x350ml"
    assert packs.pack_from_line("256G") == ""          # phone storage
    assert packs.pack_from_line("GreenFarm") == ""
    assert packs.pack_from_line("Snake light battery-operated multicolor with 200 LEDs") == ""


def test_each_row_gets_its_own_nearby_pack():
    lines = [
        # left product
        L(1152, 855, "D 5.99"), L(1153, 924, "GreenFarm"), L(1154, 953, "UppumaRava"),
        L(1152, 981, "Roasted1kg"),
        # right product, far away
        L(1400, 860, "12.50"), L(1400, 920, "Basmati Rice"), L(1400, 990, "5kg"),
    ]
    rows = [
        {"Product Name": "Green Farm Uppuma Rava", "Price": 5.99, "Pack Size / Unit": ""},
        {"Product Name": "Basmati Rice", "Price": 12.5, "Pack Size / Unit": ""},
    ]
    assert packs.fill_packs(rows, lines, is_price) == 2
    assert rows[0]["Pack Size / Unit"] == "1kg"
    assert rows[1]["Pack Size / Unit"] == "5kg"


def test_existing_pack_is_kept_and_far_lines_ignored():
    lines = [L(100, 100, "Sea Salt"), L(100, 140, "12.00"), L(100, 900, "750ml"), L(900, 900, "x")]
    rows = [{"Product Name": "Sea Salt", "Price": 12.0, "Pack Size / Unit": ""},
            {"Product Name": "Water", "Price": 1.0, "Pack Size / Unit": "500ml"}]
    packs.fill_packs(rows, lines, is_price)
    assert rows[0]["Pack Size / Unit"] == ""  # 750ml is too far down the page
    assert rows[1]["Pack Size / Unit"] == "500ml"


def test_install_wraps_records_from_ocr():
    class S:
        def _is_price_line(self, t):
            return is_price(t)

        def records_from_ocr(self, lines, *a, **k):
            return [{"Product Name": "Sea Salt", "Price": 12.0, "Pack Size / Unit": ""}]

    s, stats = S(), {}
    packs.install(s, stats)
    rows = s.records_from_ocr([L(100, 100, "Sea Salt"), L(100, 140, "12.00"), L(110, 170, "Per.Pack")])
    assert rows[0]["Pack Size / Unit"] == "Per Pack"
    assert stats["packs_from_nearby_lines"] == 1
