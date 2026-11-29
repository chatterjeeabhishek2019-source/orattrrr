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
    grouped = token_lines(words)
    made = [_line(t, W, H) for t in grouped]
    if len(made) < 12:
        return made
    typical = sorted(l["w"] for l in made)[len(made) // 2]
    out = []
    for tokens, line in zip(grouped, made):
        if line["w"] < typical * 1.55 or line["h"] > 0.05 or len(tokens) < 4:
            out.append(line)
            continue
        spans = [_box(t, W, H) for t in tokens]
        gaps = [spans[k][0] - (spans[k - 1][0] + spans[k - 1][2]) for k in range(1, len(spans))]
        usual = max(sorted(gaps)[len(gaps) // 2], 0.001)
        pieces = [[tokens[0]]]
        for k in range(1, len(tokens)):
            if gaps[k - 1] > usual * 2.6 and gaps[k - 1] > 0.009:
                pieces.append([])
            pieces[-1].append(tokens[k])
        out.extend([line] if len(pieces) == 1 else [_line(p, W, H) for p in pieces])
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


def read(path, ask):
    """Returns (pages, what was done to a photo that was lying the wrong way, or '')."""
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
    lines.sort(key=lambda l: (l["y"], l["x"]))
    what = "" if not deg else "upside down" if deg == 180 else "on its side"
    return [{"page": 1, "text": page_text(lines), "ocr": True, "lines": lines, "aspect": W / float(H),
             "px": H, "map": colour_map(img)}], what
