# -*- coding: utf-8 -*-
"""A newspaper page sent as one photo of the whole page (two for a centre spread) followed by close-ups of its columns
is read the way a person would read it (the user's method, 5 Dec 2026):

  1. The whole-page photo is the map. It gives the headline, the standfirst, how many articles there are, and which
     columns belong to which article, in reading order. Its small type is NOT used as text: read at that size it
     misreads words and figures, and letting it vote turned seven good figures into "amount unclear" on the Tips page.
  2. Each close-up is placed on the map. Lines read in both photos are matched by their wording, and from those
     matches the close-up's position on the page is worked out (a scale, a turn and a shift; refined column by column,
     because a page is never quite flat). Every line of the close-up then lands on a column of the map.
  3. Each column is put together from the close-ups alone, top to bottom. A line two close-ups both show is read once:
     the reading not cut off at a photo's edge wins, then the clearer one; two clean readings with different figures
     give "(amount unclear)".
  4. Where a column has a line in the map but no close-up shows it, the close-up that covers that spot is read again,
     zoomed in further. A part of the page no close-up covers at all is read from the whole-page photo as a last resort,
     marked, and the listener is told to add a close-up of it.
  5. Completeness: columns must carry on into one another, quotation marks must close and paragraphs must not stop
     mid-sentence. What still fails is listed in the notes ("a line may be missing here"), never guessed.

Runs entirely on this Mac. Returns None when the photos are not a whole page plus close-ups, and the old joining
(stitch.py) is used instead. The result has the same shape as stitch.stitch()."""
import difflib
import os
import random
import re
import statistics

import extract
import layout

TRACE = bool(os.environ.get("PLAN_TRACE"))


def _say(*a):
    if TRACE:
        print(*a)


# ---------------------------------------------------------------- which photo is which

def _lines(doc):
    return [l for lay in (doc.get("layout") or []) for l in (lay.get("lines") or [])]


def _aspect(doc):
    for lay in doc.get("layout") or []:
        if lay.get("aspect"):
            return float(lay["aspect"])
    return 0.75


def _type_size(doc):
    hs = [l["h"] for l in _lines(doc) if l.get("h") and len(l.get("text", "")) >= 15]
    return statistics.median(hs) if len(hs) >= 20 else None


def roles(docs):
    """(overviews, close-ups) as lists of indexes into docs, or None. A photo is a close-up of another when its lines
    are found in the other's, in the same arrangement, with its type shown larger: it fits inside the other at a
    magnification. A whole-page photo is one that close-ups fit inside and that fits inside no other photo. (Type size
    alone was not enough: the Varanasi page of 5 Dec 2026 was photographed closer than the Tips page, its type was 0.61
    of the close-ups', and a 0.6 limit missed it.) The order the photos were sent in is not relied on."""
    if len(docs) < 2:
        return None
    sizes = [_type_size(d) for d in docs]
    if not all(sizes):
        return None
    inside = {}                                   # j -> [i, ...]: photo j fits inside photo i, magnified
    for j in range(len(docs)):
        CL = _lines(docs[j])
        for i in range(len(docs)):
            if i == j or sizes[i] >= 0.9 * sizes[j]:
                continue                          # a whole page shows the type smaller than its close-ups do
            OL = _lines(docs[i])
            T, inl = place(match_lines(CL, OL), _aspect(docs[j]), _aspect(docs[i]), 0.8 * sizes[i])
            if T is not None and len(inl) >= 6 and _scale(T) < 0.85:
                inside.setdefault(j, []).append(i)
    over = sorted({i for js in inside.values() for i in js if i not in inside})
    close = [j for j in range(len(docs)) if j not in over]
    if not over or not close or len(over) > 2:
        return None
    # every close-up must fit inside a whole-page photo: a wider shot of part of a feature (the Biennale photos of
    # 5 Dec 2026) is not a page, and reading from it would lose what only the other photos show
    if not all(any(i in over for i in inside.get(j, [])) for j in close):
        return None
    if not all(docs[i].get("articles") for i in over):
        return None
    return over, close


# ---------------------------------------------------------------- placing a close-up on the map

def _key(text):
    return re.sub(r"[^a-z0-9 ]", "", text.lower().replace("’", "'")).strip()


def match_lines(cl_lines, ov_lines):
    """Pairs (close-up line, overview line, likeness) for lines whose wording is clearly the same. A line that reads
    nearly the same as two places on the page (a repeated phrase) is left out."""
    ov = [(o, _key(o["text"])) for o in ov_lines if len(_key(o["text"])) >= 12]
    pairs = []
    for c in cl_lines:
        k = _key(c["text"])
        if len(k) < 12:
            continue
        sm = difflib.SequenceMatcher(None, k, "", autojunk=False)
        scored = []
        for o, ok in ov:
            if abs(len(ok) - len(k)) > 0.5 * max(len(ok), len(k)):
                continue
            sm.set_seq2(ok)
            if sm.real_quick_ratio() < 0.75 or sm.quick_ratio() < 0.75:
                continue
            r = sm.ratio()
            if r >= 0.75:
                scored.append((r, o))
        if not scored:
            continue
        scored.sort(key=lambda t: -t[0])
        if len(scored) > 1 and scored[1][0] > scored[0][0] - 0.08:
            continue
        pairs.append((c, scored[0][1], scored[0][0]))
    return pairs


class Similarity:
    """Close-up position -> page position: a uniform scale, a turn and a shift, worked in true proportions (x times
    the photo's width over height), so it holds for a close-up of a single column, whose matched lines all start at
    one left edge."""

    def __init__(self, a, b, tx, ty, ca, oa):
        self.a, self.b, self.tx, self.ty, self.ca, self.oa = a, b, tx, ty, ca, oa

    def __call__(self, x, y):
        X = x * self.ca
        u = self.a * X - self.b * y + self.tx
        v = self.b * X + self.a * y + self.ty
        return u / self.oa, v

    @staticmethod
    def fit(src, dst, ca, oa):
        """Least squares from point pairs ((x, y) close-up, (u, v) page)."""
        n = len(src)
        if n < 2:
            return None
        P = [(x * ca, y) for x, y in src]
        Q = [(u * oa, v) for u, v in dst]
        mx = sum(p[0] for p in P) / n
        my = sum(p[1] for p in P) / n
        mu = sum(q[0] for q in Q) / n
        mv = sum(q[1] for q in Q) / n
        sxx = sum((p[0] - mx) ** 2 + (p[1] - my) ** 2 for p in P)
        if sxx < 1e-12:
            return None
        a = sum((p[0] - mx) * (q[0] - mu) + (p[1] - my) * (q[1] - mv) for p, q in zip(P, Q)) / sxx
        b = sum((p[0] - mx) * (q[1] - mv) - (p[1] - my) * (q[0] - mu) for p, q in zip(P, Q)) / sxx
        tx = mu - (a * mx - b * my)
        ty = mv - (b * mx + a * my)
        return Similarity(a, b, tx, ty, ca, oa)


def _points(pairs):
    """Matched points: the left end of each line, and the right end too where both readings are about as long (a
    reading that lost a word at the end would shift it)."""
    src, dst, tag = [], [], []
    for c, o, r in pairs:
        src.append((c["x"], c["y"] + c["h"] / 2))
        dst.append((o["x"], o["y"] + o["h"] / 2))
        tag.append(id(c))
        if r >= 0.9 and abs(len(c["text"]) - len(o["text"])) <= 2:
            src.append((c["x"] + c["w"], c["y"] + c["h"] / 2))
            dst.append((o["x"] + o["w"], o["y"] + o["h"] / 2))
            tag.append(id(c))
    return src, dst, tag


def place(pairs, ca, oa, tol):
    """The close-up's position on the page, from its matched lines, ignoring wrong matches (RANSAC). Returns
    (Similarity, inlier pairs) or (None, [])."""
    if len(pairs) < 4:
        return None, []
    rnd = random.Random(7)
    best = (0, None)
    for _ in range(300):
        p, q = rnd.sample(pairs, 2)
        if abs(p[0]["y"] - q[0]["y"]) < 0.02:
            continue
        s, d, _t = _points([p, q])
        T = Similarity.fit(s, d, ca, oa)
        if T is None or not (0.05 < (T.a ** 2 + T.b ** 2) ** 0.5 < 2):
            continue
        good = [pr for pr in pairs if _err(T, pr) < tol]
        if len(good) > best[0]:
            best = (len(good), good)
    if best[0] < 4:
        return None, []
    inl = best[1]
    for _ in range(3):
        s, d, _t = _points(inl)
        T = Similarity.fit(s, d, ca, oa)
        if T is None:
            return None, []
        inl = [pr for pr in pairs if _err(T, pr) < tol]
    return T, inl


def _err(T, pr):
    c, o, _ = pr
    u, v = T(c["x"], c["y"] + c["h"] / 2)
    return max(abs(v - (o["y"] + o["h"] / 2)), abs(u - o["x"]) * 0.5)


def _inverse(T, u, v):
    """Page position -> close-up position (the inverse of a Similarity)."""
    X, Y = u * T.oa - T.tx, v - T.ty
    d = T.a ** 2 + T.b ** 2
    return (T.a * X + T.b * Y) / d / T.ca, (-T.b * X + T.a * Y) / d


def _scale(T):
    return (T.a ** 2 + T.b ** 2) ** 0.5


def _mapped(T, l):
    """A close-up line's box on the page."""
    u, v = T(l["x"], l["y"] + l["h"] / 2)
    s = _scale(T)
    h = l["h"] * s
    return {"x": u, "y": v - h / 2, "w": l["w"] * T.ca * s / T.oa, "h": h}


# ---------------------------------------------------------------- the map

CREDIT = re.compile(r"(?i)^\s*(illustration|illustrations|photo|photos|graphic|graphics|picture|image|cartoon)s?\s+by\b|"
                    r"^\s*(photo|illustration|graphic)\s*:|\b(getty images|istockphoto|shutterstock|reuters|pti|ani|afp|ap)\s*$")


class Slot:
    """One line of a column as the whole-page photo shows it: where it is, and the readings of it the close-ups give."""
    __slots__ = ("line", "y", "readings", "col")

    def __init__(self, line, col):
        self.line, self.col = line, col
        self.y = line["y"] + line["h"] / 2
        self.readings = []


class Column:
    __slots__ = ("article", "index", "slots", "inserts", "loose", "x0", "x1", "y0", "y1", "h", "width", "side")

    def __init__(self, article, index, lines):
        self.article, self.index = article, index
        self.slots = [Slot(l, self) for l in sorted(lines, key=lambda l: l["y"])]
        self.inserts = []                                   # readings of lines the whole-page photo missed
        self.loose = []                                     # readings split off a slot that held two lines
        self.x0 = min(l["x"] for l in lines)
        self.x1 = max(l["x"] + l["w"] for l in lines)
        self.y0 = min(l["y"] for l in lines)
        self.y1 = max(l["y"] + l["h"] for l in lines)
        self.h = statistics.median(l["h"] for l in lines)
        self.width = statistics.median(l["w"] for l in lines)
        self.side = False


def _overlap(a, b):
    oy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    return max(0.0, oy) / max(1e-6, min(a["h"], b["h"])), max(0.0, ox) / max(1e-6, min(a["w"], b["w"]))


# A picture caption opens with where the picture is: "(from top) 'Yatra' by Tilfi; ...", "(above) 'The Endless Weave'".
_CAPTION_MARK = r"\((?:from (?:top|left|right|bottom)|above|below|left|right|top|bottom|inset|clockwise from [a-z ]+)\)"
CAPTION_START = re.compile(r"^\s*" + _CAPTION_MARK, re.I)
CAPTION_MID = re.compile(r"\s" + _CAPTION_MARK + r"\s", re.I)


def _drop_captions(col):
    """A caption set inside a column of the map: from its opening marker to the line that ends its sentence (at most
    six lines). Google read the Varanasi page's captions as lines of the story (6 Dec 2026)."""
    out, i = [], 0
    while i < len(col):
        if CAPTION_START.match(col[i].get("text", "")):
            j = i
            while j < len(col) - 1 and j - i < 5 and not re.search(r"[.!?]['\u2019\u201d\"]?\s*$", col[j]["text"]):
                j += 1
            i = j + 1
            continue
        out.append(col[i])
        i += 1
    return out


def _fill_side(col, others, loose):
    """A short, narrow column (a Q&A panel beside the story) whose top lines the page's sorting left out: Google set the
    bold first question of the Tips page's panel as a small headline, and the answers under it were dropped as text
    floating beside the illustration (6 Dec 2026). Lines no article owns that sit straight above the column, in its own
    strip and as narrow as it, line after line with no gap, are put back at its top."""
    if not col or len(col) > 18 or not others:
        return col
    body_w = statistics.median(l["w"] for l in others)
    if statistics.median(l["w"] for l in col) >= 0.62 * body_w:
        return col
    x0 = min(l["x"] for l in col) - 0.01
    x1 = max(l["x"] + l["w"] for l in col) + 0.01
    widest = max(l["w"] for l in col)
    h = statistics.median(l["h"] for l in col)
    top = min(col, key=lambda l: l["y"])
    # starting where the column's lines start (a panel is set flush left; its questions, in bigger type, run wider)
    above = sorted((l for l in loose if l["y"] < top["y"] and x0 <= l["x"] <= x0 + 0.04 and l["x"] + l["w"] <= x1 + 0.5 * widest
                    and l["w"] <= 1.6 * widest and not CREDIT.search(l.get("text", ""))), key=lambda l: -l["y"])
    added, y = [], top["y"]
    for l in above:
        if y - (l["y"] + l["h"]) > 2.5 * h:
            break
        added.append(l)
        y = l["y"]
    return sorted(added, key=lambda l: l["y"]) + col if added else col


def _map_of(doc, page_no):
    """The articles of a whole-page photo, as Columns of Slots, plus its own reading (for front matter)."""
    arts = []
    paras = doc.get("paras") or []
    owned = {(l["text"], round(l["y"], 4)) for a in doc.get("articles") or [] for c in a.get("columns") or [] for l in c}
    loose = [l for l in _lines(doc) if (l["text"], round(l["y"], 4)) not in owned and l["text"].strip()]
    for n, a in enumerate(doc.get("articles") or []):
        mine = [p for p in paras if p.get("article") == n]
        head = [p for p in mine if p.get("headline")]
        body = [p for p in mine if not p.get("headline")]
        front = [" ".join(p["sentences"]) for p in body[:a.get("front") or 0]]
        cols = []
        everything = [l for c in a.get("columns") or [] for l in c]
        for i, col in enumerate(a.get("columns") or []):
            col = _drop_captions([l for l in col if not CREDIT.search(l.get("text", ""))])
            col = _fill_side(col, [l for l in everything if l not in col], loose)
            if not col:
                continue
            if len(col) <= 2 and sum(len(l["text"]) for l in col) < 25:
                continue                              # a scrap (a pull quote's first word, a stray letter)
            cols.append(Column(len(arts), len(cols), col))
        arts.append({"title": a["title"], "box": bool(a.get("box")), "continued": bool(a.get("continued")),
                     "front": front, "head": [" ".join(p["sentences"]) for p in head], "columns": cols,
                     "page": page_no, "own": [" ".join(p["sentences"]) for p in body[a.get("front") or 0:]]})
    header = [" ".join(p["sentences"]) for p in paras if p.get("article") is None]
    return arts, header


# ---------------------------------------------------------------- readings

class Reading:
    __slots__ = ("text", "box", "photo", "cut", "c", "z", "src")

    def __init__(self, text, box, photo, cut, c, z=False, src=None):
        self.text, self.box, self.photo, self.cut, self.c, self.z, self.src = text, box, photo, cut, c, z, src

    def score(self):
        import stitch
        toks = stitch._tokens(self.text)
        return (0 if self.cut else 1, stitch._mean_quality(toks) if toks else -9, self.c >= 0.6, len(self.text))


def _cut_at_edge(l):
    return l["x"] < 0.012 or l["x"] + l["w"] > 0.988


def _assign(k, cl_lines, T, inliers, ov_lines, cols, slot_of, furniture=()):
    """Each close-up line onto the map: a column's Slot, or an insertion in a column, or nowhere (a pull quote,
    a caption, the page's furniture, another article the map has no column for)."""
    matched = {id(c): o for c, o, _ in inliers}
    stray = 0
    # A finer fit for each column: the close-up's matched lines in that column give a straight-line fit of position,
    # which absorbs a page that is not quite flat.
    fits = {}
    for c, o, _ in inliers:
        s = slot_of.get(id(o))
        if s is not None:
            fits.setdefault(id(s.col), []).append((c, o))
    for l in cl_lines:
        if not l.get("text", "").strip():
            continue
        # a story line and the caption beside it, read by Google as one line ("took months of (from top) 'Yatra' by
        # Tilfi"): only the story's part is the column's
        cm = CAPTION_MID.search(l.get("text", ""))
        if cm and cm.start() > 0:
            l["text"] = l["text"][:cm.start()].rstrip()
        # a scrap of the neighbouring column cut off by the photo's edge (", a silk", "ry in a" at the left edge of a
        # Varanasi close-up read by Google, 6 Dec 2026): never a whole line, and another close-up shows that column
        if _cut_at_edge(l) and l["w"] < 0.08 and len(l["text"].split()) <= 3:
            continue
        m = _mapped(T, l)
        if any(min(_overlap(m, f)) > 0.3 for f in furniture):
            continue
        # a byline's name and e-mail (furniture) read by a close-up a little off its place on the page
        if EMAIL.search(l["text"].strip()) or any(
                f.get("text") and _key(f["text"]) == _key(l["text"]) and abs(f["y"] - m["y"]) < 0.03
                and abs(f["x"] - m["x"]) < 0.05 for f in furniture):
            continue
        o = matched.get(id(l))
        if o is not None:
            s = slot_of.get(id(o))
            if s is None:
                continue                              # the map left this line out: furniture, a pull quote, a caption
            s.readings.append(Reading(l["text"], _refined(m, l, fits.get(id(s.col)), T), k, _cut_at_edge(l), l.get("c", 1),
                                      bool(l.get("z")), l))
            continue
        # not matched by wording: first the same words a line or two away (a close-up placed a line off, as at the
        # top of a column beside a drop cap on the Varanasi page), then by position
        near = None
        for o in ov_lines:
            if abs((o["y"] + o["h"] / 2) - (m["y"] + m["h"] / 2)) < 2.5 * o["h"] and _overlap(m, o)[1] > 0.3 \
                    and len(_key(o["text"])) >= 12:
                r = difflib.SequenceMatcher(None, _key(l["text"]), _key(o["text"])).ratio()
                if r >= 0.85 and (near is None or r > near[0]):
                    near = (r, o)
        if near is not None and slot_of.get(id(near[1])) is not None:
            s = slot_of[id(near[1])]
            s.readings.append(Reading(l["text"], _refined(m, l, fits.get(id(s.col)), T), k, _cut_at_edge(l),
                                      l.get("c", 1), bool(l.get("z")), l))
            continue
        best = None
        for o in ov_lines:
            oy, ox = _overlap(m, o)
            if oy > 0.45 and ox > 0.3:
                r = difflib.SequenceMatcher(None, _key(l["text"]), _key(o["text"])).ratio()
                if best is None or (r, oy) > best[0]:
                    best = ((r, oy), o)
        if best is not None:
            s = slot_of.get(id(best[1]))
            o = best[1]
            same_place = abs((m["y"] + m["h"] / 2) - (o["y"] + o["h"] / 2)) < 0.45 * o["h"]
            if s is None and (best[0][0] >= 0.5 or same_place):
                continue                              # the map left this line out: furniture, a caption
            if s is not None and (best[0][0] >= 0.5 or (same_place and m["h"] <= 1.7 * s.col.h)):
                s.readings.append(Reading(l["text"], _refined(m, l, fits.get(id(s.col)), T), k, _cut_at_edge(l),
                                          l.get("c", 1), bool(l.get("z")), l))
                continue
            # different words, off the line's centre: a line the whole-page photo did not read (below)
        # nothing read there on the whole-page photo: a line it missed, if it sits inside a column
        cx = m["x"] + min(m["w"], 0.5 * (m["w"])) / 2
        home = [c for c in cols if c.x0 - 0.3 * c.h * 3 <= m["x"] <= c.x1 - 0.3 * c.width
                and c.y0 - 3 * c.h <= m["y"] <= c.y1 + 3 * c.h]
        # (an italic line half read comes back with a box up to twice as tall as the type: a full-width line of
        # several words is still a body line)
        tall_ok = bool(home) and m["h"] <= 2.4 * max(c.h for c in home) and len(l["text"].split()) >= 4 and \
            m["w"] >= 0.7 * min(c.width for c in home)
        if not home or not (0.6 * min(c.h for c in home) <= m["h"] <= 1.6 * max(c.h for c in home) or tall_ok):
            if 0.7 * statistics.median(c.h for c in cols) <= m["h"] <= 1.4 * statistics.median(c.h for c in cols) \
                    and len(l["text"]) >= 25:
                stray += 1
            continue
        col = min(home, key=lambda c: abs(c.x0 - m["x"]))
        if col.slots and m["y"] + m["h"] / 2 > col.slots[-1].y + 1.4 * _pitch(col):
            continue
        if col.slots and m["y"] + m["h"] / 2 > col.slots[-1].y + 0.5 * _pitch(col) and len(l["text"].split()) < 3:
            continue                                  # a footer slug under the column ("Mumbai"), not a missed line
        if EMAIL.search(l["text"].strip()):
            continue
        col.inserts.append(Reading(l["text"], _refined(m, l, fits.get(id(col)), T), k, _cut_at_edge(l), l.get("c", 1),
                                   bool(l.get("z")), l))
    return stray


def _refined(m, l, pairs, T):
    """The mapped box, corrected by the nearest matched lines of the same close-up in the same column."""
    if not pairs or len(pairs) < 3:
        return m
    ly = l["y"] + l["h"] / 2
    near = sorted(pairs, key=lambda p: abs(p[0]["y"] + p[0]["h"] / 2 - ly))[:6]
    dy = statistics.median((o["y"] + o["h"] / 2) - T(c["x"], c["y"] + c["h"] / 2)[1] for c, o in near)
    dx = statistics.median(o["x"] - T(c["x"], c["y"] + c["h"] / 2)[0] for c, o in near)
    return dict(m, x=m["x"] + dx, y=m["y"] + dy)


# ---------------------------------------------------------------- settling each line

def _combine(readings):
    """One reading of a line from all the close-ups that show it. The best reading (not cut at a photo's edge, then the
    one with most real words) is the base. A word it misread that another reading has plainly is taken from there. Two
    clean readings with different figures give "(amount unclear)": figures are never voted on."""
    import stitch
    best = max(readings, key=Reading.score)
    toks = stitch._tokens(best.text)
    for other in readings:
        if other is best:
            continue
        ot = stitch._tokens(other.text)
        sm = difflib.SequenceMatcher(None, [stitch._norm(t) for t in toks], [stitch._norm(t) for t in ot], autojunk=False)
        if sm.ratio() < 0.5:
            continue
        out = []
        for op, i0, i1, j0, j1 in sm.get_opcodes():
            mine, theirs = toks[i0:i1], ot[j0:j1]
            if op == "equal":
                out += mine
            elif op == "replace" and len(mine) == len(theirs):
                for a, b in zip(mine, theirs):
                    da, db = stitch._digits([a]), stitch._digits([b])
                    if da or db:
                        if da != db and not best.cut and not other.cut and da and db:
                            out.append(stitch.AMOUNT_GAP + ("," if a.endswith(",") else ""))
                        else:
                            out.append(a)
                    elif stitch._quality(b) > stitch._quality(a) + 0.5:
                        out.append(b)
                    else:
                        out.append(a)
            elif op == "insert" and best.cut and (i0 == 0 or i0 == len(toks)):
                out += theirs                              # the other photo shows the words the edge cut off
            else:
                out += mine
        toks = out
    return Reading(" ".join(toks), best.box, best.photo, best.cut and all(r.cut for r in readings), best.c, best.z, best.src)


def _letters(text):
    return re.sub(r"[^a-z]", "", text.lower())


def _inside(T, box, margin=0.004):
    """Is this page box wholly inside the close-up's photo?"""
    for u, v in ((box["x"], box["y"] + box["h"] / 2), (box["x"] + box["w"], box["y"] + box["h"] / 2)):
        x, y = _inverse(T, u, v)
        if not (margin < x < 1 - margin and 0.002 < y < 0.998):
            return False
    return True


def _from_overview(text):
    """A line only the whole-page photo shows: its words are used, but never its figures."""
    import stitch
    return " ".join(stitch.AMOUNT_GAP if re.search(r"\d", t) else t for t in stitch._tokens(text))


def _settle(col, placed):
    """The column's lines, top to bottom, as page boxes with text, and what could not be read. placed: {photo: T}."""
    # an insertion that sits on a slot (the whole-page photo's box for that line was shorter) is a reading of it
    for r in list(col.inserts):
        ry = r.box["y"] + r.box["h"] / 2
        s = min(col.slots, key=lambda s: abs(s.y - ry))
        if abs(s.y - ry) < 0.45 * col.h:
            s.readings.append(r)
            col.inserts.remove(r)
    # two different lines of one photo on one slot: the whole-page photo read two lines as one ("100 songs." for
    # "massive catalogue of 30,000 songs." and the line under it). The one nearest the slot's wording stays.
    for s in col.slots:
        by_photo = {}
        for r in s.readings:
            by_photo.setdefault(r.photo, []).append(r)
        for rs in by_photo.values():
            if len(rs) < 2:
                continue
            rs.sort(key=lambda r: -difflib.SequenceMatcher(None, _key(r.text), _key(s.line["text"])).ratio())
            for r in rs[1:]:
                if r.src is not None and rs[0].src is not None and \
                        abs(r.src["y"] - rs[0].src["y"]) > 0.5 * min(r.src["h"], rs[0].src["h"]):
                    s.readings.remove(r)
                    col.loose.append(r)
    lines, holes = [], []
    for s in col.slots:
        if s.readings and all(r.cut for r in s.readings) and \
                max(len(_letters(r.text)) for r in s.readings) < 0.6 * len(_letters(s.line["text"])) and \
                any(_inside(T, s.line) for T in placed.values()):
            holes.append({"slot": s, "kind": "short"})       # only a sliver at a photo's edge: read it again
        if s.readings:
            r = _combine(s.readings)
            text = r.text
            # every reading cut at an edge and clearly short of the line: the missing end is taken from the whole page
            if r.cut and len(_letters(text)) < 0.75 * len(_letters(s.line["text"])):
                text, how = _patch_ends(text, s.line["text"])
                if how:
                    holes.append({"slot": s, "kind": "patched"})
            lines.append({"text": text, "x": r.box["x"], "y": r.box["y"], "w": r.box["w"], "h": r.box["h"], "slot": s,
                          "src": r})
        else:
            holes.append({"slot": s, "kind": "covered" if any(_inside(T, s.line) for T in placed.values()) else "uncovered"})
    # insertions from different close-ups at the same height are one line
    groups = []
    for r in sorted(col.inserts + col.loose, key=lambda r: r.box["y"]):
        ry = r.box["y"] + r.box["h"] / 2
        if groups and abs(ry - groups[-1][0]) < 0.5 * col.h:
            groups[-1][1].append(r)
        else:
            groups.append([ry, [r]])
    for _, rs in groups:
        if all(r.cut for r in rs) and len(_combine(rs).text.split()) < 3:
            continue                                      # a sliver of a line cut off at a photo's edge
        # the same words as a line already placed (read twice, once a little off): not a new line
        r = _combine(rs)
        if any(difflib.SequenceMatcher(None, _key(r.text), _key(l["text"])).ratio() > 0.8 for l in lines
               if abs(l["y"] - r.box["y"]) < 3 * col.h):
            continue
        lines.append({"text": r.text, "x": r.box["x"], "y": r.box["y"], "w": r.box["w"], "h": r.box["h"], "slot": None,
                      "src": r})
    lines.sort(key=lambda l: l["y"])
    return lines, holes


def _patch_ends(text, overview_text):
    import stitch
    mine = stitch._tokens(text)
    full = stitch._tokens(overview_text)
    sm = difflib.SequenceMatcher(None, [stitch._norm(t) for t in mine], [stitch._norm(t) for t in full], autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size]
    if not blocks:
        return text, False
    head = full[:blocks[0].b - blocks[0].a] if blocks[0].b > blocks[0].a else []
    last = blocks[-1]
    tail = full[last.b + last.size + (len(mine) - last.a - last.size):] if last.a + last.size >= len(mine) else []
    if not head and not tail:
        return text, False
    return " ".join([_from_overview(" ".join(head))] * bool(head) + [text] + [_from_overview(" ".join(tail))] * bool(tail)).strip(), True


def _gaps(lines, col):
    """Places in the column's rhythm where a line is missing: a gap of nearly two lines or more with nothing read,
    which no slot explains."""
    if len(lines) < 6:
        return []
    steps = [b["y"] - a["y"] for a, b in zip(lines, lines[1:]) if 0 < b["y"] - a["y"] < 2.5 * col.h]
    if len(steps) < 4:
        return []
    pitch = statistics.median(steps)
    out = []
    for a, b in zip(lines, lines[1:]):
        gap = b["y"] - a["y"]
        if gap > 1.75 * pitch and gap < 6 * pitch:
            for n in range(1, int(round(gap / pitch))):
                out.append(a["y"] + n * pitch + a["h"] / 2)
    return out


# ---------------------------------------------------------------- reading holes again, zoomed in further

def _zoom_holes(col, lines, holes, placed, closeups, photo_path, stats):
    """Each covered hole (a line the map shows that no close-up gave) and each gap in the column's rhythm is read again
    on the close-up that shows it, enlarged three times. Returns the lines found, as page boxes with text."""
    wants = [(h["slot"].y, h["slot"]) for h in holes if h["kind"] in ("covered", "short")]
    wants += [(y, None) for y in _gaps(lines, col)]
    if not wants or not photo_path:
        return []
    jobs = {}
    for y, slot in wants:
        box = {"x": col.x0 - 0.004, "y": y - col.h / 2, "w": col.x1 - col.x0 + 0.008, "h": col.h}
        for k, T in placed.items():
            if not _inside(T, dict(box, x=col.x0 + 0.003, w=col.x1 - col.x0 - 0.006)):
                continue
            (x0, y0), (x1, y1) = _inverse(T, box["x"], y - 1.1 * col.h), _inverse(T, box["x"] + box["w"], y + 1.1 * col.h)
            jobs.setdefault(k, []).append(((max(0, min(x0, x1)), max(0, min(y0, y1)), min(1, max(x0, x1)),
                                            min(1, max(y0, y1)), 3), y, slot))
            break
    found = []
    for k, items in jobs.items():
        path = photo_path(closeups[k].get("photo"))
        if not path:
            continue
        got = extract.read_regions(path, [it[0] for it in items])
        stats["zoomed"] += len(items)
        T = placed[k]
        for (_, y, slot), seen in zip(items, got):
            best = None
            for l in seen:
                if l.get("c", 1) < 0.5 or len(l["text"].strip()) < 4:
                    continue
                m = _mapped(T, l)
                if abs(m["y"] + m["h"] / 2 - y) > 0.6 * col.h or not (0.6 * col.h <= m["h"] <= 1.6 * col.h):
                    continue
                if any(difflib.SequenceMatcher(None, _key(l["text"]), _key(x["text"])).ratio() > 0.8 for x in lines
                       if abs(x["y"] - m["y"]) < 3 * col.h):
                    continue                              # a neighbour read again, not the missing line
                if best is None or len(l["text"]) > len(best[0]["text"]):
                    best = (l, m)
            if best is None:
                continue
            l, m = best
            r = Reading(l["text"], m, k, _cut_at_edge(l), max(0.6, l.get("c", 1)), True, l)
            if slot is not None:
                slot.readings.append(r)
            else:
                col.inserts.append(r)
            found.append(r)
            stats["recovered"] += 1
    return found


# ---------------------------------------------------------------- columns into paragraphs

def _reread_panel(col, lines, placed, closeups, photo_path, stats):
    """A Q&A panel is set small and narrow, and the first readings drop some of its lines (the answers, in italics:
    "'Main Wapas Aaunga'" on the Tips page of 5 Dec 2026). The panel is read again on a close-up that shows all of it,
    enlarged three times, from its first line to a few lines past its last. A line cut by the panel's sides belongs to
    the column beside it; any other line not already read is added in its place."""
    if not photo_path or not lines:
        return lines
    x0, x1 = min(l["x"] for l in lines), max(l["x"] + l["w"] for l in lines)
    y0, y1 = min(l["y"] for l in lines), max(l["y"] + l["h"] for l in lines)
    box = {"x": x0 - 0.004, "y": y0 - 0.6 * col.h, "w": x1 - x0 + 0.008, "h": y1 - y0 + 4 * col.h}
    for k, T in placed.items():
        top, foot = dict(box, h=col.h), dict(box, y=box["y"] + box["h"] - col.h, h=col.h)
        if not (_inside(T, top) and _inside(T, foot)):
            continue
        path = photo_path(closeups[k].get("photo"))
        if not path:
            continue
        (ax, ay), (bx, by) = _inverse(T, box["x"], box["y"]), _inverse(T, box["x"] + box["w"], box["y"] + box["h"])
        region = (max(0, min(ax, bx)), max(0, min(ay, by)), min(1, max(ax, bx)), min(1, max(ay, by)), 3)
        got = extract.read_regions(path, [region])
        stats["zoomed"] += 1
        edge = 0.15 * (region[2] - region[0])
        out = list(lines)
        for l in got[0] if got else []:
            if l.get("c", 1) < 0.5 or len(l["text"].strip()) < 3:
                continue
            if l["x"] < region[0] + 0.02 * edge or l["x"] + l["w"] > region[2] - 0.02 * edge:
                continue                                  # cut by the panel's side: the next column's line
            m = _mapped(T, l)
            if not (0.5 * col.h <= m["h"] <= 2.2 * col.h) or m["y"] > y1 + 3.5 * col.h:
                continue
            if any(abs((o["y"] + o["h"] / 2) - (m["y"] + m["h"] / 2)) < 0.5 * min(o["h"], m["h"])
                   or difflib.SequenceMatcher(None, _key(o["text"]), _key(l["text"])).ratio() > 0.6 for o in out):
                continue                                  # read already
            r = Reading(l["text"], m, k, False, max(0.6, l.get("c", 1)), True, l)
            out.append({"text": l["text"], "x": m["x"], "y": m["y"], "w": m["w"], "h": m["h"], "slot": None, "src": r})
            stats["recovered"] += 1
        return sorted(out, key=lambda l: l["y"])
    return lines


def _side_column(col, lines, body_width):
    """A short boxed column inside the article (a Q&A panel, a fact box): not many lines, set much narrower than the
    article's columns."""
    if len(lines) > 18 or len(lines) < 3:
        return False
    return statistics.median(l["w"] for l in lines) < 0.62 * body_width


def _letter_width(l, photo_widths):
    """How wide this line's letters are, against the body type of the photo it was read in. Questions in a panel are
    set in bigger, wider type than the answers; letter width tells them apart far better than line height."""
    r = l.get("src")
    if r is not None and r.src is not None and photo_widths.get(r.photo):
        return r.src["w"] / max(1, len(r.src["text"])) / photo_widths[r.photo]
    return l["w"] / max(1, len(l["text"])) / photo_widths.get("page", 1)


def _side_paras(lines, photo_widths):
    """A Q&A panel: each question (bigger type) with its answer under it, as one paragraph."""
    sizes = sorted(_letter_width(l, photo_widths) for l in lines)
    cut = None
    if len(sizes) >= 3:
        gaps = [(b / max(1e-9, a), (a + b) / 2) for a, b in zip(sizes, sizes[1:])]
        ratio, mid = max(gaps)
        if ratio >= 1.2:
            cut = mid
    paras, q, a = [], [], []
    for l in lines:
        big = cut is not None and _letter_width(l, photo_widths) > cut
        if big and a:
            paras.append((q, a))
            q, a = [], []
        (q if big else a).append(l["text"].strip())
    if q or a:
        paras.append((q, a))
    out = []
    for q, a in paras:
        qt = layout.hyphen_join(" ".join(q[:-1]), q[-1]) if len(q) > 1 and q[-2].endswith("-") else " ".join(q)
        at = " ".join(a)
        if qt and at:
            out.append(qt + ("" if qt[-1:] in "?:." else ":") + " " + at + ("" if at[-1:] in ".!?" else "."))
        elif qt or at:
            out.append(qt or at)
    return out


_END = ".!?:\"”’'…)"
STARTERS = {"the", "a", "an", "this", "that", "these", "those", "it", "its", "he", "she", "they", "we", "you", "his",
            "her", "their", "our", "but", "and", "so", "yet", "however", "in", "on", "at", "for", "with", "after",
            "before", "when", "while", "as", "if", "there", "here", "what", "why", "how", "according", "over",
            "since", "today", "now", "then", "also", "still", "even", "one", "some", "many", "most", "all"}


def _flow_notes(title, cols_lines):
    """Columns that do not carry on into one another, and paragraphs that stop mid-sentence."""
    notes = []
    for n, (a, b) in enumerate(zip(cols_lines, cols_lines[1:])):
        if not a or not b:
            continue
        last, first = a[-1]["text"].rstrip(), b[0]["text"].lstrip()
        word = (re.findall(r"[A-Za-z]+", first) or [""])[0]
        if last and last[-1:] not in _END + "-—–,;" and last[-1:].islower() and word[:1].isupper() and \
                word.lower() in STARTERS:
            notes.append("In “%s”, column %d ends “…%s” and column %d begins “%s…”: "
                         "a line may be missing between them. Check the print."
                         % (title, n + 1, " ".join(last.split()[-4:]), n + 2, " ".join(first.split()[:4])))
    return notes


def _para_notes(title, paras):
    notes = []
    for a, b in zip(paras, paras[1:]):
        t = a.rstrip()
        if len(t.split()) >= 6 and t[-1:] not in _END and t[-1:] != "-" and b[:1].isupper():
            notes.append("In “%s”, a paragraph stops mid-sentence (“…%s”): a line may be missing "
                         "there. Check the print." % (title, " ".join(t.split()[-5:])))
    if paras and paras[-1].rstrip()[-1:] not in _END and len(paras[-1].split()) >= 6:
        notes.append("“%s” ends mid-sentence (“…%s”): the end of the article may not be in the "
                     "photos." % (title, " ".join(paras[-1].split()[-5:])))
    return notes


def _where(col, slot, number):
    part = (slot.y - col.y0) / max(1e-6, col.y1 - col.y0)
    return "the %s of column %d" % ("top" if part < 0.33 else "middle" if part < 0.67 else "foot", number)


# ---------------------------------------------------------------- the whole job

def _body_text(docs):
    """Every photo's text in body type, column by column (the big type of a pull quote left out), to tell a pull quote
    by: the whole-page photo may not have read the sentence the quote repeats, but a close-up will have."""
    out = []
    for d in docs:
        for a in d.get("articles") or []:
            for col in a.get("columns") or []:
                ws = [l["w"] / len(l["text"]) for l in col if len(l.get("text", "")) > 20]
                if not ws:
                    continue
                lw = statistics.median(ws)
                out.append(" ".join(l["text"] for l in sorted(col, key=lambda l: l["y"])
                                    if l.get("text") and l["w"] / len(l["text"]) < 1.2 * lw))
    return " ".join(out)


class _Map:
    def __init__(self, doc, page_no, elsewhere=""):
        self.doc, self.page = doc, page_no
        self.elsewhere = elsewhere                # every photo's body-type text, column by column (see _body_text)
        self.arts, self.header = _map_of(doc, page_no)
        self.cols = [c for a in self.arts for c in a["columns"]]
        self.lines = _lines(doc)
        hs = [l["h"] for l in self.lines if len(l.get("text", "")) >= 15]
        self.mh = statistics.median(hs) if hs else 0.006
        self.aspect = _aspect(doc)
        self.placed = {}
        self.stray = 0
        self.slot_of = {}
        self.furniture = []                       # pull quotes taken out of the columns: close-ups' lines there are dropped
        self._drop_quote_articles()
        self._tidy_columns()
        self._drop_bylines()
        for o in self.lines:
            best = None
            for c in self.cols:
                if not (c.y0 - 0.02 <= o["y"] <= c.y1 + 0.02):
                    continue
                for s in c.slots:
                    oy, ox = _overlap(o, s.line)
                    if oy > 0.5 and ox > 0.5 and (best is None or oy + ox > best[0]):
                        best = (oy + ox, s)
            if best:
                self.slot_of[id(o)] = best[1]


def _drop_quote_articles_impl(self):
    """A pull quote that the page's split took for a headline ("Tips Music has / partnered with Warner Music…", when
    the whole page is sorted by the rules alone, as in the web app without Gemini): it took the column under it as an
    article of its own. The quote (the "headline" and the big type under it, whose words the story says elsewhere) is
    not read and close-ups' lines over it are dropped; the rest of the column goes back to the story before it."""
    keep = []
    for a in self.arts:
        prev = next((b for b in reversed(keep) if not b["box"]), None)
        cols = [c for c in a["columns"] if c.slots]
        if a["box"] or prev is None or not cols:
            keep.append(a)
            continue
        first = cols[0]
        # the quote's lines: letters much wider than the column's own (height alone is unreliable at a curved foot)
        lw = [sl.line["w"] / len(sl.line["text"]) for sl in first.slots if len(sl.line["text"]) > 20]
        lw = statistics.median(lw) if lw else 0
        big = []
        for sl in first.slots:
            if lw and sl.line["text"].strip() and sl.line["w"] / len(sl.line["text"]) >= 1.3 * lw:
                big.append(sl)
            else:
                break
        quote = " ".join(sl.line["text"] for sl in big)
        rest = [sl for c in cols for sl in c.slots if sl not in big]
        others = " ".join(sl.line["text"] for b in self.arts if b is not a for c in b["columns"] for sl in c.slots)
        others += " " + " ".join(sl.line["text"] for sl in rest) + " " + self.elsewhere
        if len(quote.split()) < 6 or len(quote.split()) > 60 or not _repeats(quote, others):
            keep.append(a)
            continue
        head = _key(a["title"])
        self.furniture += [sl.line for sl in big] + [l for l in self.lines if _key(l["text"]) and _key(l["text"]) in head]
        first.slots = [sl for sl in first.slots if sl not in big]
        for c in cols:
            if c.slots:
                c.article = prev["columns"][0].article if prev["columns"] else c.article
                c.y0 = min(sl.line["y"] for sl in c.slots)
                c.y1 = max(sl.line["y"] + sl.line["h"] for sl in c.slots)
                c.h = statistics.median(sl.line["h"] for sl in c.slots)
                prev["columns"].append(c)
    if len(keep) != len(self.arts):
        self.arts = keep
        self.cols = [c for a in self.arts for c in a["columns"]]


_Map._drop_quote_articles = _drop_quote_articles_impl

BYLINE = re.compile(r"^(?:By\s+)?[A-Z][a-z'\u2019.-]+(?:\s+[A-Z][a-z'\u2019.-]*){1,3}$")


def _drop_bylines_impl(self):
    """The writer's name (and e-mail) at the top of a story's first column, in short lines above the body (the
    Varanasi page: "Pooja Singh" was read as the story's first line). It is furniture: close-ups' lines there are
    dropped too. Only a short line of two to four capitalised words, at the very top, well under the column's width."""
    for a in self.arts:
        if a["box"]:
            continue
        cols = [c for c in a["columns"] if c.slots]
        if not cols:
            continue
        c = cols[0]
        gone = []
        for sl in c.slots[:3]:
            t = sl.line["text"].strip()
            if EMAIL.search(t) or (not gone and BYLINE.match(t) and sl.line["w"] < 0.6 * c.width):
                gone.append(sl)
            else:
                break
        if gone and len(c.slots) > len(gone) + 2:
            c.slots = [sl for sl in c.slots if sl not in gone]
            self.furniture += [sl.line for sl in gone]


_Map._drop_bylines = _drop_bylines_impl


def _tidy_columns_impl(self):
    """Pull quotes in big type out of the columns; lines the map's own split left out but that sit in a column, in
    body-like type, into it (the questions of a Q&A panel, set in bold, were taken for headings)."""
    used = {(round(s.line["x"], 4), round(s.line["y"], 4)) for c in self.cols for s in c.slots}
    for o in self.lines:
        if (round(o["x"], 4), round(o["y"], 4)) in used or CREDIT.search(o.get("text", "")) or EMAIL.search(o["text"]):
            continue
        if any(min(_overlap(o, s.line)) > 0.5 for c in self.cols for s in c.slots):
            continue
        for c in self.cols:
            if not c.slots or not (0.6 * c.h <= o["h"] <= 2.0 * c.h):
                continue
            if abs(o["x"] - c.x0) > 2 * c.h or o["x"] + o["w"] > c.x1 + 2 * c.h:
                continue
            pitch = _pitch(c)
            top, bottom = c.slots[0].y, c.slots[-1].y
            oy = o["y"] + o["h"] / 2
            if top - 2.5 * pitch <= oy <= bottom + 1.4 * pitch:
                c.slots.append(Slot(o, c))
                c.slots.sort(key=lambda s: s.y)
                break
    # A pull quote: a run of lines in big type whose words the article says elsewhere. (Big type alone is not
    # enough: the foot of a curved page reads tall too.)
    for c in self.cols:
        mine = [s for c2 in self.cols if c2.article == c.article for s in c2.slots]
        runs, run = [], []
        for s in c.slots:
            if s.line["h"] >= 1.3 * c.h:
                run.append(s)
            else:
                if run:
                    runs.append(run)
                run = []
        if run:
            runs.append(run)
        for run in runs:
            # the longest stretch of the run that repeats the article (big type around it, a curved foot or a first
            # line in larger type, is not part of the quote)
            done = False
            for size in range(len(run), 0, -1):
                for i in range(0, len(run) - size + 1):
                    sub = run[i:i + size]
                    text = " ".join(s.line["text"] for s in sub)
                    if len(text.split()) < 6:
                        continue
                    rest = " ".join(s.line["text"] for s in mine if s not in sub)
                    if _repeats(text, rest):
                        c.slots = [s for s in c.slots if s not in sub]
                        self.furniture += [s.line for s in sub]
                        done = True
                        break
                if done:
                    break


def _repeats(text, body):
    """Are most of this text's three-word runs found in the body?"""
    w = _key(text).split()
    b = " " + " ".join(_key(body).split()) + " "
    runs = [" %s %s %s " % tuple(w[i:i + 3]) for i in range(len(w) - 2)]
    return bool(runs) and sum(r in b for r in runs) >= 0.5 * len(runs)


_Map._tidy_columns = _tidy_columns_impl


def _pitch(col):
    steps = [b.y - a.y for a, b in zip(col.slots, col.slots[1:]) if 0 < b.y - a.y < 2.5 * col.h]
    return statistics.median(steps) if steps else 1.15 * col.h


EMAIL = re.compile(r"^\S+@\S+\.\w+$")


def coverage(maps, docs, overs):
    """Before anything is read: does every line of every article's columns appear whole in at least one close-up?
    A column whose lines run off a close-up's edge, or that no close-up shows, is not guessed from the small print of
    the whole page (the Varanasi page of 5 Dec 2026: its last close-up cut the right edge of the last column, and
    "for ₹150" came out as "fol 7150"). The user is asked for one more close-up of exactly that part.
    Returns None when all is covered, else {"retake": {...}} for the app to show."""
    asks = []
    for m in maps:
        for a in m.arts:
            if a["box"] and not a["columns"]:
                continue
            for ci, c in enumerate(a["columns"]):
                out = []
                for sl in c.slots:
                    if any(_inside(T, sl.line, 0.012) for T in m.placed.values()):
                        continue
                    partly = any(_inside(T, dict(sl.line, x=sl.line["x"] + 0.3 * sl.line["w"], w=0.4 * sl.line["w"]))
                                 for T in m.placed.values())
                    out.append((sl, partly))
                figures = any(re.search(r"\d", sl.line["text"]) for sl, _ in out)
                if len(out) < 2 and not (out and figures):
                    continue
                x0 = min(sl.line["x"] for sl, _ in out)
                y0 = min(sl.line["y"] for sl, _ in out)
                x1 = max(sl.line["x"] + sl.line["w"] for sl, _ in out)
                y1 = max(sl.line["y"] + sl.line["h"] for sl, _ in out)
                pad = 0.01
                cut = sum(1 for _, p in out if p) >= len(out) / 2
                asks.append({"page": m.page, "photo": docs[overs[m.page - 1]].get("photo"),
                             "box": {"x": max(0, x0 - pad), "y": max(0, y0 - pad), "w": min(1, x1 + pad) - max(0, x0 - pad),
                                     "h": min(1, y1 + pad) - max(0, y0 - pad)},
                             "title": a["title"], "column": ci + 1, "columns": len(a["columns"]), "lines": len(out),
                             "why": "cut" if cut else "missing"})
    if not asks:
        return None
    parts = []
    for q in asks:
        where = "column %d of %d" % (q["column"], q["columns"]) if q["columns"] > 1 else "the text"
        parts.append("%s of “%s” %s" % (where[0].upper() + where[1:], q["title"],
                     "runs off the edge of the close-ups" if q["why"] == "cut" else "is in none of the close-ups"))
    message = ("%s. Rather than guess it from the small print of the whole page, please take one more close-up of the "
               "part outlined on the page, with a little margin on every side, and send it with the others."
               % "; ".join(parts))
    return {"retake": {"message": message, "asks": asks}}


def plan(docs, photo_path=None, partial=False):
    """docs: the photos' documents as /api/load returned them, in the order sent. photo_path: name -> file on this Mac,
    for reading holes again (None: no second look). Returns one document like stitch.stitch(), or None."""
    r = roles(docs)
    if not r:
        return None
    overs, closes = r
    maps = [_Map(docs[i], n + 1, _body_text(docs)) for n, i in enumerate(overs)]
    if not any(m.cols for m in maps):
        return None
    stats = {"zoomed": 0, "recovered": 0, "figures": 0, "overview": 0, "unplaced": 0, "rupee": 0, "unsure": 0}
    unplaced = []
    for k in closes:
        CL = _lines(docs[k])
        best = None
        for m in maps:
            T, inl = place(match_lines(CL, m.lines), _aspect(docs[k]), m.aspect, 0.8 * m.mh)
            if T is not None and (best is None or len(inl) > len(best[2])):
                best = (m, T, inl)
        if best is None or len(best[2]) < 6:
            unplaced.append(k)
            continue
        m, T, inl = best
        m.placed[k] = T
        _say("photo", k + 1, "placed on page", m.page, "with", len(inl), "lines")
        m.stray += _assign(k, CL, T, inl, m.lines, m.cols, m.slot_of, m.furniture)
    if not any(m.placed for m in maps):
        return None
    retake = coverage(maps, docs, overs)
    if retake and not partial:
        return retake
    # read without the retake (the user chose so): the lines the close-ups cut off are taken from the whole-page
    # photo, and their figures are held back, as the retake screen says
    weak = {(q["page"], q["title"], q["column"]) for q in (retake or {}).get("retake", {}).get("asks", [])}
    notes, pages, splits = [], [], []
    stories_seen = []
    closeups = {k: docs[k] for k in closes}
    widths = {}                                   # each photo's body type: letters' width
    for k in closes:
        ws = [l["w"] / len(l["text"]) for l in _lines(docs[k]) if len(l.get("text", "")) >= 25]
        if ws:
            widths[k] = statistics.median(ws)
    pw = [l["w"] / len(l["text"]) for m in maps for l in m.lines if len(l.get("text", "")) >= 25]
    widths["page"] = statistics.median(pw) if pw else 1
    for m in maps:
        page_arts, boxes = [], []
        for a in m.arts:
            body_width = statistics.median(c.width for c in a["columns"]) if a["columns"] else 0.2
            col_lines, side, from_page, unread, all_lines = [], [], [], [], []
            for ci, col in enumerate(a["columns"]):
                lines, holes = _settle(col, m.placed)
                if _zoom_holes(col, lines, holes, m.placed, closeups, photo_path, stats):
                    lines, holes = _settle(col, m.placed)
                for h in holes:
                    if h["kind"] == "short":
                        continue
                    if h["kind"] == "patched":
                        stats["overview"] += 1
                        continue
                    s = h["slot"]
                    lines.append({"text": _from_overview(s.line["text"]), "x": s.line["x"], "y": s.line["y"],
                                  "w": s.line["w"], "h": s.line["h"], "slot": s, "src": None})
                    stats["overview"] += 1
                    (from_page if h["kind"] == "uncovered" else unread).append(_where(col, s, ci + 1))
                if (m.page, a["title"], ci + 1) in weak:
                    for l in lines:
                        s = l.get("slot")
                        if s is not None and l.get("src") is not None and \
                                not any(_inside(T, s.line, 0.012) for T in m.placed.values()):
                            l["text"], l["src"] = _from_overview(s.line["text"]), None
                            stats["overview"] += 1
                            from_page.append(_where(col, s, ci + 1))
                lines.sort(key=lambda l: l["y"])
                lines = _drop_captions(lines)      # a caption a close-up placed in the column
                if not lines:
                    continue
                if not a["box"] and len(a["columns"]) > 1 and _side_column(col, lines, body_width):
                    lines = _reread_panel(col, lines, m.placed, closeups, photo_path, stats)
                    side.append(lines)
                else:
                    col_lines.append(lines)
                all_lines.append(lines)
            _fix_rupees(all_lines, closeups, photo_path, stats)
            plain = [[{k2: l[k2] for k2 in ("text", "x", "y", "w", "h")} for l in ls] for ls in col_lines]
            if a["box"]:
                body = [p for ls in plain for p in layout._join(ls)]
            else:
                body = layout._text_from_columns(plain)
                if body and body[0][:1].islower() and not body[0].startswith(layout.DROP_CAP):
                    body[0] = layout.DROP_CAP + body[0]          # the article's large opening capital
            title = a["title"]
            if not any(m.placed for _ in [0]) or not body:
                continue
            notes += _flow_notes(title, col_lines) + _para_notes(title, body)
            if from_page:
                where = sorted(set(from_page), key=from_page.index)
                notes.append("“%s”: %s %s in none of the close-ups, so %s read from the whole-page photo, "
                             "where the print is small (any figures there are held back as “amount unclear”). "
                             "Add a close-up of %s." % (title, ", ".join(where[:4]) + (" and more" if len(where) > 4 else ""),
                                                        "is" if len(where) == 1 else "are",
                                                        "it was" if len(where) == 1 else "they were",
                                                        "it" if len(where) == 1 else "them"))
            if unread:
                where = sorted(set(unread), key=unread.index)
                notes.append("“%s”: a line at %s could not be read in the close-ups, even zoomed in, so the "
                             "whole-page photo's reading is used. Check the print." % (title, ", ".join(where[:4])))
            cols_out = [[{k2: l[k2] for k2 in ("text", "x", "y", "w", "h")} for l in ls] for ls in col_lines]
            if a["continued"] and stories_seen:
                stories_seen[-1]["paras"] += body
                stories_seen[-1]["columns"] += cols_out
                continue
            art = {"title": title, "paras": list(a["front"]) + body, "columns": cols_out, "front": len(a["front"]),
                   **({"box": True} if a["box"] else {})}
            (boxes if a["box"] else page_arts).append(art)
            if not a["box"]:
                stories_seen.append(art)
            for ls in side:
                boxes.append({"title": "In brief", "paras": _side_paras(ls, widths), "box": True, "front": 0,
                              "columns": [[{k2: l[k2] for k2 in ("text", "x", "y", "w", "h")} for l in ls]]})
        if m.stray >= 3:
            notes.append("%d line%s in the close-ups lie outside every column the whole-page photo shows, so %s left "
                         "out. If an article is missing, take the whole-page photo again, square on."
                         % (m.stray, "" if m.stray == 1 else "s", "it was" if m.stray == 1 else "they were"))
        lay = (m.doc.get("layout") or [{}])[0]
        pages.append({"page": m.page, "text": lay.get("text", ""), "ocr": True, "lines": m.lines, "map": lay.get("map"),
                      **({"aspect": lay["aspect"]} if lay.get("aspect") else {})})
        splits.append({"header": m.header if m.page == 1 else [], "articles": page_arts + boxes})
    if not any(s["articles"] for s in splits):
        return None
    import stitch
    figures = sum(p.count(stitch.AMOUNT_GAP) for s in splits for a in s["articles"] for p in a["paras"])
    said = "Read as one page: the whole-page photo%s gave the layout, and the %d close-up%s gave the text" % (
        "s" if len(overs) > 1 else "", len(closes) - len(unplaced), "" if len(closes) - len(unplaced) == 1 else "s")
    extra = []
    if stats["recovered"]:
        extra.append("%d line%s the first reading missed %s found by reading the close-ups again, zoomed in"
                     % (stats["recovered"], "" if stats["recovered"] == 1 else "s", "was" if stats["recovered"] == 1 else "were"))
    if stats["rupee"]:
        extra.append("%d rupee sign%s that the first reading took for a digit %s put back (read again at four "
                     "enlargements)" % (stats["rupee"], "" if stats["rupee"] == 1 else "s",
                                        "was" if stats["rupee"] == 1 else "were"))
    if figures:
        extra.append("%d figure%s could not be read for certain and %s shown as “amount unclear”: check the print"
                     % (figures, "" if figures == 1 else "s", "is" if figures == 1 else "are"))
    notes.insert(0, said + (": " + "; ".join(extra) if extra else "") + ".")
    for k in unplaced:
        notes.append("Photo %d could not be matched to the whole-page photo, so it was left out. Is it of this page?"
                     % (k + 1))
    notes.append("Read with on-Mac text recognition (English only). Check for misread words.")
    title = next((a["title"] for s in splits for a in s["articles"] if not a.get("box")), None) or "Page"
    doc = extract.article_document(title, "file", pages, splits, notes)
    order = list(overs) + [k for k in closes if k not in unplaced]
    base = len(overs)
    for j, k in enumerate(k for k in closes if k not in unplaced):
        for lay in docs[k].get("layout") or []:
            doc.setdefault("layout", []).append(dict(lay, page=base + j + 1))
    doc["photo"] = docs[overs[0]].get("photo")
    doc["photos"] = [docs[i].get("photo") or "" for i in order]
    doc["planned"] = True
    # where each close-up sits on its page, so the proofreader can cut any column out of the close-up that shows it
    doc["closeups"] = [{"photo": docs[k].get("photo") or "", "page": m.page, "T": [T.a, T.b, T.tx, T.ty, T.ca, T.oa]}
                       for m in maps for k, T in m.placed.items()]
    doc["stitched"] = True
    doc["pages"] = [m.page for m in maps]
    printed = docs[overs[0]].get("printedPage")
    if printed:
        doc["printedPage"] = printed
    stats["figures"] = figures
    doc["stats"] = stats
    return doc


# ---------------------------------------------------------------- the rupee sign

# An amount in rupees: a figure before crore or lakh, or after a price phrase. In this typeface the recogniser reads the
# rupee sign as a digit or another sign ("₹120.06 crore" came back as 7120.06, 2120.06, E120.06 and 1120.06).
_UNIT = r"(?=\s*(?:crore|lakh|cr\b|lakh\s+crore))"
_CUE = r"(?:as little as|as much as|priced at|price of|worth|costs?|for just|for only|upwards of)\s+"
MONEY = re.compile(r"(?<![\w₹$])(?:[.\-·•,'] )?([^\s\d(\[]?)(\d[\d,]*(?:\.\d+)?)" + _UNIT + r"|"
                   r"(?<=" + "as little as " + r")([^\s\d]?)(\d[\d,]*(?:\.\d+)?)")
_CUED = re.compile(r"(?i)(" + _CUE + r")(?:[.\-·•,'] )?([^\s\d(\[]?)(\d[\d,]*(?:\.\d+)?)\b(?!\s*(?:per\s*cent|%|years?|songs?|films?))")
_SIGNS = "₹$€£¥%"


def _amounts(text):
    """(start, end, lead, digits) for each money figure in a line of text."""
    out = []
    for m in re.finditer(r"(?:[.\-·•,'] )?([^\s\d(\[]?)(\d[\d,]*(?:\.\d+)?)" + _UNIT, text):
        out.append((m.start(), m.end(), m.group(1), m.group(2)))
    for m in _CUED.finditer(text):
        s = m.start(2) if m.group(2) else m.start(3)
        if not any(a <= s < b for a, b, _, _ in out):
            out.append((m.end(1), m.end(), m.group(2), m.group(3)))
    return sorted(out)


# The web app's reader (Google Cloud Vision) never turns the rupee sign into a digit in a close-up: it reads it as "*"
# (which vision.py writes "₹?") or leaves it out ("raising around 100 crore"). Seen on the Tips page, 6 Dec 2026. Set by
# the web app (webcore.py); on the Mac the sign often comes back as a digit, so a figure read the same way every time
# may still hide one.
GOOGLE_READER = False


def _valid(n):
    return bool(re.fullmatch(r"\d{1,3}(?:,\d{2,3})*(?:\.\d+)?|\d+(?:\.\d+)?", n))


def _decide(readings):
    """readings: [(lead, digits)] for one figure, read several ways. Returns the figure to print: "₹" + digits when the
    sign is plain or shows itself (its first character keeps changing while the digits after it stay the same, or a
    crore figure has four digits before the point and no thousands comma, which Mint never prints), "₹?" + digits
    when the sign may be lost, or None to leave the text as read."""
    if not readings:
        return None
    if any(lead == "₹" for lead, _ in readings):
        tails = [d for lead, d in readings if lead == "₹"]
        return "₹" + max(set(tails), key=tails.count)
    # each reading as (first character, the rest)
    split = []
    for lead, d in readings:
        if lead and lead not in "(":
            split.append((lead, d))
        elif len(d) > 1:
            split.append((d[0], d[1:].lstrip(",")))
    tails = [t for _, t in split if _valid(t)]
    if not tails:
        return None
    tail = max(set(tails), key=tails.count)
    firsts = {f for f, t in split if t == tail}
    if GOOGLE_READER:
        if "?" in firsts:
            return "\u20b9" + tail           # the sign was seen ("*"), the digits after it agree
        return None                           # no sign seen: the figure stands as read
    agree = sum(1 for _, t in split if t == tail)
    if len(firsts) >= 2 and agree >= 2:
        return "₹" + tail
    whole = [d for lead, d in readings if not lead]
    if firsts and next(iter(firsts)) in "₹$€":
        return "₹" + tail
    if whole and all(re.fullmatch(r"\d{4,}(?:\.\d+)?", w) for w in whole) and next(iter(firsts)) in "12478":
        return "₹" + tail                     # "7124.52 crore": no thousands comma, so the 7 is the sign
    return "₹?" + (whole[0] if whole else tail)


def _fix_rupees(cols_lines, closeups, photo_path, stats):
    """Every money figure in the assembled lines is checked: its line is read again in its close-up at four
    enlargements, and the readings other close-ups gave are added (see _decide)."""
    todo = []
    for lines in cols_lines:
        for l in lines:
            found = [a for a in _amounts(l["text"]) if a[2] not in "₹" or not a[2]]
            if found and l.get("src") is not None and l["src"].src is not None:
                todo.append((l, found))
    if not todo:
        return
    extra = {}
    if photo_path:
        jobs = {}
        for i, (l, _) in enumerate(todo):
            # the line as each close-up that shows it whole (not cut at its edge) read it
            rs = [l["src"]] + [r for r in (l["slot"].readings if l.get("slot") else []) if r is not l["src"]]
            done = set()
            for r in rs:
                s = r.src
                if s is None or r.cut or r.photo in done:
                    continue
                done.add(r.photo)
                for sc in (2, 3, 4, 6):
                    jobs.setdefault(r.photo, []).append(((max(0, s["x"] - 0.004), max(0, s["y"] - 0.25 * s["h"]),
                                                          min(1, s["x"] + s["w"] + 0.008), min(1, s["y"] + 1.25 * s["h"]), sc), i))
        for k, items in jobs.items():
            path = photo_path(closeups[k].get("photo"))
            if not path:
                continue
            got = extract.read_regions(path, [it[0] for it in items])
            for (_, i), seen in zip(items, got):
                # (a region read in two pieces, "to 165.74" and "crore.", is one reading)
                extra.setdefault(i, []).append(" ".join(x["text"] for x in seen if x.get("c", 1) >= 0.5))
    for i, (l, found) in enumerate(todo):
        texts = [l["text"]] + [r.text for r in (l["slot"].readings if l.get("slot") else [])] + extra.get(i, [])
        new, pos = l["text"], 0
        out = []
        for start, end, lead, digits in found:
            # the same figure in each reading: the one before the same unit word, in the same place among the figures
            idx = found.index((start, end, lead, digits))
            readings = []
            for t in texts:
                got = _amounts(t)
                if len(got) == len(found):
                    readings.append(got[idx][2:])
                elif len(got) == 1 and len(found) == 1:
                    readings.append(got[0][2:])
                elif not got and len(found) == 1:
                    # the unit word misread ("стоге"): the figure whose last digits are this one's
                    tail = re.sub(r"\D", "", digits)[-3:]
                    for m in re.finditer(r"([^\s\d(\[]?)(\d[\d,]*(?:\.\d+)?)", t):
                        if re.sub(r"\D", "", m.group(2)).endswith(tail):
                            readings.append((m.group(1), m.group(2)))
                            break
            fixed = _decide(readings)
            out.append(new[pos:start])
            if fixed is None:
                out.append(new[start:end])
            else:
                out.append(fixed)
                stats["rupee" if fixed.startswith("₹") and not fixed.startswith("₹?") else "unsure"] += 1
            pos = end
        out.append(new[pos:])
        l["text"] = "".join(out)
