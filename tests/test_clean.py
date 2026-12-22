"""Cleaning tests. Inputs are real OCR names from the WowDeals rows of 9 Dec 2026."""

import pytest

from src.sites.clean import clean_row, clean_rows, extract_pack, split_glued


def cleaned(name, price=9.99, pack=""):
    row, reason = clean_row({"Product Name": name, "Price": price, "Pack Size / Unit": pack})
    return row["Product Name"], row["Pack Size / Unit"], reason


@pytest.mark.parametrize("raw, name, pack", [
    ("Basmati Rice5kg", "Basmati Rice", "5kg"),
    ("Mehran Basmati Kernel Rice5Kg", "Mehran Basmati Kernel Rice", "5Kg"),
    ("Al Ain Mineral Water24x330ml", "Al Ain Mineral Water", "24x330ml"),
    ("Heinz Tomato Paste8x135g", "Heinz Tomato Paste", "8x135g"),
    ("Syrian Makdous5o0Gm", "Syrian Makdous", "500Gm"),                # OCR o for 0
    ("NuboShredded Mozzarella 5oog", "Nubo Shredded Mozzarella", "500g"),
    ("Galaxy Smooth Milk2x137.5gm", "Galaxy Smooth Milk", "2x137.5gm"),
    ("Kelloggs Corn Flakes375g", "Kelloggs Corn Flakes", "375g"),
    ("Cucumber Pickles per 500gm", "Cucumber Pickles", "Per 500gm"),
    ("PotatoSweet/kg", "Potato Sweet", "Per kg"),
    ("Australian Lamb Shoulder Bone In Per Kg", "Australian Lamb Shoulder Bone In", "Per Kg"),
    ("Chamomile/Hibiscus Tea Organic25s", "Chamomile/Hibiscus Tea Organic", "25s"),
    ("Seara Tender Chicken Breast2X900g", "Seara Tender Chicken Breast", "2x900g"),
])
def test_weight_moves_to_its_own_column(raw, name, pack):
    got_name, got_pack, reason = cleaned(raw)
    assert (got_name, got_pack, reason) == (name, pack, "")


@pytest.mark.parametrize("raw, name", [
    ("PREMIUMFAVABEANS", "Premium Fava Beans"),          # wordninja
    ("PEACOCKMUSTARD", "Peacock Mustard"),
    ("BATTERYOPERATED", "Battery Operated"),
    ("Decorativerockinghorse christmas", "Decorative Rocking Horse Christmas"),
    ("SadiaBroasted Chicken ClassicStrips", "Sadia Broasted Chicken Classic Strips"),
    ("TitanDishRack", "Titan Dish Rack"),
    ("Tide Triple PowerWashing", "Tide Triple Power Washing"),
    ("Nescafe Gold Instant Coffee", "Nescafe Gold Instant Coffee"),   # brand left whole
    ("Vaseline Cloud Soft Moisturising", "Vaseline Cloud Soft Moisturising"),
    ("Persil Deep Clean", "Persil Deep Clean"),
])
def test_glued_words_are_split_but_brands_are_not(raw, name):
    assert cleaned(raw)[0] == name


@pytest.mark.parametrize("raw, reason", [
    ("pllalacqoao", "single unclear word"),
    ("(lgl）xoVo", "OCR symbols in name"),
    ("MOOOUHT", "repeated letters (OCR noise)"),
    ("jgls luluacqitoJitaj", "no recognisable word"),
    ("Wrapped in Comfort, Styled with Grace.", "sentence / slogan"),
    ("JoinourwhatsAppchannel for the latestoffers!", "sentence / slogan"),
    ("Wow!", "sentence / slogan"),
    ("Available Colors", "label, not a product"),
    ("RegularPrice", "label, not a product"),
    ("AlsoAvailableL Tablerunner size,33x180cm", "label, not a product"),
    ("Italy", "incomplete name (one word)"),
    ("Chicken", "incomplete name (one word)"),
    ("aab468g6g4aj", "letters and digits mixed (OCR noise)"),
])
def test_unusable_rows_are_removed_with_a_reason(raw, reason):
    assert cleaned(raw)[2] == reason


def test_merged_products_are_removed():
    raw = "Chicn Choc Double Chocolate Muffin Plaisir Quotidien Assorted Waffles 100g 200g 300g"
    assert cleaned(raw)[2] == "several products merged into one line"
    assert cleaned("Toilet Rolls 400's x2Ply 10Rolls")[2] == ""   # one product, several numbers


def test_price_sanity():
    assert cleaned("Basmati Rice 5kg", price=None)[2] == "price missing or out of range"
    assert cleaned("Basmati Rice 5kg", price=0.1)[2] == "price missing or out of range"


def test_existing_pack_column_is_kept_and_not_duplicated():
    assert cleaned("Basmati Rice5kg", pack="5kg")[1] == "5kg"
    assert cleaned("Dates Safawi", pack="PerKg")[1] == "Per Kg"


def test_original_text_is_kept_for_review():
    kept, removed = clean_rows([
        {"Product Name": "Basmati Rice5kg", "Price": 27.99},
        {"Product Name": "pllalacqoao", "Price": 7.0},
    ])
    assert kept[0]["Original OCR Text"] == "Basmati Rice5kg"
    assert removed[0]["Original OCR Text"] == "pllalacqoao"
    assert removed[0]["Removed Because"] == "single unclear word"


def test_split_glued_and_extract_pack_directly():
    assert split_glued("XmasBall") == "Xmas Ball"
    assert extract_pack("Lurpak Foil Butter 2x400g Assorted") == ("Lurpak Foil Butter Assorted", "2x400g")


@pytest.mark.parametrize("raw, name", [
    ("0 Coloulwliillgugollinjlugo Sprite Mini Lemon & Mint Flavoured Can", "Sprite Mini Lemon & Mint Flavoured Can"),
    ("California Garden Solid Skipjackachsaajuaiguajljgau U", "California Garden Solid Skipjack"),
    ("Kasia Tuna Solid Sunflower Oil pVxngughigi", "Kasia Tuna Solid Sunflower Oil"),
    ("Oirolgigig Loacker Wafer Tortina Biscuit", "Loacker Wafer Tortina Biscuit"),
    # real words, brands and leading quantities are kept
    ("Neutrogena Makeup Remover", "Neutrogena Makeup Remover"),
    ("2 Burner Gas Stove", "2 Burner Gas Stove"),
    ("Mcvities Digestive Vanilla", "Mcvities Digestive Vanilla"),
])
def test_noise_words_inside_a_good_name_are_removed(raw, name):
    assert cleaned(raw)[0] == name


# --- Dec 2026: rows that came out mixed on Lulu / D4D / ShoppingInformer flyers -------------
import pytest as _pytest  # noqa: E402

from src.sites.clean import clean_row as _clean_row  # noqa: E402


@_pytest.mark.parametrize("raw, name, pack", [
    ("Stolen Bread, Per Plece, UAE", "Stolen Bread, UAE", "Per Piece"),
    ("Yule Chocolate Black Forest Per Pece", "Yule Chocolate Black Forest", "Per Piece"),
    ("Lamb Shoulder Slice, Per", "Lamb Shoulder Slice", ""),
    ("Tofu, Pack, UAE", "Tofu, UAE", "Per Pack"),
    ("Okra, Lndia", "Okra, India", ""),
    ("Dinner Bell American Cheddar Cheese Perkg", "Dinner Bell American Cheddar Cheese", "Per Kg"),
    ("Sunflower Sunfiower Oil", "Sunflower Oil", ""),
    ("Walkie Talkie + Watch", "Walkie Talkie + Watch", ""),
    ("Chupa Chups Daisy Mallow", "Chupa Chups Daisy Mallow", ""),
    ("Jliuwla Sogi Girl'sChristmasskirt", "Girl's Christmas Skirt", ""),
    ("Ondollgolallakos Red Velvet Cranberry Mini Muffins", "Red Velvet Cranberry Mini Muffins", ""),
])
def test_mixed_rows_are_tidied(raw, name, pack):
    out, reason = _clean_row({"Product Name": raw, "Pack Size / Unit": "", "Price": 5})
    assert reason == ""
    assert out["Product Name"] == name
    assert out["Pack Size / Unit"] == pack


@_pytest.mark.parametrize("raw", [
    "Piece, UAE", "Pice, UAE", "Kg, Norway", "Piece, Brazil", "Pieces Assorted",
    "Thursday Only", "Wednesdayto Thursday", "Connect Withus on", "Than Ever", "Promo Pack",
    "Uul Jgiliul Aqi",
])
def test_rows_without_a_real_product_name_are_removed(raw):
    _, reason = _clean_row({"Product Name": raw, "Pack Size / Unit": "", "Price": 5})
    assert reason


def test_only_one_per_unit_is_kept():
    from src.sites.clean import tidy_pack
    assert tidy_pack("Per Kg Per Pc") == "Per Kg"
    assert tidy_pack("200G Per Piece") == "200G Per Piece"
