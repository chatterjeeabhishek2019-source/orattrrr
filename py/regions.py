# -*- coding: utf-8 -*-
"""Boxes, tinted panels and figures on a photographed newspaper page.

The text-only layout engine (layout.py) sees lines of text, not coloured backgrounds. A story set in its own tinted
box (for example "A rainforest in recovery" under "Misreading the forest") was read as the carry-on of the article
above it, and a "Key numbers" box or a chart was read in the middle of the story.

Here Claude looks at the whole photo once and says which rectangles are what. This Mac then deals the OCR lines out:
  - a "panel" (a separate story or sidebar with its own headline) becomes an article of its own,
  - a "figure" (chart, graph, table, key-numbers box, infographic) is taken out of every article and kept apart;
    it can be read at the end of the related article, but only with numbers that the Mac's own OCR also saw,
  - an advertisement or a pull quote is left out.
Everything else goes through the ordinary layout split, as before.
Cloud only: the photo goes to Anthropic (the same consent as proofreading).
"""
import json
import os
import re
import tempfile

import brain

REGION_SYSTEM = """You are the eyes of a reading tool for a listener with poor eyesight. The picture is a photograph of a newspaper page. List every distinct rectangular region of the page that is NOT an ordinary column of a main story, so that a program can keep stories apart and leave figures out.

Give each region a box [x0, y0, x1, y1] on a 0 to 1000 grid of the whole picture (x from the left, y from the top). Boxes are tight around the region's own edge (its tinted background, its frame or its ruled border). Kinds:
  "panel"   - a separate story or sidebar set in its own box or on a different background colour, with its own headline (for example "A rainforest in recovery" under another article). Its text must be read as its own article, never as a continuation of the article above it. A panel may span several columns.
  "figure"  - a chart, graph, table, infographic, map, timeline or "key numbers" box: anything whose content is numbers or labels rather than flowing paragraphs.
  "ad"      - an advertisement.
  "quote"   - a pull quote set large and apart from the text.
  "photo"   - a photograph or illustration (with its caption if the caption sits directly under it).
Do not list ordinary stories: a main story's columns, headline, deck and byline are NOT regions. A story that merely has a different headline size is not a panel unless it sits in its own box or on its own background. A small bold subheading inside a column of a story (for example "THE SHIFT", "THE CHALLENGE", "A NEW MODEL") is part of that story and is NOT a panel: a panel has a visibly different background or a frame all round, and is usually wider than one column.

For each region also give "title" (the headline or heading printed on it, or "" if none) and, for a "figure" or "photo", "about": the headline of the main story it belongs to (or "" if unsure).

Reply with ONLY JSON, no code fence:
{"upright": true, "regions": [{"kind": "panel", "title": "...", "box": [x0, y0, x1, y1], "about": ""}]}
If the picture is sideways or upside down set "upright" to false and return no regions. If there are no such regions return an empty list."""

SMALL = 1800          # long edge, in pixels, of the picture sent


def _downscaled(path):
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    w, h = img.size
    scale = min(1.0, SMALL / float(max(w, h)))
    if scale < 1.0:
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    fd, tmp = tempfile.mkstemp(prefix="oratrr_regions_", suffix=".jpg")
    os.close(fd)
    img.save(tmp, "JPEG", quality=88)
    return tmp


def parse(reply):
    """Claude's reply -> a list of safe regions ({kind, title, about, box as page fractions})."""
    m = re.search(r"\{.*\}", reply or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        return []
    if data.get("upright") is False:
        return []
    out = []
    for r in data.get("regions") or []:
        if not isinstance(r, dict) or r.get("kind") not in ("panel", "figure", "ad", "quote", "photo"):
            continue
        try:
            x0, y0, x1, y1 = [max(0.0, min(1.0, float(v) / 1000.0)) for v in r.get("box")]
        except (TypeError, ValueError):
            continue
        if x1 - x0 < 0.05 or y1 - y0 < 0.03 or (x1 - x0) * (y1 - y0) > 0.8:
            continue
        if r["kind"] == "panel" and x1 - x0 < 0.2:             # a single narrow column is a story's subheading, not a boxed story
            continue
        out.append({"kind": r["kind"], "title": str(r.get("title") or "").strip()[:120],
                    "about": str(r.get("about") or "").strip()[:120], "box": (x0, y0, x1, y1)})
    return out


def map_regions(photo_path):
    """One look at the whole photo. Returns the regions (possibly none); raises brain.BrainError on a failed call."""
    tmp = _downscaled(photo_path)
    try:
        reply = brain.ask_vision("List the boxed or separate regions of this newspaper page.", tmp, REGION_SYSTEM, model="sonnet")
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return parse(reply)


# ---------------------------------------------------------------- checking the boxes against the page's own lines
# Claude's boxes are only roughly placed: one started a whole story too high and swallowed another article's text, so the
# text of one story was read inside another. Before any box is used it is checked against the lines this Mac read:
#   - a panel or figure is anchored on its own printed headline (found among the OCR lines), so it starts where the
#     headline starts, not where Claude's box happens to begin;
#   - an edge that would cut through a line of text is moved to the nearest gap;
#   - a figure box grows downward to take the table rows just under it;
#   - a figure that is mostly sentences, or a panel with too little text, or a panel that could be neither anchored nor
#     placed cleanly, is rejected: the page is then read without it and a note says so.
PAD = 0.004


def _norm_words(t):
    return re.findall(r"[a-z0-9]+", (t or "").lower())


def _anchor(lines, title, box):
    """The (top, bottom) of the printed headline matching `title` near `box`, or None."""
    want = _norm_words(title)
    if len(want) < 2:
        return None
    x0, y0, x1, y1 = box
    cand = []
    for l in lines:
        ws = _norm_words(l["text"])
        if not ws or not all(w in want for w in ws):
            continue
        cx = l["x"] + l["w"] / 2.0
        if x0 - 0.03 <= cx <= x1 + 0.03 and y0 - 0.16 <= l["y"] <= y1:
            cand.append((l["y"], l["y"] + l["h"], ws))
    cand.sort()
    best = None
    for i in range(len(cand)):                              # consecutive lines of the headline, a line apart at most
        grp, seen = [cand[i]], set(cand[i][2])
        for c in cand[i + 1:]:
            if c[0] - grp[-1][1] > 0.02:
                break
            grp.append(c)
            seen |= set(c[2])
        cover = len(seen & set(want)) / float(len(set(want)))
        if cover >= 0.7 and (best is None or cover > best[0]):
            best = (cover, grp[0][0], grp[-1][1])
    return (best[1], best[2]) if best else None


def _cuts(lines, x0, x1, y):
    """How many lines inside the columns x0..x1 does a horizontal edge at height y cut through?"""
    return sum(1 for l in lines if l["y"] + 0.002 < y < l["y"] + l["h"] - 0.002 and l["x"] + l["w"] > x0 and l["x"] < x1)


def _clean_edge(lines, x0, x1, y, reach=0.02):
    """The edge position within `reach` of y that cuts the fewest lines (nearest first)."""
    best, cuts = y, _cuts(lines, x0, x1, y)
    if cuts == 0:
        return y, 0
    steps = [i * 0.002 for i in range(1, int(reach / 0.002) + 1)]
    for d in steps:
        for cand in (y - d, y + d):
            c = _cuts(lines, x0, x1, cand)
            if c < cuts:
                best, cuts = cand, c
        if cuts == 0:
            break
    return best, cuts


def _prose(l):
    """A line of running sentences (a newspaper column line holds only four to six words, so the bar is low)."""
    ws = l["text"].split()
    if len(ws) < 5:
        return False
    alpha = sum(1 for w in ws if re.fullmatch(r"[A-Za-z,;:'\u2019\u201c\u201d\"().-]+", w))
    lower = sum(1 for w in ws if w[:1].islower())
    return alpha >= 0.7 * len(ws) and lower >= 0.55 * len(ws)


def _longest_prose_run(lines):
    """The longest stretch of consecutive sentence-lines in one column. A caption or a key-numbers note runs to two or three
    lines; a story's column runs on for a dozen, so a figure box holding one has swallowed part of a story."""
    cols = []
    for l in sorted(lines, key=lambda l: l["x"]):
        for c in cols:
            if abs(c[0]["x"] - l["x"]) < 0.012:
                c.append(l)
                break
        else:
            cols.append([l])
    best = 0
    for c in cols:
        run, prev = 0, None
        for l in sorted(c, key=lambda l: l["y"]):
            if _prose(l) and (prev is None or l["y"] - prev <= 0.02):
                run += 1
            elif _prose(l):
                run = 1
            else:
                run = 0
            prev = l["y"] + l["h"] if _prose(l) else None
            best = max(best, run)
    return best


def _tabular(l, table_like):
    """A row that belongs under a table: mostly numbers, or (when the figure is a table of numbers) a short capitalised label."""
    ws = l["text"].split()
    nums = sum(1 for w in ws if re.fullmatch(r"[-+]?[\d.,%]+", w))
    if not ws:
        return False
    if nums >= 0.5 * len(ws):
        return True
    return table_like and len(ws) <= 4 and (ws[0][:1].isupper() or ws[0][:1].isdigit()) and not re.search(r"[a-z][.!?]$", l["text"].strip())


def snap(lines, regions):
    """Returns (checked regions, notes). Each kept region has an exact box laid on the page's own lines."""
    out, notes = [], []
    for r in regions:
        r = dict(r)
        x0, y0, x1, y1 = r["box"]
        label = ("\u201c%s\u201d" % r["title"]) if r["title"] else r["kind"]
        anchored = False
        if r["kind"] in ("panel", "figure") and r["title"]:
            a = _anchor(lines, r["title"], (x0, y0, x1, y1))
            if a and (r["kind"] == "panel" or y0 - 0.06 <= a[0] <= y0 + 0.10):
                if abs(a[0] - PAD - y0) > 0.004:
                    notes.append("%s: box moved to start at its own headline" % label)
                y0, anchored = max(0.0, a[0] - PAD), True
        if not anchored:
            y0, c0 = _clean_edge(lines, x0, x1, y0)
        y1, c1 = _clean_edge(lines, x0, x1, y1)
        if r["kind"] == "figure":                                       # table rows just under the box belong to it
            held_in = [l for l in lines if x0 <= l["x"] + l["w"] / 2.0 <= x1 and y0 <= l["y"] + l["h"] / 2.0 <= y1]
            table_like = bool(held_in) and sum(1 for l in held_in if _tabular(l, False)) >= 0.3 * len(held_in)
            for _ in range(60):
                below = [l for l in lines if x0 <= l["x"] + l["w"] / 2.0 <= x1 and y1 - 0.004 <= l["y"] <= y1 + 0.02 and l["y"] + l["h"] > y1 + 0.001]
                below = [l for l in below if _tabular(l, table_like) and not _prose(l)]
                if not below:
                    break
                y1 = max(l["y"] + l["h"] for l in below) + 0.002
        if r["kind"] == "figure":                                       # sentences above the table are the story's, not the figure's
            rows = sorted((l for l in lines if x0 <= l["x"] + l["w"] / 2.0 <= x1 and y0 <= l["y"] + l["h"] / 2.0 <= y1), key=lambda l: l["y"])
            top = [i for i, l in enumerate(rows) if _prose(l) and l["y"] < y0 + 0.6 * (y1 - y0)]
            rest = rows[top[-1] + 1:] if top else []
            numeric = [l for l in rest if _tabular(l, False) and len(l["text"].split()) > 3 or re.fullmatch(r"[-+\d.,% ]+", l["text"].strip() or "x")]
            if top and len(numeric) >= 5 and len(numeric) >= 0.4 * len(rest):      # a table of numbers under the sentences; a table of words is left whole
                y0 = rows[top[-1]]["y"] + rows[top[-1]]["h"] + 0.002
                notes.append("%s: box started inside the story's own sentences, so it was trimmed to the figure" % label)
        inside = [l for l in lines if x0 <= l["x"] + l["w"] / 2.0 <= x1 and y0 <= l["y"] + l["h"] / 2.0 <= y1]
        if r["kind"] == "figure" and _longest_prose_run(inside) >= 7:
            notes.append("%s: this box holds ordinary sentences, not figures, so it was ignored" % label)
            continue
        if r["kind"] == "panel":
            if len(inside) < 6:
                notes.append("%s: too little text to be a separate story, so it was ignored" % label)
                continue
            if not anchored and (_cuts(lines, x0, x1, y0) or c1):
                notes.append("%s: its edges could not be placed cleanly on the page, so it was left in the main text" % label)
                continue
        r["box"] = (x0, y0, x1, y1)
        out.append(r)
    # a panel holds the figures that sit inside it, so it reaches down to their bottom
    for p in out:
        if p["kind"] != "panel":
            continue
        for f in out:
            if f["kind"] == "figure" and p["box"][0] - 0.02 <= f["box"][0] and f["box"][2] <= p["box"][2] + 0.02 and p["box"][1] - 0.01 <= f["box"][1] <= p["box"][3]:
                if f["box"][3] > p["box"][3]:
                    p["box"] = (p["box"][0], p["box"][1], p["box"][2], f["box"][3])
    return out, notes


def _centre(line):
    return line["x"] + line["w"] / 2.0, line["y"] + line["h"] / 2.0


def deal(lines, regions):
    """Share the page's OCR lines out. Returns (main_lines, {region index: lines}). A line goes to the smallest region
    whose box holds its centre; a line in no region stays with the main flow."""
    main, taken = [], {}
    # a figure, photo, quote or ad inside a boxed story takes its own lines; the story gets the rest. Then the smallest box wins.
    order = sorted(range(len(regions)), key=lambda i: (regions[i]["kind"] == "panel", (regions[i]["box"][2] - regions[i]["box"][0]) * (regions[i]["box"][3] - regions[i]["box"][1])))
    for l in lines:
        cx, cy = _centre(l)
        home = None
        for i in order:
            x0, y0, x1, y1 = regions[i]["box"]
            if x0 <= cx <= x1 and y0 <= cy <= y1:
                home = i
                break
        if home is None:
            main.append(l)
        else:
            taken.setdefault(home, []).append(l)
    return main, taken


def figure_text(lines):
    """The OCR text of a figure's lines, top to bottom, left to right."""
    rows = sorted(lines, key=lambda l: (round(l["y"] / 0.008), l["x"]))
    return "\n".join(l["text"].strip() for l in rows if l["text"].strip())


# ---------------------------------------------------------------- rebuilding the document

def _panel_article(lines, title, colour_map=None):
    """A boxed story becomes an article of its own: its own headline if the layout engine finds one, else the title
    Claude read off the page, and its columns read in order (never run on from the story above)."""
    import layout
    found = layout.split(lines, None, None, min_articles=1) if len(lines) >= 10 else None
    if found and found["articles"]:
        arts = found["articles"]
        first = dict(arts[0])
        if len(arts) > 1:
            for a in arts[1:]:
                first["paras"] = first["paras"] + [a["title"]] + a["paras"]
                first["columns"] = first["columns"] + a["columns"]
        if found["header"]:
            first["paras"] = [p for p in found["header"] if len(p) > 3] + first["paras"]
        if title and len(first["title"]) < 4:
            first["title"] = title
        elif title and first["paras"]:
            # a two-line headline whose second line was taken for the start of the text: Claude read the whole headline
            have, want = _norm_words(first["title"]), _norm_words(title)
            if have and have != want and want[:len(have)] == have:
                rest = want[len(have):]
                m = re.match(r"\W*" + r"\W*".join(re.escape(w) for w in rest) + r"\W*", first["paras"][0], re.I)
                if m:
                    first["title"] = title
                    first["paras"] = [first["paras"][0][m.end():].lstrip()] + first["paras"][1:]
        return first
    body = [l for l in lines if l["text"].strip()]
    if not body:
        return None
    cols = layout._columns(body)
    paras = layout._text_from_columns(cols)
    if sum(len(p) for p in paras) < 60:
        return None
    t = title or (paras[0] if paras else "Box")
    if paras and re.sub(r"\W+", "", paras[0]).lower() == re.sub(r"\W+", "", t).lower():
        paras = paras[1:]
    return {"title": t, "paras": paras, "columns": [[{k: l[k] for k in ("text", "x", "y", "w", "h", "c") if k in l} for l in col] for col in cols],
            "front": 0}


def relayout(doc, photo_path, progress=lambda m: None, find_figures=False):
    """A new document for a photographed page, with boxed stories as articles of their own and figures taken out.
    Returns (doc, note). The note says what was done; the input document is not changed."""
    import copy
    from difflib import SequenceMatcher
    import extract, layout, rules as ruling
    pages = doc.get("layout") or []
    page = pages[0] if pages else None
    if not page or not page.get("lines"):                     # a document opened from "Recently" keeps no line boxes: read the photo again
        progress("Reading the photo again to find its lines…")
        again = extract._ocr(photo_path)
        if not again or not again[0].get("lines"):
            return doc, None
        pg = again[0]
        good = [l for l in pg["lines"] if extract._readable(l, pg.get("px") or 0)]
        page = {"page": 1, "text": pg.get("text", ""), "lines": good, "map": pg.get("map")}
        pages = [page]
    progress("Looking at the whole page for boxed stories and figures…")
    regs = map_regions(photo_path)
    if not regs:
        return doc, "Looked at the page for boxed stories and charts: none found."
    lines = page["lines"]
    regs, snap_notes = snap(lines, regs)
    if not regs:
        return doc, "; ".join(["Looked at the page for boxed stories and charts: none could be placed reliably"] + snap_notes) + "."
    main, taken = deal(lines, regs)
    page_rules = ruling.rules(photo_path)
    found = layout.split(main, page.get("map"), page_rules) or layout.split(main, page.get("map"), page_rules, min_articles=1)
    if not found:
        found = {"header": [], "articles": []}
    found = {"header": list(found["header"]), "articles": [dict(a) for a in found["articles"]]}
    panels, figures, dropped = 0, [], 0
    for i, r in enumerate(regs):
        inside = taken.get(i) or []
        if r["kind"] == "panel":
            a = _panel_article(inside, r["title"])
            if a:
                a["panel"] = True
                found["articles"].append(a)
                panels += 1
        elif r["kind"] == "figure":
            text = figure_text(inside)
            if text:
                figures.append({"title": r["title"], "about": r["about"], "text": text, "box": r["box"], "y": r["box"][1]})
        else:
            dropped += len(inside)
    if not found["articles"]:
        return doc, "Looked at the page for boxed stories and charts, but the layout could not be rebuilt."
    # a figure belongs to the article it is about (by headline), else to the nearest article above it
    titles = [a["title"] for a in found["articles"]]
    for f in figures:
        best, score = None, 0.0
        for n, t in enumerate(titles):
            sc = SequenceMatcher(None, f["about"].lower(), t.lower()).ratio() if f["about"] else 0.0
            if sc > score:
                best, score = n, sc
        f["article"] = best if score >= 0.5 else (0 if titles else None)
    new_pages = [dict(p) for p in pages]
    new_pages[0]["lines"] = main
    page_for_build = {"page": new_pages[0].get("page", 1), "text": new_pages[0].get("text", ""), "ocr": True,
                      "lines": main, "map": page.get("map")}
    new = extract.article_document(doc.get("title") or "Page", doc.get("source") or "file", [page_for_build], [found], [])
    for k in ("photo", "printedPage", "privacy"):
        if k in doc:
            new[k] = doc[k]
    new["notes"] = list(doc.get("notes") or []) + list(new.get("notes") or [])
    parts = []
    if panels:
        parts.append("%d boxed stor%s read as separate article%s" % (panels, "y" if panels == 1 else "ies", "" if panels == 1 else "s"))
    if figures:
        parts.append("%d chart%s or figure box%s kept out of the articles" % (len(figures), "" if len(figures) == 1 else "s", "" if len(figures) == 1 else "es"))
    note = "Page layout checked: " + (", ".join(parts) if parts else "no boxed story or figure needed separating") + "."
    new["notes"].append(note)
    for n in snap_notes:
        new["notes"].append("Page layout: " + n + ".")
    new["figures"] = figures
    new["relaid"] = True
    return new, note


# ---------------------------------------------------------------- reading the figures (optional, Cloud)

FIGURE_SYSTEM = """You help a listener with poor eyesight understand a chart, table or "key numbers" box printed beside a newspaper article. The picture is a crop of it. Write what it shows as 1 to 4 short plain sentences for the ear, in the order a person would explain it: first what it measures, then the main figures, then the point it makes.
Rules: use only numbers printed in the picture, written as digits exactly as printed (with their % or unit, for example "59%" or "$167 billion"). Never calculate, round, convert or estimate a number, and never add a number that is not printed. Do not describe colours, layout or illustrations. If you cannot read a figure with certainty leave it out silently: never mention blur, cut-off text, your own uncertainty or what you cannot see, and never use the words I, me or my. If the picture holds nothing readable, reply with the single word NONE.
Reply with the sentences only."""

NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _digits(text):
    return {n.replace(",", "").rstrip(".") for n in NUM.findall(text or "")}


def verified(sentences, ocr_text):
    """Keep only sentences whose every number was also seen by this Mac's own text recognition in that figure."""
    seen = _digits(ocr_text)
    keep = []
    for s in sentences:
        if re.search(r"\b(I|me|my)\b|blurr|cut off|illegible|unclear|can.?t|cannot|too small", s, re.I):
            continue                                       # a remark about the picture, not about the figure
        nums = _digits(s)
        if all(n in seen for n in nums):
            keep.append(s)
    return keep


def read_figures(doc, photo_path, progress=lambda m: None):
    """Add, after each article, a short spoken account of the figures that went with it. Returns (doc, how many)."""
    import copy
    from PIL import Image, ImageOps
    figs = doc.get("figures") or []
    if not figs:
        return doc, 0
    new = copy.deepcopy(doc)
    img = ImageOps.exif_transpose(Image.open(photo_path)).convert("RGB")
    W, H = img.size
    added = 0
    inserts = {}
    for k, f in enumerate(figs):
        progress("Reading the figures: %d of %d…" % (k, len(figs)))
        x0, y0, x1, y1 = f["box"]
        pad = 0.01
        crop = img.crop((max(0, int((x0 - pad) * W)), max(0, int((y0 - pad) * H)), min(W, int((x1 + pad) * W)), min(H, int((y1 + pad) * H))))
        if crop.width < 900:
            crop = crop.resize((900, max(1, int(crop.height * 900.0 / crop.width))), Image.LANCZOS)
        fd, tmp = tempfile.mkstemp(prefix="oratrr_fig_", suffix=".jpg")
        os.close(fd)
        crop.save(tmp, "JPEG", quality=90)
        try:
            reply = brain.ask_vision("Explain this figure.", tmp, FIGURE_SYSTEM, model="sonnet")
        except brain.BrainError as e:
            if str(e) == "not_signed_in":
                raise
            reply = "NONE"
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        reply = (reply or "").strip()
        if not reply or reply.upper().startswith("NONE"):
            continue
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", reply)) if s.strip()]
        sentences = verified(sentences, f["text"])
        if not sentences:
            continue
        n = f.get("article")
        if n is None:
            continue
        inserts.setdefault(n, []).append((f.get("title") or "", sentences))
        added += 1
    # put each article's figure accounts right after its last paragraph
    paras = new["paras"]
    out = []
    last = {}
    for i, p in enumerate(paras):
        if p.get("article") is not None:
            last[p["article"]] = i
    for i, p in enumerate(paras):
        out.append(p)
        for n, items in inserts.items():
            if last.get(n) == i:
                out.append({"page": p.get("page", 1), "ocr": True, "article": n, "sentences": ["The figures with this article."], "figure": True})
                for title, sents in items:
                    para = {"page": p.get("page", 1), "ocr": True, "article": n, "sentences": ([title.rstrip(".") + "."] if title else []) + sents, "figure": True}
                    out.append(para)
    new["paras"] = out
    new["notes"] = list(new.get("notes") or []) + ["Charts and figures read at the end of their articles (%d). Every number was checked against what this Mac's own text recognition saw in the figure; any sentence with a number it could not confirm was left out." % added]
    return new, added
