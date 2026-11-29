# -*- coding: utf-8 -*-
"""Finds the printed ruling lines on a photographed or scanned page.

Newspapers separate articles with thin dark horizontal lines. They are not text, so the text
reader never sees them; this looks at the picture itself. A rule is a long, thin, dark stripe that
is much darker than the paper around it. It may be tilted a little, because a photo of a page
rarely is square.

rules(path) -> [{"x0", "y0", "x1", "y1", "w"}]   page fractions, 0..1 from the top-left;
                                                 (x0, y0) to (x1, y1) is the line, w its thickness
Only horizontal rules are returned. Vertical hairlines usually divide the columns of one article,
so they say nothing about where one article ends.
"""
import numpy as np
from PIL import Image, ImageFilter, ImageOps

WIDTH = 1200            # the page is looked at this many pixels wide
MIN_LENGTH = 0.18       # a rule is at least this fraction of the page width
MAX_THICK = 0.006       # ... and at most this fraction of the page height thick


def _dark_mask(img, level=0.55):
    """True where a pixel is darker than `level` times the paper around it."""
    g = np.asarray(img.convert("L"), dtype=np.float32)
    small = img.convert("L").resize((max(8, g.shape[1] // 8), max(8, g.shape[0] // 8)), Image.BILINEAR)
    paper = small.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(2))
    paper = np.asarray(paper.resize((g.shape[1], g.shape[0]), Image.BILINEAR), dtype=np.float32)
    paper = np.maximum(paper, 60.0)
    return (g / paper) < level


def _runs(mask, min_len):
    """Per row, the stretches of dark pixels at least min_len long: [(row, start, end)]."""
    out = []
    padded = np.zeros((mask.shape[0], mask.shape[1] + 2), dtype=np.int8)
    padded[:, 1:-1] = mask
    diff = np.diff(padded, axis=1)
    for row in range(mask.shape[0]):
        starts = np.flatnonzero(diff[row] == 1)
        if not len(starts):
            continue
        ends = np.flatnonzero(diff[row] == -1)
        for s, e in zip(starts, ends):
            if e - s >= min_len:
                out.append((row, int(s), int(e)))
    return out


def find(img):
    """Horizontal rules in a PIL image. A black rule is found at a strict level, a grey one at a looser
    level (where a black rule can merge with dark type beside it), so both are tried."""
    img = ImageOps.exif_transpose(img)
    w, h = img.size
    scale = WIDTH / float(w)
    img = img.convert("RGB").resize((WIDTH, max(8, int(round(h * scale)))), Image.BILINEAR)
    H = img.size[1]
    found = []
    for level in (0.55, 0.68):
        for r in _find_at(img, level, H):
            if not any(abs((r["y0"] + r["y1"]) - (o["y0"] + o["y1"])) < 0.02 and r["x0"] < o["x1"] and r["x1"] > o["x0"]
                       for o in found):
                found.append(r)
    found.sort(key=lambda r: (r["y0"] + r["y1"]) / 2)
    return found


def _find_at(img, level, H):
    mask = _dark_mask(img, level)
    # a little vertical thickening so a tilted hairline stays in one piece
    thick = mask.copy()
    for d in (1, 2):
        thick[d:] |= mask[:-d]
        thick[:-d] |= mask[d:]
    runs = _runs(thick, int(MIN_LENGTH * WIDTH))
    # join runs on neighbouring rows that overlap sideways
    comps = []
    for row, s, e in runs:
        for c in comps:
            if row - c["last"] <= 1 and s < c["x1"] and e > c["x0"]:
                c["pts"].append((row, s, e))
                c["last"] = row
                c["x0"], c["x1"] = min(c["x0"], s), max(c["x1"], e)
                break
        else:
            comps.append({"pts": [(row, s, e)], "last": row, "x0": s, "x1": e})
    found = []
    for c in comps:
        rows = [p[0] for p in c["pts"]]
        thickness = max(rows) - min(rows) + 1 - 4          # minus what the thickening added
        if thickness > MAX_THICK * H or c["x1"] - c["x0"] < MIN_LENGTH * WIDTH:
            continue
        # the line's height at each end: the middle of the rows covering the left and right fifth
        span = c["x1"] - c["x0"]
        def height_near(x):
            near = [p[0] for p in c["pts"] if p[1] <= x <= p[2]]
            return float(np.mean(near)) if near else float(np.mean(rows))
        found.append({"x0": c["x0"] / WIDTH, "x1": c["x1"] / WIDTH,
                      "y0": height_near(c["x0"] + 0.1 * span) / H, "y1": height_near(c["x1"] - 0.1 * span) / H,
                      "w": max(thickness, 1) / H})
    return found


def rules(path):
    try:
        with Image.open(path) as img:
            return find(img)
    except Exception:
        return []


def y_at(rule, x):
    """The rule's height at a given x (page fraction)."""
    if rule["x1"] == rule["x0"]:
        return rule["y0"]
    t = min(1.0, max(0.0, (x - rule["x0"]) / (rule["x1"] - rule["x0"])))
    return rule["y0"] + t * (rule["y1"] - rule["y0"])
