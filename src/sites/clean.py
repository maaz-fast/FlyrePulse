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

import difflib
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
    text = re.sub(r"(?<=[a-z]'s)(?=[A-Z])", " ", text)            # Girl'sChristmas -> Girl's Christmas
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
    r"also available.*|available in .*|imported|product of .*|origin .*|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day\s*(?:to\s*(?:mon|tues|wednes|thurs|fri|satur|sun)day)?(?:\s*only)?|"
    r"weekend(?:\s*only)?|free\s*home\s*delivery.*|home delivery.*|sign\s*up.*|connect\s*with\s*us.*|follow us.*|than ever|promo pack|limited (?:time|offer).*)$",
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
    pers = re.findall(r"Per \w+", pack)
    if len(pers) > 1:  # "Per Kg Per Pc": two neighbours' labels, keep the first
        for extra in pers[1:]:
            pack = pack.replace(extra, "", 1)
    return " ".join(pack.split())


_OCR_WORD_FIXES = [
    (re.compile(r"(?i)\b(?:p[l1]eces|peices)\b"), "Pieces"),
    (re.compile(r"(?i)\b(?:p[l1]ece|pece|pice|peice)\b"), "Piece"),
    (re.compile(r"(?i)\bpe\s+piece\b"), "Piece"),
    (re.compile(r"(?i)\b(?:lndia|inia|lndi)\b"), "India"),
    (re.compile(r"(?i)\begyt\b"), "Egypt"),
]
_PER_UNIT = re.compile(
    r"(?i),?\s*\bper\s*(piece|kg|kilo|pack|pc|pcs|dozen|box|bag|bunch|tray|set|\d+\s*(?:g|gm|kg|ml|l))\b"
)
_DANGLING_PER = re.compile(r"(?i)(?:,\s*|\s+)per\b(?=\s*(?:,|$))")

# Origins printed after the name on Lulu-style flyers ("Okra, India").
_ORIGINS = {
    "uae", "ae", "india", "egypt", "oman", "norway", "brazil", "korea", "poland", "china", "turkey",
    "spain", "italy", "france", "usa", "uk", "ksa", "saudi", "kenya", "pakistan", "iran", "jordan",
    "lebanon", "syria", "yemen", "sri", "lanka", "thailand", "vietnam", "chile", "peru", "argentina",
    "australia", "netherlands", "holland", "germany", "south", "africa", "philippines", "indonesia",
    "malaysia", "morocco", "tunisia", "ethiopia", "uganda", "tanzania", "madagascar", "greece",
    "ukraine", "russia", "belgium", "denmark", "ireland", "zealand", "new", "mexico", "colombia",
    "ecuador", "bangladesh", "nepal", "japan", "kuwait", "qatar", "bahrain", "local", "imported",
}
_UNIT_WORDS = {"assorted", "piece", "pieces", "pc", "pcs", "kg", "kilo", "pack", "per", "g", "gm", "ml",
               "l", "box", "bag", "set", "dozen", "tray", "bunch", "each", "only"}


def fix_ocr_words(text: str) -> str:
    """'Per Plece' -> 'Per Piece', 'Okra, Lndia' -> 'Okra, India'."""
    for pattern, repl in _OCR_WORD_FIXES:
        text = pattern.sub(repl, text)
    return text


def only_unit_or_origin(name: str) -> bool:
    """'Piece, UAE', 'Kg, Norway', 'Pieces Assorted': the real product line was lost."""
    words = re.findall(r"[A-Za-z]+", name.lower())
    return bool(words) and all(w in _ORIGINS or w in _UNIT_WORDS for w in words)


def pull_per_unit(name: str) -> Tuple[str, str]:
    """'Stolen Bread, Per Piece, UAE' -> ('Stolen Bread, UAE', 'Per Piece');
    'Lamb Shoulder Slice, Per' -> ('Lamb Shoulder Slice', '')."""
    found = ""
    m = _PER_UNIT.search(name)
    if m:
        unit = m.group(1)
        unit = unit.replace(" ", "") if re.match(r"\d", unit) else unit.capitalize()
        found = f"Per {unit}"
        name = name[:m.start()] + name[m.end():]
    name = _DANGLING_PER.sub("", name)
    bare = re.search(r"(?i),\s*(piece|kg|pack)\s*(?=,|$)", name)
    if bare and not found and not only_unit_or_origin(name):
        found = f"Per {bare.group(1).capitalize()}"
        name = name[:bare.start()] + name[bare.end():]
    return " ".join(name.split()).strip(" ,"), found


_ARABIC_AS_LATIN = re.compile(r"(?:jl|lj|gl[ilu]|ii|iio|lg[ou]|uu|jg|gj|wj|jw)", re.I)


def _arabic_noise(token: str) -> bool:
    """'Igllugb', 'Eggiiogogi', 'Jgiliul': Arabic script read as Latin letters."""
    word = re.sub(r"[^A-Za-z]", "", token)
    if len(word) < 4 or (_KNOWN and word.lower() in _KNOWN):
        return False
    low = word.lower()
    share = sum(ch in "iljgou" for ch in low) / len(low)
    return (bool(_ARABIC_AS_LATIN.search(low)) and share >= 0.5) or share >= 0.8


def drop_arabic_noise(name: str) -> str:
    """Drop Arabic-read-as-Latin words, plus short unknown words right next to them
    ("Hou Jabll Totas Acgliophol Pampers" -> "Pampers"). Longer unknown words such as
    brands ("Loacker", "Tortina") stay."""
    tokens = name.split()
    drop = [_arabic_noise(t) for t in tokens]
    if not any(drop):
        return name

    def short_unknown(t: str) -> bool:
        w = t.strip(".,-")
        return bool(_KNOWN) and bool(re.fullmatch(r"[A-Za-z]{1,5}", w)) and w.lower() not in _KNOWN

    changed = True
    while changed:
        changed = False
        for i, t in enumerate(tokens):
            if drop[i] or not short_unknown(t):
                continue
            if (i > 0 and drop[i - 1]) or (i + 1 < len(tokens) and drop[i + 1]):
                drop[i] = changed = True
    text = " ".join(t for t, d in zip(tokens, drop) if not d)
    text = re.sub(r"^[\s\-/+.,]+|[\s\-/+.,]+$", "", text)
    return text or name


def drop_repeated_words(name: str) -> str:
    """'Sunflower Sunfiower' -> 'Sunflower' (OCR read the same word twice)."""
    words = name.split()
    out: List[str] = []
    for w in words:
        prev = out[-1].lower() if out else ""
        if (len(prev) >= 5 and len(w) >= 5 and prev[0] == w[0].lower() and prev != w.lower()
                and difflib.SequenceMatcher(None, prev, w.lower()).ratio() >= 0.85):
            continue
        out.append(w)
    return " ".join(out)


def clean_row(row: Dict[str, object]) -> Tuple[Dict[str, object], str]:
    """Return (cleaned row, removal reason). Reason "" means keep the row."""
    raw = str(row.get("Product Name") or "").strip()
    pre, per_pack = pull_per_unit(fix_ocr_words(_fix_ocr_digits(raw)))
    name, pack = extract_pack(split_glued(pre))
    if per_pack and per_pack.lower().replace(" ", "") not in pack.lower().replace(" ", ""):
        pack = f"{pack} {per_pack}".strip()
    name, _ = pull_per_unit(name)
    if not re.search(r"[^\x00-\x7F]|[()\[\]{}<>|\\]", name):  # symbol rows keep their own reason
        name = drop_arabic_noise(name)
    name = drop_repeated_words(name)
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
    if not reason and only_unit_or_origin(name):
        reason = "only unit / origin, product name missing"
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
