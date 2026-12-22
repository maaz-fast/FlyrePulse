"""One-word names completed from nearby lines. Lines copied from real flyer OCR (Dec 2026)."""

import re

from src.sites import names
from src.sites.clean import clean_row


def is_price(text):
    return bool(re.fullmatch(r"[^\w]*[\dDB:.,\s中]+", text.strip())) and any(c.isdigit() for c in text)


def L(x, y, text):
    return {"x": x, "y": y, "text": text, "score": 0.9}


def test_description_line_replaces_misread_brand():
    lines = [L(975, 890, "Pabneli"), L(1005, 966, "Almaral"), L(1143, 973, "32.95"),
             L(993, 985, "Pabnei"), L(1122, 991, "26.95"), L(1133, 1029, "700gm"),
             L(962, 1057, "Almarai Premium Labneh Full Fat 700gm")]
    rows = [{"Product Name": "Pabnei", "Price": 26.95}]
    assert names.complete_names(rows, lines, is_price) == 1
    assert rows[0]["Product Name"] == "Almarai Premium Labneh Full Fat 700gm"


def test_stacked_short_lines_are_joined():
    lines = [L(284, 1115, "COCD"), L(258, 1171, "HARDWOOD"), L(259, 1188, "CHARCOAL"),
             L(356, 1241, "30.00"), L(368, 1276, "PerPc")]
    rows = [{"Product Name": "HARDWOOD", "Price": 30.0}]
    names.complete_names(rows, lines, is_price)
    assert rows[0]["Product Name"] == "HARDWOOD CHARCOAL"


def test_neighbours_description_is_not_borrowed():
    lines = [L(100, 100, "Downy"), L(110, 130, "20.50"),
             L(400, 100, "Persil"), L(410, 130, "30.00"),
             L(400, 160, "Persil Deep Clean Liquid 3L")]
    rows = [{"Product Name": "Downy", "Price": 20.5}, {"Product Name": "Persil", "Price": 30.0}]
    names.complete_names(rows, lines, is_price)
    assert rows[0]["Product Name"] == "Downy"                    # nothing of its own nearby
    assert rows[1]["Product Name"] == "Persil Deep Clean Liquid 3L"


def test_full_names_are_left_alone():
    lines = [L(100, 100, "Basmati Rice"), L(100, 140, "12.50"), L(100, 170, "India Gate Basmati Rice 5kg")]
    rows = [{"Product Name": "Basmati Rice", "Price": 12.5}]
    assert names.complete_names(rows, lines, is_price) == 0


def test_arabic_noise_line_is_not_used():
    lines = [L(100, 100, "Comfort"), L(110, 130, "21.50"), L(100, 160, "Psacaaagr.rojlas iyluaag slgcl Jgeogu")]
    rows = [{"Product Name": "Comfort", "Price": 21.5}]
    names.complete_names(rows, lines, is_price)
    assert rows[0]["Product Name"] == "Comfort"


def test_free_home_delivery_is_a_label():
    _, reason = clean_row({"Product Name": "FREEHOME DELIVERY", "Price": 59.99, "Pack Size / Unit": ""})
    assert reason
