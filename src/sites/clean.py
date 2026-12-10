"""Clean OCR product names for the per-site collectors.

RapidOCR's default model reads Chinese + English and often drops the spaces
between English words, and flyer layouts mix weights, slogans and Arabic
text into the lines we read as names. This module tidies one row at a time:

    "PREMIUMFAVABEANS"                 -> name "Premium Fava Beans"
    "Basmati Rice5kg"                  -> name "Basmati Rice",          pack "5kg"
    "Al Ain Mineral Water24x330ml"     -> name "Al Ain Mineral Water",  pack "24x330ml"
    "Alkhazna Fresh Whole Chicken1oo Ogm" -> name "Alkhazna Fresh Whole Chicken", pack "1000gm"
    "pllalacqoao", "(lgl）xoVo"        -> removed (unreadable OCR)
    "Wrapped in Comfort, Styled with Grace." -> removed (slogan, not a product)

Rows are never dropped silently: clean_row() returns the reason, and the
collector writes removed rows to their own sheet for review.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

try:  # wordninja splits glued words ("peacockmix" -> "peacock mix")
    import wordninja

    _WN = wordninja.DEFAULT_LANGUAGE_MODEL
    _KNOWN = _WN._wordcost  # word -> cost, ~126k English words
    _LOG_N = __import__("math").log(len(_KNOWN))
except ImportError:  # pragma: no cover - cleaning still works, just without splitting
    wordninja = None
    _WN = None
    _KNOWN = {}

# ---------------------------------------------------------------------------
# Pack size / weight
# ---------------------------------------------------------------------------
_UNIT = (
    r"(?:kgs?|kilo(?:gram)?s?|gms?|grams?|g|mg|ml|ltrs?|litres?|liters?|lt|l|cl|oz|lbs?"
    r"|pcs|pc|ps|pieces?|pkts?|packs?|rolls?|sheets?|ply|bags?|tabs?|caps?|sachets?|'s|s)"
)
_NUM = r"\d+(?:[.,]\d+)?"
_PACK_RES = [
    # 4L x 2pcs, 500/550gm
    re.compile(rf"(?<![A-Za-z\d.]){_NUM}\s*{_UNIT}\s*[x×X\*]\s*{_NUM}\s*{_UNIT}?(?![A-Za-z])", re.I),
    re.compile(rf"(?<![A-Za-z\d.]){_NUM}\s*/\s*{_NUM}\s*{_UNIT}(?![A-Za-z])", re.I),
    # Per 100g
    re.compile(rf"\bper\s*{_NUM}\s*{_UNIT}(?![A-Za-z])", re.I),
    # 6 x 330ml, 24x330ml, 2 x 1.5 L
    re.compile(rf"(?<![A-Za-z\d.]){_NUM}\s*[x×X\*]\s*{_NUM}\s*{_UNIT}(?![A-Za-z])", re.I),
    # 5kg, 1.5 L, 500 gm, 20's, 100s, 6pcs, 2 Ply, x8pcs
    re.compile(rf"(?<![A-Za-z\d.])(?:x\s*)?{_NUM}\s*{_UNIT}(?![A-Za-z])", re.I),
    # per kg / per piece / /kg
    re.compile(r"(?:\bper\s+(?:kg|kilo|piece|pc|pack|dozen|box)\b|/\s*(?:kg|pc|piece|pack)\b)", re.I),
]


def _fix_ocr_digits(text: str) -> str:
    """'1oo Ogm' -> '1000gm', '5o0g' -> '500g', 'Naseem0ud' -> 'Naseemoud'."""
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"(\d)[oO](?=[oO\d]*\s*(?:[oO]\s*)?" + _UNIT + r"\b)", r"\g<1>0", text)
        text = re.sub(r"(\d)\s+[oO](?=[oO\d]*\s*" + _UNIT + r"\b)", r"\g<1>0", text)
        text = re.sub(r"(\d)[oO](?=\d)", r"\g<1>0", text)
    # Then the other way round, inside words only: "Naseem0ud" -> "Naseemoud"
    return re.sub(r"(?<=[A-Za-z]{2})0(?=[A-Za-z]{2})", "o", text)


def extract_pack(name: str) -> Tuple[str, str]:
    """Split the weight / count out of a product name. Returns (name, pack)."""
    text = _fix_ocr_digits(name)
    packs: List[str] = []
    for pattern in _PACK_RES:
        for m in pattern.finditer(text):
            packs.append(re.sub(r"\s+", "", m.group(0)).replace("/", "Per ").replace("×", "x"))
        text = pattern.sub(" ", text)
    text = re.sub(r"\b\d+\.\d{2}(?:\d+\.\d{2})*\b", " ", text)  # prices glued into the name
    text = re.sub(r"\s*[,+/&-]\s*$", "", " ".join(text.split()))
    pack = " ".join(dict.fromkeys(p.strip() for p in packs if p.strip()))
    pack = re.sub(r"(?i)^per(\w)", r"Per \1", pack)
    return text.strip(" ,.-/+&"), pack


# ---------------------------------------------------------------------------
# Glued words
# ---------------------------------------------------------------------------
def _rank(word: str) -> float:
    """Frequency rank of a word in wordninja's list (1 = most common)."""
    import math

    return math.exp(_KNOWN[word]) / _LOG_N - 1


def _split_token(token: str) -> str:
    """wordninja split, accepted only when every piece is a real word."""
    if wordninja is None or len(token) < 8 or not token.isalpha():
        return token
    # Glued OCR words come out ALLCAPS or all lowercase; a Title-case word like
    # "Vaseline" is a real word or brand and must not become "Vase Line".
    if not (token.isupper() or token.islower() or len(token) >= 12):
        return token
    low = token.lower()
    if low in _KNOWN:
        return token
    pieces = wordninja.split(low)
    if len(pieces) < 2 or any(len(p) < 3 or p not in _KNOWN for p in pieces):
        return token  # brand names like "nescafe" -> "nescaf e" are left alone
    if any(len(p) == 3 and _rank(p) > 10000 for p in pieces):
        return token  # rare 3-letter pieces are usually a wrong cut ("NUREEN" -> "nur een")
    return " ".join(pieces)


def split_glued(name: str) -> str:
    text = re.sub(r"(?i)(?<=[a-z])per\s*(kg|kilo|piece|pc|pack)\b", r" per \1", name)  # Bunchperkg
    text = re.sub(r"(?i)(?<=[a-z]{3})x(?=\d)", " x", text)         # Zaatarx8pcs -> Zaatar x8pcs
    text = re.sub(r"(?<=[a-z]{2})([A-Z])", r" \1", text)          # XmasBall -> Xmas Ball
    text = re.sub(r"([A-Za-z]{2,})(\d)", r"\1 \2", text)            # Rice5kg -> Rice 5kg
    text = re.sub(r"(\d)([A-Za-z]{3,})", lambda m: m.group(0) if re.match(_UNIT + r"$", m.group(2), re.I)
                  else f"{m.group(1)} {m.group(2)}", text)          # 2JumboRolls -> 2 JumboRolls
    text = re.sub(r"\s*([,/&+])\s*", r" \1 ", text)
    return " ".join(_split_token(t) for t in text.split())


def _junk_token(token: str) -> str:
    """Strip Arabic-read-as-Latin noise glued into a word.

    "Coloulwliillgugollinjlugo" -> ""        (all noise)
    "Skipjackachsaajuaiguajljgau" -> "Skipjack"  (real word + noise)
    Real words and brands ("Nescafe", "Hayatna") are returned unchanged.
    """
    if wordninja is None or len(token) < 10 or not token.isalpha() or token.lower() in _KNOWN:
        return token
    pieces = wordninja.split(token.lower())
    tiny = sum(len(p) <= 2 or p not in _KNOWN for p in pieces)
    if len(pieces) < 5 or tiny * 2 < len(pieces):  # real words/brands: <= 4 pieces
        return token
    first = pieces[0]
    # Keep a real word at the start ("skipjack"), drop the noise after it.
    return first.capitalize() if len(first) >= 5 and first in _KNOWN else ""


def drop_noise_words(name: str) -> str:
    words = [_junk_token(w) for w in name.split()]
    text = " ".join(w for w in words if w)
    text = re.sub(r"^0+\s+(?=[A-Za-z])", "", text)         # "0 Sprite ..." -> "Sprite ..." ("2 Burner" stays)
    return re.sub(r"\s+[A-Za-z]$", "", text).strip()       # "... Skipjack U" -> "... Skipjack"


def tidy_case(name: str) -> str:
    """Title-case words that were all caps or all lower after splitting."""
    words = []
    for w in name.split():
        if w.isupper() and len(w) > 3 or w.islower() and len(w) > 2:
            w = w.capitalize()
        words.append(w)
    text = " ".join(words)
    text = re.sub(r"\s*/\s*", "/", text)
    text = re.sub(r"\s*,\s*", ", ", text)
    text = re.sub(r"(?:,\s*)+(?=,)", "", text)            # ", , UAE" -> ", UAE"
    text = re.sub(r"\s*&\s*", " & ", text)
    return text.strip(" ,'\"`.-/+&")


# ---------------------------------------------------------------------------
# Unreadable OCR and non-product lines
# ---------------------------------------------------------------------------
_NOT_PRODUCTS = re.compile(
    r"^(?:available colou?rs?|regular price|new price|special price|assorted|asstd|offer|offers|"
    r"months assorted available colou?rs?|per pack|per piece|per kg|wow|buy \d+ get \d+.*|"
    r"also available.*|available in .*|imported|product of .*|origin .*)$",
    re.I,
)
_SLOGAN_WORDS = {"your", "you", "our", "with", "styled", "comfort", "keeps", "enjoy", "discover",
                 "celebrate", "save", "shop", "now", "more", "best", "deals", "offer", "offers"}


def _known(word: str) -> bool:
    return word.lower() in _KNOWN


def garbage_reason(name: str) -> str:
    """Why a cleaned name is not a usable product name ("" = usable)."""
    if not name:
        return "empty name"
    if re.search(r"[^\x00-\x7F]", name) or re.search(r"[()\[\]{}<>|\\]", name):
        return "OCR symbols in name"
    letters = sum(ch.isalpha() for ch in name)
    if letters < 3:
        return "fewer than 3 letters"
    if re.search(r"([A-Za-z])\1\1", name):
        return "repeated letters (OCR noise)"
    if re.search(r"\b[a-z]+[A-Z][a-z]*[A-Z]", name):
        return "mixed-case noise"
    if re.search(r"[A-Za-z]\d+[A-Za-z]+\d|\d[A-Za-z]\d[A-Za-z]", name):
        return "letters and digits mixed (OCR noise)"
    if name.rstrip().endswith("!") or (name.rstrip().endswith((".", "?")) and len(name.split()) >= 3):
        return "sentence / slogan"
    if _NOT_PRODUCTS.match(name.strip(" ,.!")):
        return "label, not a product"
    words = re.findall(r"[A-Za-z]{3,}", name)
    if not words:
        return "no real word"
    if sum(w.lower() in _SLOGAN_WORDS for w in words) >= 2 and len(words) >= 3:
        return "sentence / slogan"
    if _KNOWN:
        known = sum(_known(w) for w in words)
        if len(words) == 1 and not known:
            return "single unclear word"
        if len(words) >= 2 and known == 0:
            return "no recognisable word"
    if not re.search(r"[aeiouyAEIOUY]", name):
        return "no vowels"
    if len(name.split()) == 1:
        # "Chicken", "Mars", "Italy": a brand, category or origin line on its
        # own. OCR split the real name over several lines; not comparable.
        return "incomplete name (one word)"
    return ""


def tidy_pack(pack: str) -> str:
    """'PerKg' -> 'Per Kg', 'packof3' -> 'Pack of 3', '2X900g' -> '2x900g'."""
    pack = re.sub(r"(?i)\bper\s*", "Per ", pack)
    pack = re.sub(r"(?i)\bpack\s*of\s*(\d+)", r"Pack of \1", pack)
    pack = re.sub(r"(?<=\d)X(?=\d)", "x", pack)
    return " ".join(pack.split())


def clean_row(row: Dict[str, object]) -> Tuple[Dict[str, object], str]:
    """Return (cleaned row, removal reason). Reason "" means keep the row."""
    raw = str(row.get("Product Name") or "").strip()
    name, pack = extract_pack(split_glued(_fix_ocr_digits(raw)))
    if len(name.split()) >= 2:
        name = drop_noise_words(name)
    name = tidy_case(name)
    existing = str(row.get("Pack Size / Unit") or "").strip()
    if existing and existing.lower() != "nan":
        existing = re.sub(r"\s+", "", _fix_ocr_digits(existing))
        if existing.lower() not in pack.lower().replace(" ", ""):
            pack = f"{existing} {pack}".strip() if pack else existing
    out = dict(row)
    out["Product Name"] = name
    out["Pack Size / Unit"] = tidy_pack(pack)
    out["Original OCR Text"] = raw
    reason = garbage_reason(name)
    weights = re.findall(r"\d+(?:\.\d+)?\s*(?:kg|g|gm|ml|l|ltr)\b", out["Pack Size / Unit"], re.I)
    if not reason and len(set(w.lower() for w in weights)) >= 2 and len(name.split()) >= 6:
        # "Double Chocolate Muffin Plaisir Quotidien Assorted Waffles" + "100g 200g 300g":
        # the OCR line joined neighbouring products, so the price can't be trusted.
        reason = "several products merged into one line"
    if not reason:
        try:
            price = float(row.get("Price"))
        except (TypeError, ValueError):
            price = None
        if price is None or not 0.25 <= price <= 50000:
            reason = "price missing or out of range"
    return out, reason


def clean_rows(rows: List[Dict[str, object]]) -> Tuple[List[Dict[str, object]], List[Dict[str, object]]]:
    """Split rows into (kept, removed); removed rows carry a "Removed Because" column."""
    kept: List[Dict[str, object]] = []
    removed: List[Dict[str, object]] = []
    for row in rows:
        cleaned, reason = clean_row(row)
        if reason:
            cleaned["Removed Because"] = reason
            removed.append(cleaned)
        else:
            kept.append(cleaned)
    return kept, removed


def is_available() -> Optional[str]:
    """None when wordninja is installed, else a hint for the run log."""
    return None if wordninja is not None else "wordninja not installed: glued words will not be split"
