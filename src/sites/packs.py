"""Find pack size / weight for OCR rows that came out without one.

Why rows miss it: on a flyer the weight is usually printed on its own little line
("1kg", "40g", "Per Pack", "Roasted1kg") somewhere around the product name and price.
The shared engine only looks at the 3 OCR lines before/after the price *in OCR order*,
which is often not the lines that are physically close, so most packs are lost.

What this does, per flyer page, for rows that still have no pack:
  1. Find where the row sits on the page: its name line(s) and its price line.
  2. Collect every line on the page that looks like a pack ("500g", "2x1.5L", "Per Pc").
  3. Give each pack line to the row it is physically closest to (so one product
     never steals its neighbour's weight), within a small box around the row.

It wraps ``scraper.records_from_ocr`` on the scraper object only; src/web_scraper.py
itself is not changed.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from src.sites import names
from src.sites.clean import _fix_ocr_digits, extract_pack, split_glued, tidy_pack

PACK_COL = "Pack Size / Unit"

_PER = re.compile(
    r"(?i)(?<![a-z])per\W{0,2}(pack|pkt|pcs|pc|pe|piece|kg|kilo|set|box|bag|bunch|tray|dozen|roll|bottle|ltr)(?![a-z])"
)
_STORAGE = re.compile(r"(?:\d+\+)?(?:16|32|64|128|256|512|1024)G", re.I)
_PER_NAMES = {"pe": "Pc", "pcs": "Pc", "kilo": "Kg", "pkt": "Pack"}


def _words(text: str) -> List[str]:
    return [w for w in re.findall(r"[a-z]{3,}", text.lower())]


def pack_from_line(text: str) -> str:
    """The pack written on one OCR line, or ''."""
    raw = " ".join(str(text or "").split())
    if not raw or len(raw) > 40:  # long lines are descriptions, not a weight label
        return ""
    per = _PER.search(raw.replace(".", " "))
    _, pack = extract_pack(split_glued(_fix_ocr_digits(raw)))
    if pack and _STORAGE.fullmatch(pack.replace(" ", "")):
        pack = ""  # "256G", "8+256G": phone / laptop storage, not a weight
    if pack:
        return tidy_pack(pack)
    if per:
        unit = per.group(1).lower()
        return f"Per {_PER_NAMES.get(unit, unit.capitalize())}"
    return ""


def _point(line: Dict[str, Any]) -> Tuple[float, float]:
    return float(line.get("x", 0.0) or 0.0), float(line.get("y", 0.0) or 0.0)


def _row_points(row: Dict[str, Any], lines: List[Dict[str, Any]], is_price_line) -> List[Tuple[float, float]]:
    """Where the row's name and price are on the page."""
    points: List[Tuple[float, float]] = []
    name_words = set(_words(row.get("Product Name", "")))
    if name_words:
        best, best_score = None, 0.0
        for line in lines:
            letters = re.sub(r"[^a-z]", "", str(line.get("text", "")).lower())
            if len(letters) < 3:
                continue
            hits = sum(len(w) for w in name_words if w in letters)
            score = hits / max(len(letters), 1) ** 0.5
            if score > best_score:
                best, best_score = line, score
        if best is not None:
            points.append(_point(best))
    try:
        price = float(row.get("Price"))
    except (TypeError, ValueError):
        price = None
    if price is not None:
        target = f"{price:.2f}"
        hits = [l for l in lines if is_price_line(str(l.get("text", ""))) and target in
                re.sub(r"[^\d.]", "", str(l.get("text", "")).replace(":", ".").replace(",", "."))]
        if hits:
            if points:
                ax, ay = points[0]
                hits.sort(key=lambda l: math.dist(_point(l), (ax, ay)))
            points.append(_point(hits[0]))
    return points


def fill_packs(rows: List[Dict[str, Any]], lines: List[Dict[str, Any]], is_price_line) -> int:
    """Fill PACK_COL for rows on one page that have none. Returns how many were filled."""
    if not rows or not lines:
        return 0
    xs = [_point(l)[0] for l in lines]
    ys = [_point(l)[1] for l in lines]
    width = max(max(xs) - min(xs), 1.0)
    height = max(max(ys) - min(ys), 1.0)
    max_dx, max_dy = max(0.22 * width, 120.0), max(0.09 * height, 90.0)

    anchors = [_row_points(r, lines, is_price_line) for r in rows]
    candidates = []
    for line in lines:
        text = str(line.get("text", ""))
        if is_price_line(text):
            continue
        pack = pack_from_line(text)
        if pack:
            candidates.append((_point(line), pack))

    def distance(points, p) -> float:
        best = math.inf
        for ax, ay in points:
            dx, dy = abs(p[0] - ax), abs(p[1] - ay)
            if dx <= max_dx and dy <= max_dy:
                best = min(best, math.hypot(dx, dy * 1.5))
        return best

    best_for_row: Dict[int, Tuple[float, str]] = {}
    for point, pack in candidates:
        dists = [distance(a, point) for a in anchors]
        owner = min(range(len(rows)), key=lambda i: dists[i])
        if dists[owner] == math.inf:
            continue
        if owner not in best_for_row or dists[owner] < best_for_row[owner][0]:
            best_for_row[owner] = (dists[owner], pack)

    filled = 0
    for i, row in enumerate(rows):
        if str(row.get(PACK_COL) or "").strip():
            continue
        if i in best_for_row:
            row[PACK_COL] = best_for_row[i][1]
            filled += 1
    return filled


def install(scraper: Any, stats: Optional[Dict[str, Any]] = None) -> None:
    """Make this scraper object fill missing packs on every OCR page."""
    if getattr(scraper, "_packs_installed", False) or not hasattr(scraper, "records_from_ocr"):
        return
    original = scraper.records_from_ocr
    is_price_line = scraper._is_price_line

    def records_with_packs(lines, *args, **kwargs):
        rows = original(lines, *args, **kwargs)
        completed = names.complete_names(rows, lines or [], is_price_line)
        filled = fill_packs(rows, lines or [], is_price_line)
        target = kwargs.get("stats") if kwargs.get("stats") is not None else stats
        if target is not None:
            if completed:
                target["names_completed_from_nearby_lines"] = (
                    target.get("names_completed_from_nearby_lines", 0) + completed)
            if filled:
                target["packs_from_nearby_lines"] = target.get("packs_from_nearby_lines", 0) + filled
        return rows

    scraper.records_from_ocr = records_with_packs
    scraper._packs_installed = True
