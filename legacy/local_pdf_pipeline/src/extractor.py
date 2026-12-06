"""
100% Local & Dynamic PDF Data Extraction Engine
ZERO API KEYS NEEDED. ZERO CLOUD DEPENDENCIES. 100% OFFLINE.

Handles:
1. Native Digital Vector PDFs -> PyMuPDF local coordinate/table parser
2. Scanned / Image Flyers (e.g. ClicFlyer & camera scans) -> RapidOCR local ONNX neural network
"""

import json
import math
import re
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

import fitz  # PyMuPDF
from PIL import Image, ImageOps
import io
from rapidocr_onnxruntime import RapidOCR


VALIDITY_PATTERNS = [
    re.compile(r"Valid\s+(?:Till|Until|From)\s*[:\-]?\s*[A-Za-z0-9,\-\s]{4,40}", re.IGNORECASE),
    re.compile(r"\b\d{1,2}\s*[-–]\s*\d{1,2}\s*[A-Za-z]{3,9}(?:\s+\d{2,4})?\b", re.IGNORECASE),
    re.compile(r"\b\d{1,2}\s+[A-Za-z]{3,9}\s*[-–to]+\s*\d{1,2}\s+[A-Za-z]{3,9}(?:\s+\d{2,4})?\b", re.IGNORECASE),
]

UNIT_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?(?:\s*[xX*×]\s*\d+(?:\.\d+)?)?\s*"
    r"(?:kg|g|gm|gms|mg|ltr|ltrs|l|ml|pcs|pc|pack|packs|tin|tins|can|cans|s|gb|tb|inch|\")(?:\s*[xX*×]\s*\d+)?|"
    r"per\s*(?:kg|pc|pack|box|tray))\b",
    re.IGNORECASE,
)

SKIP_SUBSTRINGS = (
    "camscanner",
    "scanned by",
    "terms and conditions",
    "t&cs apply",
    "valid from",
    "valid till",
    "valid until",
    "hurry",
    "while stocks last",
    "spend less",
    "shop more",
    "www.",
    "http",
    ".com",
    ".ae",
    "where the world comes to shop",
    "there the worid comes to shop",
    "wihere the world comes to shop",
    "reward points",
    "instant discount",
    "amazing offer",
    "click to shop",
    "click to buy",
    "join now",
    "joinnow",
    "selected store only",
    "selected only",
    "product colour",
    "anyone.any",
    "onegift card",
    "unlimitedchoices",
    "shoppingift",
    "get a chance",
    "getachance",
    "scan qrcode",
    "download now",
    "downlodd now",
    "delivered in minutes",
    "tabby",
    "tobby",
    "tamara",
    "emib",
    "emid",
    "emip",
    "/month",
    "/ month",
    "product colour",
    "productolou",
    "functions are for",
    "actual product",
    "reference only",
    "t&cs apply",
    "t&cspy",
    "also available",
    "alsoavailable",
    "most popular",
    "days only",
    "fresh catch",
    "great sauings",
    "great savings",
    "yourweekday savings",
    "enjoyapocket",
    "shoppingexperience",
    "abudhabi",
    "abu dhabi",
    "al ain",
    "alain",
    "clicflyer",
    "icflyer",
    "ram expansion",
    "free replacement",
    "extended warranty",
    "replacement guarantee",
    "backonyourlulupurchases",
    "1+1 free",
    "1+1free",
    "special offer",
    "value pack",
)

NOISE_EXACT = {
    "hot",
    "price",
    "hot price",
    "deal",
    "deals",
    "sale",
    "offer",
    "offers",
    "only",
    "new",
    "big",
    "mart",
    "bigmart",
    "bigmartuae",
    "aed",
    "dhs",
    "points",
    "point",
    "lulu",
    "lulu.",
    "cucu",
    "lucu",
    "appiness",
    "happiness",
    "exclusive",
    "guaranteed",
    "super",
    "friday",
    "superproducts",
    "superdeals",
    "seafood",
    "fest",
    "lastdeal",
    "last deal",
    "from",
    "starting",
    "adcb",
    "adcbe",
    "lyer",
    "flye",
    "licf",
    "clicf",
    "icfly",
    "from?",
    "uaeproduct",
    "uae product",
    "+plusprice",
    "plusprice",
    "price lowered",
    "buy",
    "scan",
    "to win",
    "puck",
    "sadia",
    "arla",
    "protein",
    "xmage",
    "now",
    "feed your",
    "drive",
    "discover",
    "emirates",
    "your way",
    "make it special",
    "you make it special",
    "gcc",
    "gcc&pakistan",
    "india",
    "before no",
    "minimum of",
    "our",
    "blo",
    "smooth",
    "free gift",
    "warranty",
    "save",
    "braud",
    "indiabanglade",
}

DATE_RANGE_RE = re.compile(
    r"^(?:\d{1,2}\s*[-–]\s*\d{1,2}\s*[A-Za-z]{3,9}(?:\s*\d{2,4})?|"
    r"[A-Za-z]{3,9}\s*\d{1,2}\s*[-–]\s*\d{1,2}(?:,?\s*\d{2,4})?.*)$",
    re.IGNORECASE,
)

# Common English/retail words and short tokens so we don't accidentally drop valid brand/unit words
SAFE_LOWERCASE_WORDS = {
    "a", "an", "and", "or", "of", "in", "on", "to", "for", "by", "with", "per", "perkg", "perpc",
    "kg", "gm", "gms", "g", "mg", "ml", "l", "ltr", "ltrs", "pc", "pcs", "pack", "packs", "box",
    "set", "mix", "hot", "red", "new", "pro", "max", "air", "se", "gt", "d3", "14i", "xs", "xl",
    "xxl", "usb", "led", "hd", "tv", "wifi", "ram", "gb", "tb", "tea", "oil", "rice", "milk",
    "fish", "crab", "peas", "bite", "mini", "chef", "free", "buds", "clip", "watch", "mate",
    "pad", "nova", "pura", "tab", "assorted", "flavours", "flavors", "fresh", "extra", "large",
    "small", "medium", "whole", "cleaned", "boneless", "skinless", "organic", "frozen", "chilled",
    "spicy", "sweet", "pure", "natural", "classic", "regular", "white", "black", "green", "gold",
    "super", "big", "only", "each", "all", "any", "made", "from", "the", "up", "plus", "more",
    "less", "buy", "get", "off", "no", "sugar", "salt", "fat", "meat", "chicken", "beef", "lamb",
    "cheese", "cream", "sauce", "juice", "water", "coffee", "bread", "butter", "yogurt", "eggs",
    "honey", "jam", "pasta", "noodles", "soup", "beans", "corn", "onion", "garlic", "ginger",
    "potato", "tomato", "apple", "banana", "orange", "lemon", "mango", "grape", "dates", "olives",
    "nuts", "almonds", "cashew", "peanuts", "raisins", "cookies", "biscuits", "chocolate", "cake",
    "candy", "chips", "snacks", "soap", "shampoo", "lotion", "gel", "spray", "serum", "mask",
    "diapers", "wipes", "tissue", "detergent", "powder", "liquid", "cleaner", "fillet", "steak",
    "prawns", "shrimps", "oysters", "salmon", "tuna", "mussels", "squid", "mackerel", "lobster",
    "pomfret", "sardine", "king", "nuggets", "franks", "fries", "crispy", "popcorn", "protein",
    "shake", "mozzarella", "shredded", "cooking", "bechamel", "spaghetti", "vermicelli", "flour",
    "sweetener", "stevia", "sticks", "cut", "day", "night", "eye", "volume", "bright", "cleanser",
    "moisture", "hydrating", "grape", "perfect", "pasta", "lasagne", "tabby", "lulu", "puck",
    "sadia", "arla", "tin", "can", "jar", "bottle", "pouch", "bag", "tray", "slice", "slices",
    "pieces", "stems", "salad", "seasoning", "curry", "masala", "ghee", "flour", "atta", "dal",
    "stuffed", "leaves", "zaatar", "jordan", "uae", "abu", "dhabi",
}


class LocalDynamicPDFExtractor:
    def __init__(self, digital_text_threshold: int = 50):
        """
        :param digital_text_threshold: Minimum character count per page to consider a PDF digital.
        """
        self.digital_text_threshold = digital_text_threshold
        self.ocr_engine = RapidOCR()

    def inspect_pdf(self, pdf_path: str) -> Dict[str, Any]:
        """Inspects PDF locally to classify whether it is digital vector or a scanned/image flyer."""
        doc = fitz.open(pdf_path)
        total_pages = len(doc)
        total_chars = 0
        image_count = 0

        for page in doc:
            text = page.get_text().strip()
            clean_text = re.sub(r"(?i)camscanner|scanned by", "", text).strip()
            total_chars += len(clean_text)
            image_count += len(page.get_images())

        doc.close()
        avg_chars = total_chars / total_pages if total_pages > 0 else 0
        is_scanned = avg_chars < self.digital_text_threshold

        return {
            "pdf_path": pdf_path,
            "filename": Path(pdf_path).name,
            "total_pages": total_pages,
            "total_chars": total_chars,
            "avg_chars_per_page": round(avg_chars, 2),
            "image_count": image_count,
            "is_scanned": is_scanned,
            "engine": "Local Neural OCR (RapidOCR)" if is_scanned else "Local Vector Parser (PyMuPDF)",
        }

    # ------------------------------------------------------------------
    # Price & Text Cleaning Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _detect_validity(text: str) -> str:
        for pat in VALIDITY_PATTERNS:
            m = pat.search(text)
            if m:
                return " ".join(m.group(0).split())[:50]
        return ""

    @staticmethod
    def _parse_price_info(text: str) -> Optional[Dict[str, Any]]:
        """
        Parses promotional and 'WAS' prices while ignoring weights/sizes/installments.
        Handles UAE Dirham symbol OCR artifacts ('D9.50', 'D599', '#17.90', 'Đ27.90'),
        'WAS36.99', 'From D799', '36.90-', and standalone decimals ('16.99').
        """
        clean = " ".join(text.strip().split())
        if not clean:
            return None

        lower = clean.lower()
        # Ignore installment / percentage / date / unit strings unless explicit currency
        if any(k in lower for k in (
            "tabby", "taby", "tobby", "kabby", "obby", "nbty",
            "emi", "emib", "emid", "emip", "gemi",
            "points", "pts", "alsoavailable", "also available", "%", "off"
        )):
            return None
        if re.search(r"kg|gm|gms|\bg\b|ltr|ml|pcs|gb|tb|inch|202\d", lower):
            if not re.search(r"(?:AED|DHS|SAR|USD|\$)", clean, re.IGNORECASE):
                return None

        # 1. Explicit WAS / Before price (e.g. 'WAS36.99', 'WAS 15.90', 'WAS.D229', 'WASD.299')
        m_was = re.fullmatch(
            r"(?:WAS|BEFORE|OLD)\s*[:\-.\s]*(?:AED|DHS|SAR|USD|\$|[DĐ#])?\s*[:\-.\s]*(\d{1,5}(?:[.,]\d{1,2})?)[-:*]?",
            clean,
            re.IGNORECASE,
        )
        if m_was:
            try:
                val = float(m_was.group(1).replace(",", "."))
                if 0.5 <= val <= 99999.0:
                    return {"val": val, "has_currency": True, "is_was": True}
            except ValueError:
                return None

        # 2. Explicit currency + number (e.g. 'AED 29', '25 AED', 'Dhs 19.50')
        m_curr = re.search(
            r"(?:AED|DHS|SAR|USD|\$)\s*(\d{1,5}(?:[.,]\d{1,2})?)|(\d{1,5}(?:[.,]\d{1,2})?)\s*(?:AED|DHS|SAR|USD)",
            clean,
            re.IGNORECASE,
        )
        if m_curr:
            num_raw = (m_curr.group(1) or m_curr.group(2)).replace(",", "")
            try:
                val = float(num_raw)
                if 0.5 <= val <= 99999.0:
                    return {"val": val, "has_currency": True, "is_was": False}
            except ValueError:
                return None

        # 3. New UAE Dirham symbol OCR artifacts ('D9.50', 'D599', 'From D799', '#17.90', 'Đ 27.90', 'D 46.90 perkea')
        m_dirham = re.fullmatch(
            r"(?:From\s+)?([DĐ#])\s*(\d{1,5}(?:[.,]\d{1,2})?)[-:*]?(?:\s+(?:per\s*\w+|er\s*\w+|perkg|perpc|perkea))?",
            clean,
            re.IGNORECASE,
        )
        if m_dirham:
            prefix = m_dirham.group(1)
            num_str = m_dirham.group(2).replace(",", "")
            try:
                val = float(num_str)
                has_dec = "." in num_str
                # Guard against tiny codes like 'D3' when integer-only
                if (has_dec and 0.5 <= val <= 99999.0) or (not has_dec and (prefix != "D" or val >= 5) and 1.0 <= val <= 99999.0):
                    return {"val": val, "has_currency": True, "is_was": False}
            except ValueError:
                return None

        # 4. Standalone decimal badge (e.g. '16.99', '36.90-', '1,299.00', 'From 9.95')
        cleaned_badge = re.sub(r"^(?:From\s+)|^[*•:\s]+|[*•!:\-\s]+$", "", clean, flags=re.IGNORECASE)
        if len(cleaned_badge) <= 12:
            m_dec = re.fullmatch(r"(\d{1,3}(?:,\d{3})*|\d{1,4})[.,](\d{1,2})", cleaned_badge)
            if m_dec:
                num_raw = f"{m_dec.group(1).replace(',', '')}.{m_dec.group(2)}"
                try:
                    val = float(num_raw)
                    if 0.5 <= val <= 99999.0:
                        return {"val": val, "has_currency": False, "is_was": False}
                except ValueError:
                    return None

        return None

    @staticmethod
    def _parse_price(text: str) -> Optional[float]:
        info = LocalDynamicPDFExtractor._parse_price_info(text)
        return info["val"] if info and not info["is_was"] else None

    @staticmethod
    def _merge_boxes_geom(a: Dict[str, Any], b: Dict[str, Any], text: str) -> Dict[str, Any]:
        x1 = min(a["x1"], b["x1"])
        y1 = min(a["y1"], b["y1"])
        x2 = max(a["x2"], b["x2"])
        y2 = max(a["y2"], b["y2"])
        return {
            "text": text,
            "x1": x1,
            "y1": y1,
            "x2": x2,
            "y2": y2,
            "cx": (x1 + x2) / 2.0,
            "cy": (y1 + y2) / 2.0,
            "w": x2 - x1,
            "h": y2 - y1,
            "score": max(a.get("score", 0.8), b.get("score", 0.8)),
        }

    def _merge_split_prices(
        self,
        raw_boxes: List[Dict[str, Any]],
        img_bytes: bytes,
        img_w: float,
        img_h: float,
    ) -> List[Dict[str, Any]]:
        """
        Merges split integer + decimal price badges (e.g. '12.' + '99', '#17' + '.90',
        '#27:' + '.90', '42:' + '.99'). For orphaned '.90' tails, runs a tiny high-contrast
        left-crop OCR pass to recover the missing integer prefix (e.g. '7' + '.90').
        """
        consumed = set()
        merged: List[Dict[str, Any]] = []
        pil_img: Optional[Image.Image] = None

        for idx, item in enumerate(raw_boxes):
            if idx in consumed:
                continue
            t = item["text"].strip()
            is_dot_tail = bool(re.fullmatch(r"(?:\.{1,2}|[a-zA-Z]\.)\d{2}[-:*]?", t))
            is_int_dot = bool(re.fullmatch(r"(?:From\s+)?(?:[DĐ#]|AED\s*)?\d{1,4}[.:]{1,2}", t, re.IGNORECASE))

            if is_dot_tail:
                # Normalize leading corrupted char/double-dot (e.g. 't.95' or '..95' -> '.95')
                clean_tail = "." + t.split(".", 1)[-1].rstrip("-:*")
                best_j = None
                best_d = float("inf")
                for j, cand in enumerate(raw_boxes):
                    if j == idx or j in consumed:
                        continue
                    ct = cand["text"].strip()
                    if not re.fullmatch(r"(?:From\s+)?(?:[DĐ#]|AED\s*)?\d{1,4}[.:]{0,2}", ct, re.IGNORECASE):
                        continue
                    dx = item["cx"] - cand["cx"]
                    dy = abs(item["cy"] - cand["cy"])
                    if -0.02 * img_w <= dx <= 0.14 * img_w and dy <= 0.05 * img_h:
                        d = math.hypot(dx, dy)
                        if d < best_d:
                            best_d = d
                            best_j = j

                if best_j is not None:
                    prefix = re.sub(r"[.:]+$", "", raw_boxes[best_j]["text"].strip())
                    # Leading '0' in 3-digit integer before decimal (e.g. '014' + 't.95') is a misread UAE Dirham symbol 'Đ'
                    if re.fullmatch(r"0\d{2}", prefix):
                        prefix = "D" + prefix[1:]
                    consumed.add(idx)
                    consumed.add(best_j)
                    merged.append(self._merge_boxes_geom(raw_boxes[best_j], item, f"{prefix}{clean_tail}"))
                    continue

                # Orphaned decimal tail (e.g. '.90' where the integer digit was missed by full-page OCR)
                if pil_img is None:
                    pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
                crop_x1 = max(0, int(item["x1"] - 0.10 * img_w))
                crop_y1 = max(0, int(item["y1"] - 0.008 * img_h))
                crop_x2 = max(crop_x1 + 1, int(item["x1"] + 6))
                crop_y2 = min(int(img_h), int(item["y2"] + 0.008 * img_h))
                if crop_x2 > crop_x1 + 10 and crop_y2 > crop_y1 + 10:
                    crop = pil_img.crop((crop_x1, crop_y1, crop_x2, crop_y2))
                    crop = ImageOps.expand(crop.resize((crop.width * 3, crop.height * 3)), border=20, fill=(255, 255, 255))
                    buf = io.BytesIO()
                    crop.save(buf, format="PNG")
                    sub_res, _ = self.ocr_engine(buf.getvalue())
                    recovered_digits = None
                    for _sbox, stxt, sscore in (sub_res or []):
                        st_clean = stxt.strip()
                        if st_clean.startswith(".") or float(sscore) < 0.55:
                            continue
                        m_rec = re.fullmatch(r"(?:[DĐ#B]\s*)?(\d{1,3})", st_clean)
                        if m_rec:
                            digits = m_rec.group(1)
                            if re.fullmatch(r"0\d{2}", digits):
                                digits = digits[1:]
                            recovered_digits = digits
                            break
                    if recovered_digits:
                        consumed.add(idx)
                        recovered_box = dict(item)
                        recovered_box["text"] = f"D{recovered_digits}{clean_tail}"
                        recovered_box["x1"] = float(crop_x1)
                        merged.append(recovered_box)
                        continue

            if is_int_dot:
                best_j = None
                best_d = float("inf")
                for j, cand in enumerate(raw_boxes):
                    if j == idx or j in consumed:
                        continue
                    ct = cand["text"].strip().rstrip("-:*")
                    if not re.fullmatch(r"\.{0,2}\d{2}", ct):
                        continue
                    dx = cand["cx"] - item["cx"]
                    dy = abs(cand["cy"] - item["cy"])
                    if -0.02 * img_w <= dx <= 0.14 * img_w and dy <= 0.05 * img_h:
                        d = math.hypot(dx, dy)
                        if d < best_d:
                            best_d = d
                            best_j = j
                if best_j is not None:
                    prefix = re.sub(r"[.:]+$", "", t)
                    tail = raw_boxes[best_j]["text"].strip().lstrip(".").rstrip("-:*")
                    consumed.add(idx)
                    consumed.add(best_j)
                    merged.append(self._merge_boxes_geom(item, raw_boxes[best_j], f"{prefix}.{tail}"))
                    continue

        for idx, item in enumerate(raw_boxes):
            if idx not in consumed:
                merged.append(item)
        return merged

    @staticmethod
    def _resolve_card_prices(
        price_items: List[Dict[str, Any]],
        non_price_boxes: List[Dict[str, Any]],
        img_w: float,
        img_h: float,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        1. Promotes unparsed 3-4 digit integers immediately below a WAS price (e.g. '4999' -> 49.99).
        2. Pairs stacked old/WAS price (top) + active promo price (bottom) so only the promo price remains.
        """
        used_non_price = set()
        for p in list(price_items):
            if not p["is_was"]:
                continue
            for idx, nb in enumerate(non_price_boxes):
                if idx in used_non_price:
                    continue
                t = nb["text"].strip()
                if re.fullmatch(r"\d{3,4}", t):
                    dx = abs(nb["cx"] - p["cx"])
                    dy = nb["cy"] - p["cy"]
                    if dx < 0.06 * img_w and 0 < dy < 0.06 * img_h:
                        int_val = int(t)
                        promo_val = float(int_val)
                        if promo_val > p["val"] * 5 and int_val >= 100:
                            promo_val = int_val / 100.0
                        if 0.5 <= promo_val <= p["val"]:
                            used_non_price.add(idx)
                            item_copy = dict(nb)
                            item_copy.update({"val": promo_val, "has_currency": False, "is_was": False, "raw": t})
                            price_items.append(item_copy)
                            break

        remaining_non_price = [b for i, b in enumerate(non_price_boxes) if i not in used_non_price]

        # Sort top-to-bottom to pair stacked old/promo prices
        sorted_prices = sorted(price_items, key=lambda x: (x["cy"], x["cx"]))
        drop_indices = set()

        for i, top_p in enumerate(sorted_prices):
            if i in drop_indices:
                continue
            best_j = None
            best_dy = float("inf")
            for j in range(i + 1, len(sorted_prices)):
                if j in drop_indices:
                    continue
                bot_p = sorted_prices[j]
                dy = bot_p["cy"] - top_p["cy"]
                if dy > 0.075 * img_h:
                    break
                dx = abs(bot_p["cx"] - top_p["cx"])
                if dy > 0.005 * img_h and dx < 0.075 * img_w:
                    is_valid_pair = (
                        top_p["is_was"]
                        or (
                            not bot_p["is_was"]
                            and bot_p["val"] <= top_p["val"]
                            and (bot_p["has_currency"] or not top_p["has_currency"] or bot_p["h"] >= top_p["h"] * 0.9)
                        )
                    )
                    if is_valid_pair and dy < best_dy:
                        best_dy = dy
                        best_j = j
            if best_j is not None:
                drop_indices.add(i)

        active_prices = [
            p for i, p in enumerate(sorted_prices)
            if i not in drop_indices and not p["is_was"]
        ]
        return active_prices, remaining_non_price

    ARABIC_OCR_GARBAGE_WORDS = {
        "jo", "jio", "jov", "jovr", "joro", "jorvo", "jy", "egio", "eguio", "egilo", "egito",
        "egitor", "cguio", "clles", "fvo", "pvo", "aul", "ggouy", "ugsuy", "jjeil",
        "aalisl", "sigd", "ubiin", "alnio", "uaail", "jgf", "igf", "lwf", "acgito",
        "jal", "juwl", "obl", "sloqudigi", "eubguoli", "px", "ix", "ae", "icfly",
        "pw", "onis", "jugl", "jinl", "elpuail", "aigpoa", "rilaloligo", "plie", "braud",
    }

    @classmethod
    def _is_garbled_token(cls, tok: str, score: float = 0.8) -> bool:
        """Detects single OCR-garbled Arabic or corrupted artifact tokens."""
        if tok in {"+", "&", "/", "-"}:
            return False
        # Bracket/asterisk/quote noise like '[*', 'I*', 'P*', "'Jo", "F'", "P*p29"
        if any(ch in tok for ch in ("[", "]", "{", "}", "~", "`")) or (tok.endswith("*") and len(tok) <= 3) or tok.startswith("*"):
            if not re.fullmatch(r"\*\d+.*", tok):
                return True
        if "*" in tok and re.search(r"[a-zA-Z]\*[a-zA-Z]", tok):
            return True
        t = tok.strip(".,;:!?()[]\"'*")
        if not t:
            return True
        tl = t.lower()
        if tl in SAFE_LOWERCASE_WORDS:
            return False
        if re.fullmatch(r"\d+(?:[./xX×]\d+)?(?:kg|gm|gms|g|ml|l|ltr|pcs|pc|pack|gb|tb|s)?(?:\s*[xX×]\s*\d+)?", tl):
            return False
        if tl in cls.ARABIC_OCR_GARBAGE_WORDS:
            return True

        # Garbled markers: mid-word '..', '//', '@', leading '+', trailing '!' or ')'
        if ".." in t or "//" in t or "@" in t or tok.startswith("+") or tok.endswith("!") or (")" in tok and "(" not in tok):
            return True
        # Mid-word '+' between non-unit letters (e.g. 'Aul+Jo', 'LEpu+sleips', 'obl+p')
        if "+" in t and not re.search(r"(?:ml|gm|kg|gb|tb|cream|oil|wash|mask|shampoo|conditioner|serum|day|night|buy|1\+1)", tl):
            return True
        # Internal dot in non-numeric, non-brand token (e.g. 'n.uwigii', 'ghol.giuall', 'Awr.o', 't.95', 'F.Jiiw')
        if "." in t and not re.search(r"\d", t):
            if re.search(r"^[a-zA-Z]{1,3}\.[a-zA-Z]{1,}$|[a-z]+\.[a-z]{3,}", t):
                if tl not in {"st.ives", "dr.beckmann"}:
                    return True
        if re.fullmatch(r"[a-zA-Z]{1,2}\.\d{2}", t):
            return True
        # Stray Dirham-like or corrupted letter+digit OCR artifacts such as 'D11.s', 'D29', "E'p2", 'P*p29'
        if re.fullmatch(r"[DĐ#]\d+(?:\.\w*)?", t, re.IGNORECASE):
            return True
        if "'" in t and re.search(r"\d", t):
            return True
        # Lowercase 'j' glued onto Capitalized Arabic-OCR gibberish (e.g. 'jRilaloligo')
        if score < 0.72 and re.fullmatch(r"j[A-Z][a-z]{4,}", t):
            return True
        # Mixed digits inside all-lowercase or low-confidence mixed words (e.g. '2jib', 'Glgilacga2o'), excluding specs/models
        if (t.islower() or score < 0.72) and re.search(r"(?:[a-z]\d+[a-z]|[a-z]{3,}\d+)", t) and not re.search(r"(?:kg|gm|gms|ml|gb|tb|ltr|pcs|pc|x\d|s\d|14i|90s|10/20|\d+s|\d+x|spf\d+|mpn\d+|se\d+)", tl):
            return True
        # Triple consecutive identical letters (e.g. 'Jslalllow', 'jjeil' / 'olooogc')
        if re.search(r"([a-z])\1\1", tl):
            return True
        # Arabic-to-Latin OCR letter/cluster patterns (case-insensitive)
        if len(tl) >= 3 and re.search(
            r"(?:ojb|pjo|rbc|ghj|jjo|oliul|igf|lwf|cgii|wwil|gilis|yligo|ojgiuo|robloh|hoblay|"
            r"gablull|dohall|afeste|glis|giio|jioln|uajw|jhiu|owg|uguj|jicj|jau|ubja|sgc|dlew|"
            r"ogol|ogal|clow|agyl|dgha|blh|eipe|clg|slg|jib|ugob|ugab|uu|jj|jl|lj|jw|jc|jh|jg|jb|jp|gj|uj|oj|dj|"
            r"iwl|cwl|lwl|iiw|giu|guol|aaig|uuig|uwig|oolg|giio|ubj|qaa|ghaa|egil|egul|acgl|sloq|jiwl|bobeleg|iyalu|sogas|aillg|lilol|ogha|riw|aigp|elpu|glgi)",
            tl,
        ):
            if tl not in {"adjust", "adjacent", "enjoy", "object", "juice", "major", "project", "original"}:
                return True
        # Implausible English token at lower OCR confidence (missing vowels, long consonant run, or all-lowercase non-safe word)
        if score < 0.76 and re.fullmatch(r"[a-zA-Z]{4,}", t):
            vowels = sum(1 for c in tl if c in "aeiouy")
            if vowels == 0 or re.search(r"[bcdfghjklmnpqrstvwxz]{5,}", tl):
                return True
        # All-lowercase words >= 4 chars at low OCR confidence (<0.72) not in SAFE_LOWERCASE_WORDS are typically Arabic OCR noise
        if score < 0.72 and re.fullmatch(r"[a-z]{4,}", t) and tl not in SAFE_LOWERCASE_WORDS:
            return True
        # Tiny all-lowercase non-whitelisted fragments (<=3 chars) like 'pl', 'jo', 'ua'
        if re.fullmatch(r"[a-z]{1,3}", t) and t not in SAFE_LOWERCASE_WORDS:
            return True
        return False

    @classmethod
    def _clean_ocr_text_box(cls, text: str, score: float) -> str:
        """
        Filters flyer chrome, dates, slogans, installment badges, and garbled Arabic OCR lines.
        Returns cleaned English text or '' if the box should be discarded.
        """
        clean = " ".join(text.strip().split())
        if len(clean) < 2:
            return ""
        lower = clean.lower()

        if lower in NOISE_EXACT or any(sub in lower for sub in SKIP_SUBSTRINGS):
            return ""
        if DATE_RANGE_RE.match(clean):
            return ""
        if re.fullmatch(r"[\W\d_]+", clean):
            return ""
        # Standalone clock times on watches (10:08) or page numbers
        if re.fullmatch(r"\d{1,2}[:.]\d{2}", clean):
            return ""
        # Price/WAS/Tabby/EMI OCR artifacts that must never become product names
        if re.match(r"^(?:WAS|BEFORE|OLD)[\s.\-:#DĐ]*\d+", clean, re.IGNORECASE):
            return ""
        if re.fullmatch(r"[a-zA-Z]{0,2}\.\d{2}[-:*]?", clean):
            return ""
        if re.search(r"\b(?:tabby|taby|tobby|kabby|obby|nbty)\s*[dĐ#bp]?\s*\d+", clean, re.IGNORECASE):
            return ""
        if re.fullmatch(r"G?EM[I1lP]\s*[DĐ#P]?\s*\d{1,4}[*°]?", clean, re.IGNORECASE):
            return ""

        tokens = clean.split()
        garbled_flags = [cls._is_garbled_token(tok, score) for tok in tokens]
        garbled_count = sum(garbled_flags)

        if garbled_count == len(tokens):
            return ""

        # Low-confidence boxes with high garbled ratio are Arabic OCR noise
        if score < 0.74 and (garbled_count / len(tokens)) >= 0.40:
            return ""

        # Low-confidence box whose only surviving tokens are tiny 1-2 char fragments (e.g. 'Jo F', 'Jo I: Clles', 'F Jo Pvo')
        if score < 0.74:
            meaningful_survivors = [
                tok for tok, is_bad in zip(tokens, garbled_flags)
                if not is_bad and len(re.sub(r"[^a-zA-Z0-9]", "", tok)) >= 3
            ]
            if not meaningful_survivors:
                return ""

        # Low-confidence box with any garbled token and no clean TitleCase/ALLCAPS word (>=3 chars) is Arabic OCR noise
        if score < 0.70 and garbled_count >= 1:
            has_clean_cap = any(
                not is_bad and re.fullmatch(r"[A-Z][a-zA-Z0-9&'-]{2,}", tok.strip(".,;:"))
                for tok, is_bad in zip(tokens, garbled_flags)
            )
            if not has_clean_cap:
                return ""

        kept_tokens = [tok for tok, is_bad in zip(tokens, garbled_flags) if not is_bad]
        # Strip stray leading/trailing 1-char or punctuation fragments left behind by Arabic-OCR stripping
        while kept_tokens and (len(re.sub(r"[^a-zA-Z0-9]", "", kept_tokens[0])) <= 1 and kept_tokens[0] not in {"&", "+"}):
            kept_tokens.pop(0)
        while kept_tokens and (len(re.sub(r"[^a-zA-Z0-9]", "", kept_tokens[-1])) <= 1 and kept_tokens[-1] not in {"&", "+"}):
            kept_tokens.pop()

        result = " ".join(kept_tokens).strip(" -|,.")
        if len(result) < 2 or re.fullmatch(r"[\W\d_]+", result):
            return ""
        if result.lower() in NOISE_EXACT:
            return ""
        return result

    @staticmethod
    def _normalize_product_title(title: str) -> str:
        """Restores missing spaces in tight OCR text while keeping units/specs intact."""
        t = " ".join(title.split())
        # Fix common OCR 'O'/'o' digit slips inside unit quantities (e.g. '5Oml' -> '50ml', '1oogm' -> '100gm', '17Ogmx3' -> '170gmx3')
        t = re.sub(
            r"(?<![0-9])(\d[0-9Oo]{1,2})\s*(?:O)?\s*(kg|gm|gms|g|ml|ltr|l)(?=\b|[xX*×])",
            lambda m: m.group(1).replace("O", "0").replace("o", "0") + m.group(2),
            t,
            flags=re.IGNORECASE,
        )
        # Insert space before units or digits glued onto words (e.g. 'Cream500ml' -> 'Cream 500ml', 'Choc42gmx10' -> 'Choc 42gmx10')
        t = re.sub(r"([A-Za-z])(\d+(?:[./xX×]\d+)?\s*(?:kg|gm|gms|g|ml|ltr|l|pcs|pc|pack|gb|tb|inch)(?:\s*[xX*×]\s*\d+)?)", r"\1 \2", t, flags=re.IGNORECASE)
        t = re.sub(r"([A-Za-z])(\d+(?:\.\d+)?(?:kg|gm|gms|ml|ltr|pcs|pc)[xX*×]\d+)", r"\1 \2", t, flags=re.IGNORECASE)
        # Normalize compact unit+multiplier like '42gmx10' -> '42gm x 10'
        t = re.sub(r"(\d+(?:\.\d+)?)\s*(kg|gm|gms|g|ml|ltr|l|pcs|pc|pack|gb|tb|inch)\s*[xX*×]\s*(\d+)", r"\1\2 x \3", t, flags=re.IGNORECASE)
        # Insert space after unit+multiplier glued onto trailing words (e.g. '300mlx2Assorted' -> '300mlx2 Assorted', '270mlperpc' -> '270ml per pc')
        t = re.sub(r"(\d+(?:\.\d+)?\s*(?:kg|gm|gms|g|ml|ltr|l|pcs|pc|pack)(?:\s*[xX*×]\s*\d+)?)(Assorted|per\s*pc|per\s*kg|per\s*pack)\b", r"\1 \2", t, flags=re.IGNORECASE)
        t = re.sub(r"\bper(pc|kg|pack|box)\b", r"per \1", t, flags=re.IGNORECASE)
        # Insert space between lowercase and Uppercase ('BlackTigerPrawns' -> 'Black Tiger Prawns')
        t = re.sub(r"([a-z])([A-Z])", r"\1 \2", t)
        # Insert space between ALLCAPS brand glued to TitleCase ('HUAWEIWATCH' -> 'HUAWEI WATCH', 'HUAWEIFree' -> 'HUAWEI Free')
        t = re.sub(r"([A-Z]{3,})([A-Z][a-z])", r"\1 \2", t)
        # Fix common OCR letter-digit slips in units ('500mi' -> '500ml')
        t = re.sub(r"\b(\d+)\s*mi\b", r"\1ml", t)
        # Tidy slashes
        t = re.sub(r"\s*/\s*", " / ", t)
        return " ".join(t.split()).strip()

    @staticmethod
    def _group_text_blocks(text_items: List[Dict[str, Any]], img_w: float, img_h: float) -> List[Dict[str, Any]]:
        """
        Groups adjacent multi-line text boxes belonging to the same product description
        into unified blocks so 2-4 line product titles stay intact.
        """
        if not text_items:
            return []

        ordered = sorted(text_items, key=lambda b: (b["y1"], b["x1"]))
        blocks: List[Dict[str, Any]] = []

        for item in ordered:
            best_block = None
            best_gap = float("inf")

            for blk in blocks:
                last = blk["lines"][-1]
                # Horizontal alignment: either boxes overlap in X or their centers are close
                x_overlap = min(blk["x2"], item["x2"]) - max(blk["x1"], item["x1"])
                center_dx = abs(blk["cx"] - item["cx"])
                left_dx = abs(blk["x1"] - item["x1"])
                if x_overlap < -0.025 * img_w and center_dx > 0.075 * img_w and left_dx > 0.075 * img_w:
                    continue

                dy = item["y1"] - last["y2"]
                max_line_h = max(last["h"], item["h"], 14.0)
                min_line_h = min(last["h"], item["h"])
                # Avoid merging a small caption line with a huge product-photo logo far below/above it
                if item["h"] > 2.2 * last["h"] and dy > 0.015 * img_h:
                    continue
                if -0.4 * max_line_h <= dy <= max(1.8 * min_line_h, 0.022 * img_h):
                    if dy < best_gap:
                        best_gap = dy
                        best_block = blk

            if best_block is not None:
                best_block["lines"].append(item)
                best_block["x1"] = min(best_block["x1"], item["x1"])
                best_block["y1"] = min(best_block["y1"], item["y1"])
                best_block["x2"] = max(best_block["x2"], item["x2"])
                best_block["y2"] = max(best_block["y2"], item["y2"])
                best_block["cx"] = (best_block["x1"] + best_block["x2"]) / 2.0
                best_block["cy"] = (best_block["y1"] + best_block["y2"]) / 2.0
            else:
                blocks.append({
                    "lines": [item],
                    "x1": item["x1"],
                    "y1": item["y1"],
                    "x2": item["x2"],
                    "y2": item["y2"],
                    "cx": item["cx"],
                    "cy": item["cy"],
                })

        for blk in blocks:
            blk["lines"].sort(key=lambda l: (round(l["cy"] / 12.0), l["x1"]))
            blk["text"] = " ".join(l["text"] for l in blk["lines"]).strip()
        return blocks

    @staticmethod
    def _box_distance(a: Dict[str, Any], b: Dict[str, Any]) -> float:
        dx = max(0.0, max(a["x1"] - b["x2"], b["x1"] - a["x2"]))
        dy = max(0.0, max(a["y1"] - b["y2"], b["y1"] - a["y2"]))
        return math.hypot(dx, dy)

    # ------------------------------------------------------------------
    # 1. LOCAL DIGITAL PDF PARSER
    # ------------------------------------------------------------------
    def extract_digital_pdf(
        self,
        pdf_path: str,
        promo_validity: str = "",
        currency: str = "AED",
    ) -> List[Dict[str, Any]]:
        """Parses digital vector text, tables, and product attributes locally."""
        doc = fitz.open(pdf_path)
        records: List[Dict[str, Any]] = []
        filename = Path(pdf_path).name

        price_pattern = re.compile(
            r"(?:AED|Dhs|USD|\$|SAR)?\s*(\d{1,5}(?:[.,]\d{2}))(?:\s*(?:AED|Dhs|USD|\$|SAR))?",
            re.IGNORECASE,
        )

        detected_validity = promo_validity
        for page_idx, page in enumerate(doc, start=1):
            full_text = page.get_text()
            if not detected_validity:
                detected_validity = self._detect_validity(full_text)

            for b in page.get_text("blocks"):
                block_text = b[4].strip()
                if not block_text:
                    continue

                for line in block_text.split("\n"):
                    line = line.strip()
                    m = price_pattern.search(line)
                    if not m:
                        continue
                    raw_price = m.group(1).replace(",", ".")
                    try:
                        price_val = float(raw_price)
                    except ValueError:
                        continue

                    unit_val = ""
                    u = UNIT_PATTERN.search(line)
                    if u:
                        unit_val = u.group(1)

                    cleaned_title = price_pattern.sub("", line).strip()
                    cleaned_title = re.sub(r"^[-*•\s]+", "", cleaned_title)

                    if len(cleaned_title) >= 3 and not cleaned_title.isdigit():
                        records.append({
                            "Source File": filename,
                            "Page": page_idx,
                            "Product Name": cleaned_title,
                            "Pack Size / Unit": unit_val,
                            "Price": price_val,
                            "Currency": currency,
                            "Promo Validity": detected_validity,
                            "Extraction Method": "PyMuPDF Local Digital Parser",
                        })

        doc.close()
        return records

    # ------------------------------------------------------------------
    # 2. LOCAL OCR FLYER PARSER (For image flyers & camera scans)
    # ------------------------------------------------------------------
    def extract_scanned_pdf(
        self,
        pdf_path: str,
        promo_validity: str = "",
        currency: str = "AED",
    ) -> List[Dict[str, Any]]:
        """
        Parses camera-scanned and image flyers using local RapidOCR.
        Groups multi-line product titles into blocks, separates old/promo prices,
        filters Arabic-OCR & chrome noise, and pairs each active price to its product block.
        """
        doc = fitz.open(pdf_path)
        records: List[Dict[str, Any]] = []
        filename = Path(pdf_path).name
        detected_validity = promo_validity

        for page_idx, page in enumerate(doc, start=1):
            rect = page.rect
            max_dim = max(rect.width, rect.height, 1.0)
            scale = min(max(2000.0 / max_dim, 1.0), 2.5)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
            img_bytes = pix.tobytes("png")
            img_w, img_h = float(pix.width), float(pix.height)
            diag = math.hypot(img_w, img_h)

            ocr_results, _ = self.ocr_engine(img_bytes)
            if not ocr_results:
                continue

            if not detected_validity:
                all_ocr_text = " ".join(t.strip() for _, t, _ in ocr_results if t)
                detected_validity = self._detect_validity(all_ocr_text)

            raw_boxes: List[Dict[str, Any]] = []
            for box, text, score in ocr_results:
                text_clean = (text or "").strip()
                if len(text_clean) < 2:
                    continue
                xs = [float(p[0]) for p in box]
                ys = [float(p[1]) for p in box]
                x1, x2 = min(xs), max(xs)
                y1, y2 = min(ys), max(ys)
                raw_boxes.append({
                    "text": text_clean,
                    "x1": x1,
                    "y1": y1,
                    "x2": x2,
                    "y2": y2,
                    "cx": (x1 + x2) / 2.0,
                    "cy": (y1 + y2) / 2.0,
                    "w": x2 - x1,
                    "h": y2 - y1,
                    "score": float(score),
                })

            merged_boxes = self._merge_split_prices(raw_boxes, img_bytes, img_w, img_h)

            price_items: List[Dict[str, Any]] = []
            non_price_boxes: List[Dict[str, Any]] = []

            for item in merged_boxes:
                p_info = self._parse_price_info(item["text"])
                if p_info is not None:
                    p_entry = dict(item)
                    p_entry.update(p_info)
                    p_entry["raw"] = item["text"]
                    price_items.append(p_entry)
                else:
                    non_price_boxes.append(item)

            active_prices, remaining_boxes = self._resolve_card_prices(
                price_items, non_price_boxes, img_w, img_h
            )

            text_items: List[Dict[str, Any]] = []
            for item in remaining_boxes:
                cleaned = self._clean_ocr_text_box(item["text"], item.get("score", 0.8))
                if cleaned:
                    clean_item = dict(item)
                    clean_item["text"] = cleaned
                    text_items.append(clean_item)

            text_blocks = self._group_text_blocks(text_items, img_w, img_h)

            max_dist = diag * 0.14
            used_blocks = set()

            for p in active_prices:
                candidates = []
                for idx, blk in enumerate(text_blocks):
                    if idx in used_blocks:
                        continue
                    dist = self._box_distance(p, blk)
                    if dist < max_dist:
                        # Favor blocks above the price or directly beside it on the same row
                        dy = blk["cy"] - p["cy"]
                        same_row_right = abs(dy) <= 0.06 * img_h and blk["cx"] > p["cx"]
                        above = dy <= 0.02 * img_h
                        weight = 0.80 if (same_row_right or above) else 1.05
                        # Penalize matching a lone 'per kg'/'per pc' unit block over a real title block
                        if re.fullmatch(r"per\s*(?:kg|pc|pack|box)", blk["text"], re.IGNORECASE):
                            weight *= 1.6
                        candidates.append((dist * weight, idx))

                if not candidates:
                    continue

                candidates.sort(key=lambda x: x[0])
                best_idx = candidates[0][1]
                used_blocks.add(best_idx)
                matched_blk = text_blocks[best_idx]

                # Attach an immediately adjacent trailing unit/spec block (e.g. 'per kg' or '8GB | 256GB') if ungrouped
                extra_parts = []
                prefix_parts = []

                # If matched block is just a spec/unit/variant line (e.g. '8GB | 256GB', 'per kg', '700g', '250MLX2'), look above it for the main title
                norm_blk = matched_blk["text"].strip()
                is_spec_only = bool(
                    re.fullmatch(
                        r"(?:[\d/+*.\s]+(?:GB|TB|MB|4G|5G)(?:\s*[*+]+\s*\d+(?:GB|TB|MB))?|Wi\s*Fi|PaperMatt.*|per\s*(?:kg|pc|pack|box)|"
                        r"\*?\d+\+\d+\s*GB\s*Extended\s*Ram|"
                        r"\d+(?:\.\d+)?\s*(?:kg|gm|gms|g|ml|ltr|l|pcs|pc|pack)(?:\s*[xX*×+]\s*\d+(?:\.\d+)?\s*(?:kg|gm|gms|g|ml|ltr|l|pcs|pc|s)?)*|"
                        r"Assorted\s*(?:per\s*pc)?)"
                        r"(?:\s*[|/+*\s]+\s*(?:[\d/+*.\s]+(?:GB|TB|MB|4G|5G)|\*?\d+\+\d+\s*GB\s*Extended\s*Ram|\"?Selected\s*stores\s*only|[\w\s*+]+))*",
                        norm_blk,
                        re.IGNORECASE,
                    )
                )
                if is_spec_only:
                    best_title_idx = None
                    best_title_dy = float("inf")
                    for idx, blk in enumerate(text_blocks):
                        if idx in used_blocks:
                            continue
                        dy_up = matched_blk["y1"] - blk["y2"]
                        if 0 <= dy_up <= 0.16 * img_h and abs(blk["cx"] - matched_blk["cx"]) <= 0.20 * img_w:
                            if not re.fullmatch(r"(?:[\d/+*.\s]+(?:GB|TB|MB|4G|5G)|Wi\s*Fi|\*?\d+\+\d+\s*GB\s*Extended\s*Ram).*", blk["text"], re.IGNORECASE):
                                if dy_up < best_title_dy:
                                    best_title_dy = dy_up
                                    best_title_idx = idx
                    if best_title_idx is not None:
                        prefix_parts.append(text_blocks[best_title_idx]["text"])
                        used_blocks.add(best_title_idx)
                    elif re.fullmatch(r"[\d\s/+*.\"']+?(?:kg|gm|gms|g|ml|ltr|l|pcs|pc|gb|tb|mb|4g|5g|extended|ram|selected|stores|only|assorted|per|pc|\s)+", norm_blk, re.IGNORECASE):
                        continue

                for idx, blk in enumerate(text_blocks):
                    if idx in used_blocks:
                        continue
                    if len(blk["text"]) <= 22 and (
                        UNIT_PATTERN.search(blk["text"]) or re.fullmatch(r"\(.*\)", blk["text"])
                    ):
                        gap_y = blk["y1"] - matched_blk["y2"]
                        overlap_x = min(blk["x2"], matched_blk["x2"]) - max(blk["x1"], matched_blk["x1"])
                        if 0 <= gap_y <= 0.03 * img_h and overlap_x > -0.02 * img_w:
                            extra_parts.append(blk["text"])
                            used_blocks.add(idx)

                raw_title = " ".join(prefix_parts + [matched_blk["text"]] + extra_parts)
                product_title = self._normalize_product_title(raw_title)
                if len(product_title) < 3:
                    continue

                unit_val = ""
                u_match = UNIT_PATTERN.search(product_title)
                if u_match:
                    unit_val = u_match.group(1)

                records.append({
                    "Source File": filename,
                    "Page": page_idx,
                    "Product Name": product_title,
                    "Pack Size / Unit": unit_val,
                    "Price": p["val"],
                    "Currency": currency,
                    "Promo Validity": detected_validity,
                    "Extraction Method": "Local RapidOCR Neural Engine",
                })

        doc.close()
        return records

    # ------------------------------------------------------------------
    # 3. UNIFIED DYNAMIC ENTRY POINT
    # ------------------------------------------------------------------
    def process_file(
        self,
        pdf_path: str,
        store_name: Optional[str] = None,
        promo_validity: Optional[str] = None,
        currency: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Automatically routes to the best 100% local parser and applies sidecar metadata if present."""
        pdf_file = Path(pdf_path)
        meta: Dict[str, Any] = {}
        meta_path = pdf_file.with_suffix(".meta.json")
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}

        resolved_store = store_name or meta.get("store_name") or "BIG mart"
        resolved_validity = promo_validity if promo_validity is not None else meta.get("promo_validity", "")
        resolved_currency = currency or meta.get("currency") or "AED"
        resolved_url = meta.get("source_url", "")

        info = self.inspect_pdf(pdf_path)
        print(f"\n[*] Inspecting '{info['filename']}' ({resolved_store}):")
        print(f"    - Type: {'Scanned / Image Flyer' if info['is_scanned'] else 'Digital Vector PDF'}")
        print(f"    - Pages: {info['total_pages']} | Digital characters found: {info['total_chars']}")
        print(f"    - Engine: {info['engine']} (100% Local, No API Key)")

        if info["is_scanned"]:
            records = self.extract_scanned_pdf(
                pdf_path,
                promo_validity=resolved_validity,
                currency=resolved_currency,
            )
        else:
            records = self.extract_digital_pdf(
                pdf_path,
                promo_validity=resolved_validity,
                currency=resolved_currency,
            )

        base_url = re.sub(r"/\d+(?:/\d+)?$", "", resolved_url.rstrip("/")) if resolved_url else ""
        total_pages = int(meta.get("pages") or info.get("total_pages") or 0)
        is_clicflyer_flyer = "clicflyer.com" in base_url.lower() and "/flyers/" in base_url.lower()

        for r in records:
            r["Source Site"] = resolved_store
            if is_clicflyer_flyer and total_pages > 0 and r.get("Page"):
                r["Source Link"] = f"{base_url}/{int(r['Page'])}/{total_pages}"
            else:
                r["Source Link"] = resolved_url

        print(f"[+] Extracted {len(records)} product records locally.")
        return records
