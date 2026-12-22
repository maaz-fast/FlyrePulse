"""Complete product names that OCR cut down to just the brand.

Why: flyers print the brand big ("Barilla", "Comfort", "HARDWOOD") and the real name small,
on its own line just below or beside it ("Almarai Premium Labneh Full Fat 700gm",
"CHARCOAL"). The shared engine often keeps only the big line, the cleaner then drops the
row as "incomplete name (one word)" and a real offer is lost.

What this does, per flyer page, for rows whose name has one real word:
  1. Find the row's name line on the page.
  2. Look for a full description line close by (3+ words) and use it as the name
     (lines that repeat the brand win).
  3. If there is none, join the short lines stacked right under the brand
     ("HARDWOOD" + "CHARCOAL" -> "HARDWOOD CHARCOAL").
  A line is only given to the row it is physically closest to, so a neighbour's
  description is never borrowed.

Runs on the scraper object (see ``install`` in src/sites/packs.py); src/web_scraper.py is
not changed.
"""

from __future__ import annotations

import difflib
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from src.sites.clean import _arabic_noise, split_glued

NAME_COL = "Product Name"


def _point(line: Dict[str, Any]) -> Tuple[float, float]:
    return float(line.get("x", 0.0) or 0.0), float(line.get("y", 0.0) or 0.0)


def _real_words(text: str) -> List[str]:
    return re.findall(r"[A-Za-z][A-Za-z']{2,}", text)


def needs_more(name: str) -> bool:
    return len(_real_words(name)) <= 1


def _is_description(text: str) -> bool:
    words = _real_words(split_glued(text))
    if len(words) < 3 or len(text) > 90:
        return False
    if sum(_arabic_noise(w) for w in words) * 3 >= len(words):
        return False
    letters = sum(ch.isalpha() for ch in text)
    return letters >= 0.6 * len(text.replace(" ", ""))


def _is_word_line(text: str) -> bool:
    """A short stacked line such as 'CHARCOAL' or 'dress' (no price, no pack, no noise)."""
    words = _real_words(text)
    if not words or len(words) > 3 or re.search(r"\d", text):
        return False
    return not any(_arabic_noise(w) for w in words)


def _same_word(a: str, b: str) -> bool:
    a, b = a.lower(), b.lower()
    return a == b or (len(a) >= 4 and len(b) >= 4 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.75)


def _anchor(name: str, lines: List[Dict[str, Any]]) -> Optional[int]:
    """Index of the line the row's name came from."""
    target = re.sub(r"[^a-z]", "", name.lower())
    if not target:
        return None
    best, best_score = None, 0.0
    for i, line in enumerate(lines):
        text = re.sub(r"[^a-z]", "", str(line.get("text", "")).lower())
        if not text:
            continue
        score = difflib.SequenceMatcher(None, target, text).ratio()
        if score > best_score:
            best, best_score = i, score
    return best if best_score >= 0.6 else None


def complete_names(rows: List[Dict[str, Any]], lines: List[Dict[str, Any]], is_price_line) -> int:
    """Extend one-word names on one page. Returns how many rows were extended."""
    if not rows or not lines:
        return 0
    xs = [_point(l)[0] for l in lines]
    ys = [_point(l)[1] for l in lines]
    width = max(max(xs) - min(xs), 1.0)
    height = max(max(ys) - min(ys), 1.0)
    box_dx, box_dy = max(0.2 * width, 150.0), max(0.08 * height, 110.0)

    anchors = [_anchor(str(r.get(NAME_COL, "")), lines) for r in rows]
    anchor_points = [_point(lines[a]) for a in anchors if a is not None]
    taken = {a for a in anchors if a is not None}

    def closest_to(i_anchor: int, point: Tuple[float, float]) -> bool:
        mine = math.dist(_point(lines[i_anchor]), point)
        return all(mine <= math.dist(p, point) + 1e-6 for p in anchor_points)

    extended = 0
    for row, a in zip(rows, anchors):
        name = str(row.get(NAME_COL, "")).strip()
        if a is None or not needs_more(name):
            continue
        ax, ay = _point(lines[a])
        brand = (_real_words(name) or [name])[0]

        # 1. a full description line close by
        best, best_key = None, None
        for j, line in enumerate(lines):
            if j in taken:
                continue
            text = " ".join(str(line.get("text", "")).split())
            if is_price_line(text) or not _is_description(text):
                continue
            x, y = _point(line)
            dy = y - ay
            if abs(x - ax) > box_dx or not (-0.4 * box_dy <= dy <= box_dy):
                continue
            if not closest_to(a, (x, y)):
                continue
            has_brand = any(_same_word(brand, w) for w in _real_words(text))
            key = (0 if has_brand else 1, math.hypot(x - ax, dy * 1.5))
            if best_key is None or key < best_key:
                best, best_key = j, key
        if best is not None:
            text = " ".join(str(lines[best].get("text", "")).split())
            # The small line is the full name; the big brand line is often misread
            # ("Pabnei" for "Labneh") or a label ("PerPack"), so it is not glued in front.
            row[NAME_COL] = text
            taken.add(best)
            extended += 1
            continue

        # 2. short lines stacked right under the brand
        stack, last_y = [], ay
        below = sorted(
            (j for j in range(len(lines)) if j not in taken and _point(lines[j])[1] > ay),
            key=lambda j: _point(lines[j])[1],
        )
        for j in below:
            x, y = _point(lines[j])
            if y - last_y > 30 or abs(x - ax) > 80:
                if y - last_y > 30:
                    break
                continue
            text = " ".join(str(lines[j].get("text", "")).split())
            if is_price_line(text) or not _is_word_line(text):
                break
            stack.append(j)
            last_y = y
            if len(stack) == 2:
                break
        if stack:
            row[NAME_COL] = " ".join([name] + [" ".join(str(lines[j]["text"]).split()) for j in stack])
            taken.update(stack)
            extended += 1
    return extended
