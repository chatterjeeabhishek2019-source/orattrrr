# -*- coding: utf-8 -*-
"""Google Cloud Vision in place of macOS's text reader (extract.js).

read(path, ask) gives pages in exactly the shape the Mac's extract._ocr gives, so the Mac's layout, hold-back and
reading rules run on them unchanged:
    [{"page", "text", "ocr", "lines": [{"text", "x", "y", "w", "h", "c"}], "aspect", "px", "map"}]
positions being fractions of the page measured from its top-left corner.

`ask(jpeg_bytes)` returns Google's reply for one picture. The file at `path` is rewritten upright, so that everything
afterwards (printed rules, "See the photo", the zoom on a spot) works on the same picture the positions belong to.
Needs Pillow. Runs the same way in the browser and, for testing, on the Mac.
"""
import io
import math
import re

MAX_SIDE = 4096
BREAKS = ("EOL_SURE_SPACE", "LINE_BREAK", "HYPHEN")          # the breaks that end a printed line
SPACES = ("SPACE", "SURE_SPACE")


def request_body(jpeg_b64):
    # No language hint: an English-only hint made Google read Hindi pages badly; it tells the languages apart itself.
    return {"requests": [{"image": {"content": jpeg_b64}, "features": [{"type": "DOCUMENT_TEXT_DETECTION"}]}]}


def words_of(reply):
    """Every word in reading order: its letters, four corners (pixels), confidence and what follows it."""
    out = []
    full = (reply or {}).get("fullTextAnnotation") or {}
    for page in full.get("pages") or []:
        for block in page.get("blocks") or []:
            for para in block.get("paragraphs") or []:
                first = len(out)
                for word in para.get("words") or []:
                    symbols = word.get("symbols") or []
                    text = "".join(s.get("text", "") for s in symbols)
                    box = (word.get("boundingBox") or {}).get("vertices") or []
                    if not text or len(box) != 4:
                        continue
                    after = (((symbols[-1].get("property") or {}).get("detectedBreak")) or {}).get("type", "")
                    out.append({"text": text, "v": [(float(p.get("x", 0)), float(p.get("y", 0))) for p in box],
                                "c": float(word.get("confidence", 1.0)), "after": after})
                if len(out) > first and out[-1]["after"] not in BREAKS:
                    out[-1]["after"] = "LINE_BREAK"          # a paragraph never runs on into the next one's line
    return out


def turn_of(words):
    """How far (degrees, anticlockwise, as PIL turns) the picture must be turned for the print to read upright.
    Google gives each word's corners in the order of the print: top-left, top-right, bottom-right, bottom-left."""
    weight = {0: 0, 90: 0, 180: 0, -90: 0}
    for w in words:
        if len(w["text"]) < 3:
            continue
        (x0, y0), (x1, y1) = w["v"][0], w["v"][1]
        angle = math.degrees(math.atan2(y1 - y0, x1 - x0))   # 0: left to right; 90: running down the picture
        nearest = min((0, 90, 180, -90, -180), key=lambda a: abs(angle - a))
        weight[180 if nearest == -180 else nearest] += len(w["text"])
    total = sum(weight.values())
    best = max(weight, key=weight.get)
    return best if total and weight[best] >= 0.6 * total else 0


def turned_words(words, deg, W, H):
    """The words' corners after the picture (W x H) is turned by `deg` as PIL's rotate(deg, expand=True) does."""
    if deg == 90:
        move = lambda x, y: (y, W - x)
    elif deg == -90:
        move = lambda x, y: (H - y, x)
    else:
        move = lambda x, y: (W - x, H - y)
    return [dict(w, v=[move(x, y) for x, y in w["v"]]) for w in words]


def _box(words, W, H):
    xs = [x for w in words for x, _ in w["v"]]
    ys = [y for w in words for _, y in w["v"]]
    x0, x1 = max(0.0, min(xs) / W), min(1.0, max(xs) / W)
    y0, y1 = max(0.0, min(ys) / H), min(1.0, max(ys) / H)
    return x0, y0, x1 - x0, y1 - y0


def _line(tokens, W, H):
    """tokens: printed words, each a list of Google's words with no space between them ('years' + ',')."""
    parts = [w for t in tokens for w in t]
    text = " ".join("".join(w["text"] for w in t) for t in tokens)
    if parts[-1]["after"] == "HYPHEN":
        text += "-"
    # Google reads the rupee sign of Indian print as "*" (seen on 29 Nov: "264 pages, *599"). The figure may be right
    # but the sign is a guess, so it is marked as an unclear amount and its article is held back, as on the Mac.
    text = re.sub(r"(?<![\w*])\*\s?(?=\d)", "\u20b9?", text)
    letters = sum(len(w["text"]) for w in parts)
    x, y, w, h = _box(parts, W, H)
    return {"text": text, "x": x, "y": y, "w": w, "h": h,
            "c": round(sum(p["c"] * len(p["text"]) for p in parts) / max(1, letters), 3)}


def token_lines(words):
    """Google's words grouped into printed lines, each a list of printed words."""
    lines, tokens, token = [], [], []
    for w in words:
        token.append(w)
        if w["after"] in SPACES or w["after"] in BREAKS:
            tokens.append(token)
            token = []
        if w["after"] in BREAKS:
            lines.append(tokens)
            tokens = []
    if token:
        tokens.append(token)
    if tokens:
        lines.append(tokens)
    return lines


def lines_of(words, W, H):
    """Printed lines, cut where two neighbouring columns came back as one (the Mac's splitAtGutters)."""
    return [_line(t, W, H) for t in line_tokens(words, W, H)]


def line_tokens(words, W, H):
    """As lines_of, each line still as its printed words (marks.py needs to know where each word stands)."""
    grouped = token_lines(words)
    made = [_line(t, W, H) for t in grouped]
    if len(made) < 12:
        return grouped
    typical = sorted(l["w"] for l in made)[len(made) // 2]
    out = []
    for tokens, line in zip(grouped, made):
        if line["w"] < typical * 1.55 or line["h"] > 0.05 or len(tokens) < 4:
            out.append(tokens)
            continue
        spans = [_box(t, W, H) for t in tokens]
        gaps = [spans[k][0] - (spans[k - 1][0] + spans[k - 1][2]) for k in range(1, len(spans))]
        usual = max(sorted(gaps)[len(gaps) // 2], 0.001)
        pieces = [[tokens[0]]]
        for k in range(1, len(tokens)):
            if gaps[k - 1] > usual * 2.6 and gaps[k - 1] > 0.009:
                pieces.append([])
            pieces[-1].append(tokens[k])
        out.extend(pieces)
    return out


def page_text(lines):
    """A tall gap between two lines means a new paragraph (as on the Mac)."""
    out, bottom, height = [], None, 0
    for l in lines:
        if bottom is not None and l["y"] - bottom > max(height, l["h"]) * 0.8:
            out.append("")
        out.append(l["text"])
        bottom, height = l["y"] + l["h"], l["h"]
    return "\n".join(out)


def colour_map(img):
    """A coarse map of the page: for each cell how bright (0-9) and how coloured (0-9). Paper is bright and
    uncoloured; photographs and book covers are not."""
    from PIL import Image
    W, H = img.size
    gw, gh = 110, max(20, min(240, int(round(110.0 * H / W))))
    small = img.resize((gw, gh), Image.BOX).convert("RGB")
    bright, colour = [], []
    for r, g, b in small.getdata():
        hi, lo = max(r, g, b), min(r, g, b)
        bright.append(str(min(9, int(hi / 255.0 * 10))))
        colour.append(str(min(9, int(((hi - lo) / float(hi) if hi else 0) * 10))))
    return {"w": gw, "h": gh, "bright": "".join(bright), "colour": "".join(colour)}


def upright(path):
    """The photo as it is meant to be seen (the camera's turn applied), no larger than Google needs."""
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    if max(img.size) > MAX_SIDE:
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    return img


def _save(img, path):
    if path.lower().endswith(".png"):
        img.save(path, format="PNG")
    else:
        img.save(path, format="JPEG", quality=94)


def read(path, ask, seen=None):
    """Returns (pages, what was done to a photo that was lying the wrong way, or ''). seen: a dict that is given the
    printed words of each line and the turn made, for marks.py."""
    img = upright(path)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    words = words_of(ask(buf.getvalue()))
    W, H = img.size
    deg = turn_of(words)
    if deg:
        words = turned_words(words, deg, W, H)
        img = img.rotate(deg, expand=True)
        W, H = img.size
    _save(img, path)
    lines = lines_of(words, W, H)
    if seen is not None:
        seen.update(tokens=line_tokens(words, W, H), size=(W, H), turned=deg)
    lines.sort(key=lambda l: (l["y"], l["x"]))
    what = "" if not deg else "upside down" if deg == 180 else "on its side"
    return [{"page": 1, "text": page_text(lines), "ocr": True, "lines": lines, "aspect": W / float(H),
             "px": H, "map": colour_map(img)}], what


# ------------------------------------------------------------------ a closer look at parts of a photo (pageplan.py)
SHEET_MAX = 4096                                   # the tallest picture sent; more regions go in another
SHEET_GAP = 40                                     # white between two regions, so no line runs from one into the next
CROP_MAX_W = 2000


def read_regions(path, regions, ask):
    """The Mac's extract.read_regions, with Google: each region (x0, y0, x1, y1, scale), in fractions of the photo, is
    cut out and enlarged, and all of a photo's regions are stacked on one white sheet, so a closer look costs one
    request, not one per region. Google reads small print well, so the Mac's enlargements (made for its own reader)
    are toned down: x2 becomes x1.33, x6 becomes x3. Returns one list of lines per region, positioned on the photo."""
    from PIL import Image
    out = [[] for _ in regions]
    if not regions:
        return out
    img = Image.open(path).convert("RGB")
    W, H = img.size
    crops = []                                     # (region index, crop box in pixels, enlargement, picture)
    for i, (x0, y0, x1, y1, scale) in enumerate(regions):
        box = (int(max(0.0, x0) * W), int(max(0.0, y0) * H), int(math.ceil(min(1.0, x1) * W)), int(math.ceil(min(1.0, y1) * H)))
        bw, bh = box[2] - box[0], box[3] - box[1]
        if bw < 4 or bh < 4:
            continue
        s = max(1.0, min(float(scale) / 1.5, 3.0, CROP_MAX_W / float(bw), (SHEET_MAX - 2 * SHEET_GAP) / float(bh)))
        crops.append((i, box, s, img.crop(box).resize((max(1, int(bw * s)), max(1, int(bh * s))), Image.LANCZOS)))
    sheets, sheet, height = [], [], SHEET_GAP
    for c in crops:
        if sheet and height + c[3].size[1] + SHEET_GAP > SHEET_MAX:
            sheets.append(sheet)
            sheet, height = [], SHEET_GAP
        sheet.append((c, height))
        height += c[3].size[1] + SHEET_GAP
    if sheet:
        sheets.append(sheet)
    for sheet in sheets:
        SW = max(c[3].size[0] for c, _ in sheet) + 2 * SHEET_GAP
        SH = sheet[-1][1] + sheet[-1][0][3].size[1] + SHEET_GAP
        page = Image.new("RGB", (SW, SH), "white")
        for c, top in sheet:
            page.paste(c[3], (SHEET_GAP, top))
        buf = io.BytesIO()
        page.save(buf, "JPEG", quality=92)
        for l in lines_of(words_of(ask(buf.getvalue())), SW, SH):
            lx, ly, lw, lh = l["x"] * SW, l["y"] * SH, l["w"] * SW, l["h"] * SH
            mid = ly + lh / 2
            for (i, box, s, pic), top in sheet:
                if not top <= mid < top + pic.size[1]:
                    continue
                if ly < top - 0.3 * lh or ly + lh > top + pic.size[1] + 0.3 * lh:
                    break                          # runs across two regions: not one line of either
                px, py = (lx - SHEET_GAP) / s + box[0], (ly - top) / s + box[1]
                out[i].append(dict(l, x=px / W, y=py / H, w=lw / s / W, h=lh / s / H))
                break
    for lines in out:
        lines.sort(key=lambda l: (l["y"], l["x"]))
    return out


def fingerprint(jpeg):
    """A picture's size and a coarse 16 x 16 grey copy: the same picture saved by another JPEG encoder still matches.
    Used only by the test page, to find the stand-in reply kept for a picture."""
    from PIL import Image
    img = Image.open(io.BytesIO(jpeg))
    return [img.size[0], img.size[1]] + list(img.convert("L").resize((16, 16), Image.BOX).getdata())


def fingerprint_distance(a, b):
    if abs(a[0] - b[0]) > 2 or abs(a[1] - b[1]) > 2:
        return float("inf")
    return sum(abs(x - y) for x, y in zip(a[2:], b[2:])) / float(len(a) - 2)
