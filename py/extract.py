# -*- coding: utf-8 -*-
"""Turns a file, a web link or pasted text into paragraphs and sentences.

Everything here runs on this Mac. Fetching a web link sends only the link.
"""
import difflib
import json
import os
import re
import statistics
import subprocess
import sys
import urllib.error
import urllib.request
from html.parser import HTMLParser

import director
import layout
import repair
import rules

HERE = os.path.dirname(os.path.abspath(__file__))
HELPER = os.path.join(HERE, "extract.js")

PDF_LIKE = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".heic")
IMAGE_LIKE = (".png", ".jpg", ".jpeg", ".tif", ".tiff")
WORD_LIKE = (".docx", ".doc", ".rtf", ".odt")
TEXT_LIKE = (".txt", ".md")

ABBREV_END = re.compile(
    r"(?:\b(?i:Mr|Mrs|Ms|Dr|Prof|Shri|Smt|Sri|St|No|Nos|Rs|vs|approx|govt|cr|Ltd|Pvt|Co|Inc|Jr|Sr|"
    r"dt|dtd|ref|dept|amt|i\.e|e\.g|etc|viz)|\b[A-Z])\.$")


class LoadError(Exception):
    pass


# ---------------------------------------------------------------- text shaping

def clean(text):
    text = text.replace("\u00a0", " ").replace("\u200b", "").replace("\r", "").replace("\f", "\n")
    text = re.sub(r"(?m)^[ \t]*[•▪◦●○■□➢➤✓✔‣⁃*][ \t]+", "", text)      # bullet glyphs
    text = re.sub(r"(?m)^[ \t]+|[ \t]+$", "", text)
    text = re.sub(r"[ ]*\t+[ ]*", "; ", text)                           # table cells
    return re.sub(r" +", " ", text)


def paragraphs_from_lines(text):
    """PDF text arrives one visual line at a time. Rejoin lines into paragraphs."""
    blocks = []
    for chunk in re.split(r"\n\s*\n", clean(text)):
        lines = [l.strip() for l in chunk.split("\n") if l.strip()]
        if not lines:
            continue
        typical = statistics.median(len(l) for l in lines) if len(lines) > 2 else 0
        cur = ""
        for i, line in enumerate(lines):
            if cur.endswith("-") and line[:1].islower():
                cur = cur[:-1] + line
            else:
                cur = (cur + " " + line).strip()
            last = i == len(lines) - 1
            short = typical and len(line) < typical * 0.72
            ends = line[-1:] in ".!?:।\"”"
            next_bullet = (not last) and re.match(r"^(?:[•\-–*]|\(?\d{1,2}[.)])\s", lines[i + 1])
            if last or (short and ends) or next_bullet:
                blocks.append(cur)
                cur = ""
        if cur:
            blocks.append(cur)
    return blocks


def sentences(paragraph):
    pieces = re.split(r"(?<=[.!?।])[\"”’)]*\s+(?=[\"“‘(]?[A-Z0-9₹ऀ-ॿ])", paragraph.strip())
    out = []
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        if out and (ABBREV_END.search(out[-1]) or re.fullmatch(r"\(?\d{1,2}[.)]", out[-1])):    # "1." belongs to its item
            out[-1] += " " + piece
        else:
            out.append(piece)
    # A song or quotation in another Indian language, typed in English letters, becomes a sentence
    # of its own so that it can be read in that language.
    return [part for piece in out for part in director.split_foreign(piece)]


# A price read from a photo. The rupee sign is often read as another character, usually a digit
# ("₹4,550" comes back as "14,550"), so a price without a sign cannot be trusted. It is marked
# "₹?" and the reader says "amount unclear" instead of a figure that may be wrong.
_PRICE_WORD = re.compile(r"(?i)\b(?:priced|prices?|costs?|costing|worth|upwards\s+of|starting\s+at|affair\s+at|"
                         r"fees?|charges?|charged|pay(?:ing)?|paid|spen[dt]|spending|bill|budget|"
                         r"menu\s+at|meal\s+at|tickets?|passe?s?|fares?|admission|entry|subscriptions?|"
                         r"rent|salary|stipend|grants?)\b(?:\W+\w+){0,3}?\W*$")
_FIGURE = re.compile(r"(?<![\w\u20b9$.,])([TKtkIl]?)(\d{1,3}(?:,\d{2,3})+)(?!\d|,\d)")
# A price of four or more digits set without thousands commas ("priced at 2100", where the print says "₹100" and the sign
# came back as a 2). Three digits ("priced at 450") cannot hide a sign read as a digit.
_BARE = re.compile(r"(?<![\w\u20b9$.,/:\-])([TKtkIl]?)(\d{4,6})(?![\d%]|[.,]\d|\s*(?:per\s*cent|percent)\b)")
_SIGNED = re.compile(r"(?i)(?:\u20b9|rs\.?|inr|rupees?|\$|usd|us\$|eur|\u00a3)\s*$")
_WHEN = re.compile(r"(?i)\b(?:in|since|until|till|by|year|years|from|during|around|circa|c\.)\s*$")


def mark_unclear_amounts(text):
    """Mark prices that follow a price word but carry no currency sign: ₹?14,550, ₹?2100."""
    def mark(m, bare=False):
        before = text[max(0, m.start() - 40):m.start()]
        if _SIGNED.search(before) or not _PRICE_WORD.search(before):
            return m.group(0)
        if bare and _WHEN.search(before):
            return m.group(0)                 # "fees went up in 2019": a year, not a price
        return "\u20b9?" + m.group(2)
    text = _FIGURE.sub(mark, text)
    return _BARE.sub(lambda m: mark(m, True), text)


def build(title, source, blocks, notes=None):
    """blocks: list of (page, ocr, paragraph_text) or
    (page, ocr, paragraph_text, article_number_or_None, is_headline)."""
    paras = []
    for block in blocks:
        page, ocr, text = block[:3]
        article, headline = (block[3], block[4]) if len(block) > 3 else (None, False)
        if ocr and not headline:
            text = mark_unclear_amounts(text)
        s = [text.strip()] if headline else sentences(text)
        if s and s[0]:
            para = {"page": page, "ocr": ocr, "sentences": s}
            if article is not None:
                para["article"] = article
            if headline:
                para["headline"] = True
            paras.append(para)
    if not paras:
        raise LoadError("No readable text was found.")
    pages = sorted({p["page"] for p in paras})
    notes = list(notes or [])
    doubtful = [m.group(0)[2:].strip() for p in paras for s in p["sentences"] for m in director.UNCLEAR.finditer(s)]
    if doubtful:
        notes.append("%d amount%s in this photo may have lost the rupee sign (it is often read as a digit, so \"\u20b94,550\" "
                     "can come back as \"14,550\"). %s shown as \u20b9? and read aloud as \"amount unclear\": %s. "
                     "Check %s against the page." % (len(doubtful), "" if len(doubtful) == 1 else "s",
                                                     "It is" if len(doubtful) == 1 else "They are", ", ".join(doubtful),
                                                     "it" if len(doubtful) == 1 else "them"))
    return {"title": title, "source": source, "paras": paras, "pages": pages, "notes": notes}


def article_document(title, source, pages, splits, notes):
    """pages: the page list from the page reader. splits: for each page, the result of
    layout.split (or of the AI tidy), or None for a page read as plain text."""
    blocks, articles = [], []
    for p, found in zip(pages, splits):
        if not found:
            for para in paragraphs_from_lines(p["text"]):
                blocks.append((p["page"], p["ocr"], para))
            continue
        for para in found["header"]:
            if re.fullmatch(r"[\d\s.]+", para):               # a page number is not something to read
                continue
            blocks.append((p["page"], True, para))
        for a in found["articles"]:
            n = len(articles)
            articles.append({"title": a["title"], "page": p["page"], "columns": a.get("columns") or [], "front": a.get("front") or 0,
                             "verified": False,
                             **({"continued": True} if a.get("continued") else {}),
                             **({"box": True} if a.get("box") else {})})
            if not a.get("continued"):
                blocks.append((p["page"], True, a["title"], n, True))
            for para in a["paras"]:
                blocks.append((p["page"], True, para, n, False))
    # Tidy what was recognised from a photo or scan: joined words, misread names, lost first letters.
    seen = [i for i, b in enumerate(blocks) if b[1]]
    for i, text in zip(seen, repair.fix([blocks[i][2] for i in seen])):
        blocks[i] = (blocks[i][0], blocks[i][1], text) + tuple(blocks[i][3:])
    for a in articles:
        a["title"] = repair.split_glued(a["title"])
    # Read each article through for a name spelt two ways (no cloud needed).
    import review
    notes = list(notes or [])
    for n, a in enumerate(articles):
        idx = [i for i, b in enumerate(blocks) if len(b) > 3 and b[3] == n and not b[4]]
        fixed, found = review.local_names([blocks[i][2] for i in idx])
        for i, text in zip(idx, fixed):
            blocks[i] = blocks[i][:2] + (text,) + blocks[i][3:]
        if found:
            notes.append("Names in \u201c%s\u201d: %s." % (a["title"], "; ".join(found)))
    doc = build(title, source, blocks, notes)
    if articles:
        doc["articles"] = articles
        doc["layout"] = [{"page": p["page"], "text": p["text"], "lines": p.get("lines") or [], "map": p.get("map"),
                          **({"aspect": p["aspect"]} if p.get("aspect") else {})}
                         for p in pages if p.get("lines")]
    return doc


# ---------------------------------------------------------------- files

def _readable(line, page_px):
    """Was this line really read, or is it a guess at text too small or blurred to see?
    The recogniser reports how sure it is: 1.0 for clear text, 0.5 or 0.3 for guesses."""
    sure = line.get("c", 1)
    if sure >= 0.6:
        return True
    # Display lettering (a headline in a stylised face, a large drop capital) is never too small to read; the
    # recogniser is only less sure of it because the letters are unusual.
    if line["h"] >= 0.02 and sure >= 0.4 and len(line["text"].strip()) >= 3:
        return True
    if sure < 0.4:
        return False
    if page_px and line["h"] * page_px < 13:          # only a few pixels tall
        return False
    words = re.findall(r"[A-Za-z]{3,}", line["text"])
    if bool(words) and sum(director._known(w) for w in words) >= 0.6 * len(words):
        return True
    # A short line of capitalised words is most likely a name (a writer's byline), which
    # no word list will recognise.
    parts = line["text"].split()
    # (a middle initial, as in "Kevin T Dugan", counts as one of the words)
    return (2 <= len(parts) <= 4 and all(re.fullmatch(r"[A-Z][A-Za-z.'’]+|[A-Z]\.?", w) for w in parts)
            and sum(len(w) > 2 for w in parts) >= 2)


def _column_tail(line, lines, page_px):
    """A short scrap the recogniser was only half sure of ('Buffett."', 'is,"') that sits directly under a clearly read line
    of the same column is the end of that paragraph or the start of the next line, not noise: a name or a lone short word
    simply is not in the word list. Dropping it cut quotes short ("people think Warren")."""
    text = line["text"].strip()
    if line.get("c", 1) < 0.4 or not text or len(text.split()) > 4 or len(text) > 30:
        return False
    if page_px and line["h"] * page_px < 13:
        return False
    if not re.search(r"[A-Za-z]{2,}", text):
        return False
    for p in lines:
        if p is line or p.get("c", 1) < 0.6 or p["w"] < 0.08 or len(p["text"].strip()) < 20:
            continue
        # (same size of type as the line above: a taller box is a garbled reading around a large capital, "B forthe cur")
        if (abs(p["x"] - line["x"]) < 0.013 and 0 < line["y"] - p["y"] <= 1.6 * max(p["h"], line["h"]) + 0.002
                and line["h"] <= 1.35 * p["h"]):
            # a closing double quote read as two asterisks ('Buffett.**')
            line["text"] = re.sub(r"\*\*$", "”", text)
            return True
    return False


def _split_at_bars(lines):
    """Two neighbouring columns read as one line, with the printed column rule between them read as "|"
    ("1996 gathering at the Holiday Inn | tions. While some..."). Cut it at the bar; each piece's position is
    estimated from its share of the characters."""
    if len(lines) < 12:
        return lines
    widths = sorted(l["w"] for l in lines)
    typical = widths[len(widths) // 2]
    out = []
    for l in lines:
        parts = [s.strip() for s in re.split(r"\s+\|\s+", l["text"])]
        if len(parts) < 2 or l["w"] < 1.5 * typical or any(len(s) < 4 for s in parts):
            out.append(l)
            continue
        total, at = len(l["text"]), 0
        for s in parts:
            start = l["text"].find(s, at)
            out.append(dict(l, text=s, x=l["x"] + l["w"] * start / total, w=l["w"] * len(s) / total))
            at = start + len(s)
    return out


def looks_garbled(text):
    """Old Hindi fonts (Kruti Dev and similar) extract as symbol soup."""
    letters = [c for c in text if not c.isspace()]
    if len(letters) < 200:
        return False
    odd = sum(1 for c in letters if c in "[]{}|\\^~`<>=+@#$" or 0xC0 <= ord(c) <= 0xFF)
    return odd / len(letters) > 0.12


def _ocr(path):
    r = subprocess.run(["osascript", "-l", "JavaScript", HELPER, path], capture_output=True, timeout=900)
    if r.returncode != 0:
        raise LoadError("This file could not be opened.")
    return json.loads(r.stdout.decode("utf-8"))


def read_regions(path, regions):
    """Zoomed re-reading: each region (x0, y0, x1, y1, scale), in fractions of the photo, is cut out, enlarged and read
    on its own (extract.js --regions). Returns one list of lines per region, positioned on the whole photo."""
    import tempfile
    if not regions:
        return []
    fd, spec = tempfile.mkstemp(suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump([list(r) for r in regions], f)
        r = subprocess.run(["osascript", "-l", "JavaScript", HELPER, "--regions", path, spec], capture_output=True,
                           timeout=60 + 15 * len(regions))
        if r.returncode != 0:
            return [[] for _ in regions]
        return json.loads(r.stdout.decode("utf-8"))
    except Exception:
        return [[] for _ in regions]
    finally:
        os.remove(spec)


MAX_TILES = 48


def _overlap_share(a, b):
    """How much two line boxes cover each other: (share of the shorter's height, share of the narrower's width)."""
    oy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    return (max(0.0, oy) / max(1e-6, min(a["h"], b["h"])), max(0.0, ox) / max(1e-6, min(a["w"], b["w"])))


def _known_words(text):
    words = re.findall(r"[A-Za-z]{3,}", text)
    return sum(director._known(w.lower()) for w in words), len(words)


def zoom_pass(path, page):
    """Read the photo again in overlapping tiles about one column wide and thirty lines tall, each on its own and
    enlarged where the type is small. Read as a whole, the recogniser drops some lines outright (italic titles: the
    Tips Music page of 5 Dec 2026 lost "HMV (now Saregama) and Music India", "Patthar Ke Phool and Phool Aur Kaante,"
    and four more in every photo) and is unsure of others; read on its own, each tile gives them back.
    A tile's line is added only where nothing was read, and only if it sits in a column like its neighbours (same left
    edge as a clearly read line just above or below, body-size type), so text in a drawing does not creep in. A line
    the first reading was unsure of is replaced by a clearly read one. Added lines carry "z": 1. Returns the lines and
    how many were added."""
    lines = page.get("lines") or []
    body = [l for l in lines if l.get("c", 1) >= 0.6 and len(l["text"]) >= 20]
    if len(body) < 12:
        return lines, 0
    mw = statistics.median(l["w"] for l in body)
    mh = statistics.median(l["h"] for l in body)
    px = page.get("px") or 0
    scale = 2 if px and mh * px < 24 else 1                     # small type is enlarged
    tw, th = min(1.0, 1.5 * mw), min(1.0, 30 * mh)
    while True:
        regions, y = [], 0.0
        while True:
            x = 0.0
            while True:
                regions.append((x, y, min(1.0, x + tw), min(1.0, y + th), scale))
                if x + tw >= 1:
                    break
                x = min(x + 0.6 * tw, 1 - tw)
            if y + th >= 1:
                break
            y = min(y + 0.8 * th, 1 - th)
        if len(regions) <= MAX_TILES or th >= 1:
            break
        th = min(1.0, th * 1.4)
    got = read_regions(path, regions)
    edge = 0.25 * mh
    seen = []
    for (x0, y0, x1, y1, _), tile in zip(regions, got):
        for l in tile:
            if not l.get("text", "").strip():
                continue
            # a line cut by the tile's edge is read whole in a neighbouring tile
            if (x0 > 0 and l["x"] < x0 + edge) or (x1 < 1 and l["x"] + l["w"] > x1 - edge) or \
               (y0 > 0 and l["y"] < y0 + 0.2 * mh) or (y1 < 1 and l["y"] + l["h"] > y1 - 0.2 * mh):
                continue
            twin = next((s for s in seen if min(_overlap_share(s, l)) > 0.6), None)
            if twin is None:
                seen.append(l)
            elif (l.get("c", 1), len(l["text"])) > (twin.get("c", 1), len(twin["text"])):
                seen[seen.index(twin)] = l
    out = list(lines)
    added = 0

    def in_column(l):
        """In a column like its neighbours: the same left edge (or the same right edge, for a line ending a
        paragraph's indent) as a clearly read body line of the same column close above or below (lining up with a
        line in the next column proves nothing); and a few words under a column's last line are a slug or credit
        ("Mumbai" on the Buffett page of 3 Dec 2026), not its text, so a short line needs the column going on below."""
        near = [o for o in out if o is not l and o.get("c", 1) >= 0.6 and abs(o["y"] - l["y"]) < 3.2 * mh
                and 0.7 * mh <= o["h"] <= 1.5 * mh
                and min(o["x"] + o["w"], l["x"] + l["w"]) - max(o["x"], l["x"]) > 0.5 * min(o["w"], l["w"])]
        # (a body column: a narrow box beside the text, a Q&A panel or a caption, is left as first read, or its
        # few lines grow into a group of its own and take the columns after it, as the Tips page did on 5 Dec 2026)
        if not any((abs(o["x"] - l["x"]) < 0.6 * mh * 3 or abs(o["x"] + o["w"] - l["x"] - l["w"]) < 0.6 * mh * 3)
                   and o["w"] >= 0.6 * mw for o in near):
            return False
        return len(l["text"].split()) >= 3 or any(0 < o["y"] - l["y"] < 2.2 * mh for o in near)

    for l in seen:
        if not (0.7 * mh <= l["h"] <= 1.5 * mh) or len(l["text"].strip()) < 4:
            continue                                            # body-size lines only; headlines read well anyway
        hits = [o for o in out if min(_overlap_share(o, l)) > 0.3]
        if hits:
            weak = [o for o in hits if o.get("c", 1) < 0.6]
            # (an unsure line would be thrown away later, so making it sure is an addition: same column checks)
            if len(hits) == 1 and weak and _overlap_share(weak[0], l)[1] > 0.6 and in_column(l):
                same = difflib.SequenceMatcher(None, weak[0]["text"].lower(), l["text"].lower()).ratio() >= 0.85
                if same and l.get("c", 1) >= 0.5:
                    # Two separate readings agree on a line each was only half sure of (italic type, mostly): it is
                    # kept. Alone, the first reading would be thrown away as a guess.
                    out[out.index(weak[0])] = dict(weak[0], c=0.6, z=1)
                    added += 1
                elif l.get("c", 1) >= 0.6:
                    out[out.index(weak[0])] = dict(l, z=1)      # a clear reading of a line read unsure
                    added += 1
            continue
        k, n = _known_words(l["text"])
        sure = l.get("c", 1) >= 0.6 or (l.get("c", 1) >= 0.5 and len(l["text"].split()) >= 3)
        if not sure or (n and k < 0.3 * n and l.get("c", 1) < 0.6):
            continue
        if not in_column(l):
            continue
        out.append(dict(l, z=1, c=max(l.get("c", 1), 0.6)))
        added += 1
    out.sort(key=lambda l: (l["y"], l["x"]))
    return out, added


MONTHS = "JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|SEPT|OCT|NOV|DEC|JANUARY|FEBRUARY|MARCH|APRIL|JUNE|JULY|AUGUST|SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER"


def _printed_page(page):
    """The page number printed in the running head or foot, beside the date (\"08  SATURDAY, 21 NOVEMBER 2026\"),
    so that photos of the pages of one article can be put in order whatever they are called."""
    band = [l for l in page.get("lines") or [] if l["y"] < 0.07 or l["y"] > 0.94]
    if not any(re.search(r"\b20\d\d\b", l["text"]) for l in band):
        return None
    for l in band:                                           # the number on a line of its own, out at the edge
        if re.fullmatch(r"\d{1,3}", l["text"].strip()) and (l["x"] < 0.25 or l["x"] + l["w"] > 0.75):
            return int(l["text"])
    for l in band:                                           # or on the date's own line
        text = l["text"].upper()
        for m in re.finditer(r"\b(\d{1,3})\b(?!\s*(?:%s)\b)" % MONTHS, text):
            if re.search(r"\b20\d\d\b", text) and not text[:m.start()].rstrip().endswith(("20", "19")):
                return int(m.group(1))
    return None


def _known_share(page):
    """How much of what was read is real English: low for text read sideways or upside down."""
    words = [w for l in (page.get("lines") or []) for w in re.findall(r"[A-Za-z]{4,}", l["text"])]
    if len(words) < 25:
        return None
    return sum(1 for w in words if director._known(w.lower())) / len(words)


def _sideways_share(page):
    """The share of recognised lines that are taller than wide: a page photographed on its side."""
    lines = page.get("lines") or []
    if len(lines) < 12:
        return 0
    return sum(1 for l in lines if l["h"] > l["w"]) / len(lines)


def _straighten(path, pages):
    """Photos taken with the phone turned, or of a page lying sideways, often carry no rotation tag, so
    the text runs up or down the picture and is read as nonsense. Turn the photo each way, keep the
    turn that reads as real English, and rewrite the file so everything after (columns, proofreading)
    works on the upright picture. Returns (pages, what was done or '')."""
    page = pages[0]
    here = _known_share(page)
    sideways = _sideways_share(page) >= 0.4
    if not sideways and (here is None or here >= 0.5):
        return pages, ""
    try:
        from PIL import Image, ImageOps
        img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    except Exception:
        return pages, ""
    best = (here if here is not None else 0, 0, pages)
    tries = (-90, 90) if sideways else (180, -90, 90)
    for deg in tries:
        copy = path + ".turn.jpg"
        try:
            img.rotate(deg, expand=True).save(copy, quality=95)
            got = _ocr(copy)
        except Exception:
            continue
        share = _known_share(got[0]) if got else None
        if share is None:
            continue
        if sideways:
            # Text that was already readable sideways stays readable once upright; what matters is which way up it is.
            if _sideways_share(got[0]) < 0.4 and (best[1] == 0 or share > best[0]):
                best = (share, deg, got)
        elif share > best[0] + 0.08:
            best = (share, deg, got)
        if share >= 0.8 and best[1]:
            break
    if os.path.exists(path + ".turn.jpg"):
        os.remove(path + ".turn.jpg")
    deg = best[1]
    if not deg:
        return pages, ""
    turned = img.rotate(deg, expand=True)
    if path.lower().endswith(".png"):
        turned.save(path, format="PNG")
    else:
        turned.save(path, format="JPEG", quality=95)
    what = {180: "upside down", -90: "on its side", 90: "on its side"}[deg]
    return best[2], what


def _books():
    """books.py, the web app's reader of books: the copy the build keeps with the Mac app, else the original."""
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, "orator", "py", "books.py"), os.path.join(os.path.dirname(here), "web", "src", "books.py")):
        if os.path.exists(path):
            spec = importlib.util.spec_from_file_location("orator_books", path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules.setdefault("extract", sys.modules[__name__])
            spec.loader.exec_module(mod)
            return mod
    return None


def _in_columns(lines, width):
    """Is this page set in columns (a newspaper, a journal)? Then PDFKit's own order is trusted, not the lines' places."""
    wide = [l for l in lines if l["w"] > width * 0.15]
    beside = sum(1 for l in wide if any(m is not l and abs(m["y"] - l["y"]) < l["h"] * 0.5
                                        and (m["x"] > l["x"] + l["w"] or l["x"] > m["x"] + m["w"]) for m in wide))
    return len(wide) >= 8 and beside > len(wide) * 0.3


def load_book(path, title):
    """29 Dec 2026: a PDF of text, read as the web app reads a book: without the title printed at the top of every page
    (it was read aloud on nearly 300 pages of the user's book), split into its chapters. Entirely on this Mac.
    None when it is not such a PDF: scans and pages in columns are read as before."""
    r = subprocess.run(["osascript", "-l", "JavaScript", HELPER, "--book", path], capture_output=True, timeout=900)
    if r.returncode != 0:
        return None
    got = json.loads(r.stdout.decode("utf-8") or "null")
    pages = (got or {}).get("pages") or []
    texts = [p for p in pages if not p.get("scan") and sum(len(l["t"]) for l in p["lines"]) >= 25]
    if len(pages) < 2 or len(texts) < len(pages) * 0.7 or sum(_in_columns(p["lines"], p["w"]) for p in texts) > len(texts) * 0.15:
        return None
    books = _books()
    if not books:
        return None
    for p in pages:
        p["lines"].sort(key=lambda l: (round(l["y"] + l["h"]), l["x"]))
    doc = books.book_document(title, pages, got.get("outline") or [])
    if doc.get("articles"):                          # the copyright page, contents and index: after the chapters, not before
        arts, order = doc["articles"], []
        order = [k for k, a in enumerate(arts) if not a.get("extra")] + [k for k, a in enumerate(arts) if a.get("extra")]
        paras = []
        for new, k in enumerate(order):
            paras += [dict(p, article=new) for p in doc["paras"] if p.get("article") == k]
        doc["paras"], doc["articles"] = paras, [arts[k] for k in order]
        doc["notes"] = [n.replace("are listed but not read unless ticked", "come after the chapters")
                         .replace("is listed but not read unless ticked", "comes after the chapters") for n in doc["notes"]]
    scans = sum(1 for p in pages if p.get("scan"))
    if scans:
        doc["notes"].append("%d page%s held a picture instead of text and %s read with on-Mac text recognition."
                            % (scans, "" if scans == 1 else "s", "was" if scans == 1 else "were"))
    return doc


def _running_lines(pages):
    """The same words at the top or foot of three pages or more: a running head, left out (pages in columns, and any PDF
    that is not read as a book)."""
    if len(pages) < 4:
        return
    key = lambda t: re.sub(r"[^\w#]+", "", re.sub(r"\d+", "#", t.lower()))
    ends = []
    for p in pages:
        lines = [l for l in p["text"].split("\n")]
        real = [i for i, l in enumerate(lines) if l.strip()]
        ends.append((lines, real[:1], real[-2:]))
    seen = {}
    for lines, top, foot in ends:
        for where, idx in (("t", top), ("f", foot)):
            for k in {key(lines[i]) for i in idx}:
                seen[(where, k)] = seen.get((where, k), 0) + 1
    for p, (lines, top, foot) in zip(pages, ends):
        if p.get("ocr"):
            continue
        drop = {i for where, idx in (("t", top), ("f", foot)) for i in idx
                if len(lines[i].strip()) <= 90 and seen[(where, key(lines[i]))] >= 3}
        if drop:
            p["text"] = "\n".join(l for i, l in enumerate(lines) if i not in drop)


def load_file(path, name):
    ext = os.path.splitext(name)[1].lower()
    title = os.path.splitext(os.path.basename(name))[0]
    notes = []
    if ext in PDF_LIKE:
        if ext not in IMAGE_LIKE:
            try:
                book = load_book(path, title)
            except Exception:
                book = None                          # read the older way instead
            if book:
                return book
        pages = _ocr(path)
        if ext not in IMAGE_LIKE:
            _running_lines(pages)
        if ext in IMAGE_LIKE and len(pages) == 1:
            pages, turned = _straighten(path, pages)
            if turned:
                notes.append("This photo was %s, so Oratrr Lab turned it upright before reading it." % turned)
            if os.environ.get("ORATRR_NO_ZOOM") != "1":
                try:
                    pages[0]["lines"], added = zoom_pass(path, pages[0])
                except Exception:
                    added = 0
                if added:
                    pages[0]["text"] = "\n".join(l["text"] for l in pages[0]["lines"])
                    notes.append("Read again in close-up sections: %d line%s the first reading missed %s been added."
                                 % (added, "" if added == 1 else "s", "has" if added == 1 else "have"))
        scanned = sum(1 for p in pages if p["ocr"])
        unreadable = total = 0
        tiny = []
        for p in pages:
            lines = p.get("lines") or []
            # The recogniser says how sure it is of each line. Unsure lines are text too
            # small or blurred to read; reading them aloud would be nonsense.
            lines = p["lines"] = _split_at_bars(lines)
            good = [l for l in lines if _readable(l, p.get("px") or 0) or _column_tail(l, lines, p.get("px") or 0)]
            total += len(lines)
            unreadable += len(lines) - len(good)
            if len(good) < len(lines):
                if p.get("px"):
                    tiny += [l["h"] * p["px"] for l in lines if not _readable(l, p["px"])]
                p["lines"] = good
                text, last = [], None
                for l in sorted(good, key=lambda l: (round(l["y"] / 0.006), l["x"])):
                    if last is not None and l["y"] - (last["y"] + last["h"]) > max(l["h"], last["h"]) * 0.8:
                        text.append("")
                    text.append(l["text"])
                    last = l
                p["text"] = "\n".join(text)
        page_rules = rules.rules(path) if ext in IMAGE_LIKE and len(pages) == 1 else None
        splits = [layout.split(p["lines"], p.get("map"), page_rules) if p.get("lines") else None for p in pages]
        # One photographed page that holds a single article: still worth splitting off, so that its caption and
        # pull quotes are left out and its columns can be looked at again.
        if len(pages) == 1 and ext in IMAGE_LIKE and pages[0].get("lines") and not splits[0]:
            splits = [layout.split(pages[0]["lines"], pages[0].get("map"), page_rules, min_articles=1)]
        # A page of a long article that began on another page has no headline at all: read its columns in order.
        if len(pages) == 1 and ext in IMAGE_LIKE and pages[0].get("lines") and not splits[0]:
            splits = [layout.continuation(pages[0]["lines"], pages[0].get("map"))]
        if unreadable >= 4 and unreadable >= 0.2 * total:
            size = (" The unread text is only about %d pixels tall in this photo; it needs roughly 20."
                    % round(statistics.median(tiny))) if tiny else ""
            notes.append("Most of the small print could not be read, so only the lines Oratrr Lab is sure of are shown "
                         "(%d of %d lines were left out).%s Take the photo closer so one article fills the frame, "
                         "in good light, and send the original file: WhatsApp shrinks photos unless you send them "
                         "as a Document." % (unreadable, total, size))
        # Small print that was "read" can still be wrong. Many words that match no real word, together with
        # small type, mean the photo does not show enough detail.
        # (Names, in capitals, and halves of words broken at a line's end are not misreadings: on a page about Buffett,
        # Berkshire and Omaha they alone made a sharp photo look 16% unreadable.)
        words = [w for p in pages for l in (p.get("lines") or [])
                 for w in re.findall(r"(?<![\w'’-])[A-Za-z]{4,}(?![\w'’-])", l["text"].rstrip("-"))
                 if not l["text"].rstrip().endswith(w + "-")]
        if scanned and len(words) >= 200:
            odd = sum(1 for w in words if not w[:1].isupper() and not director._known(w.lower())) / len(words)
            heights = [l["h"] * p["px"] for p in pages if p.get("px") for l in (p.get("lines") or [])]
            tall = statistics.median(heights) if heights else 0
            if odd >= 0.15 and not (unreadable >= 4 and unreadable >= 0.2 * total):
                notes.append("About %d%% of the words in this photo do not match real words, so expect many misreadings%s. "
                             "The print is too small for a reliable reading: take the photo closer, one article at a time, "
                             "in good light, and send the original file (not a WhatsApp copy)."
                             % (round(odd * 100), " (the print is only about %d pixels tall; 25 or more reads cleanly)" % round(tall) if tall else ""))
        if scanned:
            notes.append("%d scanned page%s read with on-Mac text recognition (English only). "
                         "Check for misread words." % (scanned, "" if scanned == 1 else "s"))
        if any(splits):
            notes.append("This looks like a page with several articles, so it has been split by headline. "
                         "The split is a best guess from the page layout.")
        if looks_garbled(" ".join(p["text"] for p in pages)):
            notes.append("This text looks garbled. The file may use an old Hindi font that cannot be read reliably.")
        doc = article_document(title, "file", pages, splits, notes)
        if len(pages) == 1 and ext in IMAGE_LIKE:
            number = _printed_page(pages[0])
            if number:
                doc["printedPage"] = number
        return doc
    if ext in WORD_LIKE:
        r = subprocess.run(["textutil", "-convert", "txt", "-stdout", path], capture_output=True, timeout=120)
        if r.returncode != 0:
            raise LoadError("This Word file could not be opened.")
        return load_text(r.stdout.decode("utf-8", "replace"), title, "file")
    if ext in TEXT_LIKE:
        with open(path, "rb") as f:
            return load_text(f.read().decode("utf-8", "replace"), title, "file")
    raise LoadError("This file type is not supported. Use PDF, Word, text, or an image of a page.")


def load_text(text, title="Pasted text", source="paste"):
    blocks = []
    for chunk in re.split(r"\n\s*\n|\n", clean(text)):
        chunk = chunk.strip()
        if chunk:
            blocks.append((1, False, chunk))
    return build(title, source, blocks)


# ---------------------------------------------------------------- web pages

class _Article(HTMLParser):
    SKIP = {"script", "style", "nav", "header", "footer", "aside", "form", "noscript", "svg",
            "button", "figure", "figcaption", "iframe", "select", "template", "table", "sup"}
    BLOCK = {"p", "h1", "h2", "h3", "h4", "li", "blockquote"}
    VOID = {"br", "img", "hr", "input", "meta", "link", "source", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.article = 0
        self.cur = None
        self.blocks = []          # (in_article, text)
        self.title = ""
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.VOID:
            if tag == "br" and self.cur is not None:
                self.cur.append(" ")
            return
        if tag == "title":
            self.in_title = True
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("article", "main"):
            self.article += 1
        elif tag in self.BLOCK and not self.skip:
            self._flush()
            self.cur = []

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in ("article", "main"):
            self._flush()
            self.article = max(0, self.article - 1)
        elif tag in self.BLOCK:
            self._flush()

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif self.cur is not None and not self.skip:
            self.cur.append(data)

    def _flush(self):
        if self.cur is not None:
            text = re.sub(r"\s+", " ", "".join(self.cur)).strip()
            if text:
                self.blocks.append((self.article > 0, text))
        self.cur = None


def load_url(url):
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Macintosh) reader",
        "Accept": "text/html,application/xhtml+xml",
    })
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            ctype = r.headers.get("Content-Type", "")
            raw = r.read(6000000)
    except urllib.error.HTTPError as e:
        raise LoadError("The website refused the request (error %s). Copy the text and paste it instead." % e.code)
    except Exception:
        raise LoadError("The page could not be reached. Check the link, or paste the text instead.")
    if "html" not in ctype and "text" not in ctype:
        raise LoadError("That link is not a web page. Download the file and load it instead.")
    m = re.search(r"charset=([\w-]+)", ctype) or re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", raw[:3000])
    enc = m.group(1) if m else "utf-8"
    if isinstance(enc, bytes):
        enc = enc.decode("ascii", "replace")
    try:
        html = raw.decode(enc, "replace")
    except LookupError:
        html = raw.decode("utf-8", "replace")
    parser = _Article()
    parser.feed(html)
    parser._flush()
    inside = [t for a, t in parser.blocks if a]
    texts = inside if sum(len(t) for t in inside) > 500 else [t for _, t in parser.blocks]
    texts = [t for t in texts if len(t) > 60 or re.search(r"[.!?।:]$", t)]
    if sum(len(t) for t in texts) < 200:
        raise LoadError("No article text was found on that page. Copy the text and paste it instead.")
    title = re.sub(r"\s+", " ", parser.title).strip() or url
    return build(title, "web", [(1, False, t) for t in texts])
