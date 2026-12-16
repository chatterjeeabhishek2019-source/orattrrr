# -*- coding: utf-8 -*-
"""Articles the listener marked on the photo (17 Dec 2026, the user's proposal).

Finding where one article ends and the next begins was the step that went wrong most often on a newspaper page, and
everything after it inherited the mistake. Now the page is shown first, with outlines suggested; the listener corrects
them, and each article is cut out along its boundary, its neighbours painted over, and read on its own.

    suggest(lines, split)                 outlines to start from: [{"title", "parts": [box, ...]}]
    assign(tokens, size, articles)        which printed words belong to which marked article and part
    pictures(photo, parts, others)        the article's parts cut out, neighbours painted over
    request(parts)                        what Gemini is asked
    check(reading, lines)                 Google's reading of the same boundary against Gemini's: words made up, figures
                                          that differ, and (new, possible only inside a boundary) lines left out
    by_rules(parts, layout)               the article from Google's words alone, when there is no Gemini reading

A box is {"x", "y", "w", "h"} in fractions of the upright photo. An article may have several (an L-shaped story, a story
that goes round an advert); they are read in the order given. Runs the same in the browser and, for tests, on the Mac.
"""
import base64
import io
import re
import unicodedata

import arrange
import vision

SNAP = 0.6                                         # this much of a printed line inside a boundary: the whole line is in


# ---------------------------------------------------------------- outlines to start from
def _bounds(lines):
    x0, y0 = min(l["x"] for l in lines), min(l["y"] for l in lines)
    x1, y1 = max(l["x"] + l["w"] for l in lines), max(l["y"] + l["h"] for l in lines)
    return [x0, y0, x1, y1]


def _join_box(a, b):
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def _holds(b, l):
    cx, cy = l["x"] + l["w"] / 2.0, l["y"] + l["h"] / 2.0
    return b[0] <= cx <= b[2] and b[1] <= cy <= b[3]


def _letters(text):
    """Letters, digits and vowel signs only, in lower case: works for every script."""
    return "".join(ch for ch in arrange.ascii_digits(text).lower() if unicodedata.category(ch)[0] in "LMN")


def suggest(lines, found):
    """Outlines from the page as the app's own rules sort it (found: layout.split's result, or None). A first guess,
    for the listener to correct. A box grows only while it takes in next to none of another article's lines."""
    arts = []
    for a in (found or {}).get("articles") or []:
        cols = [c for c in a.get("columns") or [] if c]
        if not cols:
            continue
        title = re.sub(r"^⁣box⁣\w+⁣box⁣", "", a.get("title") or "")
        arts.append({"title": title, "cols": cols, "box": a.get("title", "") != title})
    everyone = [(n, l) for n, a in enumerate(arts) for c in a["cols"] for l in c]
    for n, a in enumerate(arts):                   # its headline stands above its columns: find those lines again
        whole, t = _bounds([l for c in a["cols"] for l in c]), _letters(a["title"])
        heads = [l for l in lines if len(_letters(l["text"])) > 2 and _letters(l["text"]) in t
                 and l["y"] < whole[3] and l["x"] < whole[2] + 0.02 and l["x"] + l["w"] > whole[0] - 0.02 and whole[1] - l["y"] < 0.2]
        a["head"] = heads if a["title"] and a["title"] != "Continued" else []
        everyone += [(n, l) for l in a["head"]]
    out = []
    for n, a in enumerate(arts):
        foreign = [l for k, l in everyone if k != n]
        mine = [l for k, l in everyone if k == n]

        def free(b):                               # on a photo taken at a slant a straight box clips a neighbour or two
            own = sum(1 for l in mine if _holds(b, l))
            return sum(1 for l in foreign if _holds(b, l)) <= 0.08 * own
        boxes = ([_bounds(a["head"])] if a["head"] else []) + [_bounds(c) for c in sorted(a["cols"], key=lambda c: _bounds(c)[0])]

        def overlap(p, q):                         # parts are read one after another, so two of one article never overlap
            w, h = min(p[2], q[2]) - max(p[0], q[0]), min(p[3], q[3]) - max(p[1], q[1])
            small = min((p[2] - p[0]) * (p[3] - p[1]), (q[2] - q[0]) * (q[3] - q[1]))
            return w > 0 and h > 0 and w * h > 0.04 * small
        merged = True
        while merged and len(boxes) > 1:
            merged = False
            for i in range(len(boxes)):
                for j in range(i + 1, len(boxes)):
                    b = _join_box(boxes[i], boxes[j])
                    if overlap(boxes[i], boxes[j]) or free(b):
                        boxes[i] = b
                        del boxes[j]
                        merged = True
                        break
                if merged:
                    break
        boxes = [b for b in boxes if (b[2] - b[0]) * (b[3] - b[1]) > 0.0004 or len(boxes) == 1]
        out.append({"title": a["title"] if a["title"] != "Continued" else "", "box": a["box"],
                    "parts": [box_of(b, 0.006) for b in boxes[:6]]})
    return out


def box_of(b, pad=0.0):
    x0, y0 = max(0.0, b[0] - pad), max(0.0, b[1] - pad * 0.6)
    x1, y1 = min(1.0, b[2] + pad), min(1.0, b[3] + pad * 0.6)
    return {"x": round(x0, 4), "y": round(y0, 4), "w": round(x1 - x0, 4), "h": round(y1 - y0, 4)}


def clean_articles(raw):
    """The boundaries as the page sent them, made safe: numbers in range, no empty boxes, side boxes after a story."""
    out = []
    for a in (raw or [])[:40]:
        parts = []
        for p in (a.get("parts") or [])[:12]:
            try:
                x0, y0 = max(0.0, float(p["x"])), max(0.0, float(p["y"]))
                x1, y1 = min(1.0, float(p["x"]) + float(p["w"])), min(1.0, float(p["y"]) + float(p["h"]))
            except (KeyError, TypeError, ValueError):
                continue
            if x1 - x0 > 0.005 and y1 - y0 > 0.003:
                parts.append({"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0, **({"cut": p["cut"], "cutBox": p["cutBox"]} if p.get("cut") and p.get("cutBox") else {})})
        if parts:
            out.append({"parts": parts, "side": bool(a.get("side"))})
    return out


# ---------------------------------------------------------------- whose words are whose
def _owner(cx, cy, rects):
    """The marked part a printed word stands in. A box drawn inside another (a side box in a story) has its own words;
    where two boundaries merely overlap at their edges, the word goes to the one it is deeper inside."""
    inside = [r for r in rects if r["x"] <= cx <= r["x"] + r["w"] and r["y"] <= cy <= r["y"] + r["h"]]
    if len(inside) < 2:
        return inside[0] if inside else None
    area = lambda r: r["w"] * r["h"]                                                # noqa: E731
    small = min(inside, key=area)

    def within(a, b):                              # how much of a lies in b
        w = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
        h = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
        return max(0.0, w) * max(0.0, h) / area(a)
    if all(r is small or within(small, r) >= 0.85 for r in inside):
        return small
    return max(inside, key=lambda r: min(cx - r["x"], r["x"] + r["w"] - cx, cy - r["y"], r["y"] + r["h"] - cy))


def assign(tokens, size, articles):
    """[[lines of part 1, lines of part 2, ...] for each article], and the printed lines that belong to nobody.
    tokens: vision.line_tokens. A hand-drawn edge clips words, so a line that is mostly inside is taken whole; a line
    Google ran across two articles is cut between them."""
    W, H = size
    rects = [dict(p, art=n, part=k) for n, a in enumerate(articles) for k, p in enumerate(a["parts"])]
    out, loose = [[[] for _ in a["parts"]] for a in articles], []
    for line in tokens:
        spots = []
        for t in line:
            x, y, w, h = vision._box(t, W, H)
            spots.append((_owner(x + w / 2.0, y + h / 2.0, rects), sum(len(q["text"]) for q in t)))
        total = float(sum(n for _, n in spots)) or 1.0
        share = {}
        for r, n in spots:
            key = (r["art"], r["part"]) if r else None
            share[key] = share.get(key, 0) + n / total
        owned = {k: v for k, v in share.items() if k is not None}
        best = max(owned, key=owned.get) if owned else None
        # with two parts of one article side by side, a line across both is judged by the article
        if best is not None and sum(v for k, v in owned.items() if k[0] == best[0]) >= SNAP:
            keys = [(r["art"], r["part"]) if r and (r["art"] != best[0]) and owned[(r["art"], r["part"])] >= 0.2 else
                    (r["art"], r["part"]) if r and r["art"] == best[0] else best for r, _ in spots]
        elif best is None or (len(owned) == 1 and owned[best] < 0.25):
            keys = [None] * len(spots)
        else:
            keys = [(r["art"], r["part"]) if r else None for r, _ in spots]
        at = 0
        while at < len(line):
            end = at
            while end < len(line) and keys[end] == keys[at]:
                end += 1
            made = vision._line(line[at:end], W, H)
            (loose if keys[at] is None else out[keys[at][0]][keys[at][1]]).append(made)
            at = end
    for a in out:
        for p in a:
            p.sort(key=lambda l: (l["y"], l["x"]))
    return out, loose


# ---------------------------------------------------------------- the pictures Gemini reads
def _paper(piece):
    """The colour of the paper in a piece of the page: a bright part of what is there (print is dark on light)."""
    n, out = piece.size[0] * piece.size[1], []
    hist = piece.histogram()
    for c in range(3):
        left, v = n * 0.2, 255
        while v > 0 and left > 0:
            left -= hist[c * 256 + v]
            v -= 1
        out.append(v)
    return tuple(out)


def cut_out(photo, part, mine, others):
    """One part cut from the upright photo, with room for every line that belongs to it and the lines of its
    neighbours painted over. part may bring a sharper cut of its own (made by the page from a photo larger than the
    app keeps): {"cut": base64 JPEG, "cutBox": where on the page it is}."""
    from PIL import Image, ImageDraw
    b = [part["x"], part["y"], part["x"] + part["w"], part["y"] + part["h"]]
    if mine:
        own = _bounds(mine)
        b = _join_box(b, [own[0] - 0.004, own[1] - 0.003, own[2] + 0.004, own[3] + 0.003])
    b = [max(0.0, b[0]), max(0.0, b[1]), min(1.0, b[2]), min(1.0, b[3])]
    img, ox, oy, pw, ph = photo, 0.0, 0.0, 1.0, 1.0
    if part.get("cut"):
        try:
            c = part["cutBox"]
            big = Image.open(io.BytesIO(base64.b64decode(part["cut"]))).convert("RGB")
            if c["x"] <= b[0] + 0.002 and c["y"] <= b[1] + 0.002 and c["x"] + c["w"] >= b[2] - 0.002 and c["y"] + c["h"] >= b[3] - 0.002 \
                    and big.size[0] > c["w"] * photo.size[0] * 1.05:
                img, ox, oy, pw, ph = big, c["x"], c["y"], c["w"], c["h"]
        except Exception:                          # the sharper cut is a bonus: the kept photo will do
            pass
    W, H = img.size
    at = lambda x, y: (int(round((x - ox) / pw * W)), int(round((y - oy) / ph * H)))                  # noqa: E731
    x0, y0 = at(b[0], b[1])
    x1, y1 = at(b[2], b[3])
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    out = img.crop((x0, y0, max(x0 + 8, x1), max(y0 + 8, y1))).convert("RGB")
    clean, draw = out.copy(), ImageDraw.Draw(out)

    def place(l, dx=0.0, dy=0.0):
        a, c = at(l["x"] - dx, l["y"] - dy), at(l["x"] + l["w"] + dx, l["y"] + l["h"] + dy)
        return (max(0, a[0] - x0), max(0, a[1] - y0), min(out.size[0], c[0] - x0), min(out.size[1], c[1] - y0))
    painted = False
    for l in others:
        r = place(l, 0.002, 0.0)
        if r[2] - r[0] > 1 and r[3] - r[1] > 1:
            draw.rectangle((r[0], r[1], r[2] - 1, r[3] - 1), fill=_paper(clean.crop(r)))
            painted = True
    if painted:                                    # boxes of slanted lines reach into each other: the article's own print stays
        for l in mine:
            r = place(l, 0.001, 0.0)
            if r[2] - r[0] > 1 and r[3] - r[1] > 1:
                out.paste(clean.crop(r), (r[0], r[1]))
    return out


MARK_SYSTEM = """You are the eyes of a reading tool for a listener in India with poor eyesight. The listener drew a boundary round ONE article on a photo of a newspaper or magazine page. You are given that article only, cut out of the page: one part, or several parts in the order they are read (the story continues from one part to the next). Print that belongs to neighbouring articles has been painted over in the colour of the paper; ignore those blank patches and any sliver of print beside them. Transcribe the article so that it can be read aloud.

Return one JSON object:
  "header": every piece of print inside the pictures that you did NOT put in the article, each copied as a short string: photo captions, photo credits, pull quotes (large-type quotations that repeat the article's own words), advertisements, page furniture. This list is used to check that nothing was missed, so leave nothing out of both. May be empty
  "articles": the article as ONE entry of "kind" "article": {"headline": its headline as printed, on one line ("" if it has none, for example when it continues from another page), "paras": [its paragraphs in reading order], "kind": "article", "with": ""}. Only if the pictures also hold a box that goes with it (a data or "key numbers" box, a table, a highlights list, a short side note), usually on a tint, in a frame or in another typeface: that box as its own entry after the article, each row or item one paragraph, "kind" "box" ("highlights" for a list of key points, "quote" for a quotation set apart that is NOT repeated in the text), its label if any as "headline", and "with" the article's headline

Copying rules (most important):
- Copy the words exactly as printed: the same spelling, names, numbers, dates, currency signs (₹, $, Rs) and punctuation. Do not correct, modernise, translate, summarise, shorten or add anything.
- Copy ALL of the article, from its first word to its last. Do not stop early and do not skip a paragraph or a column.
- Each printed paragraph is one string. Join a word broken by a hyphen at the end of a line ("hospi-" + "tality" -> "hospitality"); keep real hyphens ("well-known").
- The standfirst (the sentence or two under the headline) and the byline are the first paragraphs. A subheading inside the article is a paragraph of its own.
- Body text runs down one column, then continues at the top of the next column.
- If a word cannot be made out, write [?] in its place. Never guess a figure: an amount or number you cannot read clearly is [?].
- If text runs off the edge of the photo or is hidden, end that paragraph with [cut off].
- Hindi or other scripts: copy them in their own script."""

# The page readers, then more of Google's Flash models: one request per article uses up a model's free day sooner.
READERS = arrange.READERS + ("gemini-3.7-flash", "gemini-3.6-flash")


def _jpeg(im, q):
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=q)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def request(cuts):
    """The request that asks Gemini to read one article. cuts: its parts (cut_out), in reading order. As for a whole page
    (arrange.page_parts): each part whole for its layout, then overlapping close-ups for the words."""
    from PIL import Image
    grids, size = [], 1.0
    while True:                                    # close-ups of about the same size of print, at most 16 in all
        grids = [(max(1, int(round(c.size[0] / (arrange.TILE_W * size)))), max(1, int(round(c.size[1] / (arrange.TILE_H * size))))) for c in cuts]
        if sum(a * b for a, b in grids if a * b > 1) <= arrange.MAX_TILES:
            break
        size *= 1.12
    parts, n, several = [], 1, len(cuts) > 1
    for k, (cut, (cols, rows)) in enumerate(zip(cuts, grids)):
        name = "part %d of %d of the article" % (k + 1, len(cuts)) if several else "the article"
        whole = cut
        if max(whole.size) < 1100:                 # a small piece is shown enlarged
            s = 1100.0 / max(whole.size)
            whole = whole.resize((max(1, int(whole.size[0] * s)), max(1, int(whole.size[1] * s))), Image.LANCZOS)
        elif max(whole.size) > 2048:
            whole = whole.copy()
            whole.thumbnail((2048, 2048), Image.LANCZOS)
        parts.append({"text": "Picture %d is %s%s." % (n, name, ", whole: use it for the layout (the headline, the columns and their order)" if cols * rows > 1 else "")})
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": _jpeg(whole, 90)}})
        n += 1
        if cols * rows < 2:
            continue
        W, H = cut.size
        for r in range(rows):
            for c in range(cols):
                box = (int(max(0.0, c / float(cols) - arrange.OVERLAP_X) * W), int(max(0.0, r / float(rows) - arrange.OVERLAP_Y) * H),
                       int(min(1.0, (c + 1.0) / cols + arrange.OVERLAP_X) * W), int(min(1.0, (r + 1.0) / rows + arrange.OVERLAP_Y) * H))
                parts.append({"text": "Picture %d: close-up of row %d of %d, column %d of %d of %s (it overlaps its neighbours)." % (
                    n, r + 1, rows, c + 1, cols, "part %d" % (k + 1) if several else "it")})
                parts.append({"inlineData": {"mimeType": "image/jpeg", "data": _jpeg(cut.crop(box), 90)}})
                n += 1
    parts.append({"text": "Transcribe this article. Read every word from the close-ups, where the print is sharp. Text in the overlaps appears in two close-ups: write it once."
                  if n > len(cuts) + 1 else "Transcribe this article."})
    body = arrange.read_request(parts)
    body["systemInstruction"] = {"parts": [{"text": MARK_SYSTEM}]}
    return body


# ---------------------------------------------------------------- what came back
def one_article(reading):
    """The listener said this is one article: if Gemini still found two in it, the second goes on from the first, its
    headline as a paragraph. Boxes inside the boundary stay apart."""
    main, boxes = None, []
    for a in reading["articles"]:
        if a["kind"] != "article":
            boxes.append(a)
        elif main is None:
            main = a
        else:
            main["paras"] += ([a["headline"]] if a["headline"] else []) + a["paras"]
    if main is None:                               # only boxes: the first is what was marked
        main = dict(boxes.pop(0), kind="article")
    return {"header": reading["header"], "articles": [main] + boxes}


def _shingles(s, k=6):
    return set(s[i:i + k] for i in range(len(s) - k + 1))


def left_out(lines, reading, k=8):
    """Passages Google read inside the boundary that are in neither the article nor Gemini's list of what it left out.
    lines: column by column. A letter counts as there when some run of eight letters around it is in Gemini's text, so a
    misread letter here and there does not matter, and a narrow column of two-word lines is judged like a wide one."""
    texts = list(reading["header"]) + [t for a in reading["articles"] for t in [a["headline"]] + a["paras"]]
    have = _shingles("\n".join(_letters(t) for t in texts), k) | _shingles(_letters(" ".join(texts)), k)
    heights = sorted(l["h"] for l in lines)
    usual = heights[len(heights) // 2] if heights else 0
    bits = [_letters(l["text"]) for l in lines]
    whole = "".join(bits)
    there = bytearray(len(whole))
    for i in range(len(whole) - k + 1):
        if whole[i:i + k] in have:
            there[i:i + k] = b"\1" * k
    runs, run, at = [], [], 0
    for l, b in zip(lines, bits):
        found = sum(there[at:at + len(b)])
        at += len(b)
        if not b or l.get("c", 1.0) < 0.6 or not 0.6 * usual <= l["h"] <= 2.2 * usual:
            continue                               # hardly read at all, or lettering in a picture: it tells nothing
        if found < 0.4 * len(b) and (not run or (abs(l["x"] - run[-1]["x"]) < 0.06 and -0.001 <= l["y"] - run[-1]["y"] < 5 * usual)):
            run.append(l)
            continue
        runs.append(run)
        run = [l] if found < 0.4 * len(b) else []
    runs.append(run)
    out = []
    for r in runs:
        text = re.sub(r"(\w)-\s+(\w)", r"\1\2", " ".join(l["text"] for l in r)).strip()
        if len(_letters(text)) >= 20:
            out.append({"text": text, "lines": len(r)})
    return out


def by_columns(lines):
    """One part's lines, column by column, so that a passage stays together (Google's lines run across the page)."""
    cols = []
    for l in sorted(lines, key=lambda l: (l["y"], l["x"])):
        home = next((c for c in cols if abs(c[-1]["x"] - l["x"]) < 0.03), None)
        if home is None:
            cols.append([l])
        else:
            home.append(l)
    return [l for c in sorted(cols, key=lambda c: c[0]["x"]) for l in c]


def check(reading, parts):
    """Gemini's reading of one marked article against Google's reading of the same boundary. parts: assign()'s lines.
    Returns {"articles": [{title, paras}], ...what was found}. Raises ArrangeError when the two do not match."""
    lines = [l for p in parts for l in by_columns(p)]
    if not lines:
        raise arrange.ArrangeError("there is no print inside this boundary")
    reading = one_article(reading)
    theirs = _shingles(_letters(" ".join(l["text"] for l in lines)), 5)
    ours = _shingles(_letters(" ".join(t for a in reading["articles"] for t in [a["headline"]] + a["paras"])), 5)
    match = sum(1 for s in ours if s in theirs) / float(len(ours) or 1)
    if match < 0.5:
        raise arrange.ArrangeError("Gemini's reading matched Google's for only %d%% of it" % round(match * 100))
    seen = arrange.Seen(lines)
    doubts = arrange.unseen(reading, seen)
    words = sum(len(re.findall(r"[A-Za-z0-9]+", t)) for a in reading["articles"] for t in [a["headline"]] + a["paras"])
    invented = [d for d in doubts if not d[0].isdigit()]                           # figures are judged one by one below
    if len(invented) > max(4, 0.004 * words):      # a short article has few words, so the page's 0.2% would be too strict
        raise arrange.ArrangeError("%d of Gemini's words were not on the page as Google read it" % len(invented))
    missing = left_out(lines, reading)
    confirmed, held = arrange.check_figures(reading, seen)
    arts = []
    for a in reading["articles"]:
        arts.append({"kind": a["kind"], "title": a["headline"], "paras": a["paras"]})
    return {"articles": arts, "confirmed": confirmed, "held": held, "missing": missing,
            "cut": sum(1 for a in arts for p in a["paras"] if p.endswith("(the rest is cut off in the photo)")),
            "doubts": invented, "match": round(match, 3)}


def by_rules(parts, layout, colour_map=None):
    """The article from Google's words alone, put in order by the app's own rules, part by part."""
    title, paras = "", []
    for k, lines in enumerate(parts):
        if not lines:
            continue
        got = None
        try:
            got = layout.split([dict(l) for l in lines], colour_map, None, min_articles=1) if len(lines) > 5 else None
        except Exception:
            got = None
        took = []
        for a in (got or {}).get("articles") or []:
            name = re.sub(r"⁣box⁣\w+⁣box⁣", "", a["title"] or "")
            if not title and not paras and not took and name:
                title = name
            elif name and name != "Continued":
                took.append(name)
            took += a["paras"]
        words = len(_letters(" ".join(took) + title))
        if not took or words < 0.6 * len(_letters(" ".join(l["text"] for l in lines))):    # the rules dropped too much: all of it, in order
            took = []
            heights = sorted(l["h"] for l in lines)
            body = heights[len(heights) // 2]
            heads = [l for l in lines if l["h"] > 1.6 * body and len(l["text"]) > 3][:4] if k == 0 else []
            title = " ".join(l["text"] for l in heads) if heads else ("" if k == 0 else title)
            rest = [l for l in lines if not any(l is h for h in heads)]
            took = layout._text_from_columns(layout._columns(rest)) if rest else []
        paras += took
    return {"kind": "article", "title": re.sub(r"\s+", " ", title).strip(), "paras": paras}
