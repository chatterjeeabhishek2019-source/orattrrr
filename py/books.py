"""Books in the web app (9 Dec 2026): chapters, and the print around the text that is never read aloud.

* A PDF arrives as lines with their place on the page (taken out by PDF.js in the page). Running heads and feet (the
  book's or chapter's title repeated at the top of every page, page numbers, "Page 3 of 40", a newspaper's name and date
  line) are left out. A paragraph that runs over a page break is joined again.
* Chapters come from the PDF's own contents (its outline), else from large headings at the top of a page or lines such
  as "Chapter 4". EPUB books have their contents built in. Word files use their heading styles. Plain text uses
  "Chapter ..." lines.
* Each chapter is an "article" of the document, so the reader's article tools (contents, Read this, ticks, the
  signature between pieces) work on chapters unchanged. Text before the first chapter is "Opening pages".
"""
import io
import posixpath
import re
import statistics
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser

import extract

PAGE_NO = re.compile(r"^[\W_]*(?:page|p\.|pg\.?|पृष्ठ)?\s*(?:\d{1,4}|[ivxlcdm]{1,7})(?:\s*(?:of|/)\s*\d{1,4})?[\W_]*$", re.I)
CHAPTER_WORD = re.compile(
    r"^(?:chapter|part|book|prologue|epilogue|introduction|preface|foreword|afterword|appendix|interlude|"
    r"अध्याय|भाग|প্রথম|অধ্যায়|পর্ব)\b", re.I)
_WORDS = (r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
          r"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|first|second|third|fourth|fifth|sixth|seventh|"
          r"eighth|ninth|tenth|last|final")
NUMBERED = re.compile(r"^(?:chapter|part|book|अध्याय|भाग|অধ্যায়|পর্ব)\s+(?:\d+|[ivxlcdm]+|[०-९]+|[০-৯]+|(?:%s)(?:[-\s](?:%s))?)\b(?!\s+(?:of|and)\b)" % (_WORDS, _WORDS), re.I)
# 20 Dec 2026: a chapter's label printed on a line of its own above its title ("SECTION 1", "Chapter Four", "Part II", "3")
LABEL = re.compile(r"^(?:(?:chapter|section|part|book|lesson|unit|अध्याय|भाग|খণ্ড|অধ্যায়|পর্ব)\s+(?:\d{1,3}|[ivxlcdm]{1,6}|[०-९]{1,3}|[০-৯]{1,3}|(?:%s)(?:[-\s](?:%s))?)|\d{1,3}|[ivxlcdm]{1,6})[.:]?$" % (_WORDS, _WORDS), re.I)
ENDS = ".!?:;।\"”’)…"
OPENING = "Opening pages"


FIGURE = re.compile(r"^(?:figure|fig\.?|table|chart|exhibit|graph|diagram|illustration|plate|चित्र|तालिका)\s*\d+(?:[.\-–]\d+)*[a-z]?\b", re.I)


def _head_key(t):
    """A running head as compared from page to page: figures alike, and letter-spaced print closed up."""
    k = _norm(t)
    return k.replace(" ", "") if _SPACED.search(t) else k


def _norm(t):
    t = re.sub(r"\d+", "#", t.lower())
    return re.sub(r"[^\w#]+", " ", t).strip()


# ------------------------------------------------------------------ chapters, and the pages that are not (20 Dec 2026)
# The user's request: a book is listed by its chapters (a foreword, preface, introduction, prologue or epilogue counts
# as one). The pages around them, copyright and reprint details, a dedication, the contents list, a note of thanks, an
# index, references, "about the author", are listed at the foot of the list, unticked, and are never read unless ticked.
EXTRAS = (   # kind, what the list calls it, the printed titles it goes by (the whole title, case ignored)
    ("contents", "Contents list", r"(?:table of )?contents(?: at a glance)?|brief contents|विषय[- ]?सूची|अनुक्रम(?:णिका)?"),
    ("copyright", "Copyright and printing details", r"copyright(?: page)?|imprint|publication data|catalogu?ing.*|colophon"),
    ("dedication", "Dedication", r"dedication|समर्पण"),
    ("thanks", "Acknowledgements (note of thanks)", r"acknowledge?ments?|(?:a )?note of thanks|(?:with )?thanks|gratitude|आभार(?: प्रदर्शन)?|कृतज्ञता(?: ज्ञापन)?|धन्यवाद"),
    ("about", "About the author", r"about the (?:authors?|editors?|translators?|contributors?)|(?:meet )?the authors?|लेखक (?:के बारे में|परिचय)|लेखक-परिचय"),
    ("alsoby", "Other books and praise", r"(?:also|other (?:books|titles)) by.*|books by.*|by the same author.*|(?:advance )?praise for.*|what (?:people|readers|critics) are saying.*"),
    ("index", "Index", r"(?:general |subject |name )?index"),
    ("biblio", "Bibliography and references", r"(?:select(?:ed)? )?bibliography|references|works cited|(?:further|suggested|recommended) reading|sources|resources|संदर्भ(?: ग्रंथ)?(?: सूची)?|ग्रंथ ?सूची"),
    ("notes", "Notes", r"(?:end ?)?notes|notes (?:and|&) sources|chapter notes|टिप्पणियाँ"),
    ("glossary", "Glossary", r"glossary|शब्दावली"),
    ("lists", "Lists of figures or tables", r"list of (?:figures|tables|illustrations|abbreviations|plates|charts|exhibits)|abbreviations"),
    ("disclaimer", "Disclaimer", r"disclaimer"),
    ("title", "Title page", r"title page|half[- ]title|cover|frontispiece"),
)
EXTRA_LABEL = {k: label for k, label, _ in EXTRAS}
_EXTRA_RE = [(k, re.compile(r"(?:%s)" % pat, re.I)) for k, _, pat in EXTRAS]
_BACK = {"index", "biblio", "notes", "about", "alsoby", "thanks", "glossary", "contents"}
_COPYRIGHT = re.compile(r"©|\(c\) ?\d{4}|\bcopyright\b|all rights reserved|\bISBN\b|first (?:published|edition|printing)|\breprint(?:ed|s)?\b|"
                        r"printed (?:in|and bound|by)|published by|publisher|library of congress|catalogu?ing|typeset|"
                        r"सर्वाधिकार|प्रथम संस्करण|संस्करण|मुद्रक|प्रकाशक|पुनर्मुद्रण", re.I)
_DEDICATION = re.compile(r"^(?:for|to|in (?:loving )?memory|dedicated|this book is dedicated)\b", re.I)


def _plain_title(t):                              # a chapter's own label ("Chapter 9: Notes") keeps it a chapter
    return re.sub(r"[\s.:;,\-–—]+$", "", (t or "").strip()).strip()


def extra_by_title(title):
    """The kind of a page that is not a chapter, from its printed title ("Acknowledgments" -> "thanks"), else None."""
    t = _plain_title(title)
    if not t or len(t) > 60:
        return None
    for kind, rx in _EXTRA_RE:
        if rx.fullmatch(t):
            return kind
    return None


def _copyright_page(text):
    hits = {m.group(0).lower() for m in _COPYRIGHT.finditer(text[:6000])}
    return len(hits) >= 2 and len(text) < 6000


def _label_case(t):
    t = t.strip().rstrip(".:")
    return t[:1].upper() + t[1:].lower() if t.isupper() else t


# ------------------------------------------------------------------ PDF

_SPACED = re.compile(r"(?:(?<!\S)\S(?!\S)\s*){5,}")


def _letters(t):
    """The words as bare letters and digits, spaces ignored: a running head is often set with a space between its
    letters ("C H A P T E R 5 T R A D I N G  W I T H"), and never the same way twice."""
    return re.sub(r"[\W_]+", "", (t or "").lower())


def head_names(title, outline):
    """29 Dec 2026: what a running head may say, from the book's own contents: each chapter's title, with and without
    its "Chapter 5", and the book's title. A short chapter prints its head once or twice, too seldom to be caught by
    being repeated."""
    out = {}
    for o in outline or []:
        t = o.get("title") or ""
        for v in (t, re.sub(r"^(?:chapter|part|section|unit|lesson)\s+(?:\d+|[ivxlcdm]+)\b[\s.:\-–—]*", "", t, flags=re.I)):
            k = _letters(v)
            if len(k) >= 6:
                out[k] = min(out.get(k, 1 << 30), o.get("page") or 0)
    k = _letters(re.sub(r"\s[-–—_]\s.*$", "", title or ""))
    if len(k) >= 8:
        out.setdefault(k, 0)
    return out


def _is_head(t, names, page):
    """Is this line, at the top or foot of a page, one of those titles (with or without a page number at an end)?"""
    k = re.sub(r"^\d{1,3}|\d{1,3}$", "", _letters(t))
    k2 = re.sub(r"^(?:chapter|part|section)\d{1,2}", "", _letters(t))
    k2 = re.sub(r"\d{1,3}$", "", k2)
    for v in (_letters(t), k, k2):
        if v in names and names[v] != page:
            return True
    return False


def strip_furniture(pages, names=None, first=1):
    """pages: [{"w", "h", "lines": [{"t", "x", "y", "w", "h"}]}] in points, y from the top. Returns the pages without
    their running heads, feet and page numbers, and how many lines were left out."""
    heights = [l["h"] for p in pages for l in p["lines"] if l["t"].strip()]
    body = statistics.median(heights) if heights else 10
    zones = []
    for p in pages:
        # Lines that come with their column (r, from the PDF reader) are already in reading order, column by column:
        # kept so (13 Dec 2026). Others (scans) are put top to bottom.
        kept = [l for l in p["lines"] if l["t"].strip()]
        p["lines"] = kept if kept and all("r" in l for l in kept) else sorted(kept, key=lambda l: l["y"])
        lines = sorted(p["lines"], key=lambda l: l["y"])
        H = p.get("h") or 1
        # the first line (and a second only when it sits close under it, as a two-line head does); the same at the foot
        top = [l for l in lines[:1] if l["y"] < H * 0.16]
        if top and len(lines) > 1 and lines[1]["y"] < H * 0.16 and lines[1]["y"] - (top[0]["y"] + top[0]["h"]) < body * 1.2:
            top.append(lines[1])
        foot = [l for l in lines[-1:] if l["y"] + l["h"] > H * 0.84 and l not in top]
        if foot and len(lines) > 2 and lines[-2] not in top and lines[-2]["y"] + lines[-2]["h"] > H * 0.84 \
                and foot[0]["y"] - (lines[-2]["y"] + lines[-2]["h"]) < body * 1.2:
            foot.insert(0, lines[-2])
        zones.append((top, foot))
    seen = {}
    for top, foot in zones:
        for where, group in (("t", top), ("f", foot)):
            for key in {_head_key(l["t"]) for l in group}:
                seen[(where, key)] = seen.get((where, key), 0) + 1
    need = 2 if len(pages) <= 6 else 3
    removed = 0
    for n, (p, (top, foot)) in enumerate(zip(pages, zones), first):
        n = p.get("n") or n
        drop = []
        for where, group in (("t", top), ("f", foot)):
            for l in group:
                key = _head_key(l["t"])
                if FIGURE.match(l["t"].strip()) or any(FIGURE.match(m["t"].strip()) and abs(m["y"] - l["y"]) < l["h"] for m in p["lines"]):
                    continue                 # "Figure 5.3" at the foot of many pages belongs to its picture (29 Dec 2026)
                if PAGE_NO.match(l["t"].strip()):
                    drop.append(l)
                elif names and l["h"] <= body * 1.1 and _is_head(l["t"], names, n) and not _labels_title(l, p["lines"]):
                    drop.append(l)
                elif l["h"] <= body * 1.3 and len(key) >= 2 and seen.get((where, key), 0) >= need and not _labels_title(l, p["lines"]):
                    drop.append(l)           # the same words at the top (or foot) of three pages or more (two in a short PDF)
        if drop:
            p["lines"] = [l for l in p["lines"] if l not in drop]
            removed += len(drop)
    return pages, removed


_CAPS = re.compile(r"^[A-Z]{1,2}(?:\s+[A-Z]{1,2})*$")
_SMALL_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "nor", "of", "on", "or", "over", "the", "to",
                "up", "upon", "with", "vs", "via"}


def _cap_word(w):
    m = re.search(r"[^\W\d_]", w)
    return w if not m else w[:m.start()] + w[m.start()].upper() + w[m.start() + 1:].lower()


def _title_case(words):
    out = []
    for k, w in enumerate(words):
        low = w.lower()
        out.append(low if k and low in _SMALL_WORDS else "-".join(_cap_word(p) for p in w.split("-")))
    return re.sub(r"- ", "-", " ".join(out))


def small_caps(pages):
    """20 Dec 2026: a heading set in small capitals ("GO BEYOND YOUR COMFORT ZONE": each word's first letter in big
    capitals, the rest in small ones) comes out of a PDF as two lines on one baseline, "G B Y C Z" and "O EYOND OUR
    OMFORT ONE", read aloud as nonsense. The letters are put back on their words by where they stand, and the heading is
    written in ordinary title case and kept apart as a heading."""
    joined = 0
    for p in pages:
        lines = p.get("lines") or []
        caps = [l for l in lines if _CAPS.match(l["t"].strip())]
        if not caps:
            continue
        used = set()
        for s in lines:
            t = s["t"].strip()
            letters = [c for c in t if c.isalpha()]
            if id(s) in used or len(letters) < 2 or sum(1 for c in letters if c.isupper()) < len(letters) * 0.85:
                continue
            base = s["y"] + s["h"]
            mine = [c for c in caps if c is not s and id(c) not in used and abs(c["y"] + c["h"] - base) <= max(1.5, s["h"] * 0.15)
                    and c["h"] >= s["h"] * 1.2 and c["x"] >= s["x"] - c["h"] * 3 and c["x"] <= s["x"] + s["w"] + c["h"]]
            if not mine:
                continue
            # where each big letter and each small word starts (spread evenly over their line: a good enough guess)
            big = []
            for c in mine:
                txt = c["t"].strip()
                for k, ch in enumerate(txt):
                    if ch.isalpha():
                        big.append({"x": c["x"] + c["w"] * k / max(1, len(txt)), "ch": ch, "aim": c["h"] * 0.65})
            step = s["w"] / max(1, len(t))
            words, pre = [], ""
            for m in re.finditer(r"\S+", t):
                w = m.group(0)
                if not re.search(r"\w", w):            # an opening quote or bracket waits for its word: “ XTENDED”
                    pre += w
                    continue
                words.append({"x": s["x"] + step * m.start(), "t": w, "pre": pre, "ch": ""})
                pre = ""
            near = max(c["h"] for c in mine) * 1.3
            pairs = sorted((abs(w["x"] - (b["x"] + b["aim"])), i, j) for i, b in enumerate(big) for j, w in enumerate(words))
            took = set()
            for d, i, j in pairs:                       # the closest pairs first: each letter to one word, each word one letter
                if d > near or i in took or words[j]["ch"]:
                    continue
                words[j]["ch"] = big[i]["ch"]
                took.add(i)
            toks = [(w["x"] - 0.01, w["pre"] + w["ch"] + w["t"]) for w in words] + [(b["x"], b["ch"]) for i, b in enumerate(big) if i not in took]
            text = _title_case([tok for _, tok in sorted(toks)])
            x0 = min([s["x"]] + [c["x"] for c in mine])
            x1 = max([s["x"] + s["w"]] + [c["x"] + c["w"] for c in mine])
            top = min([s["y"]] + [c["y"] for c in mine])
            s.update(t=text, x=x0, w=x1 - x0, y=top, h=max(c["h"] for c in mine), head=True)
            used.update(id(c) for c in mine)
            joined += 1
        if used:
            p["lines"] = [l for l in lines if id(l) not in used]
    return joined


MARK = re.compile(r"^(?:[•▪●◦■□▶➤✓✔]|\(?\d{1,2}[.)]|\(?[a-z][.)])$")
_SYMBOL = re.compile(r"^[snlqvwu§Øü·Ÿ\uf000-\uf0ff](?:\x00)?$")


def tidy_lines(pages):
    """29 Dec 2026, from the user's book (Minervini), where these were read aloud as printed odds and ends:
    * a list's number or bullet stands apart from its item, so all the numbers came first and the items after them (and
      a "4." at the foot of a page was taken for a page number): it is put back on its item's line;
    * a bullet drawn with a symbol typeface comes out as the letter "s": it is made a bullet;
    * a chapter's large first letter ("M" beside "y success in the market") is put back on its word."""
    done = {"marks": 0, "capitals": 0}
    heights = [l["h"] for p in pages for l in p.get("lines") or [] if l["t"].strip()]
    body = statistics.median(heights) if heights else 10
    for p in pages:
        lines = p.get("lines") or []
        if not lines or (p.get("cols") or 1) >= 4:
            continue
        gone = set()
        for l in lines:
            t = l["t"].replace("\x00", "").strip()
            symbol = _SYMBOL.match(l["t"].strip()) is not None
            if not (symbol or MARK.match(t)) or l["w"] > l["h"] * 2.2:
                continue
            right = [m for m in lines if m is not l and id(m) not in gone and abs(m["y"] + m["h"] - l["y"] - l["h"]) <= max(2, l["h"] * 0.35)
                     and -l["h"] * 0.3 <= m["x"] - (l["x"] + l["w"]) <= l["h"] * 3 and re.search(r"[^\W\d_]", m["t"])
                     and not MARK.match(m["t"].strip())]
            if not right:
                continue
            m = min(right, key=lambda m: m["x"])
            if symbol and (l.get("f") or "") == (m.get("f") or "") and not re.search(r"[\x00\uf000-\uf0ff]", l["t"]):
                continue                       # a real letter in the text's own typeface
            m["t"] = ("•" if symbol else t) + " " + m["t"].strip()
            m["tx"] = m["x"]                    # where the item's own words start: its next lines start there too
            m["w"] = m["x"] + m["w"] - l["x"]
            m["x"] = l["x"]
            m["item"] = True
            gone.add(id(l))
            done["marks"] += 1
        for l in lines:
            m = re.match(r"^(?:\x00\s+|[snlqvwu§Øü](?:\x00\s*|\s{1,3}))(?=[A-Z0-9“‘\"(])", l["t"])
            if m and ("\x00" in m.group(0) or l["t"][0] in "§Øü" or (l["t"][0] == "s" and m.end() >= 2)):
                l["t"] = "• " + l["t"][m.end():]
                l["item"] = True
                done["marks"] += 1
        for l in lines:
            t = l["t"].strip()
            if id(l) in gone or l["h"] < body * 1.6 or not re.match(r"^[“\"‘']?[A-Z]$", t):
                continue
            side = [m for m in lines if m is not l and id(m) not in gone and m["h"] < l["h"] * 0.75 and m["y"] + m["h"] > l["y"] and m["y"] < l["y"] + l["h"]
                    and -l["h"] * 0.4 <= m["x"] - (l["x"] + l["w"]) <= l["h"] * 0.8]
            if not side:
                continue
            m = min(side, key=lambda m: m["y"])
            w = re.match(r"[^\W\d_]+", m["t"].strip())
            if not w:
                continue
            one = t[-1] in "AIO" and (not w.group(0)[0].islower() and not w.group(0).isupper()
                                      or _word(w.group(0)) and not (_word(t[-1] + w.group(0)) and t[-1] != "A"))
            m["t"] = t + (" " if one else "") + m["t"].strip()
            m["w"] = m["x"] + m["w"] - l["x"]
            m["x"] = l["x"]
            m["opens"] = True
            for q in side:
                q["x"] = l["x"]                 # the lines beside the letter are not indented paragraphs
            gone.add(id(l))
            done["capitals"] += 1
        if gone:
            p["lines"] = [l for l in lines if id(l) not in gone]
    return done


def _word(w):
    import director
    return director._known(w.lower())


def close_up(t):
    """"C H A P T E R 1" -> "Chapter 1": a heading printed with a space between its letters, put back into words."""
    if not _SPACED.search(t):
        return t
    toks = t.split()
    if sum(1 for w in toks if len(w) == 1) < len(toks) * 0.7:
        return t
    out = []
    for run in re.findall(r"[^\W\d_]+|\d+|[^\w\s]+", "".join(toks)):
        if not run[0].isalpha() or len(run) > 60:
            out.append(run)
            continue
        best = {0: (0, [])}                         # the fewest known words that make up the run
        for j in range(1, len(run) + 1):
            for i in range(max(0, j - 18), j):
                w = run[i:j]
                if i in best and (len(w) > 1 and _word(w) or w.lower() in ("a", "i")):
                    c = (best[i][0] + (1 if len(w) > 2 else 1.6), best[i][1] + [w])
                    if j not in best or c[0] < best[j][0]:
                        best[j] = c
        out += best[len(run)][1] if len(run) in best else [run]
    s = _title_case(out) if "".join(toks).isupper() else " ".join(out)
    return re.sub(r"\s+([,.;:!?’”)])", r"\1", s)


def _rejoin(a, b):
    """A word cut at a line's end: "accumula-" + "tion" is one word, "ever-" + "increasing" keeps its hyphen."""
    h, t = re.search(r"[A-Za-z]{2,}(?=-$)", a), re.match(r"[a-z]{3,}", b)
    if h and t and not _word(h.group(0) + t.group(0)) and _word(h.group(0)) and _word(t.group(0)):
        return a + b
    return a[:-1] + b


def _labels_title(l, lines):
    """20 Dec 2026: "SECTION 5" at the top of a page with the chapter's title in bigger type under it is the chapter's
    label, not a running head, though every chapter has one ("Section #" seen on eleven pages)."""
    if not LABEL.match(l["t"].strip()):
        return False
    under = [m for m in lines if m["y"] > l["y"] and m["y"] - (l["y"] + l["h"]) < l["h"] * 4]
    return bool(under) and min(under, key=lambda m: m["y"])["h"] >= l["h"] * 1.15


def _blocks_from_pages(pages, first=1):
    """Lines -> paragraphs, across page breaks. Each block: {"page", "t", "big"} (big = heading-sized type)."""
    heights = [l["h"] for p in pages for l in p["lines"]]
    body = statistics.median(heights) if heights else 10
    blocks, cur, prev = [], None, None
    for n, p in enumerate(pages, first):
        n = p.get("n") or n                       # chosen chapters of a scanned book: pages with gaps between them
        lines = p["lines"]
        if not lines:
            continue
        wide = [l for l in lines if l["w"] > (p.get("w") or 1) * 0.35] or lines
        left = min(l["x"] for l in wide)
        right = max(l["x"] + l["w"] for l in wide)
        edges = {}                                 # a page in columns (13 Dec 2026): each column's own left and right
        box_right, box_left = {}, {}               # and each box's edges (13 Dec 2026 d)
        for l in lines:
            if l.get("b"):
                box_right[l["b"]] = max(box_right.get(l["b"], 0), l["x"] + l["w"])
                box_left[l["b"]] = min(box_left.get(l["b"], 1e9), l["x"])
        for l in lines:
            if "r" in l:
                e = edges.setdefault(l["r"], [l["x"], l["x"] + l["w"]])
                e[0], e[1] = min(e[0], l["x"]), max(e[1], l["x"] + l["w"])
        for i, l in enumerate(lines):
            if l.get("r") in edges and (p.get("cols") or 1) > 1:
                left, right = edges[l["r"]]
            t = l["t"].strip()
            # 20 Dec 2026: 1.3 missed a book's chapter titles set at 1.25 times the text; pages in columns (newspapers) keep 1.3
            big = l["h"] >= body * (1.3 if (p.get("cols") or 1) > 1 else 1.2)
            box = ("%s:%s" % (n, l["b"])) if l.get("b") else None
            style = (l.get("f") or "", l.get("k") or "")
            new = cur is None
            if not new and (box != cur.get("box") or (style[0] and prev["style"][0] and style != prev["style"] and not big and not cur["big"]
                                                      and ((p.get("cols") or 1) > 1 or prev["t"].rstrip()[-1:] in ENDS))):
                new = True                         # a box begins or ends; or the typeface or ink colour changes (13 Dec 2026 d)
                # (20 Dec 2026: on a page of one column, only where a sentence ends: a line in italics is not a new paragraph)
            if not new:
                same_page = prev["page"] == n
                gap = l["y"] - (prev["y"] + prev["h"]) if same_page else 0
                indent = l["x"] - left > body * 0.8 and l["x"] - left < body * 8
                short = prev["x"] + prev["w"] < prev["right"] - body * 2.5
                ended = prev["t"].rstrip()[-1:] in ENDS
                if big != cur["big"] or (big and gap > body * 0.6):
                    new = True
                elif l.get("item") or l.get("opens"):
                    new = True                     # a list's next item; a paragraph with a large first letter
                elif FIGURE.match(t) and (not same_page or gap > body * 0.3 or ended or style != prev["style"]) and (
                        style != prev["style"] or abs(l["h"] - prev["h"]) > 0.4 or ended):
                    new = True
                elif FIGURE.match(cur["t"]) and abs(l["h"] - prev["h"]) > 0.4:
                    new = True                     # the caption ends where the text's own type begins again
                elif same_page and cur.get("tx") is not None and abs(l["x"] - cur["tx"]) <= 2 and gap <= max(l["h"], prev["h"]) * 0.75:
                    new = False                    # a list item runs on under its own first word
                elif (p.get("cols") or 1) == 1 and style[0] and prev["style"][0] and style != prev["style"] and not ended and same_page \
                        and gap > 0 and cur["n"] == 1 and len(cur["t"]) <= 70 and prev["x"] + prev["w"] < prev["right"] - body * 2.5 \
                        and cur["t"][:1].isupper() and re.match(r"[A-Z“‘\"0-9]", t):
                    new = True                     # 29 Dec 2026: a small heading in its own typeface over its paragraph
                elif l.get("head") or prev.get("head") or LABEL.match(t) or LABEL.match(prev["t"].strip()) or (not same_page and len(t) <= 60 and (
                        CHAPTER_WORD.match(t) or extra_by_title(t))):
                    new = True                     # "SECTION 5" or "Acknowledgments" opening a page, and the line after a label
                elif same_page and (p.get("cols") or 1) == 1 and cur["n"] == 1 and not ended and cur["above"] >= gap + body * 0.4 and gap > 0 \
                        and len(cur["t"]) <= 70 and prev["x"] + prev["w"] < prev["right"] - body * 5 and cur["t"][:1].isupper() \
                        and re.match(r"[A-Z“‘\"]", t):
                    new = True                     # a short line with more space above it than below: a small heading
                elif abs(l["h"] - prev["h"]) > max(l["h"], prev["h"]) * 0.2 and (ended or short or len(t) <= 60):
                    new = True                     # a change of type size: a heading, an epigraph, a quotation
                elif same_page and gap > max(l["h"], prev["h"]) * 0.75:
                    new = True
                elif indent and ended:
                    new = True
                elif short and ended:
                    new = True
                elif box and box == cur.get("box") and (t[:1].isupper() or t[:1].isdigit()) and prev["t"].rstrip()[-1:] not in ",(-–" \
                        and prev["w"] < (box_right[l["b"]] - box_left[l["b"]]) * 0.9:
                    new = True                     # a row of a data box or a list: a line short of the box's width ends it
                elif not same_page and ended and (indent or not prev["t"].rstrip()):
                    new = True
                elif re.match(r"^(?:[•▪●◦\-–*]|\(?\d{1,2}[.)])\s", t) and prev["t"].rstrip()[-1:] not in "-–":
                    new = True
                elif CHAPTER_WORD.match(t) and len(t) < 60 and ended:
                    new = True
            if new:
                cur = {"page": n, "t": t, "big": big, "h": l["h"], "box": box, "chars": {}, "n": 1, "tx": l.get("tx"),
                       "above": l["y"] - (prev["y"] + prev["h"]) if prev and prev["page"] == n else 0}
                blocks.append(cur)
            else:
                if cur["t"].endswith("-") and t[:1].islower():
                    cur["t"] = _rejoin(cur["t"], t)
                else:
                    cur["t"] = cur["t"] + " " + t
                cur["n"] += 1
            cur["chars"][style] = cur["chars"].get(style, 0) + len(t)
            prev = dict(l, page=n, t=t, right=right, style=style)
    for b in blocks:
        b["t"] = re.sub(r"\s+", " ", extract.clean(b["t"])).strip()
        # 20 Dec 2026: two paragraphs run together in the file, "hitters.As a stock trader": the space put back
        b["t"] = re.sub(r"(?<=[a-z\u2019\"”)][.!?])(?=[A-Z\u201c][a-z])|(?<=[a-z][.!?][\"”\u2019])(?=[A-Z][a-z])", " ", b["t"])
        # and "trading:respect risk", "Scenario A.You bought": a word after a colon, or after a lone capital's full stop
        b["t"] = re.sub(r"(?<![a-z])(?!https?:|mailto:|ftp:)([a-z]{3,}):(?=[a-z]{3})", r"\1: ", b["t"])
        b["t"] = re.sub(r"^(Chapter|Part|Section) (\d) (\d)$", r"\1 \2\3", b["t"])       # "C H A P T E R 1 0"
        b["t"] = re.sub(r"(?<=\b[A-Z][.])(?=[A-Z][a-z]{2})(?<!\b[A-Z][.][A-Z][.])", " ", b["t"])
        chars = b.pop("chars")
        b["style"] = max(chars, key=chars.get) if chars else ("", "")
    return [b for b in blocks if b["t"]]


NUMBERS_ONLY = re.compile(r"^[^A-Za-z\u0900-\u09ff]*$")
BLANK_PAGE = re.compile(r"^\W*this page (?:is |has been |was )?(?:intentionally )?left (?:intentionally )?blank\W*$", re.I)
CREDIT = re.compile(r"^(?:\(?(?:chart|charts|photo|photograph|image|picture|graph|figure|data)s? (?:is |are )?(?:courtesy|reproduced|used by permission|by permission)\b|(?:source|courtesy)\s*:).{0,160}$", re.I)


def tidy_blocks(blocks):
    """29 Dec 2026: what stands around a book's pictures. The figures along a chart's sides, a chart's credit line and
    "This page intentionally left blank" are left out; a caption that falls in the middle of a sentence ("how-" ... "ever")
    is read after the paragraph instead. Returns the blocks and how many pieces were left out."""
    out, left = [], 0
    small = sorted(b["h"] for b in blocks)
    body = small[len(small) // 2] if small else 10
    pictured = {b["page"] for b in blocks if FIGURE.match(b["t"].strip())}
    for k, b in enumerate(blocks):
        t = b["t"].strip()
        if b["page"] in pictured and b["h"] < body * 0.85 and len(t) <= 80 and t[-1:] not in ENDS and not FIGURE.match(t) \
                and not (out and out[-1].get("cap") and out[-1]["page"] == b["page"]):
            left += 1                               # the words printed inside a chart ("Operating income", "iPhone")
            continue
        if out and t[:1].islower() and not out[-1]["big"] and not out[-1].get("cap") and out[-1]["t"][-1:] in ";,)" and not b["big"] \
                and not re.match(r"[a-z][.)]\s", t) and abs(out[-1]["h"] - b["h"]) < 0.6 and (out[-1]["page"] != b["page"] or out[-1]["t"][-1:] != ";"):
            out[-1]["t"] += " " + t                 # the same sentence, over the page
            continue
        if BLANK_PAGE.match(t) or CREDIT.match(t):
            left += 1
            continue
        if NUMBERS_ONLY.match(t) and not b["big"] and not (LABEL.match(t) and k + 1 < len(blocks) and blocks[k + 1]["big"]):
            left += 1
            continue
        # "Figure 5.2a" and its words, set side by side, are one caption
        if out and out[-1].get("cap") and out[-1]["page"] == b["page"] and re.fullmatch(FIGURE.pattern, out[-1]["t"], re.I) and not b["big"]:
            out[-1]["t"] += ". " + t
            out[-1]["h"] = b["h"]
            continue
        # and the note under it, in the caption's small type, goes with it
        if out and out[-1].get("cap") and b["page"] == out[-1]["page"] and not b["big"] and not FIGURE.match(t) and b["h"] < body * 0.97 \
                and len(t) <= 600:
            out[-1]["t"] = out[-1]["t"] + ("" if out[-1]["t"][-1:] in ENDS else ".") + " " + t
            continue
        b["cap"] = bool(FIGURE.match(t)) and len(t) <= 400 and (b["h"] < body * 0.97 or not re.match(FIGURE.pattern + r"\s+[a-z]", t, re.I)
                                                              or len(t) <= 60)
        out.append(b)
    k = 0
    while k < len(out):                             # a sentence cut in two by captions is joined, and they follow it
        j = k + 1
        while j < len(out) and out[j].get("cap"):
            j += 1
        a = out[k]
        if j > k + 1 and j < len(out) and not a["big"] and not a.get("cap") and not out[j]["big"] and a["t"][-1:] not in ENDS \
                and out[j]["page"] - a["page"] <= 3 and not _BULLET.match(out[j]["t"]) and len(a["t"]) > 40:
            b = out[j]
            a["t"] = _rejoin(a["t"], b["t"]) if a["t"].endswith("-") and b["t"][:1].islower() else a["t"] + " " + b["t"]
            del out[j]
            continue                                # and again: it may be cut by another figure further on
        k += 1
    for b in out:
        if b.get("cap") and b["t"][-1:] not in ENDS:
            b["t"] += "."
    return out, left


def _title_blocks(title, texts, i):
    """How many blocks from i print the chapter's title: "Chapter 5" / "Trading with" / "the Trend" under a chapter the
    contents call "Chapter 5 Trading With the Trend" (it was read out twice)."""
    want = {_letters(title), _letters(re.sub(r"^(?:chapter|part|section|unit|lesson)\s+(?:\d+|[ivxlcdm]+)\b[\s.:\-–—]*", "", title, flags=re.I))} - {""}
    got, used, best = "", 0, 0
    for page, t in texts[i:i + 6]:
        if page != texts[i][0] or len(t) > 140:
            break
        got += _letters(t)
        used += 1
        if got in want:
            best = used
        if not any(w.startswith(got) for w in want):
            break
    return best


def _fits(title, text):
    a, b = _norm(title), _norm(text)
    return bool(a) and bool(b) and (b.startswith(a[:40]) or a.startswith(b[:40]))


def _outline_starts(blocks, outline, npages, need=2):
    """The block index where each outline entry starts."""
    if not outline:
        return []
    top = [o for o in outline if o.get("level", 0) == 0 and o.get("page")]
    pick = top if len(top) >= 3 else [o for o in outline if o.get("level", 0) <= 1 and o.get("page")]
    starts, last = [], -1
    for o in sorted(pick, key=lambda o: o["page"]):
        on_page = [i for i, b in enumerate(blocks) if b["page"] == o["page"] and i > last]
        if not on_page:
            later = [i for i, b in enumerate(blocks) if b["page"] > o["page"] and i > last]
            if not later:
                continue
            on_page = later[:1]
        at = next((i for i in on_page[:6] if _fits(o["title"], blocks[i]["t"])), on_page[0])
        if starts and starts[-1][0] == at:
            starts[-1] = (at, o["title"])      # two entries on one spot (a part and its first chapter): the later wins
        else:
            starts.append((at, o["title"]))
        last = at
    return starts if len(starts) >= need else []


def _heading_starts(blocks):
    """Chapters from the print itself: big type opening a page, else "Chapter 4"-style lines."""
    first_on_page = set()
    seen_pages = set()
    for i, b in enumerate(blocks):
        if b["page"] not in seen_pages:
            seen_pages.add(b["page"])
            first_on_page.add(i)
    cands = [i for i in sorted(first_on_page) if blocks[i]["big"] and len(blocks[i]["t"]) <= 120]
    # A book's chapters share one heading style: the largest type that opens three pages or more. A designed report
    # (many sizes of display type) gives no single style, or far too many "chapters": then none are made.
    for size in sorted({round(blocks[i]["h"]) for i in cands}, reverse=True):
        starts = [i for i in cands if abs(blocks[i]["h"] - size) <= size * 0.08]
        if len(starts) >= 3:
            distinct = len({_norm(blocks[i]["t"]) for i in starts})
            if len(starts) <= max(3, len(seen_pages) / 3.0) and distinct >= len(starts) * 0.8:
                return _titled(blocks, starts)
            break                                  # a repeated label ("Expert speak") is not a chapter title
    starts = [i for i, b in enumerate(blocks) if len(b["t"]) <= 80 and NUMBERED.match(b["t"])]
    if len(starts) >= 2:
        return _titled(blocks, starts)
    return []


def _label_starts(blocks):
    """20 Dec 2026: chapters that open with a small label on a line of its own ("SECTION 1", "Chapter Four") and their
    title in big type under it. The label may be no bigger than the text, so the big-heading rule above misses them."""
    seen, starts = set(), []
    for i, b in enumerate(blocks):
        if b["page"] in seen:
            continue
        seen.add(b["page"])
        nxt = blocks[i + 1] if i + 1 < len(blocks) else None
        if len(b["t"]) <= 30 and (LABEL.match(b["t"]) or CHAPTER_WORD.match(b["t"]) and len(b["t"].split()) <= 2) \
                and nxt and nxt["page"] == b["page"] and nxt["big"] and len(nxt["t"]) <= 120 and not LABEL.match(nxt["t"].strip()):
            starts.append((i, _label_case(b["t"]) + ": " + nxt["t"]))
    return starts if len(starts) >= 2 else []


CONTENTS_HEAD = re.compile(r"^(?:table of )?contents|^brief contents$|^विषय[- ]?सूची$|^अनुक्रम(?:णिका)?$", re.I)
_TRAIL = re.compile(r"(?:\s*[.·…_]{2,}\s*|\s{2,}|\s+)(?:\d{1,4}|[ivxlcdm]{1,6})$", re.I)   # dot leaders and a page number


def _contents_entries(pages, first=1):
    """The book's own printed contents page (20 Dec 2026): [{"label", "title"}], and the number of its last page.
    A label on a line of its own ("SECTION 1", "INTRODUCTION") is joined to the title under it."""
    limit = max(8, min(40, len(pages) // 4))
    for k, p in enumerate(pages[:limit]):
        lines = sorted(p["lines"], key=lambda l: l["y"])
        head = next((l for l in lines[:2] if CONTENTS_HEAD.match(l["t"].strip()) and len(l["t"].strip()) <= 30), None)
        if not head:
            continue
        rest, last = lines[lines.index(head) + 1:], k
        for q in range(k + 1, min(len(pages), k + 5)):      # a contents list that runs on: short lines ending in page numbers
            more = [l for l in pages[q]["lines"] if l["t"].strip()]
            if len(more) < 4 or sum(1 for l in more if len(l["t"]) <= 80) < len(more) * 0.8 \
                    or sum(1 for l in more if _TRAIL.search(l["t"].strip())) < len(more) * 0.5:
                break
            rest += sorted(more, key=lambda l: l["y"])
            last = q
        plain = [l["t"].strip() for l in rest if l["t"].strip() and not LABEL.match(l["t"].strip())]
        numbered = sum(1 for t in plain if _TRAIL.search(t)) >= max(1, len(plain) * 0.5)
        entries, label = [], None
        for n, l in enumerate(rest):
            t = l["t"].strip()
            if not t or len(t) > 140:
                continue
            nxt = rest[n + 1] if n + 1 < len(rest) else None
            if LABEL.match(t):
                if label:
                    entries.append({"label": "", "title": label["t"]})
                label = {"t": t, "x": l["x"]}
                continue
            if CHAPTER_WORD.match(t) and len(t.split()) <= 2 and nxt and nxt["x"] > l["x"] + 8 and not LABEL.match(nxt["t"].strip()):
                if label:
                    entries.append({"label": "", "title": label["t"]})
                label = {"t": t, "x": l["x"]}       # "INTRODUCTION" over its indented title
                continue
            title = _TRAIL.sub("", t).strip() if numbered and not LABEL.match(t) else t
            if not title:
                continue
            entries.append({"label": label["t"] if label else "", "title": title})
            label = None
        if label:
            entries.append({"label": "", "title": label["t"]})
        if len(entries) >= 2:
            return entries, pages[last].get("n") or last + first
    return None, None


def _same_title(want, text):
    a, b = _norm(want), _norm(text)
    return bool(a) and bool(b) and (a == b or (len(a) >= 8 and b.startswith(a)) or (len(b) >= 12 and a.startswith(b)))


def _contents_starts(pages, blocks, first=1):
    """Chapters found by matching the book's printed contents to the headings at the top of its pages."""
    entries, after = _contents_entries(pages, first)
    if not entries:
        return []
    rank, seen = [], {}
    for b in blocks:
        rank.append(seen.get(b["page"], 0))
        seen[b["page"]] = rank[-1] + 1
    starts, j = [], 0
    for e in entries:
        for i in range(j, len(blocks)):
            b = blocks[i]
            if b["page"] <= after or rank[i] > 3:
                continue
            label_here = e["label"] and i and blocks[i - 1]["page"] == b["page"] and _same_title(e["label"], blocks[i - 1]["t"])
            if _same_title(e["title"], b["t"]) or (e["label"] and _same_title(e["label"] + " " + e["title"], b["t"])):
                at = i - 1 if label_here else i
                if starts and starts[-1][0] >= at:
                    break
                title = e["title"] if not e["label"] else _label_case(e["label"]) + ": " + e["title"]
                starts.append((at, title))
                j = i + 1
                break
    return starts if len(starts) >= max(2, len(entries) * 0.5) else []


def _titled(blocks, starts):
    """A chapter's title: its heading, plus the next line when that is a big title too ("Chapter 1" + "The Beginning")."""
    out = []
    for i in starts:
        title = blocks[i]["t"]
        nxt = blocks[i + 1] if i + 1 < len(blocks) else None
        if nxt and nxt["big"] and nxt["page"] == blocks[i]["page"] and len(nxt["t"]) <= 100 and len(title) <= 40:
            title = title.rstrip(".:") + ": " + nxt["t"]
        out.append((i, title))
    return out


def _front_starts(tp, starts, groups=None):
    """20 Dec 2026: the pages before the first chapter, cut where each begins: the title page, copyright and reprint
    details, a dedication, the contents, a foreword or preface. Returns starts as (index, title, kind); kind None is a
    chapter. groups: what counts as one page (the page number; an EPUB's file)."""
    first = starts[0][0] if starts else 0
    if first <= 0:
        return starts
    key = groups or [p for p, _ in tp]
    pages = []
    for i in range(first):
        if pages and key[i] == key[pages[-1][0]]:
            pages[-1].append(i)
        else:
            pages.append([i])
    found = []
    for idx in pages:
        head = tp[idx[0]][1].strip()
        text = " ".join(tp[i][1] for i in idx)
        kind = extra_by_title(head) if len(head) <= 60 else None
        title = head if kind else None
        if not kind and _copyright_page(text):
            kind = "copyright"
        elif not kind and len(head) <= 40 and CHAPTER_WORD.match(head) and head[-1:] not in ".!?,;":
            found.append((idx[0], head, None))           # a foreword, a preface, an introduction: a chapter
            continue
        elif not kind and len(text) <= 260 and _DEDICATION.match(text):
            kind = "dedication"
        elif not kind and len(text) <= 400:
            kind = "title"                              # a short page: the title page, a half-title, an epigraph
        if kind:
            if found and found[-1][2] == kind and kind != "contents":
                continue                                # the same kind runs on (two pages of copyright details)
            found.append((idx[0], title or EXTRA_LABEL[kind], kind))
        elif not found:
            found.append((idx[0], OPENING, None))       # long text with no heading: kept as a chapter, to be safe
    return [s for s in found if s[0] < first] + [s for s in starts if s[0] >= first] if found else starts


def _back_starts(tp, starts, groups=None):
    """Pages after the chapters that are not chapters (an index, notes, references, about the author, a note of thanks)
    found by their title at the top of a page, when the contents did not list them (20 Dec 2026)."""
    if not starts:
        return starts
    key = groups or [p for p, _ in tp]
    have = {s[0] for s in starts}
    extra = []
    for i in range(starts[-1][0] + 1, len(tp)):
        if i in have or key[i] == key[i - 1]:
            continue
        t = tp[i][1].strip()
        kind = extra_by_title(t) if len(t) <= 40 else None
        if kind in _BACK:
            extra.append((i, t, kind))
    return sorted(starts + extra, key=lambda s: s[0])


def chapters(texts_and_pages, starts, ocr=False, groups=None):
    """texts_and_pages: [(page, text)]; starts: [(index, title)] or [(index, title, kind)]. -> blocks for extract.build,
    and the articles. ocr: the text was read from pictures (a scanned book), so amounts are checked and the chapters are
    not "verified". Each article that is not a chapter carries "extra": its kind (20 Dec 2026)."""
    out, arts = [], []
    starts = [tuple(s) if len(s) == 3 else (s[0], s[1], None) for s in starts]
    if starts:
        starts = _back_starts(texts_and_pages, _front_starts(texts_and_pages, starts, groups), groups)
    kinds = {s[0]: s[2] for s in starts}
    starts = [(s[0], s[1]) for s in starts]
    marks = dict(starts)
    first = starts[0][0] if starts else len(texts_and_pages)
    if first > 0 and starts:
        arts.append({"title": OPENING, "page": texts_and_pages[0][0], "verified": not ocr})
        out.append((texts_and_pages[0][0], False, OPENING, 0, True))
    n = len(arts) - 1
    skip_next = False
    skip = 0
    for i, (page, text) in enumerate(texts_and_pages):
        if skip:
            skip -= 1
            continue
        if skip_next:
            skip_next = False
            continue
        if not starts:
            out.append((page, ocr, text))
            continue
        if i in marks:
            n = len(arts)
            title = marks[i]
            arts.append({"title": title, "page": page, "verified": not ocr})
            if kinds.get(i):
                arts[-1]["extra"] = kinds[i]
            out.append((page, False, title, n, True))
            printed = _title_blocks(title, texts_and_pages, i)
            if printed:
                skip = printed - 1
                continue
            if _fits(title, text) or _norm(text) == _norm(title):
                # the heading itself is the title; a second title line joined into it is not read twice
                if ": " in title and i + 1 < len(texts_and_pages) and _fits(title.split(": ", 1)[1], texts_and_pages[i + 1][1]):
                    skip_next = True
                continue
        out.append((page, ocr, text, n, False))
    # what a chapter from the book's own contents (or EPUB contents) is called tells what it is
    text_of = {}
    for item in out:
        if len(item) > 3 and not item[4]:
            text_of[item[3]] = text_of.get(item[3], "") + " " + item[2]
    seen_chapter = False
    for k, a in enumerate(arts):
        if "extra" not in a:
            kind = extra_by_title(a["title"]) if a["title"] != OPENING else None
            if not kind and not seen_chapter and _copyright_page(text_of.get(k, "")):
                kind = "copyright"
            if kind == "contents" and seen_chapter and "अनुक्रमणिका" in a["title"]:
                kind = "index"                          # अनुक्रमणिका at the back of a book is its index
            if kind:
                a["extra"] = kind
        seen_chapter = seen_chapter or "extra" not in a
    return out, arts


def book_document(title, pages, outline=None, ocr=False, first=1, need=2):
    """The PDF reader's pages (lines with their places) -> a document, split into chapters where it can be.
    ocr: the pages are scans read by Google Vision (places are fractions of the page; scaled to points here)."""
    if ocr:
        for p in pages:
            W, H = 1000.0, 1000.0 * (p.get("h") or 1) / (p.get("w") or 1)
            p["w"], p["h"] = W, H
            p["lines"] = [dict(l, x=l["x"] * W, y=l["y"] * H, w=l["w"] * W, h=l["h"] * H) for l in p.get("lines") or []]
    if not ocr:
        small_caps(pages)
    tidy_lines(pages)
    pages, removed = strip_furniture(pages, head_names(title, outline), first)
    for p in pages:
        for l in p["lines"]:
            l["t"] = close_up(l["t"]).replace("\x00", "")
    blocks = _blocks_from_pages(pages, first)
    around = 0
    if blocks and not any((p.get("cols") or 1) >= 3 for p in pages):       # a book, not a newspaper page
        blocks, around = tidy_blocks(blocks)
    if not blocks:
        raise extract.LoadError("No print could be read on these pages." if ocr else "This PDF has no text in it.")
    how = "outline" if _outline_starts(blocks, outline or [], len(pages), need) else ""
    starts = _outline_starts(blocks, outline or [], len(pages), need)
    if not starts:                                 # 20 Dec 2026: the printed contents page, then labels over titles
        starts = _contents_starts(pages, blocks, first)
        how = "contents" if starts else ""
    starts = starts or _label_starts(blocks) or _heading_starts(blocks)
    paper = not starts and any((p.get("cols") or 1) >= 3 for p in pages)
    if paper:
        starts = _headline_starts(blocks)
    boxes = {"box": 0, "aside": 0, "quotes": 0}
    if paper and starts:
        items, arts, boxes = paper_articles(blocks, starts, ocr)
    else:
        items, arts = chapters([(b["page"], b["t"]) for b in blocks], starts, ocr)
    notes = []
    if ocr:
        notes.append("%d scanned page%s read by Google Vision. Check for misread words; amounts that may be misread are "
                     "held back, as for photos." % (len(pages), "" if len(pages) == 1 else "s"))
    if removed:
        notes.append("Page numbers and the titles printed at the top or foot of each page are left out "
                     "(%d line%s)." % (removed, "" if removed == 1 else "s"))
    if around:
        notes.append("The figures along the sides of charts, chart credits and blank-page notices are left out (%d)." % around)
    if arts and paper:
        main = len([a for a in arts if a["title"] != OPENING and not a.get("box")])
        notes.append("This looks like a newspaper or magazine page: it was read column by column and split into %d "
                     "article%s at the headlines. Tick the ones you want, then press Read selected."
                     % (main, "" if main == 1 else "s"))
        extra = []
        if boxes["box"] + boxes["aside"]:
            n = boxes["box"] + boxes["aside"]
            extra.append("%d box%s and side piece%s (told apart by %s) %s read after the story %s belong%s to, and listed under it"
                         % (n, "" if n == 1 else "es", "" if n == 1 else "s",
                            "their tint" if not boxes["aside"] else "their type and colour" if not boxes["box"] else "their tint, type and colour",
                            "is" if n == 1 else "are", "it" if n == 1 else "they", "s" if n == 1 else ""))
        if boxes["quotes"]:
            extra.append("%d pull quote%s that repeat%s the story's own words %s left out"
                         % (boxes["quotes"], "" if boxes["quotes"] == 1 else "s", "s" if boxes["quotes"] == 1 else "",
                            "is" if boxes["quotes"] == 1 else "are"))
        if extra:
            notes.append(". ".join(e[0].upper() + e[1:] for e in extra) + ".")
    elif arts:
        notes.append(split_note(arts, {"outline": " from the book's own contents", "contents": " from the book's printed contents page"}.get(how, "")))
    if extract.looks_garbled(" ".join(b["t"] for b in blocks[:400])):
        notes.append("This text looks garbled. The file may use an old Hindi font that cannot be read reliably.")
    doc = extract.build(title, "file", items, notes)
    if arts:
        doc["articles"] = arts
        doc["book"] = not paper
    return doc


def split_note(arts, how=""):
    """The note under a book's title: how many chapters, and what is left out unless ticked (20 Dec 2026)."""
    n = len([a for a in arts if a["title"] != OPENING and not a.get("extra")])
    x = len([a for a in arts if a.get("extra")])
    out = "Split into %d chapter%s%s." % (n, "" if n == 1 else "s", how)
    if x:
        out += " %d other part%s (copyright and printing details, contents, thanks, index and the like) %s listed but not read unless ticked." % (
            x, "" if x == 1 else "s", "is" if x == 1 else "are")
    return out + " Tick the ones you want, then press Read selected."


def _headline_starts(blocks):
    """A page of several articles (a newspaper or magazine PDF): each headline, in type well above the body's,
    opens an article. A kicker or strap set big just under it joins its title."""
    heights = sorted(b["h"] for b in blocks if not b["big"]) or [10]
    body = heights[len(heights) // 2]
    starts = [i for i, b in enumerate(blocks) if b["big"] and b["h"] >= body * 1.6 and 3 <= len(b["t"]) <= 160
              and not (i and blocks[i - 1]["big"] and blocks[i - 1]["h"] >= b["h"] * 0.9)]
    # a heading inside a box (13 Dec 2026 d) is the box's own: the box goes with the story before it
    starts = [i for k, i in enumerate(starts) if not (blocks[i].get("box") and k and any(not blocks[j].get("box") for j in starts[:k]))]
    return _titled(blocks, starts) if len(starts) >= 2 else []


# ------------------------------------------------------------------ a newspaper page's boxes and asides (13 Dec 2026 d)
# The user's request: a page has stories, and beside them data boxes, highlights and side pieces. These are told apart
# by what sets them apart in print: a tint behind them (the PDF reader marks such lines with their box), or a type and
# colour of their own. Each is read after the story it stands in, announced, and listed under it. A pull quote (the
# story's own words again, in bigger type) is left out; a standfirst under the headline is kept where it is.
BOX_MARK = "⁣box⁣"                        # a box's title, until finish_boxes() names it (photos, web)
_HIGHLIGHTS = re.compile(r"^(key )?(highlights?|points|takeaways|key points|at a glance|in brief|in short|quick (read|take)s?|"
                         r"what we know|the big picture|tl;?dr|top (points|takeaways))\b", re.I)
_BULLET = re.compile(r"^\s*(?:[•▪●◦■□►▶➤✓✔\-–*]|\(?\d{1,2}[.)])\s")


def _words(t):
    return re.findall(r"[^\W_]+", t.lower())


def _repeats(text, rest):
    """How much of `text` is the same words, in the same order, as somewhere in `rest` (0 to 1)."""
    w = _words(text)
    if len(w) < 4:
        return 0.0
    grams = {tuple(w[i:i + 3]) for i in range(len(w) - 2)}
    r = _words(rest)
    have = {tuple(r[i:i + 3]) for i in range(len(r) - 2)}
    return len(grams & have) / max(1, len(grams))


def box_kind(title, texts):
    words = sum(len(_words(t)) for t in texts)
    if _HIGHLIGHTS.match(title or "") or (len(texts) >= 2 and sum(1 for t in texts if _BULLET.match(t)) >= len(texts) * 0.6):
        return "highlights"
    if not title and texts and texts[0][:1] in "\"“‘'" and words <= 80:
        return "quote"
    return "box"


def _hindi(texts):
    letters = "".join(texts)
    dev = len(re.findall(r"[ऀ-ॿ]", letters))
    return dev > len(re.findall(r"[A-Za-z]", letters))


def box_heading(kind, title, texts):
    """What is said before a box: "Alongside this story, a box: In numbers." (in Hindi on a Hindi page)."""
    title = (title or "").strip().rstrip(".:;")
    if _hindi([title] + list(texts)):
        if kind == "highlights":
            return "इस ख़बर की मुख्य बातें" + (": " + title if title and not _HIGHLIGHTS.match(title) else "") + "।"
        if kind == "quote":
            return "इस ख़बर के साथ एक उद्धरण" + (": " + title if title else "") + "।"
        return "इस ख़बर के साथ एक बॉक्स" + (": " + title if title else "") + "।"
    if kind == "highlights":
        return "Alongside this story, the highlights" + (": " + title if title and not _HIGHLIGHTS.match(title) else "") + "."
    if kind == "quote":
        return "Alongside this story, a quote" + (": " + title if title else "") + "."
    return "Alongside this story, a box" + (": " + title if title else "") + "."


def box_label(kind, title):
    """Its name in the contents: "Box · In numbers"."""
    word = {"highlights": "Highlights", "quote": "Quote"}.get(kind, "Box")
    title = (title or "").strip()
    return word if not title or _norm(title) == _norm(word) else word + " · " + title


def _box_title(group, body_h):
    """A box's own heading: its first paragraph, when it is short and set apart (bigger, or another type), and not the
    first item of a list."""
    if len(group) < 2:
        return ""
    first = group[0]
    t = first["t"]
    others = group[1:]
    own = first["big"] or first["h"] > max(b["h"] for b in others) * 1.08 or first.get("style") != others[0].get("style")
    if len(t) <= 80 and len(_words(t)) <= 12 and t.rstrip()[-1:] not in ".;" and (own or t.isupper()) and not _BULLET.match(t):
        return t.rstrip(":")
    return ""


def dropped_before(kept, k, main):
    """True when the block just before main[k] was left out (so main[k] may finish kept[-1]'s sentence)."""
    return k > 0 and main[k - 1] is not kept[-1] and kept[-1] is not main[k - 1]


def paper_articles(blocks, starts, ocr=False):
    """A newspaper page's blocks and headline starts -> blocks for extract.build, the articles, and what was done."""
    out, arts = [], []
    done = {"box": 0, "aside": 0, "quotes": 0}
    marks = dict(starts)
    first = starts[0][0]
    ranges = []
    if first > 0:
        ranges.append((None, 0, first))
    for k, (i, title) in enumerate(starts):
        ranges.append((title, i, starts[k + 1][0] if k + 1 < len(starts) else len(blocks)))
    hs = sorted(b["h"] for b in blocks if not b["big"]) or [10]
    page_body = hs[len(hs) // 2]

    def emit(title, group, page, box=None):
        n = len(arts)
        if box:
            texts = [b["t"] for b in group]
            arts.append({"title": box_label(box, title), "page": page, "verified": not ocr, "box": box})
            out.append((page, False, box_heading(box, title, texts), n, True))
        else:
            arts.append({"title": title, "page": page, "verified": not ocr})
            out.append((page, False, title, n, True))
        for b in group:
            out.append((b["page"], ocr, b["t"], n, False))

    for title, s, e in ranges:
        group = blocks[s:e]
        if title is None:                          # before the first headline: as before
            n = len(arts)
            arts.append({"title": OPENING, "page": group[0]["page"], "verified": not ocr})
            out.append((group[0]["page"], False, OPENING, n, True))
            for b in group:
                out.append((b["page"], ocr, b["t"], n, False))
            continue
        head = group[0]
        rest = group[1:] if (_fits(title, head["t"]) or _norm(head["t"]) == _norm(title)) else group[:]
        if rest and ": " in title and _fits(title.split(": ", 1)[1], rest[0]["t"]):
            rest = rest[1:]                         # a second title line joined into the title
        main, boxes = [], []
        for b in rest:
            if b.get("box"):
                if boxes and boxes[-1][0] == b["box"]:
                    boxes[-1][1].append(b)
                else:
                    boxes.append((b["box"], [b]))
            else:
                main.append(b)
        # the story's own type: what most of its letters are set in
        count = {}
        for b in main:
            if not b["big"]:
                count[b["style"]] = count.get(b["style"], 0) + len(b["t"])
        body_style = max(count, key=count.get) if count else None
        body_h = statistics.median([b["h"] for b in main if b["style"] == body_style] or [page_body])
        # pull quotes: bigger, or other, type repeating the story's own words
        story = " ".join(b["t"] for b in main)
        kept = []
        for k, b in enumerate(main):
            w = len(_words(b["t"]))
            set_apart = b["h"] >= body_h * 1.2 or (body_style and b["style"] != body_style)
            others = story.replace(b["t"], " ")
            if k >= 1 and set_apart and 4 <= w <= 70 and _repeats(b["t"], others) >= 0.6:
                done["quotes"] += 1
                continue
            if kept and dropped_before(kept, k, main) and kept[-1]["t"].rstrip()[-1:] not in ENDS and b["t"][:1].islower():
                kept[-1] = dict(kept[-1], t=kept[-1]["t"] + " " + b["t"])    # the sentence the quote stood in, joined again
                continue
            kept.append(b)
        main = kept
        # asides: a run of paragraphs, after the story has begun, in a type and colour of their own, of some length
        if body_style and body_style[0]:
            body_at = next((k for k, b in enumerate(main) if b["style"] == body_style and not b["big"]), None)
            if body_at is not None:
                keep, run = [], []

                def close(run):
                    words = sum(len(_words(b["t"])) for b in run)
                    if len(run) >= 2 and words >= 30:
                        boxes.append((None, run))
                        done["aside"] += 1
                    else:
                        keep.extend(run)
                for k, b in enumerate(main):
                    if k > body_at and b["style"] != body_style:
                        run.append(b)
                        continue
                    if run:
                        close(run)
                        run = []
                    keep.append(b)
                if run:
                    close(run)
                main = keep
        if not main and boxes:                     # a story that is all box: it is the story
            main = [b for _, g in boxes for b in g]
            boxes = []
        emit(title, main, head["page"])
        for key, g in boxes:
            if key is not None:
                done["box"] += 1
            own = _box_title(g, body_h)
            body = g[1:] if own else g
            if not body:
                body, own = g, ""
            emit(own, body, g[0]["page"], box=box_kind(own, [b["t"] for b in body]))
    return out, arts, done


def finish_boxes(doc):
    """Boxes marked by the photo and link readers (their title starts with BOX_MARK): named in the contents, and their
    heading said as "Alongside this story, a box: ..."."""
    arts = doc.get("articles") or []
    for n, a in enumerate(arts):
        t = a.get("title") or ""
        if not t.startswith(BOX_MARK):
            continue
        kind, _, title = t[len(BOX_MARK):].partition(BOX_MARK)
        kind = kind if kind in ("box", "highlights", "quote") else "box"
        texts = [" ".join(p["sentences"]) for p in doc["paras"] if p.get("article") == n and not p.get("headline")]
        if not texts and title:
            texts = [title]
        a["title"] = box_label(kind, title)
        a["box"] = kind
        for p in doc["paras"]:
            if p.get("article") == n and p.get("headline"):
                p["sentences"] = [box_heading(kind, title, texts)]
                break
    return doc


# ------------------------------------------------------------------ text already in paragraphs (Word, plain text)

def split_by_headings(doc, levels=None):
    """A built document with no articles: chapters at its "Chapter 4" lines (or at the given heading paragraphs)."""
    if doc.get("articles"):
        return doc
    paras = doc["paras"]
    texts = [" ".join(p["sentences"]) for p in paras]
    if levels is None:
        starts = [i for i, t in enumerate(texts) if len(t) <= 80 and NUMBERED.match(t)]
        if len(starts) < 2:
            return doc
        starts = [(i, texts[i]) for i in starts]
    else:
        starts = levels
        if len(starts) < 2:
            return doc
    items, arts = chapters([(p["page"], t) for p, t in zip(paras, texts)], starts)
    new = extract.build(doc["title"], doc.get("source", "file"), items, doc.get("notes"))
    new["articles"] = arts
    new["book"] = True
    new["notes"] = list(doc.get("notes") or []) + [split_note(arts)]
    return new


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_document(data, title):
    """A .docx with its heading styles kept, so Heading 1 (or Title) paragraphs become chapters."""
    z = zipfile.ZipFile(io.BytesIO(data))
    names = {}
    try:
        for s in ET.fromstring(z.read("word/styles.xml")).iter(_W + "style"):
            sid = s.get(_W + "styleId") or ""
            nm = s.find(_W + "name")
            names[sid] = (nm.get(_W + "val") if nm is not None else sid).lower()
    except KeyError:
        pass
    texts, levels = [], []
    for p in ET.fromstring(z.read("word/document.xml")).iter(_W + "p"):
        buf = []
        for el in p.iter():
            if el.tag == _W + "t":
                buf.append(el.text or "")
            elif el.tag == _W + "tab":
                buf.append("\t")
            elif el.tag == _W + "br":
                buf.append("\n")
        text = "".join(buf).strip()
        if not text:
            continue
        level = None
        ppr = p.find(_W + "pPr")
        if ppr is not None:
            st = ppr.find(_W + "pStyle")
            name = names.get(st.get(_W + "val"), (st.get(_W + "val") or "").lower()) if st is not None else ""
            m = re.search(r"heading\s*(\d)", name)
            if m:
                level = int(m.group(1))
            elif name == "title":
                level = 0
            ol = ppr.find(_W + "outlineLvl")
            if level is None and ol is not None and (ol.get(_W + "val") or "").isdigit():
                level = int(ol.get(_W + "val")) + 1
        texts.append(text)
        levels.append(level)
    return _styled_document(title, texts, levels)


def _styled_document(title, texts, levels):
    if not texts:
        raise extract.LoadError("No text was found in this file.")
    doc = extract.load_text("\n\n".join(texts), title, "file")
    # load_text may join or split paragraphs; find each heading again by its words
    paras = doc["paras"]
    ptexts = [" ".join(p["sentences"]) for p in paras]
    chosen = None
    for lv in (1, 2, 0):
        heads = [t for t, l in zip(texts, levels) if l == lv and len(t) <= 150]
        if len(heads) >= 2:
            chosen = heads
            break
    if not chosen:
        return split_by_headings(doc)
    starts, j = [], 0
    for h in chosen:
        while j < len(ptexts) and _norm(ptexts[j]) != _norm(h) and not _fits(h, ptexts[j]):
            j += 1
        if j < len(ptexts):
            starts.append((j, h))
            j += 1
    return split_by_headings(doc, starts)


# ------------------------------------------------------------------ EPUB

def _local(tag):
    return tag.rsplit("}", 1)[-1]


class _Blocks(HTMLParser):
    """An EPUB page -> its blocks of text in order, with the ids met on the way (for the contents' #fragments)."""
    BLOCK = {"p", "div", "li", "blockquote", "pre", "h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd", "td", "th",
             "section", "article", "figcaption", "br", "tr", "hr"}
    SKIP = {"script", "style", "head", "title", "svg", "math"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.buf, self.skip, self.heading = [], [], 0, 0

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        if text:
            self.out.append(("text", text, self.heading))
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
            return
        if tag in self.BLOCK:
            self.flush()
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.heading = int(tag[1])
        for k, v in attrs:
            if k in ("id", "name") and v:
                self.flush()
                self.out.append(("id", v, 0))

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if tag in self.BLOCK:
            self.flush()
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.heading = 0

    def handle_data(self, data):
        if not self.skip:
            self.buf.append(data)


def _toc(z, opf, base, manifest):
    """[(file, fragment, title, depth)] from the EPUB 3 nav page, else the EPUB 2 toc.ncx."""
    out = []
    nav = next((m for m in manifest.values() if "nav" in (m.get("properties") or "").split()), None)
    if nav:
        path = posixpath.normpath(posixpath.join(base, nav["href"]))
        try:
            root = ET.fromstring(z.read(path))
        except Exception:
            root = None
        if root is not None:
            navs = [e for e in root.iter() if _local(e.tag) == "nav"]
            toc = next((e for e in navs if any(v == "toc" for k, v in e.attrib.items() if k.endswith("type"))),
                       navs[0] if navs else None)

            def walk(ol, depth):
                for li in [c for c in ol if _local(c.tag) == "li"]:
                    a = next((c for c in li.iter() if _local(c.tag) in ("a", "span")), None)
                    if a is not None and a.get("href"):
                        href = urllib.parse.unquote(a.get("href"))
                        f, _, frag = href.partition("#")
                        out.append((posixpath.normpath(posixpath.join(posixpath.dirname(path), f)), frag,
                                    re.sub(r"\s+", " ", "".join(a.itertext())).strip(), depth))
                    for sub in [c for c in li if _local(c.tag) == "ol"]:
                        walk(sub, depth + 1)
            if toc is not None:
                ol = next((c for c in toc.iter() if _local(c.tag) == "ol"), None)
                if ol is not None:
                    walk(ol, 0)
    if out:
        return out
    spine = next((e for e in opf.iter() if _local(e.tag) == "spine"), None)
    ncx_id = spine.get("toc") if spine is not None else None
    ncx = manifest.get(ncx_id) or next((m for m in manifest.values() if m.get("media-type") == "application/x-dtbncx+xml"), None)
    if not ncx:
        return out
    path = posixpath.normpath(posixpath.join(base, ncx["href"]))
    try:
        root = ET.fromstring(z.read(path))
    except Exception:
        return out

    def points(node, depth):
        for np_ in [c for c in node if _local(c.tag) == "navPoint"]:
            label = next((c for c in np_.iter() if _local(c.tag) == "text"), None)
            content = next((c for c in np_ if _local(c.tag) == "content"), None)
            if content is not None and content.get("src"):
                f, _, frag = urllib.parse.unquote(content.get("src")).partition("#")
                out.append((posixpath.normpath(posixpath.join(posixpath.dirname(path), f)), frag,
                            re.sub(r"\s+", " ", label.text or "").strip() if label is not None else "", depth))
            points(np_, depth + 1)
    navmap = next((e for e in root.iter() if _local(e.tag) == "navMap"), None)
    if navmap is not None:
        points(navmap, 0)
    return out


def epub_document(data, title):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        container = ET.fromstring(z.read("META-INF/container.xml"))
        opf_path = next(e.get("full-path") for e in container.iter() if _local(e.tag) == "rootfile")
        opf = ET.fromstring(z.read(opf_path))
    except Exception:
        raise extract.LoadError("This EPUB could not be opened. It may be damaged, or locked by DRM (books bought from "
                                "Kindle or some shops are locked and cannot be read by other apps).")
    if any(n.startswith("META-INF/encryption.xml") for n in z.namelist()):
        enc = z.read("META-INF/encryption.xml").decode("utf-8", "replace")
        if "font" not in enc.lower() or enc.lower().count("<enc:encrypteddata") > enc.lower().count("font"):
            raise extract.LoadError("This EPUB is locked by DRM, so its text cannot be read. Books from Kindle, Google "
                                    "Play and some other shops are locked; DRM-free EPUBs work.")
    base = posixpath.dirname(opf_path)
    book_title = next((e.text for e in opf.iter() if _local(e.tag) == "title" and e.text), None) or title
    manifest = {}
    for e in opf.iter():
        if _local(e.tag) == "item":
            manifest[e.get("id")] = {"href": urllib.parse.unquote(e.get("href") or ""), "media-type": e.get("media-type"),
                                     "properties": e.get("properties")}
    spine = [e.get("idref") for e in opf.iter() if _local(e.tag) == "itemref" and e.get("linear") != "no"]
    files = [posixpath.normpath(posixpath.join(base, manifest[i]["href"])) for i in spine if i in manifest]
    toc = [t for t in _toc(z, opf, base, manifest) if t[2]]
    top = [t for t in toc if t[3] == 0]
    pick = top if len(top) >= 3 else [t for t in toc if t[3] <= 1]
    at_file = {}
    for f, frag, name, _ in pick:
        at_file.setdefault(f, []).append((frag, name))
    texts, starts, heads = [], [], []
    for n, f in enumerate(files, 1):
        try:
            raw = z.read(f).decode("utf-8", "replace")
        except KeyError:
            continue
        parser = _Blocks()
        parser.feed(raw)
        parser.flush()
        wanted = dict(at_file.get(f, []))
        if "" in wanted:
            starts.append((len(texts), wanted.pop("")))
        first_head = None
        for kind, value, level in parser.out:
            if kind == "id":
                if value in wanted:
                    starts.append((len(texts), wanted.pop(value)))
                continue
            if level and first_head is None:
                first_head = (len(texts), value)
            texts.append((n, value))
        for name in wanted.values():                       # a fragment never met: start at the end of the page
            starts.append((len(texts), name))
        if first_head:
            heads.append(first_head)
    texts_clean = []
    for page, t in texts:                          # an EPUB has no printed pages: all of it is "page 1"
        texts_clean.append((1, extract.clean(t).strip()))
    if not any(t for _, t in texts_clean):
        raise extract.LoadError("No text was found in this EPUB.")
    # keep starts that point at text, one per spot, in order
    good, used = [], set()
    for i, name in sorted(starts, key=lambda s: s[0]):
        if i < len(texts_clean) and i not in used:
            good.append((i, name))
            used.add(i)
    if len(good) < 2:
        good = [(i, t) for i, t in heads if len(t) <= 120]
    if len(good) < 2:
        good = []
    items, arts = chapters(texts_clean, good, groups=[n for n, _ in texts])      # an EPUB's pages: its files
    notes = [split_note(arts, " from the book's own contents")] if arts else []
    doc = extract.build(re.sub(r"\s+", " ", book_title).strip(), "file", [it for it in items if it[2]], notes)
    if arts:
        doc["articles"] = arts
        doc["book"] = True
    return doc
