#!/usr/bin/env python3
"""Extract schematic PDF text, IC pin tables, DNP flags and high-DPI PNG crops (requires PyMuPDF)."""
from __future__ import annotations

import argparse
import collections
import math
import os
import re
import sys
import tempfile
from pathlib import Path

try:
    import pymupdf as fitz  # type: ignore
except ImportError:
    try:
        import fitz  # type: ignore
    except ImportError:
        sys.stderr.write(
            "extract_pdf.py: PyMuPDF (pymupdf) is not installed. "
            "Install it with `pip install pymupdf` (or `python -m pip install pymupdf`).\n"
        )
        sys.exit(2)


REFDES_RE = re.compile(r"^(U|IC|R|RN|RP|C|L|FB|D|CR|Q|M|Y|X|J|P|CN|TP|SW|S|F|T)\d+[A-Z]?$")
IC_REF_RE = re.compile(r"^(U|IC)\d+[A-Z]?$")
PASSIVE_REF_RE = re.compile(r"^(R|RN|RP|C|L|FB|D|CR|Q|Y|X|F)\d+[A-Z]?$")
PIN_NO_RE = re.compile(r"^(?:\d{1,3}|[A-HJ-NP-Z]{1,2}\d{1,2}|EP|PAD|THERMAL)$")


def _is_pin_no(txt: str) -> bool:
    """True for pin numbers (1..999, BGA A1..AA12, EP/PAD), never component designators like TP1/C2/R5."""
    if not PIN_NO_RE.match(txt):
        return False
    if txt.isdigit() or txt in ("EP", "PAD", "THERMAL"):
        return True
    if REFDES_RE.match(txt):
        return False
    return True
DNP_RE = re.compile(
    r"^(?:dnp|dni|dnf|dnm|nc|n\.?p\.?|no[_ -]?stuff|no[_ -]?pop|not[_ -]?fitted|do[_ -]?not[_ -]?(?:populate|place|fit|stuff|install))$",
    re.I,
)
VALUE_RE = re.compile(
    r"^(?:\d+(?:\.\d+)?\s*(?:[pnuµmkMG]?[FHΩR]|[kM]?ohm|[kM]?Hz|V|mV|A|mA|%)|"
    r"\d+[kKmMrR]\d*|\d+uF|\d+nF|\d+pF|0R|0\s*ohm|1%|5%|0\.1%|X7R|X5R|C0G|NP0)$",
    re.I,
)
TI_PART_RE = re.compile(
    r"^(?:MSPM\d[A-Z0-9-]+|MSP430[A-Z0-9-]+|TMS\d{3}[A-Z0-9-]+|"
    r"TPS\d[A-Z0-9-]+|TLV\d[A-Z0-9-]+|TL\d{3,4}[A-Z0-9-]+|LM\d{2,4}[A-Z0-9-]+|LMR\d[A-Z0-9-]+|LP\d{4}[A-Z0-9-]+|"
    r"INA\d{3,4}[A-Z0-9-]+|ISO\d{3,4}[A-Z0-9-]+|ISOW\d[A-Z0-9-]+|UCC\d{4,5}[A-Z0-9-]+|UCD\d{4,5}[A-Z0-9-]+|"
    r"DRV\d{3,4}[A-Z0-9-]+|OPA\d{3,4}[A-Z0-9-]+|ADS\d{4}[A-Z0-9-]+|DAC\d{4,5}[A-Z0-9-]+|"
    r"TMP\d{3,4}[A-Z0-9-]+|TCAN\d{3,4}[A-Z0-9-]+|TCA\d{4}[A-Z0-9-]+|SN74[A-Z0-9-]+|SN65[A-Z0-9-]+|"
    r"BQ\d{4,5}[A-Z0-9-]+|REF\d{3,4}[A-Z0-9-]+|TS3[A-Z0-9-]+|TXS\d{4}[A-Z0-9-]+|TXB\d{4}[A-Z0-9-]+|"
    r"AMC\d{4}[A-Z0-9-]+|CSD\d{5}[A-Z0-9-]+|XTR\d{3}[A-Z0-9-]+|OPT\d{4}[A-Z0-9-]+|HDC\d{4}[A-Z0-9-]+)$",
    re.I,
)
POWER_NET_RE = re.compile(
    r"^(?:GND|AGND|DGND|PGND|VSS|AVSS|DVSS|VDD|AVDD|DVDD|VCC|VCCA|VCCB|PVDD|VBAT|VBUS|VIN|VOUT|VREF[+-]?|"
    r"\+?\d+(?:V\d+|\.\d+V)|P\d+V\d+[A-Z0-9_]*|POS\d+V\d+[A-Z0-9_]*|\d+V\d+[A-Z0-9_]*)$",
    re.I,
)
# Altium Smart PDF invisible hyperlink tags overlaid onto schematics (CO<ref>, PI<ref>0<pin>, NL<net>, PO<port>)
ALTIUM_SMART_TAG_RE = re.compile(r"^(?:CO[A-Z]+\d+|PI[A-Z]+\d+0\d+|NL[A-Z0-9_+-]+|PO[A-Z0-9_+-]+)$")


class Word:
    __slots__ = ("x0", "y0", "x1", "y1", "text", "cx", "cy", "h")

    def __init__(self, x0: float, y0: float, x1: float, y1: float, text: str):
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        self.text = text
        self.cx = (x0 + x1) * 0.5
        self.cy = (y0 + y1) * 0.5
        self.h = max(0.5, y1 - y0)


def _extract_visible_words(page: fitz.Page) -> list[Word]:
    """Visible vector words with (x0, y0, x1, y1), stripping Altium Smart-PDF invisible bookmark tags."""
    raw_words = page.get_text("words")
    # Identify invisible spans (render_mode == 3 or transparent/zero-size) if present
    invisible_texts: set[tuple[int, int, str]] = set()
    try:
        for b in page.get_text("dict").get("blocks", []):
            for line in b.get("lines", []):
                for sp in line.get("spans", []):
                    # PyMuPDF sets flags; also Altium Smart PDF puts hyperlink overlays as tiny/hidden text
                    if sp.get("size", 1) <= 0.2 or sp.get("alpha", 255) == 0:
                        bx = sp.get("bbox", (0, 0, 0, 0))
                        for tok in sp.get("text", "").split():
                            invisible_texts.add((round(bx[0]), round(bx[1]), tok))
    except Exception:
        pass

    # Detect whether this page has Altium Smart PDF overlay tags (PI* + CO* tokens)
    smart_hits = sum(1 for w in raw_words if ALTIUM_SMART_TAG_RE.match(w[4]))
    drop_smart = smart_hits >= 5

    seen: set[tuple[int, int, str]] = set()
    out: list[Word] = []
    for x0, y0, x1, y1, txt, *_ in raw_words:
        txt = txt.strip()
        if not txt:
            continue
        if (round(x0), round(y0), txt) in invisible_texts:
            continue
        if drop_smart and ALTIUM_SMART_TAG_RE.match(txt):
            continue
        key = (round(x0 * 2), round(y0 * 2), txt)
        if key in seen:
            continue
        seen.add(key)
        out.append(Word(x0, y0, x1, y1, txt))
    return out


def _extract_segments_and_boxes(page: fitz.Page) -> tuple[list[tuple[float, float, float, float]], list[fitz.Rect]]:
    """Vector line segments and candidate IC symbol rectangles from page.get_drawings()."""
    pw, ph = page.rect.width, page.rect.height
    segments: list[tuple[float, float, float, float]] = []
    raw_boxes: list[fitz.Rect] = []

    for dr in page.get_drawings():
        items = dr.get("items", [])
        rect = dr.get("rect")
        # Collect straight line segments for wire tracing and line-drawn box reconstruction
        for it in items:
            op = it[0]
            if op == "l":
                p1, p2 = it[1], it[2]
                segments.append((p1.x, p1.y, p2.x, p2.y))
            elif op == "re":
                r = it[1]
                if 24 <= r.width <= pw * 0.78 and 24 <= r.height <= ph * 0.88:
                    raw_boxes.append(fitz.Rect(r))
                elif r.width <= 2.5 and r.height > 4:
                    segments.append((r.x0, r.y0, r.x0, r.y1))
                elif r.height <= 2.5 and r.width > 4:
                    segments.append((r.x0, r.y0, r.x1, r.y0))
        if rect and 24 <= rect.width <= pw * 0.78 and 24 <= rect.height <= ph * 0.88:
            # Closed 4-line rectangle path
            if len(items) in (3, 4, 5) and all(it[0] == "l" for it in items):
                xs = [p.x for it in items for p in (it[1], it[2])]
                ys = [p.y for it in items for p in (it[1], it[2])]
                if len({round(x, 1) for x in xs}) == 2 and len({round(y, 1) for y in ys}) == 2:
                    raw_boxes.append(fitz.Rect(rect))

    # Fallback: reconstruct axis-aligned rectangles drawn as 4 independent segments
    if not raw_boxes and segments:
        horiz = []
        vert = []
        for x1, y1, x2, y2 in segments:
            if abs(y1 - y2) <= 1.0 and abs(x2 - x1) >= 24:
                horiz.append((min(x1, x2), max(x1, x2), (y1 + y2) * 0.5))
            elif abs(x1 - x2) <= 1.0 and abs(y2 - y1) >= 24:
                vert.append(((x1 + x2) * 0.5, min(y1, y2), max(y1, y2)))
        tol = 2.5
        for i, (xa, xb, y_top) in enumerate(horiz):
            for xa2, xb2, y_bot in horiz[i + 1 :]:
                if abs(xa - xa2) <= tol and abs(xb - xb2) <= tol and 24 <= abs(y_bot - y_top) <= ph * 0.88:
                    y0, y1 = min(y_top, y_bot), max(y_top, y_bot)
                    has_l = any(abs(vx - xa) <= tol and abs(vy0 - y0) <= tol and abs(vy1 - y1) <= tol for vx, vy0, vy1 in vert)
                    has_r = any(abs(vx - xb) <= tol and abs(vy0 - y0) <= tol and abs(vy1 - y1) <= tol for vx, vy0, vy1 in vert)
                    if has_l and has_r and (xb - xa) <= pw * 0.78:
                        raw_boxes.append(fitz.Rect(xa, y0, xb, y1))

    # Deduplicate near-identical boxes (e.g., separate fill + stroke paths)
    dedup: list[fitz.Rect] = []
    for r in sorted(raw_boxes, key=lambda b: (round(b.x0), round(b.y0), -b.width * b.height)):
        if any(
            abs(r.x0 - d.x0) <= 3 and abs(r.y0 - d.y0) <= 3 and abs(r.x1 - d.x1) <= 3 and abs(r.y1 - d.y1) <= 3
            for d in dedup
        ):
            continue
        dedup.append(r)
    return segments, dedup


def _is_ic_box(box: fitz.Rect, words: list[Word], page_rect: fitz.Rect) -> tuple[bool, str, str]:
    """Return (is_ic, refdes, part_label) for a candidate rectangle."""
    # Ignore title-block rectangles near bottom-right corner
    if box.x0 > page_rect.width * 0.65 and box.y0 > page_rect.height * 0.82:
        return False, "", ""

    # Count words inside the box near its left/right edges (typical pin names)
    inside = [w for w in words if box.x0 - 1 <= w.cx <= box.x1 + 1 and box.y0 - 1 <= w.cy <= box.y1 + 1]
    near_edge = [
        w
        for w in inside
        if (w.x0 - box.x0 <= 30) or (box.x1 - w.x1 <= 30) or (w.y0 - box.y0 <= 18) or (box.y1 - w.y1 <= 18)
    ]

    # Look for IC designator (U1, U118, IC2) above, below, or inside the box
    margin_x, margin_y = 25, 22
    nearby = [
        w
        for w in words
        if box.x0 - margin_x <= w.cx <= box.x1 + margin_x and box.y0 - margin_y <= w.cy <= box.y1 + margin_y
    ]
    ic_refs = [w for w in nearby if IC_REF_RE.match(w.text)]
    # Prefer the closest refdes to the box perimeter/top
    ref = ""
    if ic_refs:
        ic_refs.sort(key=lambda w: (abs(w.cy - box.y0) if w.cy <= box.y0 + 18 else abs(w.cy - box.y1) + 20, abs(w.x0 - box.x0)))
        ref = ic_refs[0].text

    # Look for a part number (TI part or generic IC part number) near top/bottom/inside
    part = ""
    part_cands = []
    for w in nearby:
        if w.text == ref or PIN_NO_RE.match(w.text) or REFDES_RE.match(w.text) or VALUE_RE.match(w.text):
            continue
        if TI_PART_RE.match(w.text):
            part_cands.append((0, abs(w.cy - box.y1), w.text))
        elif re.match(r"^[A-Z]{2,5}\d{2,6}[A-Z0-9-]*$", w.text) and len(w.text) >= 5 and w not in near_edge:
            part_cands.append((1, abs(w.cy - box.y1), w.text))
    if part_cands:
        part_cands.sort()
        part = part_cands[0][2]

    # Filter out grouping boxes that wrap passive banks (e.g. boxed RC filter arrays with many R/C refs inside)
    passive_inside = sum(1 for w in inside if PASSIVE_REF_RE.match(w.text))
    if passive_inside >= 4 and not (ref and len(near_edge) >= 4):
        return False, "", ""

    # Confirm IC box: has an IC refdes or TI part AND at least 3 edge pin-like words (or >= 6 edge words)
    if (ref or part) and len(near_edge) >= 3:
        return True, ref or "U?", part
    if len(near_edge) >= 8 and box.width >= 35 and box.height >= 40:
        return True, ref or "U?", part
    return False, "", ""


def _trace_stub(
    pin_x: float,
    pin_y: float,
    direction: str,
    segments: list[tuple[float, float, float, float]],
    words: list[Word],
    box: fitz.Rect,
    pin_pitch: float = 10.0,
) -> tuple[str, str]:
    """Trace a short vector wire stub from a pin outward; returns (net_label_or_empty, confidence_tag)."""
    # Find the exact wire y (for L/R) or x (for T/B) leaving the pin edge
    wire_y = pin_y
    wire_x = pin_x
    reach_x0, reach_x1, reach_y0, reach_y1 = pin_x, pin_x, pin_y, pin_y
    traced = False
    y_tol = min(2.2, pin_pitch * 0.45)

    if direction in ("L", "R"):
        best_dy = y_tol + 0.1
        for x1, y1, x2, y2 in segments:
            if abs(y1 - y2) <= 1.2:
                sy = (y1 + y2) * 0.5
                dy = abs(sy - pin_y)
                if dy <= y_tol:
                    sx0, sx1 = min(x1, x2), max(x1, x2)
                    touches = (direction == "L" and sx1 >= box.x0 - 16 and sx0 < box.x0 + 2) or (
                        direction == "R" and sx0 <= box.x1 + 16 and sx1 > box.x1 - 2
                    )
                    if touches and dy < best_dy:
                        best_dy, wire_y, traced = dy, sy, True
                        reach_x0 = min(reach_x0, sx0) if direction == "L" else reach_x0
                        reach_x1 = max(reach_x1, sx1) if direction == "R" else reach_x1
        if traced:
            for _ in range(3):
                for x1, y1, x2, y2 in segments:
                    if abs(y1 - y2) <= 1.2 and abs((y1 + y2) * 0.5 - wire_y) <= 1.2:
                        sx0, sx1 = min(x1, x2), max(x1, x2)
                        if direction == "L" and sx1 >= reach_x0 - 3 and sx0 < reach_x0:
                            reach_x0 = sx0
                        elif direction == "R" and sx0 <= reach_x1 + 3 and sx1 > reach_x1:
                            reach_x1 = sx1
    else:
        for x1, y1, x2, y2 in segments:
            if abs(x1 - x2) <= 1.2 and abs((x1 + x2) * 0.5 - pin_x) <= 3.0:
                sy0, sy1 = min(y1, y2), max(y1, y2)
                if direction == "T" and sy1 >= box.y0 - 16 and sy0 < box.y0 + 2:
                    reach_y0, wire_x, traced = min(reach_y0, sy0), (x1 + x2) * 0.5, True
                elif direction == "B" and sy0 <= box.y1 + 16 and sy1 > box.y1 - 2:
                    reach_y1, wire_x, traced = max(reach_y1, sy1), (x1 + x2) * 0.5, True

    # Require labels to overlap a traced wire's span so short unconnected pin stubs cannot steal neighbor labels.
    above_max = min(3.2, pin_pitch * 0.65)
    below_max = min(1.2, pin_pitch * 0.25)
    cands: list[tuple[float, float, str]] = []
    for w in words:
        if box.x0 - 1 <= w.cx <= box.x1 + 1 and box.y0 - 1 <= w.cy <= box.y1 + 1:
            continue
        if _is_pin_no(w.text) and (abs(w.cx - pin_x) < 15 and abs(w.cy - pin_y) < 10):
            continue
        if VALUE_RE.match(w.text) or REFDES_RE.match(w.text) or re.fullmatch(r"\d+(?:,\d+)*", w.text):
            continue
        if direction == "L":
            if w.x1 < box.x0 - 6 and (wire_y - above_max <= w.y1 <= wire_y + below_max):
                if traced and w.x1 < reach_x0 - 8:
                    continue
                dist = box.x0 - w.x1
                max_dist = (box.x0 - reach_x0 + 12.0) if traced else 65.0
                if 0 < dist <= max_dist:
                    cands.append((abs(w.y1 - wire_y), dist, w.text))
        elif direction == "R":
            if w.x0 > box.x1 + 6 and (wire_y - above_max <= w.y1 <= wire_y + below_max):
                if traced and w.x0 > reach_x1 + 8:
                    continue
                dist = w.x0 - box.x1
                max_dist = (reach_x1 - box.x1 + 12.0) if traced else 65.0
                if 0 < dist <= max_dist:
                    cands.append((abs(w.y1 - wire_y), dist, w.text))
        elif direction == "T":
            if w.y1 < box.y0 - 4 and abs(w.cx - wire_x) <= 14.0:
                if traced and w.y1 < reach_y0 - 8:
                    continue
                dist = box.y0 - w.y1
                max_dist = (box.y0 - reach_y0 + 12.0) if traced else 45.0
                if 0 < dist <= max_dist:
                    cands.append((abs(w.cx - wire_x), dist, w.text))
        elif direction == "B":
            if w.y0 > box.y1 + 4 and abs(w.cx - wire_x) <= 14.0:
                if traced and w.y0 > reach_y1 + 8:
                    continue
                dist = w.y0 - box.y1
                max_dist = (reach_y1 - box.y1 + 12.0) if traced else 45.0
                if 0 < dist <= max_dist:
                    cands.append((abs(w.cx - wire_x), dist, w.text))

    if not cands:
        return "", "visual-verify"
    cands.sort()
    return cands[0][2], ("wire" if traced else "label-aligned")


def _extract_ic_pins(
    box: fitz.Rect,
    words: list[Word],
    segments: list[tuple[float, float, float, float]],
) -> list[dict]:
    """Extract pin rows around an IC box (left, right, top, bottom edges)."""
    pins: list[dict] = []
    in_words = [w for w in words if box.x0 - 1 <= w.cx <= box.x1 + 1 and box.y0 - 1 <= w.cy <= box.y1 + 1]
    out_words = [w for w in words if not (box.x0 - 1 <= w.cx <= box.x1 + 1 and box.y0 - 1 <= w.cy <= box.y1 + 1)]

    # Left & Right edges
    for side in ("L", "R"):
        edge_x = box.x0 if side == "L" else box.x1
        pin_names = [
            w
            for w in in_words
            if (w.x0 - box.x0 <= 24 if side == "L" else box.x1 - w.x1 <= 24)
            and (box.y0 + 2 <= w.cy <= box.y1 - 2)
        ]
        pin_nums = [
            w
            for w in out_words
            if _is_pin_no(w.text)
            and (0 <= box.x0 - w.x1 <= 18 if side == "L" else 0 <= w.x0 - box.x1 <= 18)
            and (box.y0 - 4 <= w.cy <= box.y1 + 4)
        ]
        # Estimate vertical pin pitch on this side to avoid stealing neighboring pin labels
        ys = sorted(pn.cy for pn in pin_names)
        diffs = [b - a for a, b in zip(ys, ys[1:]) if b - a >= 2.5]
        pitch = min(diffs) if diffs else 10.0
        used_nums: set[int] = set()
        for pn in sorted(pin_names, key=lambda w: w.cy):
            # Match closest pin number on same y-line (within +-3.8 pt)
            best_idx, best_dy = None, min(4.0, pitch * 0.75)
            for idx, num in enumerate(pin_nums):
                if idx in used_nums:
                    continue
                dy = abs(num.cy - pn.cy)
                if dy < best_dy:
                    best_dy, best_idx = dy, idx
            if best_idx is None:
                continue
            used_nums.add(best_idx)
            num_w = pin_nums[best_idx]
            net, mode = _trace_stub(edge_x, pn.cy, side, segments, words, box, pin_pitch=pitch)
            pins.append({"pin": num_w.text, "name": pn.text, "side": side, "net": net, "mode": mode, "y": round(pn.cy, 1)})

    # Top & Bottom edges (less common, e.g. power/GND pins on top/bottom)
    for side in ("T", "B"):
        edge_y = box.y0 if side == "T" else box.y1
        pin_names = [
            w
            for w in in_words
            if (w.y0 - box.y0 <= 14 if side == "T" else box.y1 - w.y1 <= 14)
            and (box.x0 + 12 <= w.cx <= box.x1 - 12)
        ]
        pin_nums = [
            w
            for w in out_words
            if _is_pin_no(w.text)
            and (0 <= box.y0 - w.y1 <= 14 if side == "T" else 0 <= w.y0 - box.y1 <= 14)
            and (box.x0 - 4 <= w.cx <= box.x1 + 4)
        ]
        used_nums = set()
        for pn in sorted(pin_names, key=lambda w: w.cx):
            best_idx, best_dx = None, 8.0
            for idx, num in enumerate(pin_nums):
                if idx in used_nums:
                    continue
                dx = abs(num.cx - pn.cx)
                if dx < best_dx:
                    best_dx, best_idx = dx, idx
            if best_idx is None:
                continue
            used_nums.add(best_idx)
            num_w = pin_nums[best_idx]
            net, mode = _trace_stub(pn.cx, edge_y, side, segments, words, box)
            pins.append({"pin": num_w.text, "name": pn.text, "side": side, "net": net, "mode": mode, "y": round(pn.cy, 1)})

    # Sort numerically when pin numbers are digits
    pins.sort(key=lambda p: (0, int(p["pin"])) if p["pin"].isdigit() else (1, p["pin"]))
    return pins


def _value_matches_ref(ref: str, text: str) -> bool:
    """Filter out obvious cross-component bleed (e.g., an IC part number or cap value next to a resistor)."""
    prefix = re.match(r"^([A-Z]+)", ref)
    p = prefix.group(1) if prefix else ""
    is_ti = bool(TI_PART_RE.match(text))
    if p == "R":
        if is_ti or re.search(r"(?:[pnuµμ]F|nH|uH|µH|μH|mH|MHz|kHz)$", text, re.I):
            return False
        return bool(VALUE_RE.match(text))
    if p == "C":
        if is_ti or re.search(r"(?:ohm|Ω|kΩ|MΩ|nH|uH|µH|μH|mH|MHz|kHz)$", text, re.I):
            return False
        return bool(VALUE_RE.match(text))
    if p == "L":
        if is_ti or re.search(r"(?:[pnuµμ]F|MHz|kHz)$", text, re.I):
            return False
        return bool(VALUE_RE.match(text))
    return bool(VALUE_RE.match(text) or is_ti)


def _extract_components_and_dnp(words: list[Word]) -> tuple[list[dict], list[tuple[str, float, float]]]:
    """Associate refdes tokens with nearby values and DNP/NO_STUFF flags."""
    dnp_words = [w for w in words if DNP_RE.match(w.text)]
    refs = [w for w in words if REFDES_RE.match(w.text)]
    comps = []
    seen_refs: set[tuple[str, int, int]] = set()
    for r in sorted(refs, key=lambda w: (w.text[0], int(re.search(r"\d+", w.text).group()), w.y0)):
        rk = (r.text, round(r.x0 / 10), round(r.y0 / 10))
        if rk in seen_refs:
            continue
        seen_refs.add(rk)
        # Gather nearby value / part tokens aligned with this refdes (same x-column +-18 pt, below/beside +-14 pt)
        vals = []
        for w in words:
            if w is r or REFDES_RE.match(w.text) or _is_pin_no(w.text):
                continue
            if abs(w.x0 - r.x0) <= 18 and -6 <= (w.cy - r.cy) <= 16:
                if _value_matches_ref(r.text, w.text):
                    vals.append((math.hypot(w.x0 - r.x0, w.cy - r.cy), w.text))
        vals.sort()
        dnp_near = [dw.text for dw in dnp_words if math.hypot(dw.cx - r.cx, dw.cy - r.cy) <= 36]
        comps.append(
            {
                "ref": r.text,
                "values": list(dict.fromkeys(v for _, v in vals[:3])),
                "dnp": dnp_near[0] if dnp_near else "",
                "at": (round(r.cx, 1), round(r.cy, 1)),
            }
        )
    return comps, [(w.text, round(w.cx, 1), round(w.cy, 1)) for w in dnp_words]


def _render_crop(page: fitz.Page, clip: fitz.Rect, out_path: Path, dpi: int) -> tuple[int, int]:
    clip = clip & page.rect
    if clip.is_empty or clip.width < 5 or clip.height < 5:
        return 0, 0
    pix = page.get_pixmap(clip=clip, dpi=dpi, alpha=False)
    pix.save(str(out_path))
    return pix.width, pix.height


def _ic_crops(
    page: fitz.Page,
    page_no: int,
    ref: str,
    box: fitz.Rect,
    pin_count: int,
    out_dir: Path,
    dpi: int,
) -> list[dict]:
    """Render high-DPI crop(s) around an IC. Tall or high-pin-count ICs are split into overlapping readable strips."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", ref)
    # Generous margin around the IC to capture decoupling caps, pull-ups, crystal, address straps
    mx = max(75.0, box.width * 0.65)
    my = max(55.0, min(95.0, box.height * 0.25))
    full = fitz.Rect(box.x0 - mx, box.y0 - my, box.x1 + mx, box.y1 + my) & page.rect
    crops = []
    if box.height <= 210 and pin_count <= 36:
        p = out_dir / f"p{page_no}_{safe}.png"
        w, h = _render_crop(page, full, p, dpi)
        crops.append({"file": str(p), "region": "full", "rect": [round(full.x0, 1), round(full.y0, 1), round(full.x1, 1), round(full.y1, 1)], "px": f"{w}x{h}"})
    else:
        # Split tall 48-100+ pin IC into 3 overlapping vertical strips (top / mid / bottom)
        n_strips = 3 if box.height <= 380 else 4
        step = (full.y1 - full.y0) / n_strips
        overlap = max(25.0, step * 0.15)
        labels = ["top", "mid", "bot"] if n_strips == 3 else ["top", "upper_mid", "lower_mid", "bot"]
        for i, lbl in enumerate(labels):
            sy0 = max(full.y0, full.y0 + i * step - (overlap if i > 0 else 0))
            sy1 = min(full.y1, full.y0 + (i + 1) * step + (overlap if i < n_strips - 1 else 0))
            sub = fitz.Rect(full.x0, sy0, full.x1, sy1) & page.rect
            p = out_dir / f"p{page_no}_{safe}_{lbl}.png"
            w, h = _render_crop(page, sub, p, dpi)
            crops.append({"file": str(p), "region": lbl, "rect": [round(sub.x0, 1), round(sub.y0, 1), round(sub.x1, 1), round(sub.y1, 1)], "px": f"{w}x{h}"})
    return crops


def extract_pdf(
    pdf_path: Path,
    out_dir: Path,
    pages_filter: list[int] | None = None,
    dpi: int = 300,
) -> str:
    """Extract structured schematic text and render high-DPI per-IC crops."""
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(str(pdf_path))
    total_pages = len(doc)
    page_nums = pages_filter or list(range(1, total_pages + 1))

    lines: list[str] = []
    lines.append(f"# PDF SCHEMATIC EXTRACT: {pdf_path.name}")
    lines.append(f"# Pages: {len(page_nums)} of {total_pages} | Crops dir: {out_dir}")
    lines.append("# Note: PDF extraction is NOT a CAD netlist. Verify every finding and every [visual-verify] net on its high-DPI PNG crop.")
    lines.append("")

    all_ti_parts: set[str] = set()
    all_crops: list[dict] = []
    warnings: list[str] = []

    page_sections: list[str] = []
    for pno in page_nums:
        if pno < 1 or pno > total_pages:
            warnings.append(f"Page {pno} out of range (PDF has {total_pages} pages).")
            continue
        page = doc[pno - 1]
        words = _extract_visible_words(page)
        segments, boxes = _extract_segments_and_boxes(page)

        # Render overview PNG (150 DPI)
        ov_path = out_dir / f"p{pno}_overview.png"
        ow, oh = _render_crop(page, page.rect, ov_path, min(dpi, 150))
        all_crops.append({"page": pno, "part": "overview", "file": str(ov_path), "region": "overview", "px": f"{ow}x{oh}"})

        sec: list[str] = [f"## PAGE {pno} ({page.rect.width:.0f}x{page.rect.height:.0f} pt, {len(words)} words, {len(segments)} vector segments)"]
        if len(words) < 20:
            msg = f"Page {pno}: fewer than 20 vector words ({len(words)}) — likely scanned/rasterized or blank; rely on overview/manual crops."
            warnings.append(msg)
            sec.append(f"WARNING: {msg}")
            page_sections.append("\n".join(sec))
            continue

        ti_here = sorted({w.text for w in words if TI_PART_RE.match(w.text)})
        all_ti_parts.update(ti_here)
        if ti_here:
            sec.append(f"TI-like part numbers on page: {', '.join(ti_here)}")

        # Detect IC boxes and extract pin tables + per-IC crops
        ics = []
        for b in boxes:
            ok, ref, part = _is_ic_box(b, words, page.rect)
            if ok:
                ics.append((ref, part, b))
        # Deduplicate overlapping/nested IC boxes (keep outer box)
        ics.sort(key=lambda x: -(x[2].width * x[2].height))
        kept_ics = []
        for ref, part, b in ics:
            if any(kb.contains(b) for _, _, kb in kept_ics):
                continue
            kept_ics.append((ref, part, b))
        kept_ics.sort(key=lambda x: (x[0], x[2].x0, x[2].y0))

        # Fallback: if no IC boxes found on a schematic page with U* refdes, render 2x2 quadrant high-DPI crops
        if not kept_ics and any(IC_REF_RE.match(w.text) for w in words):
            sec.append("NOTE: No vector IC rectangle detected; rendered 2x2 high-DPI quadrant crops for visual inspection.")
            mx, my = page.rect.width * 0.5, page.rect.height * 0.5
            ov = 30.0
            quads = [
                ("Q_TL", fitz.Rect(0, 0, mx + ov, my + ov)),
                ("Q_TR", fitz.Rect(mx - ov, 0, page.rect.width, my + ov)),
                ("Q_BL", fitz.Rect(0, my - ov, mx + ov, page.rect.height)),
                ("Q_BR", fitz.Rect(mx - ov, my - ov, page.rect.width, page.rect.height)),
            ]
            for qlbl, qrect in quads:
                qp = out_dir / f"p{pno}_{qlbl}.png"
                qw, qh = _render_crop(page, qrect, qp, dpi)
                all_crops.append({"page": pno, "part": qlbl, "file": str(qp), "region": qlbl, "px": f"{qw}x{qh}"})

        for idx, (ref, part, b) in enumerate(kept_ics, 1):
            label = ref if ref != "U?" else f"IC_{idx}"
            pins = _extract_ic_pins(b, words, segments)
            crops = _ic_crops(page, pno, label, b, len(pins), out_dir, dpi)
            for c in crops:
                all_crops.append({"page": pno, "part": f"{label} {part}".strip(), **c})
            sec.append(f"\n### IC {label} {part or '(part number not next to box)'} | box=({b.x0:.0f},{b.y0:.0f})-({b.x1:.0f},{b.y1:.0f}) | pins_extracted={len(pins)}")
            sec.append("Crops: " + ", ".join(f"{c['region']}={c['file']} ({c['px']})" for c in crops))
            if pins:
                sec.append("Pin | Name | Side | Net / Nearby Label | Source")
                for pr in pins:
                    sec.append(f"  {pr['pin']:>4s} | {pr['name']:<18s} | {pr['side']} | {pr['net'] or '(none)'} | [{pr['mode']}]")
            else:
                sec.append("  (No pin rows aligned with box edges — inspect the high-DPI crop directly.)")

        comps, dnp_all = _extract_components_and_dnp(words)
        dnp_comps = [c for c in comps if c["dnp"]]
        if dnp_comps or dnp_all:
            sec.append("\nDNP / NO_STUFF markers on page:")
            for c in dnp_comps:
                sec.append(f"  {c['ref']} ({' '.join(c['values']) or 'no value'}) -> {c['dnp']} @ {c['at']}")
            if dnp_all and not dnp_comps:
                sec.append("  Unattached markers: " + ", ".join(f"{t}@({x},{y})" for t, x, y in dnp_all[:20]))

        if comps:
            sec.append(f"\nDetected components ({len(comps)}):")
            # Compact grouped listing (ICs first, then passives)
            for c in comps[:120]:
                vstr = " ".join(c["values"])
                dstr = f" [{c['dnp']}]" if c["dnp"] else ""
                sec.append(f"  {c['ref']:<6s} {vstr:<24s}{dstr}")
            if len(comps) > 120:
                sec.append(f"  ... (+{len(comps) - 120} more components on page {pno})")

        # List power nets seen on page
        p_nets = sorted({w.text for w in words if POWER_NET_RE.match(w.text)})
        if p_nets:
            sec.append("Power / rail labels on page: " + ", ".join(p_nets[:40]))

        page_sections.append("\n".join(sec))

    lines.append("## SUMMARY")
    lines.append(f"TI-like parts found: {', '.join(sorted(all_ti_parts)) if all_ti_parts else '(none detected by prefix — inspect components/crops)'}")
    if warnings:
        lines.append("COULD NOT READ / WARNINGS:")
        for w in warnings:
            lines.append(f"  - {w}")
    lines.append("")
    lines.append("## CROPS WRITTEN")
    for c in all_crops:
        lines.append(f"  p{c['page']} | {c['part']:<22s} | {c['region']:<10s} | {c['px']:<11s} | {c['file']}")
    lines.append("")
    lines.extend(page_sections)
    doc.close()
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    # Ensure UTF-8 stdout on Windows consoles
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="Extract structured schematic info and high-DPI crops from a schematic PDF.")
    ap.add_argument("pdf", help="Path to schematic PDF file.")
    ap.add_argument("--out", default="", help="Output directory for PNG crops (default: a new temp folder).")
    ap.add_argument("--pages", default="", help="Comma-separated 1-based page numbers, e.g. '1,2' or '24-25' (default: all).")
    ap.add_argument("--dpi", type=int, default=300, help="DPI for IC/manual crops (default: 300).")
    ap.add_argument("--crop", nargs=2, metavar=("PAGE", "X0,Y0,X1,Y1"), help="Render one custom region crop (PDF points) and print its path.")
    ap.add_argument("--text", default="", help="Write extracted text to this file instead of stdout.")
    args = ap.parse_args(argv)

    pdf_path = Path(args.pdf)
    out_dir = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="ti_pdf_review_"))

    if args.crop:
        pno = int(args.crop[0])
        x0, y0, x1, y1 = [float(v) for v in args.crop[1].split(",")]
        out_dir.mkdir(parents=True, exist_ok=True)
        doc = fitz.open(str(pdf_path))
        if pno < 1 or pno > len(doc):
            sys.stderr.write(f"Page {pno} out of range (1..{len(doc)})\n")
            return 2
        out_file = out_dir / f"p{pno}_crop_{int(x0)}_{int(y0)}_{int(x1)}_{int(y1)}.png"
        w, h = _render_crop(doc[pno - 1], fitz.Rect(x0, y0, x1, y1), out_file, args.dpi)
        doc.close()
        print(f"CROP {out_file} ({w}x{h})")
        return 0

    pages_filter: list[int] | None = None
    if args.pages.strip():
        pages_filter = []
        for tok in args.pages.split(","):
            tok = tok.strip()
            if "-" in tok:
                a, b = tok.split("-", 1)
                pages_filter.extend(range(int(a), int(b) + 1))
            elif tok:
                pages_filter.append(int(tok))

    try:
        report = extract_pdf(pdf_path, out_dir, pages_filter=pages_filter, dpi=args.dpi)
    except Exception as e:
        sys.stderr.write(f"extract_pdf.py error: {e}\n")
        return 2

    if args.text:
        Path(args.text).write_text(report, encoding="utf-8")
        print(f"WROTE {args.text} (crops in {out_dir})")
    else:
        sys.stdout.write(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
