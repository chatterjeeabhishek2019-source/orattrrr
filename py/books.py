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
ENDS = ".!?:;।\"”’)…"
OPENING = "Opening pages"


def _norm(t):
    t = re.sub(r"\d+", "#", t.lower())
    return re.sub(r"[^\w#]+", " ", t).strip()


# ------------------------------------------------------------------ PDF

def strip_furniture(pages):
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
            for key in {_norm(l["t"]) for l in group}:
                seen[(where, key)] = seen.get((where, key), 0) + 1
    need = 2 if len(pages) <= 6 else 3
    removed = 0
    for p, (top, foot) in zip(pages, zones):
        drop = []
        for where, group in (("t", top), ("f", foot)):
            for l in group:
                key = _norm(l["t"])
                if PAGE_NO.match(l["t"].strip()):
                    drop.append(l)
                elif l["h"] <= body * 1.3 and len(key) >= 2 and seen.get((where, key), 0) >= need:
                    drop.append(l)           # the same words at the top (or foot) of three pages or more (two in a short PDF)
        if drop:
            p["lines"] = [l for l in p["lines"] if l not in drop]
            removed += len(drop)
    return pages, removed


def _blocks_from_pages(pages, first=1):
    """Lines -> paragraphs, across page breaks. Each block: {"page", "t", "big"} (big = heading-sized type)."""
    heights = [l["h"] for p in pages for l in p["lines"]]
    body = statistics.median(heights) if heights else 10
    blocks, cur, prev = [], None, None
    for n, p in enumerate(pages, first):
        lines = p["lines"]
        if not lines:
            continue
        wide = [l for l in lines if l["w"] > (p.get("w") or 1) * 0.35] or lines
        left = min(l["x"] for l in wide)
        right = max(l["x"] + l["w"] for l in wide)
        edges = {}                                 # a page in columns (13 Dec 2026): each column's own left and right
        for l in lines:
            if "r" in l:
                e = edges.setdefault(l["r"], [l["x"], l["x"] + l["w"]])
                e[0], e[1] = min(e[0], l["x"]), max(e[1], l["x"] + l["w"])
        for i, l in enumerate(lines):
            if l.get("r") in edges and (p.get("cols") or 1) > 1:
                left, right = edges[l["r"]]
            t = l["t"].strip()
            big = l["h"] >= body * 1.3
            new = cur is None
            if not new:
                same_page = prev["page"] == n
                gap = l["y"] - (prev["y"] + prev["h"]) if same_page else 0
                indent = l["x"] - left > body * 0.8 and l["x"] - left < body * 8
                short = prev["x"] + prev["w"] < prev["right"] - body * 2.5
                ended = prev["t"].rstrip()[-1:] in ENDS
                if big != cur["big"] or (big and gap > body * 0.6):
                    new = True
                elif same_page and gap > max(l["h"], prev["h"]) * 0.75:
                    new = True
                elif indent and ended:
                    new = True
                elif short and ended:
                    new = True
                elif not same_page and ended and (indent or not prev["t"].rstrip()):
                    new = True
                elif re.match(r"^(?:[•▪●◦\-–*]|\(?\d{1,2}[.)])\s", t):
                    new = True
                elif CHAPTER_WORD.match(t) and len(t) < 60 and ended:
                    new = True
            if new:
                cur = {"page": n, "t": t, "big": big, "h": l["h"]}
                blocks.append(cur)
            else:
                if cur["t"].endswith("-") and t[:1].islower():
                    cur["t"] = cur["t"][:-1] + t
                else:
                    cur["t"] = cur["t"] + " " + t
            prev = dict(l, page=n, t=t, right=right)
    for b in blocks:
        b["t"] = re.sub(r"\s+", " ", extract.clean(b["t"])).strip()
    return [b for b in blocks if b["t"]]


def _fits(title, text):
    a, b = _norm(title), _norm(text)
    return bool(a) and bool(b) and (b.startswith(a[:40]) or a.startswith(b[:40]))


def _outline_starts(blocks, outline, npages):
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
    return starts if len(starts) >= 2 else []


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


def chapters(texts_and_pages, starts, ocr=False):
    """texts_and_pages: [(page, text)]; starts: [(index, title)]. -> blocks for extract.build, and the articles.
    ocr: the text was read from pictures (a scanned book), so amounts are checked and the chapters are not "verified"."""
    out, arts = [], []
    marks = dict(starts)
    first = starts[0][0] if starts else len(texts_and_pages)
    if first > 0 and starts:
        arts.append({"title": OPENING, "page": texts_and_pages[0][0], "verified": not ocr})
        out.append((texts_and_pages[0][0], False, OPENING, 0, True))
    n = len(arts) - 1
    skip_next = False
    for i, (page, text) in enumerate(texts_and_pages):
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
            out.append((page, False, title, n, True))
            if _fits(title, text) or _norm(text) == _norm(title):
                # the heading itself is the title; a second title line joined into it is not read twice
                if ": " in title and i + 1 < len(texts_and_pages) and _fits(title.split(": ", 1)[1], texts_and_pages[i + 1][1]):
                    skip_next = True
                continue
        out.append((page, ocr, text, n, False))
    return out, arts


def book_document(title, pages, outline=None, ocr=False, first=1):
    """The PDF reader's pages (lines with their places) -> a document, split into chapters where it can be.
    ocr: the pages are scans read by Google Vision (places are fractions of the page; scaled to points here)."""
    if ocr:
        for p in pages:
            W, H = 1000.0, 1000.0 * (p.get("h") or 1) / (p.get("w") or 1)
            p["w"], p["h"] = W, H
            p["lines"] = [dict(l, x=l["x"] * W, y=l["y"] * H, w=l["w"] * W, h=l["h"] * H) for l in p.get("lines") or []]
    pages, removed = strip_furniture(pages)
    blocks = _blocks_from_pages(pages, first)
    if not blocks:
        raise extract.LoadError("No print could be read on these pages." if ocr else "This PDF has no text in it.")
    starts = _outline_starts(blocks, outline or [], len(pages)) or _heading_starts(blocks)
    paper = not starts and any((p.get("cols") or 1) >= 3 for p in pages)
    if paper:
        starts = _headline_starts(blocks)
    items, arts = chapters([(b["page"], b["t"]) for b in blocks], starts, ocr)
    notes = []
    if ocr:
        notes.append("%d scanned page%s read by Google Vision. Check for misread words; amounts that may be misread are "
                     "held back, as for photos." % (len(pages), "" if len(pages) == 1 else "s"))
    if removed:
        notes.append("Page numbers and the titles printed at the top or foot of each page are left out "
                     "(%d line%s)." % (removed, "" if removed == 1 else "s"))
    if arts and paper:
        notes.append("This looks like a newspaper or magazine page: it was read column by column and split into %d "
                     "article%s at the headlines. Tick the ones you want, then press Read selected."
                     % (len([a for a in arts if a["title"] != OPENING]), "" if len(arts) == 1 else "s"))
    elif arts:
        notes.append("Split into %d chapter%s%s. Tick the ones you want, then press Read selected."
                     % (len([a for a in arts if a["title"] != OPENING]), "" if len(arts) == 1 else "s",
                        " from the book's own contents" if outline and _outline_starts(blocks, outline, len(pages)) else ""))
    if extract.looks_garbled(" ".join(b["t"] for b in blocks[:400])):
        notes.append("This text looks garbled. The file may use an old Hindi font that cannot be read reliably.")
    doc = extract.build(title, "file", items, notes)
    if arts:
        doc["articles"] = arts
        doc["book"] = not paper
    return doc


def _headline_starts(blocks):
    """A page of several articles (a newspaper or magazine PDF): each headline, in type well above the body's,
    opens an article. A kicker or strap set big just under it joins its title."""
    heights = sorted(b["h"] for b in blocks if not b["big"]) or [10]
    body = heights[len(heights) // 2]
    starts = [i for i, b in enumerate(blocks) if b["big"] and b["h"] >= body * 1.6 and 3 <= len(b["t"]) <= 160
              and not (i and blocks[i - 1]["big"] and blocks[i - 1]["h"] >= b["h"] * 0.9)]
    return _titled(blocks, starts) if len(starts) >= 2 else []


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
    new["notes"] = list(doc.get("notes") or []) + ["Split into %d chapters. Tick the ones you want, then press Read selected."
                                                     % len([a for a in arts if a["title"] != OPENING])]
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
    items, arts = chapters(texts_clean, good)
    notes = ["Split into %d chapters from the book's own contents. Tick the ones you want, then press Read selected."
             % len([a for a in arts if a["title"] != OPENING])] if arts else []
    doc = extract.build(re.sub(r"\s+", " ", book_title).strip(), "file", [it for it in items if it[2]], notes)
    if arts:
        doc["articles"] = arts
        doc["book"] = True
    return doc
