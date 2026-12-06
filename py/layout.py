# -*- coding: utf-8 -*-
"""Splits a photographed or scanned page into articles, from the position of each
recognised line. Runs entirely on this Mac.

Input:  lines = [{"text", "x", "y", "w", "h"}], positions 0..1 from the top-left.
Output: {"header": [paragraph, ...], "articles": [{"title", "paras": [...]}]}  or None
        when the page does not look like a multi-article page.

The method: lines set in clearly bigger type than the text around them, with white
space above, are headlines. Every other line belongs to the nearest headline above it
that sits over the same part of the page, or to the article of the line above it in the
same column. Inside an article, lines are read column by column, left to right.

Sizes are always compared with nearby lines, never with the whole page: in a photo
taken at an angle, print at the near edge is larger than print at the far edge.
"""
import re
import statistics

import rules as ruling

DROP_CAP = "\u00a4"          # marks a paragraph that opened with a large capital (see repair.py)
BYLINE = re.compile(r"^(?:By\s+)?(?:(?:[A-Z][a-z]+|[A-Z]\.?)(?:\s+(?:[A-Z][a-z'’\-]+|[A-Z]\.?)){1,3}"
                    r"|[A-Z]{2,}(?:\s+(?:[A-Z]\.?|[A-Z]{2,})){1,3})$")


def _overlap(a0, a1, b0, b1):
    return min(a1, b1) - max(a0, b0)


def _subhead(text):
    """A subheading inside a story: a short line in capitals ("MEGA MEETINGS", "'JUST A BUSINESS MEETING'")."""
    t = text.strip().strip("'‘’\"“”")
    return (2 <= len(t.split()) <= 5 and len(t) <= 32 and t.upper() == t and sum(c.isalpha() for c in t) >= 6
            and not re.search(r"\d", t))


def _known_form(w):
    """A word, or an inflected form of one: "quitting", "planned", "companies", "studios"."""
    import director
    if director._known(w):
        return True
    for end, adds in (("ing", ("", "e")), ("ed", ("", "e")), ("es", ("",)), ("s", ("",)), ("ies", ("y",)),
                      ("ied", ("y",)), ("ly", ("", "le")), ("er", ("", "e")), ("ers", ("", "e"))):
        if w.endswith(end) and len(w) - len(end) >= 3:
            base = w[:-len(end)]
            if any(director._known(base + x) for x in adds):
                return True
            if end in ("ing", "ed", "er", "ers") and len(base) >= 4 and base[-1] == base[-2] and director._known(base[:-1]):
                return True
    return False


def hyphen_join(left, right):
    """Join text that ends in a hyphen at a line's end to the text that carries on. The hyphen goes when it only broke a
    word ("compa-" "nies"); it stays when it joins two words ("Buffett-" "owned", "arena-" "sized", "second-most-"
    "important"), which run together would read as one nonsense word."""
    import director
    m = re.search(r"([A-Za-z][A-Za-z'’-]*)-$", left)
    r = re.match(r"[a-z]+", right)
    if m and r:
        a, b = m.group(1), r.group(0)
        whole = (a.rsplit("-", 1)[-1] + b).lower()
        # the hyphen stays only between two real words ("arena-" "sized", "second-most-" "important",
        # "Buffett-" "owned"); a broken word ("quit-" "ting", "Vara-" "nasi", "fifth-gen-" "eration") is joined up,
        # even when its halves happen to be in the word list
        if not _known_form(whole) and director._known(b) and (
                "-" in a or (len(b) >= 4 and len(a) >= 4 and
                             ((director._known(a.lower()) and not a[:1].isupper()) or (a[:1].isupper() and b.endswith(("ed", "ing")))))):
            return left + right
    return left[:-1] + right


def _join(lines):
    """Join the lines of one column into paragraphs."""
    if not lines:
        return []
    width = max(l["w"] for l in lines)
    paras, cur, prev = [], "", None
    for l in lines:
        text = l["text"].strip()
        if not text:
            continue
        new_para = False
        if prev is not None:
            gap = l["y"] - (prev["y"] + prev["h"])
            short_end = prev["w"] < width * 0.82 and prev["text"].rstrip()[-1:] in ".!?:\"”’"
            new_para = gap > max(prev["h"], l["h"]) * 0.75 or short_end or _subhead(prev["text"]) or _subhead(text)
            # A first line set in from the column's edge, after a line that ended a sentence or fell short.
            i = lines.index(l)
            nxt = lines[i + 1] if i + 1 < len(lines) else None
            if (not new_para and nxt is not None and l["x"] - nxt["x"] > 0.005 and l["x"] - prev["x"] > 0.005
                    and prev["text"].rstrip()[-1:] in ".!?,;\"”’" and text[:1] in "\"“‘'" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
                new_para = True
        if new_para and cur:
            paras.append(cur)
            cur = ""
        if not cur and text[:1].islower():
            # Two lines set in from the left, then lines that are not: a large capital sat here.
            i = lines.index(l)
            if i + 2 < len(lines) and min(l["x"], lines[i + 1]["x"]) - lines[i + 2]["x"] > 0.012:
                cur = DROP_CAP
            # A section opened under a subheading ("MEGA MEETINGS") with a large capital that was not read.
            elif prev is not None and _subhead(prev["text"]):
                cur = DROP_CAP
        if cur == DROP_CAP:
            cur += text
        elif cur.endswith("-") and text[:1].islower():
            cur = hyphen_join(cur, text)
        else:
            cur = (cur + " " + text).strip()
        prev = l
    if cur:
        paras.append(cur)
    return paras


def _stacked_columns(lines):
    """Columns found by following the text down the page: each line is joined to the line directly above it that
    it sits under. This copes with a photo taken at an angle or of a double page curved at the fold, where the
    left edges of one column wander across several columns' worth of the page. A column that a picture
    interrupts is put back together from its pieces."""
    widths = sorted(l["w"] for l in lines)
    full = widths[int(0.75 * (len(widths) - 1))]
    split = []
    for l in lines:
        # The recogniser sometimes returns two neighbouring columns as one line. Cut it where the columns meet.
        k = int(round(l["w"] / full)) if l["w"] > 1.45 * full else 1
        words = l["text"].split()
        if k < 2 or len(words) < 2 * k:
            split.append(l)
            continue
        total = len(l["text"])
        cuts, pos = [0], 0
        for n in range(1, k):
            target, at = total * n / k, 0
            best = None
            for wi, w in enumerate(words):
                at += len(w) + 1
                if wi + 1 > cuts[-1] and (best is None or abs(at - target) < abs(best[1] - target)):
                    best = (wi + 1, at)
            cuts.append(best[0])
        cuts.append(len(words))
        for n in range(k):
            part = " ".join(words[cuts[n]:cuts[n + 1]])
            if part:
                split.append(dict(l, text=part, x=l["x"] + l["w"] * n / k, w=l["w"] / k))
    ls = sorted(split, key=lambda l: (l["y"], l["x"]))
    parent = list(range(len(ls)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, l in enumerate(ls):
        best = None
        for j in range(i - 1, -1, -1):
            p = ls[j]
            if l["y"] - p["y"] > 0.12:
                break
            gap = l["y"] - (p["y"] + p["h"])
            # Large type (a standfirst) is read with boxes taller than its line spacing, so one line's box overlaps
            # the next: what counts is that this line starts clearly lower, not that the boxes do not touch.
            if l["y"] - p["y"] < 0.35 * min(l["h"], p["h"]) or gap > 1.8 * max(l["h"], p["h"]):
                continue
            if _overlap(l["x"], l["x"] + l["w"], p["x"], p["x"] + p["w"]) < 0.5 * min(l["w"], p["w"]):
                continue
            # (same left edge or same right edge: a column's lines line up on one side, never only half overlap)
            if min(abs(l["x"] - p["x"]), abs(l["x"] + l["w"] - p["x"] - p["w"])) > 0.02:
                continue
            if best is None or l["y"] - p["y"] < best[0]:      # the line directly above
                best = (l["y"] - p["y"], j)
        if best is not None:
            parent[find(i)] = find(best[1])
    comps = {}
    for i, l in enumerate(ls):
        comps.setdefault(find(i), []).append(l)
    pieces = list(comps.values())

    def core(c):
        return statistics.median(l["x"] for l in c), statistics.median(l["x"] + l["w"] for l in c)
    main = [c for c in pieces if len(c) >= 3]
    if not main:
        return None
    # Pieces of one column (a picture or a boxed note in the way): same horizontal place, one above the other.
    grp = list(range(len(main)))

    def gfind(i):
        while grp[i] != i:
            grp[i] = grp[grp[i]]
            i = grp[i]
        return i
    for a in range(len(main)):
        for b in range(a + 1, len(main)):
            (a0, a1), (b0, b1) = core(main[a]), core(main[b])
            if _overlap(a0, a1, b0, b1) >= 0.7 * min(a1 - a0, b1 - b0):
                ya0, ya1 = min(l["y"] for l in main[a]), max(l["y"] + l["h"] for l in main[a])
                yb0, yb1 = min(l["y"] for l in main[b]), max(l["y"] + l["h"] for l in main[b])
                if ya1 <= yb0 + 0.01 or yb1 <= ya0 + 0.01:       # one above the other, not side by side
                    grp[gfind(a)] = gfind(b)
    columns = {}
    for i, c in enumerate(main):
        columns.setdefault(gfind(i), []).extend(c)
    cols = list(columns.values())
    # Narrow blocks (a caption, a pull quote) are not the article's text: they are read after it, not in the middle.
    side = [c for c in cols if statistics.median(l["w"] for l in c) < 0.75 * full]
    cols = [c for c in cols if c not in side] or cols
    scraps = []
    for c in pieces:                                             # stray lines go to the column they sit inside
        if len(c) >= 3:
            continue
        for l in c:
            centre = l["x"] + l["w"] / 2

            def distance(col):
                x0, x1 = core(col)
                return max(x0 - centre, centre - x1, 0)
            near = min(cols, key=distance)
            x0, x1 = core(near)
            # lines that start and end away from the column's edges belong to a boxed note set among the columns
            if abs(l["x"] - x0) > 0.02 and abs(l["x"] + l["w"] - x1) > 0.02 and near is not cols[0] or \
               (abs(l["x"] - x0) > 0.02 and abs(l["x"] + l["w"] - x1) > 0.02):
                scraps.append(l)
            else:
                near.append(l)
    cols.sort(key=lambda c: statistics.median(l["x"] for l in c))
    out = [sorted(c, key=lambda l: l["y"]) for c in cols]
    out += [sorted(c, key=lambda l: l["y"]) for c in sorted(side, key=lambda c: (min(l["y"] for l in c), c[0]["x"]))]
    if scraps:
        out.append(sorted(scraps, key=lambda l: (round(l["y"] / 0.02), l["x"])))
    return out


def _columns(lines):
    """Group body lines into columns, left to right, by where each line starts.
    Columns are far apart compared with how much a column's edge drifts in a tilted
    photo, so lines are bucketed by their left edge. Odd lines that start somewhere
    else (beside a drop capital, or indented around a picture) join the column they
    sit inside."""
    if not lines:
        return []
    ordered = sorted(lines, key=lambda l: l["x"])
    clusters, cur = [], [ordered[0]]
    for l in ordered[1:]:
        if l["x"] - cur[-1]["x"] > 0.04:
            clusters.append(cur)
            cur = [l]
        else:
            cur.append(l)
    clusters.append(cur)
    # A cluster much wider than one column means the left edges wander (a tilted photo, a double page curved at the
    # fold) and neighbouring columns have run together: follow the text down the page instead.
    widths = sorted(l["w"] for l in lines)
    full = widths[int(0.75 * (len(widths) - 1))]
    if any(max(l["x"] for l in c) - min(l["x"] for l in c) > 1.0 * full for c in clusters if len(c) >= 10):
        stacked = _stacked_columns(lines)
        if stacked:
            return stacked
    # Lines set in from the left (beside a large first letter, or round a small picture)
    # start further right but end at the same right-hand edge: they are the same column.
    # Where a boxed note sits beside such lines, the two are told apart by how they read:
    # the article carries on in lower case, the box starts afresh with a capital.
    merged, boxes = [], {}
    for c in clusters:
        right = statistics.median(l["x"] + l["w"] for l in c)
        home = next((m for m in merged if abs(statistics.median(l["x"] + l["w"] for l in m) - right) < 0.015
                     and len(m) >= len(c)), None)
        if home is None:
            merged.append(c)
            continue
        level = [p for p in home if any(abs((p["y"] + p["h"] / 2) - (l["y"] + l["h"] / 2)) < 0.5 * l["h"] for l in c)]
        if len(level) > 0.5 * len(c):
            first_in = min(c, key=lambda l: l["y"])["text"].strip()[:1]
            first_left = min(level, key=lambda l: l["y"])["text"].strip()[:1]
            if first_in.islower() and not first_left.islower():
                for p in level:                       # the left-hand pieces are the box
                    home.remove(p)
                boxes.setdefault(id(home), []).append(level)
                home.extend(c)
            elif first_left.islower() and not first_in.islower():
                boxes.setdefault(id(home), []).append(c)     # the set-in pieces are the box
            else:
                home.extend(c)
        else:
            home.extend(c)
    clusters = merged
    main = [c for c in clusters if len(c) >= 3] or clusters
    for c in clusters:
        if c in main:
            continue
        for l in c:
            centre = l["x"] + l["w"] / 2

            def distance(col):
                x0 = min(p["x"] for p in col)
                x1 = statistics.median(p["x"] + p["w"] for p in col)
                return max(x0 - centre, centre - x1, 0)
            min(main, key=distance).append(l)
    main.sort(key=lambda c: statistics.median(l["x"] for l in c))
    out = []
    for c in main:
        out.append(sorted(c, key=lambda l: l["y"]))
        for box in boxes.get(id(c), []):              # a boxed note is read after its column
            out.append(sorted(box, key=lambda l: l["y"]))
    return out


def _body_text(lines):
    return _text_from_columns(_columns(lines))


def _text_from_columns(columns):
    paras = []
    for col in columns:
        joined = _join(col)
        # A sentence that runs on from the foot of one column to the top of the next.
        if paras and joined and paras[-1][-1:] not in ".!?:\"”’" and not joined[0].startswith(DROP_CAP):
            paras[-1] = hyphen_join(paras[-1], joined[0]) if paras[-1].endswith("-") else paras[-1] + " " + joined[0]
            joined = joined[1:]
        paras += joined
    return paras


def _mend(lines):
    """Justified text sometimes comes back as two pieces of one line. Put them together."""
    out = []

    def one_measure(p, l):
        """In a narrow column set justified, a line of two or three words is spread across the whole measure ("lowing
        <wide space> meeting"), so its pieces lie far apart. They are one line if together they span no more than the full
        lines just above or below them, which start where the first piece starts."""
        right = l["x"] + l["w"]
        for q in lines:
            if q is p or q is l or not (0 < abs(q["y"] - p["y"]) < 2.2 * max(p["h"], q["h"])):
                continue
            if abs(q["x"] - p["x"]) < 0.006 and q["x"] + q["w"] >= right - 0.006 and q["w"] < 0.25:
                return l["x"] - (p["x"] + p["w"]) < 0.4 * q["w"]
        return False
    for l in sorted(lines, key=lambda l: (round(l["y"] / 0.004), l["x"])):
        p = out[-1] if out else None
        if (p and abs(p["y"] - l["y"]) < 0.4 * max(p["h"], l["h"])
                and ((-0.012 <= l["x"] - (p["x"] + p["w"]) < 0.004      # touching, not a column gutter
                      and max(p["h"], l["h"]) / min(p["h"], l["h"]) < 1.3)
                     # (a word without ascenders or descenders, "meeting" beside "lowing", gets a shorter box)
                     or (0 <= l["x"] - (p["x"] + p["w"]) < 0.03 and max(p["h"], l["h"]) / min(p["h"], l["h"]) < 1.75
                         and one_measure(p, l)))):
            p.update(text=p["text"] + " " + l["text"], w=l["x"] + l["w"] - p["x"],
                     h=max(p["h"], l["h"]), y=min(p["y"], l["y"]), joined=True)
        else:
            out.append(dict(l))
    return out


def mended(lines):
    """The page's lines as the article splitter sees them (used for the optional AI tidy)."""
    # A short scrap touching the photo's left or right edge is the cut-off end of a line on
    # the neighbouring page.
    # (Pieces are joined first: the last word of a justified line in the page's outer column also touches the edge.)
    out = [x for x in _mend([dict(x, text=x["text"].strip()) for x in lines if x["text"].strip()])
           if x.pop("joined", False) or not (len(x["text"]) < 15 and (x["x"] < 0.004 or x["x"] + x["w"] > 0.996))]
    out.sort(key=lambda x: (x["y"], x["x"]))
    return out


def _find_headlines(lines):
    """Returns (headline groups, body lines)."""
    global_h = statistics.median(l["h"] for l in lines)
    for l in lines:
        near = [p["h"] for p in lines if abs(p["y"] - l["y"]) < 0.07]
        l["r"] = l["h"] / (statistics.median(near) if len(near) >= 8 else global_h)
        # A headline set beside a much bigger one (the page's lead headline across the way) is measured against lines that
        # include the big lettering and looks ordinary. Measured against its own strip of the page it stands out: that
        # reading is used only to rescue such a line, never to demote or inflate one that already looks like a headline.
        if l["r"] < 1.5:
            strip = [p["h"] for p in lines if abs(p["y"] - l["y"]) < 0.07
                     and _overlap(p["x"], p["x"] + p["w"], l["x"], l["x"] + l["w"]) > 0.3 * min(p["w"], l["w"])]
            r2 = l["h"] / (statistics.median(strip) if len(strip) >= 8 else global_h)
            if r2 >= 1.8 and l["h"] >= 1.8 * global_h:
                l["r"] = r2

    def wordy(l):
        letters = sum(c.isalpha() for c in l["text"])
        return letters >= 4 and letters >= len(l["text"]) * 0.6

    def gap_above(l):
        """White space between this line and the nearest line above it in the same strip."""
        above = [p for p in lines if p is not l and p["y"] + p["h"] <= l["y"] + 0.003
                 and _overlap(p["x"], p["x"] + p["w"], l["x"], l["x"] + l["w"]) > 0.3 * min(p["w"], l["w"])]
        if l["r"] >= 2:                     # a small label set just over big lettering ("THEIR VIEW") is not text above it
            above = [p for p in above if not (p["h"] < 0.45 * l["h"] and len(p["text"].strip()) <= 30
                                              and p["y"] + p["h"] > l["y"] - 0.02)]
        return l["y"] - max(p["y"] + p["h"] for p in above) if above else 1.0

    # Characters per unit of width. Type set big for a headline carries far fewer characters across the
    # same width than body text; a body line whose box came out twice as tall (two printed lines read
    # as one) carries about double. Neither a headline.
    dens = [len(l["text"].strip()) / max(l["w"], 1e-3) for l in lines if len(l["text"].strip()) >= 15]
    body_dens = statistics.median(dens) if dens else 0

    def squeezed(l):
        return body_dens and len(l["text"].strip()) >= 15 and len(l["text"].strip()) / max(l["w"], 1e-3) >= 0.85 * body_dens \
            and l["r"] < 2.5

    def detect(skip):
        heads = []
        for l in lines:
            if id(l) in skip or squeezed(l):
                continue
            # Big type may carry figures and quotation marks ("How about a '50 over 50 list'?"): still a headline.
            if not wordy(l) and not (l["r"] >= 2.5 and sum(c.isalpha() for c in l["text"]) >= 0.5 * len(l["text"])
                                     and sum(c.isalpha() for c in l["text"]) >= 8):
                continue
            if l.get("c", 1) < 0.45:
                continue                    # a big first letter read with its neighbours, not a headline
            local = l["h"] / l["r"]
            # The next line of a headline: tight under it, left edges level, about the same size.
            wraps = l["r"] >= 1.1 and any(
                -0.3 * l["h"] <= l["y"] - (p["y"] + p["h"]) < 0.6 * l["h"] and abs(l["x"] - p["x"]) < 0.025
                and (max(l["h"], p["h"]) / min(l["h"], p["h"]) < 1.38
                     or (max(l["h"], p["h"]) / min(l["h"], p["h"]) < 1.9 and min(l["r"], p["r"]) >= 2.0))
                for p in heads)
            room = gap_above(l)
            # A headline is in clearly bigger type AND has white space above it. Ordinary text
            # whose measured height came out large has neither. Unless the type is very big,
            # it must also read like a headline: start with a capital, and not break off with
            # a comma or a hyphen as running text and picture captions do.
            text = l["text"].strip()
            titled = bool(re.match(r"[\"“‘']?[A-Z0-9]", text)) and text[-1:] not in ",;-–"
            strong = l["r"] >= 1.5 and room >= 0.8 * local and (titled or l["r"] >= 2.2)
            # Lettering several times the size of the text around it is a headline even where the page above
            # runs right up to it (the fold of a photographed double page, a tilted sheet).
            strong = strong or (l["r"] >= 4 and titled and len(text) <= 60 and room > -0.02)
            weak = l["r"] >= 1.3 and room >= 1.5 * local and len(text) <= 70 and titled
            # A standfirst in big type set tight under the headline, its box touching the headline's (no white space
            # measured between): Mint, 5 Dec 2026, "Tips Music's managing director on surviving…" under "THE PLAYLIST
            # MAKER" was read as the first line of column 2.
            under_head = l["r"] >= 1.8 and any(
                -0.3 * l["h"] <= l["y"] - (p["y"] + p["h"]) < 0.6 * l["h"] and p["h"] >= 1.3 * l["h"]
                and _overlap(p["x"], p["x"] + p["w"], l["x"], l["x"] + l["w"]) > 0.6 * l["w"] for p in heads)
            if strong or weak or wraps or under_head:
                heads.append(l)
        return heads

    # First pass finds headlines; a short line of capitalised names directly under one, with
    # the article starting beneath it, is the writer's name. It is then set aside so that it
    # is neither part of the headline nor of the first paragraph.
    heads = detect(set())
    head_ids = {id(l) for l in heads}
    head_ids_strict = {id(l) for l in heads if l["r"] >= 1.5}
    typical_w = statistics.median(l["w"] for l in lines)
    bylines = []
    for l in lines:
        text = l["text"].strip()
        if not BYLINE.match(text) or len(text) > 34 or l["r"] >= 1.6 or l["w"] > 0.9 * typical_w:
            continue
        over = [p for p in lines if id(p) in head_ids and p is not l and p["y"] < l["y"]
                and l["y"] - (p["y"] + p["h"]) < 2.5 * l["h"]
                and _overlap(p["x"], p["x"] + p["w"], l["x"], l["x"] + l["w"]) > 0]
        under = [p for p in lines if p is not l and p["y"] > l["y"] and p["y"] - (l["y"] + l["h"]) < 3.5 * l["h"]
                 and _overlap(p["x"], p["x"] + p["w"], l["x"], l["x"] + l["w"]) > 0]
        # Ordinary text must follow (not more headline or standfirst), and the name must not
        # itself be the continuation of a sentence above it.
        # ... and it stands alone: a line of the same size tight beneath it means it is the
        # first line of a longer passage (a standfirst beginning with someone's name).
        runs_on = any(-0.2 * l["h"] <= p["y"] - (l["y"] + l["h"]) < 0.9 * l["h"] and abs(p["x"] - l["x"]) < 0.02
                      and max(p["h"], l["h"]) / min(p["h"], l["h"]) < 1.5 for p in under)
        if (over and under and not runs_on and not any(id(p) in head_ids for p in under)
                and id(l) not in head_ids_strict):
            bylines.append(l)
    by_ids = {id(l) for l in bylines}
    heads = detect(by_ids)
    head_ids = {id(l) for l in heads}
    body = [l for l in lines if id(l) not in head_ids and id(l) not in by_ids]

    groups = []
    for l in heads:
        fits = []
        for g in groups:
            # tall display type has boxes that overlap a little line to line (the box of big letters includes ascenders);
            # a standfirst in medium type can overlap by more than half a line, so a line that starts clearly lower
            # than the group's last line also counts as the next line
            close = (-(0.45 if min(l["h"], g["last_h"]) >= 0.025 else 0.3) * l["h"] <= l["y"] - g["y1"]
                     or l["y"] - g["last_y"] >= 0.35 * min(l["h"], g["last_h"])) \
                and l["y"] - g["y1"] < max(l["h"], g["last_h"]) * 0.5 and l["y"] > g["last_y"]
            ratio = max(l["h"], g["last_h"]) / min(l["h"], g["last_h"])
            # Lines of one headline are near enough the same size; in a photo taken at an
            # angle, big type lower down the page measures noticeably bigger.
            similar = ratio < 1.38 or (ratio < 1.9 and min(l["r"], g["r"]) >= 2.0)
            lined_up = _overlap(g["x0"], g["x1"], l["x"], l["x"] + l["w"]) > 0.3 * min(g["x1"] - g["x0"], l["w"])
            if close and similar and lined_up:
                fits.append(g)
        if fits:
            g = min(fits, key=lambda g: l["y"] - g["last_y"])       # the group whose last line is directly above
            g.update(x0=min(g["x0"], l["x"]), x1=max(g["x1"], l["x"] + l["w"]), y1=max(g["y1"], l["y"] + l["h"]),
                     last_h=l["h"], last_y=l["y"], h=max(g["h"], l["h"]), text=g["text"] + " " + l["text"])
            g["_m"].append(l)
        else:
            groups.append({"x0": l["x"], "x1": l["x"] + l["w"], "y0": l["y"], "y1": l["y"] + l["h"], "last_y": l["y"],
                           "h": l["h"], "last_h": l["h"], "r": l["r"], "text": l["text"], "lines": [], "_m": [l]})
    # A standfirst whose lines measured unevenly: every other line came out tall enough to count as headline type and the
    # ones between did not ("Lounge explores ... survive beyond" read apart from "As biennales multiply ... events in").
    # A body line level with the group's left edge, of the group's size, lying among or just over its lines, is one of them.
    for g in groups:
        m = g.pop("_m")
        if len(m) < 2:
            continue
        mh = statistics.median(x["h"] for x in m)
        mine = [l for l in body if abs(l["x"] - g["x0"]) < 0.02 and g["y0"] - 0.6 * mh <= l["y"] <= g["y1"] - 0.3 * mh
                and max(l["h"], mh) / min(l["h"], mh) < 1.38 and l["w"] <= 1.1 * (g["x1"] - g["x0"])]
        if not mine:
            continue
        ids = {id(l) for l in mine}
        body = [l for l in body if id(l) not in ids]
        m = sorted(m + mine, key=lambda x: x["y"])
        g.update(text=" ".join(x["text"] for x in m), y0=min(g["y0"], m[0]["y"]), x1=max(g["x1"], max(x["x"] + x["w"] for x in m)))
    return groups, body, bylines


def _drop_unions(lines):
    """Text recognition sometimes returns, around a large first letter, one extra line that is a garbled union of the lines
    beside it ("A patience aer six cars ofelevate" over "mericans are justifiably losing" and "patience after six years of
    elevated"). It encloses two or more other lines whole, and read as a headline it split a story in two: it is dropped."""
    import difflib
    drop = set()
    for i, l in enumerate(lines):
        inside, theirs = 0, []
        for j, p in enumerate(lines):
            if i == j or p["w"] <= 0 or p["h"] <= 0:
                continue
            ox = _overlap(l["x"], l["x"] + l["w"], p["x"], p["x"] + p["w"])
            oy = _overlap(l["y"], l["y"] + l["h"], p["y"], p["y"] + p["h"])
            if ox >= 0.8 * p["w"] and oy >= 0.8 * p["h"] and p["w"] * p["h"] < 0.9 * l["w"] * l["h"]:
                inside += 1
                theirs += re.findall(r"[a-z]{3,}", p["text"].lower())
        mine = re.findall(r"[a-z]{3,}", l["text"].lower())
        # it is a union only if its words are (garbled) words of the lines it encloses; a headline over small text is not
        echo = sum(1 for w in mine if any(difflib.SequenceMatcher(None, w, t).ratio() >= 0.75 for t in theirs))
        if inside >= 2 and mine and echo >= 0.5 * len(mine):
            drop.add(i)
    return [l for i, l in enumerate(lines) if i not in drop]


def _drop_echoes(lines):
    """A second, thinner reading of part of a line, laid over that line ("compicte the last day o" over "Right after we
    complete the last day of"; "2024: Be" over "2024: Berkshire's market value..."). It would be read twice."""
    import difflib
    drop = set()
    for i, l in enumerate(lines):
        mid = l["y"] + l["h"] / 2
        for j, p in enumerate(lines):
            if i == j or j in drop or p["w"] <= l["w"] or not (p["y"] - 0.001 <= mid <= p["y"] + p["h"] + 0.001):
                continue
            if l["x"] < p["x"] - 0.01 or l["x"] + l["w"] > p["x"] + p["w"] + 0.01:
                continue
            a, b = l["text"].strip().lower(), p["text"].strip().lower()
            got = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
            if len(a) >= 4 and got >= 0.75 * len(a):
                drop.add(i)
                break
    return [l for i, l in enumerate(lines) if i not in drop]


def cleaned(lines, colour_map=None):
    """The page's lines ready for splitting: picture text, captions and credits removed
    first, then pieces of one line joined."""
    lines = [dict(l) for l in lines if l["text"].strip()]
    lines = _drop_unions(lines)
    lines = _drop_echoes(lines)
    if colour_map:
        lines, _ = remove_picture_text(lines, colour_map)
    # Cover lettering glued to the end of a text line after a hyphen ("...Liter-A DITA F").
    for l in lines:
        m = re.match(r"^(.*[a-z]-)\s*((?:[A-Z]{1,5}\s*){1,3})$", l["text"].strip())
        if m and len(m.group(2).strip()) <= 12:
            l["text"] = m.group(1)
    if len(lines) >= 40:
        body_h = statistics.median(l["h"] for l in lines)

        def capsy(l):
            t = l["text"].strip()
            return (t.upper() == t and sum(c.isalpha() for c in t) >= 2 and len(t) <= 30
                    and len(t.split()) <= 4 and t[-1:] not in ".!?,;:\"”’)")

        def scrap(l):
            text = l["text"].strip()
            if l["h"] >= 1.45 * body_h or text[-1:] in ".!?,;:\"”’)":
                return False                              # big type may be a headline; a sentence end is text
            # Sitting in a column of ordinary text means it is text. Other short capital lines
            # above it do not count: they are the rest of the same cover, sign or logo.
            above = [p for p in lines if p is not l and 0 <= l["y"] - (p["y"] + p["h"]) < 1.5 * body_h
                     and abs(p["x"] - l["x"]) < 0.01 and not capsy(p)]
            if above:
                return False
            return capsy(l) or (l.get("c", 1) < 0.9 and len(text) <= 8)
        lines = [l for l in lines if not scrap(l)]
    return mended(lines)


RECAP_LABELS = {"WHAT", "WHERE", "HOW", "WHY", "WHEN", "WHO"}
_DATED = re.compile(r"^(\d{4}(?:\s*[-–]\s*\d{4})?|\d{1,2}\s+[A-Z][a-z]+\s+\d{4}|[A-Z][a-z]+\s+\d{4})\s*:\s*\S")


def _band(lines, cx, half, y0, y1, max_w):
    return [l for l in lines if abs(l["x"] + l["w"] / 2 - cx) <= half and y0 <= l["y"] <= y1 and l["w"] <= max_w]


def take_boxes(lines):
    """Boxes set into a story that are not the story. Returns (lines left, box items).

    - A recap box ("mint SHORT STORY": WHAT / WHERE / HOW, each with a sentence or two) restates the story in brief. It is
      not read: its sentences were being spliced into the story's columns, and its labels made it look like an article.
    - A timeline box ("Investing legacy": a heading, a line of introduction, then dated entries such as "1965: Takes
      over..." and "1 January 2026: ...") is taken out of the story and becomes an item of its own, read after it as a
      short summary followed by the entries.
    - A source credit ("Source: Reuters") under a chart or graphic is not read."""
    if len(lines) < 30:
        return lines, []
    body_w = statistics.median(l["w"] for l in lines if len(l["text"]) >= 20) if lines else 0.15
    out, items, drop = list(lines), [], set()

    # Recap box: two or more of the labels, stacked in one narrow column.
    labels = [l for l in out if l["text"].strip().upper() in RECAP_LABELS and l["text"].strip().isupper()]
    for lab in labels:
        stack = [m for m in labels if abs((m["x"] + m["w"] / 2) - (lab["x"] + lab["w"] / 2)) < 0.03
                 and abs(m["y"] - lab["y"]) < 0.25]
        if len(stack) < 2 or id(lab) in drop:
            continue
        cx = statistics.median(m["x"] + m["w"] / 2 for m in stack)
        half = 0.9 * body_w / 2 + 0.01
        top = min(m["y"] for m in stack)
        bottom = max(m["y"] for m in stack)
        # the box's own lines run on below its last label, in its narrow measure, until the story's full-width lines resume
        inside = sorted(_band(out, cx, 0.09, top - 0.04, 1.0, 1.0), key=lambda l: l["y"])
        end = bottom
        for l in inside:
            if l["y"] <= bottom:
                continue
            if l["w"] >= 0.88 * body_w or l["y"] - end > 0.03:
                break
            end = l["y"]
        for l in _band(out, cx, half, top - 0.04, end + 0.002, 0.88 * body_w):
            drop.add(id(l))
    out = [l for l in out if id(l) not in drop]

    # Timeline box: four or more dated entries, set flush left at one edge.
    dated = [l for l in out if _DATED.match(l["text"].strip())]
    used = set()
    for d in sorted(dated, key=lambda l: l["y"]):
        if id(d) in used:
            continue
        col = sorted([m for m in dated if abs(m["x"] - d["x"]) < 0.015 and 0 <= m["y"] - d["y"] < 0.4],
                     key=lambda l: l["y"])
        if len(col) < 4:
            continue
        x0 = min(m["x"] for m in col)
        same_edge = sorted([l for l in out if abs(l["x"] - x0) < 0.015 and col[0]["y"] - 0.05 <= l["y"] <= col[-1]["y"] + 0.04],
                           key=lambda l: l["y"])
        # the box: from its heading (just above the first entry) to the last entry's last line
        first, last = col[0], col[-1]
        head = [l for l in same_edge if l["y"] < first["y"]]
        chain, y = [], first["y"]
        for l in reversed(head):
            if y - (l["y"] + l["h"]) > 0.02:
                break
            chain.insert(0, l)
            y = l["y"]
        tail, y = [], last["y"] + last["h"]
        for l in same_edge:
            if l["y"] <= last["y"]:
                continue
            if l["y"] - y > 0.012 or _DATED.match(l["text"].strip()):
                break
            tail.append(l)
            y = l["y"] + l["h"]
        box = chain + [l for l in same_edge if first["y"] <= l["y"] <= last["y"]] + tail
        used.update(id(l) for l in box)
        title, intro = "", []
        for l in chain:
            if not title and l["text"].strip()[-1:] not in ".:" and len(l["text"]) <= 40:
                title = l["text"].strip()
            else:
                intro.append(l["text"].strip())
        entries = []
        for l in box[len(chain):]:
            t = l["text"].strip()
            if _DATED.match(t) or not entries:
                entries.append(t)
            elif entries[-1].endswith("-") and t[:1].islower():
                entries[-1] = entries[-1][:-1] + t
            else:
                entries[-1] += " " + t
        when = [_DATED.match(e).group(1) for e in entries]
        what = " ".join(intro).rstrip(":. ")
        what = (what[:1].lower() + what[1:]) if what else "a timeline"
        summary = "In brief: %s, %d entries in all, from %s to %s." % (what, len(entries), when[0], when[-1])
        items.append({"title": title or "Timeline", "paras": [summary] + [e if e[-1:] in ".!?" else e + "." for e in entries],
                      "lines": box})
    out = [l for l in out if id(l) not in used]
    out = [l for l in out if not re.match(r"^(Source|Sources|Data)\s*:\s*\S.{0,40}$", l["text"].strip())]
    return out, items


def director_known(word):
    import director
    return director._known(word.lower().strip(".,;:'\"’”"))


def _tints(lines, colour_map):
    """How coloured the paper is under each line (0-9, the median of the colour map's cells), by id."""
    W, H, colour = colour_map["w"], colour_map["h"], colour_map["colour"]
    out = {}
    for l in lines:
        cells = [int(colour[y * W + x])
                 for y in range(max(0, int(l["y"] * H)), min(H, int((l["y"] + l["h"]) * H) + 1))
                 for x in range(max(0, int(l["x"] * W)), min(W, int((l["x"] + l["w"]) * W) + 1))]
        out[id(l)] = statistics.median(cells) if cells else 0
    return out


def take_tinted_boxes(lines, colour_map):
    """A sidebar printed on a tinted panel ("Reaching out to the youth", on a beige box set into a long feature, Mint
    Lounge 5 Dec 2026) is a short piece of its own. Its heading was being taken for the headline of the story's later
    columns, and its sentences were spliced into the story. Returns (lines left, box items), each item
    {"title", "paras", "lines"}; the item is read after the story, like the timeline box (take_boxes).

    Runs on the page's lines BEFORE cleaned(): the tinted panel looks like a picture to picture_mask, which would drop
    some of its lines as text printed inside a photograph."""
    if not colour_map or not colour_map.get("colour") or len(lines) < 30:
        return lines, []
    tint = _tints(lines, colour_map)
    paper = statistics.median(tint.values())
    if paper > 1:                                     # the whole page is coloured (salmon newsprint, a tinted scan)
        return lines, []
    marked = sorted((l for l in lines if tint[id(l)] >= paper + 2 and len(l["text"].strip()) >= 3), key=lambda l: l["y"])
    runs = []
    for l in marked:
        for r in runs:
            x0, x1 = min(m["x"] for m in r), max(m["x"] + m["w"] for m in r)
            if (_overlap(x0, x1, l["x"], l["x"] + l["w"]) > 0.6 * min(l["w"], x1 - x0)
                    and l["y"] - max(m["y"] + m["h"] for m in r) < 0.03):
                r.append(l)
                break
        else:
            runs.append([l])
    out, items = list(lines), []
    for run in runs:
        x0, x1 = min(m["x"] for m in run), max(m["x"] + m["w"] for m in run)
        if len(run) < 8 or x1 - x0 > 0.45 or sum(len(m["text"].strip()) >= 15 for m in run) < 0.6 * len(run):
            continue
        y0, y1 = min(m["y"] for m in run), max(m["y"] + m["h"] for m in run)
        body_h = statistics.median(m["h"] for m in run)
        inside = [l for l in out if x0 - 0.012 <= l["x"] + l["w"] / 2 <= x1 + 0.012 and l["w"] <= x1 - x0 + 0.03
                  and y0 - 0.004 <= l["y"] + l["h"] / 2 <= y1 + 0.004]
        # the box's heading may sit on paler paper just above its first tinted line, in bigger type
        top = y0
        for l in sorted((l for l in out if l not in inside and x0 - 0.012 <= l["x"] + l["w"] / 2 <= x1 + 0.012
                         and l["w"] <= x1 - x0 + 0.03 and y0 - 0.07 <= l["y"] < y0), key=lambda l: -l["y"]):
            if top - (l["y"] + l["h"]) > 0.025 or l["h"] < 1.25 * body_h:
                break
            inside.append(l)
            top = l["y"]
        inside.sort(key=lambda l: (l["y"], l["x"]))
        body = [dict(l) for l in inside]
        # A large first letter: read on a line of its own ("G"), or glued to the line beside it ("Gone-time events" for
        # "one-time events", with "iven that biennales" alongside). It goes back on the first line that lost it.
        cap, first, donor = "", None, None
        for l in body[:8]:
            t = l["text"].strip()
            beside = [b for b in body[:8] if b is not l and abs(b["y"] - l["y"]) < 0.8 * max(b["h"], l["h"])
                      and b["x"] > l["x"] and b["text"].strip()[:1].islower()]
            if len(t) == 1 and t.isupper():
                cap = t
                body.remove(l)
                break
            m = re.match(r"([A-Z])([a-z].*)$", t)
            if m and beside:
                cap, l["text"], l["h"], donor = m.group(1), m.group(2), min(b["h"] for b in beside), l
                break
        head = []
        for l in body:                                # the heading: the lines in big type at the top
            if l["h"] < 1.3 * body_h or len(head) == 3:
                break
            head.append(l)
        body = [l for l in body if l not in head]
        if cap:
            first = min((b for b in body if b["text"].strip()[:1].islower() and b is not donor),
                        key=lambda b: (b["y"], b["x"]), default=None)
            if first is not None:
                t = first["text"].strip()
                # the edge of the big letter is often read as one more letter: "liven" beside a "G" is "Given"
                if not director_known(cap + t.split()[0]) and len(t.split()[0]) > 2 and director_known(cap + t.split()[0][1:]):
                    t = t[1:]
                first["text"] = cap + t
                body.remove(first)
                body.insert(0, first)
        body = mended(body)
        if first is not None:                         # mended() sorts by position; the line given back its capital leads
            lead = next((b for b in body if b["text"].startswith(first["text"][:12])), None)
            if lead is not None:
                body.remove(lead)
                body.insert(0, lead)
        paras = [p.replace(DROP_CAP, "") for p in _join(body)]
        # A sidebar has a heading of its own. Without one, a tinted run is more likely the shadow of a fold, a photo
        # behind text or an advert's panel, and the page is left to be read as before.
        if not paras or not head:
            continue
        title = " ".join(l["text"].strip() for l in head)
        drop = {id(l) for l in inside}
        out = [l for l in out if id(l) not in drop]
        items.append({"title": title, "paras": paras, "lines": [l for l in inside if l not in head]})
    return out, items


def _box_articles(boxes):
    """take_boxes / take_tinted_boxes items, in the shape of split()'s articles."""
    arts = []
    for b in boxes:
        cols = [[{k: l[k] for k in ("text", "x", "y", "w", "h", "c") if k in l} for l in col] for col in _columns(b["lines"])]
        arts.append({"title": b["title"], "paras": b["paras"], "columns": cols, "front": 1, "box": True})
    return arts


def drop_wide_captions(lines):
    """A caption set across the foot of a wide photograph, in one long line of ordinary-sized type, with the story's
    columns starting below it. Not part of any column, it was read as the top of the column under it, mid-sentence
    ("...as Buffett's reputation on Wall Street Buffett's attention to showmanship... grew.")."""
    if len(lines) < 40:
        return lines
    body = [l for l in lines if len(l["text"]) >= 20]
    col_w = statistics.median(l["w"] for l in body) if body else 0.15
    body_h = statistics.median(l["h"] for l in lines)
    keep = []
    for l in lines:
        if l["w"] >= 2.6 * col_w and l["h"] < 1.7 * body_h and l["text"].strip()[-1:] in ".!?”\"":
            above = [p for p in lines if p is not l and 0 <= l["y"] - (p["y"] + p["h"]) < 0.02
                     and _overlap(p["x"], p["x"] + p["w"], l["x"], l["x"] + l["w"]) > 0.3 * l["w"]]
            starts = {round(p["x"] / col_w) for p in lines if 0 < p["y"] - l["y"] < 0.05 and p["w"] >= 0.8 * col_w
                      and l["x"] - 0.02 <= p["x"] <= l["x"] + l["w"]}
            if not above and len(starts) >= 2:
                continue
        keep.append(l)
    return keep


def split(lines, colour_map=None, rules=None, min_articles=2):
    """rules: the printed horizontal rules on the page (rules.py), when the page image is available.
    A headline does not own text that lies beyond a rule when another headline sits below that rule."""
    lines, tinted = take_tinted_boxes([dict(l) for l in lines if l["text"].strip()], colour_map)
    lines = cleaned(lines, colour_map)
    if len(lines) < 10:
        return None
    lines, boxes = take_boxes(lines)
    boxes = tinted + boxes
    lines = drop_wide_captions(lines)
    # (a box is not a headline: with the box taken out, a page that is the rest of a long story has none, and is read
    # by continuation(), which takes the box out again in the same way)
    result = _split(lines, rules, max(1, min_articles - len(boxes) + len(tinted)))
    if result is None or not boxes:
        return result
    result["articles"] += _box_articles(boxes)
    return result


def _repeats_body(text, body):
    """A long run of big type made of the story's own words is a pull quote, not a headline. Mint, 5 Dec 2026: "Only
    when a song is part of someone's forever playlist does it stick on…" in big serif type beside the drawing became a
    second article and took the last column with it. A headline never repeats ten words of the text in order; a pull
    quote does, though edited ("[such]", a sentence left out), so half of its three-word runs are enough."""
    words = re.findall(r"[a-z0-9]+", text.lower().replace("’", "'").replace("'", ""))
    if len(words) < 10:
        return False
    runs = {tuple(words[i:i + 3]) for i in range(len(words) - 2)}
    toks = lambda l: re.findall(r"[a-z0-9]+", l["text"].lower().replace("’", "'").replace("'", ""))
    seen = set()
    # within each line, and from each line into the line below it in the same column
    ordered = sorted(body, key=lambda l: (round(l["x"] / 0.03), l["y"]))
    for k, l in enumerate(ordered):
        w = toks(l)
        nxt = ordered[k + 1] if k + 1 < len(ordered) else None
        if nxt is not None and abs(nxt["x"] - l["x"]) < 0.03 and 0 < nxt["y"] - l["y"] < 3 * max(l["h"], 0.004):
            w = w + toks(nxt)[:2]
        seen.update(tuple(w[i:i + 3]) for i in range(len(w) - 2))
    return len(runs & seen) >= 0.5 * len(runs)


def _split(lines, rules, min_articles):
    groups, body, bylines = _find_headlines(lines)
    groups, body = drop_chart_titles(groups, body)
    body = drop_key_numbers(body)
    if len(groups) < min_articles:
        return None
    body = drop_floating_text(body)

    # A standfirst (the short summary in medium type under a headline) belongs to that
    # headline's article; it is not a headline of its own.
    for g in groups:
        width = g["x1"] - g["x0"]
        parents = [p for p in groups if p is not g and p["h"] >= 1.38 * g["h"]
                   and -0.005 <= g["y0"] - p["y1"] < 0.07
                   and _overlap(g["x0"], g["x1"], p["x0"] - 0.02, p["x1"] + 0.02) > 0.6 * width]
        # ... and nothing else may sit between the two (a date line under a masthead does).
        def between(p):
            return [b for b in body if p["y1"] - 0.002 <= b["y"] and b["y"] + b["h"] <= g["y0"] + 0.002
                    and _overlap(b["x"], b["x"] + b["w"], g["x0"], g["x1"]) > 0]

        def only_kicker(mid):
            # a few small lines lying inside the standfirst's own width (a section tag such as
            # "THE BOTTOM DRAWER" and a one-line description), smaller than the standfirst itself
            return 0 < len(mid) <= 6 and all(b["h"] < 0.9 * g["h"] and b["x"] >= g["x0"] - 0.03
                                             and b["x"] + b["w"] <= g["x1"] + 0.03 for b in mid)
        # (only for a standfirst much narrower than its headline: a wide headline under a masthead
        # and a date line is a headline of its own)
        parents = [p for p in parents if not between(p) or
                   (only_kicker(between(p)) and (g["x1"] - g["x0"]) <= 0.5 * (p["x1"] - p["x0"]))]
        g["deck_of"] = max(parents, key=lambda p: p["y1"]) if parents else None
    for g in groups:
        g["decks"] = [d for d in groups if d.get("deck_of") is g]

    def top(g):
        while g is not None and g.get("deck_of") is not None:
            g = g["deck_of"]
        return g

    # Big lettering is a headline only if an article follows it. A narrow block of big type
    # with no text starting beneath it is display lettering: a book-cover title, a logo.
    typical_w = statistics.median(l["w"] for l in body) if body else 0.13
    body_h = statistics.median(l["h"] for l in body) if body else 0.01

    def article_follows(g):
        starts = [b for b in body if 0 <= b["y"] - g["y1"] < 3.5 * body_h
                  and (abs(b["x"] - g["x0"]) < 0.035 or _overlap(b["x"], b["x"] + b["w"], g["x0"], g["x1"]) > 0.5 * min(b["w"], g["x1"] - g["x0"]))]
        for b in starts:
            run = [p for p in body if abs(p["x"] - b["x"]) < 0.035 and b["y"] <= p["y"] < b["y"] + 7 * body_h]
            if len(run) >= 4:
                return True
        return False

    def is_headline(g):
        if _repeats_body(g["text"], body):
            return False                    # a pull quote in big type: the story's own words, read in their place
        if g["x1"] - g["x0"] >= 1.3 * typical_w:
            return True
        if sum(len(d["text"]) for d in g["decks"]) >= 50:
            return True
        return article_follows(g) or any(article_follows(d) for d in g["decks"])

    tops = [g for g in groups if g.get("deck_of") is None]
    keep = {id(g) for g in tops if is_headline(g)}
    groups = [g for g in groups if id(top(g)) in keep]

    def ruled_between(x0, x1, ya, yb):
        """A printed rule across this stretch of column between two heights (a box closing). The rule need only cross
        part of the stretch: the detector often finds a rule a little shorter than it is printed."""
        for r in rules or []:
            a0, a1 = max(x0, r["x0"] - 0.01), min(x1, r["x1"] + 0.01)
            if a0 < a1 and ya - 0.004 <= ruling.y_at(r, (a0 + a1) / 2) <= yb + 0.004:
                return True
        return False

    # Inside a sidebar box (a narrow headline such as "NEW ON SHELVES"), a small heading further down the same column is an
    # item of the box (a book's title, a word read big beside a drop capital), not a new article; unless a printed rule or
    # another headline closes the box first. (Mint Books page, 28 Nov 2026: the last brief became an article "Mumbai".)
    for g in [g for g in groups if g.get("deck_of") is None and g["x1"] - g["x0"] < 0.2]:
        if g not in groups:
            continue
        for o in [o for o in groups if o is not g and o.get("deck_of") is None and not o.get("decks") and o["y0"] > g["y1"]
                  and o["x1"] - o["x0"] < 0.2 and abs(o["x0"] - g["x0"]) < 0.04 and o["x1"] <= g["x1"] + 0.05
                  and o["h"] <= g["h"] and not ruled_between(o["x0"], o["x1"], g["y1"], o["y0"])
                  and not any(m is not g and m is not o and m.get("deck_of") is None and g["y1"] < m["y0"] < o["y0"]
                              and _overlap(m["x0"], m["x1"], o["x0"], o["x1"]) > 0 for m in groups)]:
            groups.remove(o)
            body.append({"text": o["text"], "x": o["x0"], "y": o["y0"], "w": o["x1"] - o["x0"], "h": o["y1"] - o["y0"], "c": 1})
    body = drop_advert_text(body, groups, rules)
    if len(groups) < min_articles:
        return None

    # A headline across several columns owns those columns even where its own words stop
    # short of the last one. It reaches sideways as far as the next headline's territory.
    for g in groups:
        g["reach0"], g["reach1"] = g["x0"] - 0.02, g["x1"] + 0.02
        if g["x1"] - g["x0"] >= 0.3 and g.get("deck_of") is None:
            right = [o["x0"] for o in groups if o is not g and o.get("deck_of") is None and o["x0"] >= g["x1"] - 0.02]
            left = [o["x1"] for o in groups if o is not g and o.get("deck_of") is None and o["x1"] <= g["x0"] + 0.02]
            g["reach1"] = (min(right) - 0.015) if right else 1.0
            g["reach0"] = (max(left) + 0.015) if left else 0.0

    for b in bylines:
        owners = [g for g in groups if g["y1"] <= b["y"] + 0.004
                  and _overlap(g["x0"] - 0.02, g["x1"] + 0.02, b["x"], b["x"] + b["w"]) > 0]
        if owners:
            top(max(owners, key=lambda g: g["y1"])).setdefault("bylines", []).append(b["text"].strip())

    def nearest(candidates, centre):
        return min(candidates, key=lambda g: (max(g["x0"] - centre, centre - g["x1"], 0), g["x0"]))

    # A standfirst set beside the headline (to its right, level with it) is the article's intro. It is
    # read first, not left to run into the text.
    for g in groups:
        if g.get("deck_of") is None and g["x1"] - g["x0"] >= 0.3:
            side = [l for l in body if g["y0"] - 0.005 <= l["y"] <= g["y1"] and l["x"] >= g["x1"] - 0.01]
            # (not a column of text that carries on down the page beside the headline: that is another article)
            runs_on = [l for l in body if l not in side and g["y1"] < l["y"] <= g["y1"] + 0.12
                       and any(abs(l["x"] - s["x"]) < 0.03 for s in side)]
            if len(side) >= 2 and len(runs_on) < 4:
                g["side"] = side
                body = [l for l in body if l not in side]

    orphans, owner = [], {}
    for l in sorted(body, key=lambda l: (l["y"], l["x"])):
        centre = l["x"] + l["w"] / 2
        # 1. The nearest headline above this line that sits over it.
        cand = None
        for g in groups:
            covers = g["reach0"] <= centre <= g["reach1"]
            if g["y0"] <= l["y"] + 0.004 and (covers or _overlap(g["x0"], g["x1"], l["x"], l["x"] + l["w"]) > 0.5 * l["w"]):
                if cand is None or g["y1"] > cand["y1"]:
                    cand = g
        # 2. The line above it in the same column.
        above = [p for p in body if id(p) in owner and p["y"] < l["y"] and abs(p["x"] - l["x"]) < 0.03]
        prev = max(above, key=lambda p: p["y"]) if above else None
        best = cand
        if prev is not None:
            prev_bottom = prev["y"] + prev["h"]
            gap = l["y"] - prev_bottom
            # More than a paragraph's gap, with a headline starting level with it (even off
            # to one side): the text below belongs to that headline's article.
            # (only a headline within a column or two of the line: one across the page, past other
            # columns and pictures, is another article's)
            level = [] if gap <= 1.2 * max(l["h"], prev["h"]) else \
                [g for g in groups if prev_bottom - 0.01 <= g["y0"] <= l["y"] + 0.02
                 and max(g["x0"] - centre, centre - g["x1"], 0) <= 0.2]
            if cand is not None and cand["reach0"] <= centre <= cand["reach1"]:
                level = [g for g in level if g["reach0"] - 0.05 <= centre <= g["reach1"] + 0.05]
            if level and (cand is None or cand["y1"] <= prev_bottom):
                best = nearest(level, centre)
            elif cand is None or cand["y0"] <= prev["y"]:
                # Otherwise text running on down a column stays in the same article,
                # unless a headline sits between the two lines.
                best = owner[id(prev)]
        elif cand is None or l["y"] - cand["y1"] > 0.1:
            level = [g for g in groups if l["y"] - 0.03 <= g["y0"] <= l["y"] + 0.02
                     and max(g["x0"] - centre, centre - g["x1"], 0) <= 0.2]
            # (a headline that sits well to one side does not take a line that the headline above it covers)
            if cand is not None and cand["reach0"] <= centre <= cand["reach1"]:
                level = [g for g in level if g["reach0"] - 0.05 <= centre <= g["reach1"] + 0.05]
            # No line above it in its column (a picture is in the way). A headline that starts
            # lower down the page than the one over this line has taken over this part of the page.
            later = [g for g in groups if cand is not None and cand["y1"] + 0.02 < g["y0"] <= l["y"]
                     and (g["reach0"] <= centre <= g["reach1"] or not (cand["reach0"] <= centre <= cand["reach1"]))]
            if level:
                best = nearest(level, centre)
            elif later:
                best = min(later, key=lambda g: (max(g["x0"] - centre, centre - g["x1"], 0), -g["y0"]))
        if best is None:
            higher = [g for g in groups if g["y0"] <= l["y"]]
            if higher:
                best = min(higher, key=lambda g: (max(g["x0"] - centre, centre - g["x1"], 0), l["y"] - g["y1"]))
        best = top(best)
        if best is not None and rules:
            # A printed rule between the headline and this line closes that article. The text below
            # it belongs to a headline that starts below the rule.
            for r in rules:
                ry = ruling.y_at(r, centre)
                if r["x0"] - 0.01 <= centre <= r["x1"] + 0.01 and best["y1"] - 0.004 <= ry <= l["y"] + 0.002:
                    # (the rule must run over the headline that takes the text: a short stretch of picture edge
                    # or table grain, taken for a rule, does not hand a column to a headline far away from it)
                    under = [g for g in groups if g.get("deck_of") is None and ry - 0.006 <= g["y0"] <= l["y"] + 0.004
                             and r["x0"] <= g["reach1"] and r["x1"] >= g["reach0"]]
                    if under:
                        best = top(nearest(under, centre))
        if best is None:
            orphans.append(l)
        else:
            best["lines"].append(l)
            owner[id(l)] = best

    def gutters(ls):
        """The white space between each of these lines and the nearest text to its left on the same level."""
        out = []
        for l in ls:
            left = [p for p in body if p["x"] + p["w"] <= l["x"] + 0.005 and abs(p["y"] - l["y"]) < 0.01 and p["x"] > l["x"] - 0.3]
            if left:
                out.append(l["x"] - max(p["x"] + p["w"] for p in left))
        return out
    ordinary = gutters([l for l in body if l["w"] >= 0.6 * typical_w])
    page_gutter = statistics.median(ordinary) if ordinary else 0.015

    # A narrow headline (a sidebar box such as "Quick picks") ends where its box ends. Below that the
    # column carries on with the article beside it: its text sits level with the neighbouring
    # columns' text, which belongs to a wider headline.
    for g in groups:
        if g.get("deck_of") is not None or g["x1"] - g["x0"] >= 0.15:
            continue
        # A column set well apart from the one beside it (a wide gutter, where a vertical rule runs) is a sidebar of its
        # own all the way down: "NEW ON SHELVES" sits about 5 gutters away from the review beside it; "Quick picks", whose
        # column carries on with the story once the box ends, sits at an ordinary gutter.
        g_gut = gutters(g["lines"])
        if rules and g_gut and statistics.median(g_gut) > max(0.025, 2.5 * page_gutter):
            continue
        own = [l["w"] for l in g["lines"] if l["y"] - g["y1"] <= 0.13]
        own_w = statistics.median(own) if own else 0
        for l in list(g["lines"]):
            if l["y"] - g["y1"] <= 0.13:
                continue
            centre = l["x"] + l["w"] / 2
            level = [p for p in body if id(p) in owner and abs(p["y"] - l["y"]) < 0.05
                     and 0.05 < centre - (p["x"] + p["w"] / 2) < 0.35 and owner[id(p)] is not g
                     and owner[id(p)]["x1"] - owner[id(p)]["x0"] >= 0.25]
            beside = [owner[id(p)] for p in level]
            # The box has ended if a printed rule closes it, or if the column's lines have widened to the width of the
            # neighbouring story's columns. A sidebar that runs on down its own column in its own narrow measure
            # ("NEW ON SHELVES", Mint Books, 28 Nov 2026) keeps its text. (Without the page's rules: as before.)
            if rules and level:
                their_w = statistics.median(p["w"] for p in level)
                widened = own_w and l["w"] >= 1.12 * own_w and abs(l["w"] - their_w) <= 0.15 * their_w
                if not (widened or ruled_between(l["x"], l["x"] + l["w"], g["y1"], l["y"])):
                    continue
            if beside:
                new_owner = max(beside, key=beside.count)
                g["lines"].remove(l)
                new_owner["lines"].append(l)
                owner[id(l)] = new_owner

    # Lines above the headline that run straight on into a column of an article (the top of a column that starts
    # higher up the page than the headline does) belong to that article, not to the page's header.
    for l in sorted(orphans, key=lambda l: -l["y"]):
        below = [p for p in body if id(p) in owner and 0 <= p["y"] - (l["y"] + l["h"]) < 0.05
                 and min(abs(p["x"] - l["x"]), abs(p["x"] + p["w"] - l["x"] - l["w"])) < 0.02]
        if below:
            home = owner[id(min(below, key=lambda p: p["y"]))]
            orphans.remove(l)
            home["lines"].append(l)
            owner[id(l)] = home
    header = _body_text(orphans)
    articles, prev_g, whole_rules = [], None, _joined_rules(rules)

    def ruled_off(a, b):
        """A printed rule between article a's text and headline b: b is a separate item of the page."""
        over = [l for l in a["lines"] if _overlap(l["x"], l["x"] + l["w"], b["x0"], b["x1"]) > 0 and l["y"] < b["y0"]]
        if not over:
            return False
        ya = max(l["y"] + l["h"] for l in over)
        for r in whole_rules:
            a0, a1 = max(b["x0"], r["x0"]), min(b["x1"], r["x1"])
            if a0 < a1 and ya - 0.004 <= ruling.y_at(r, (a0 + a1) / 2) <= b["y0"] + 0.004:
                return True
        return False
    for g in sorted(groups, key=lambda g: (round(g["y0"] / 0.03), g["x0"])):
        if g.get("deck_of") is not None:
            continue
        decks = [re.sub(r"\s+", " ", d["text"]).strip() for d in sorted(g["decks"], key=lambda d: d["y0"])]
        body_paras = _body_text(g["lines"])
        if body_paras and body_paras[0][:1].islower() and not body_paras[0].startswith(DROP_CAP):
            body_paras[0] = DROP_CAP + body_paras[0]             # an article's opening capital
        names = [n + "." for n in g.get("bylines", [])]
        decks = _body_text(g.get("side", [])) + decks
        paras = [d if d[-1:] in ".!?" else d + "." for d in decks] + names + body_paras
        title = re.sub(r"\s+", " ", g["text"]).strip()
        if sum(len(p) for p in paras) < 120:
            # A masthead, a section label or a stray scrap: not an article to navigate to.
            scrap = (title.upper() == title or not paras) and len(title.split()) <= 5   # (a label with nothing under it)
            if prev_g is not None and ruled_off(prev_g, g):
                # set apart from the article above by a printed rule: its own small item. Kept (at the top) only if it says
                # something in sentences; a strap and a few words of advert copy ("Medium Talk", Mint 28 Nov) are not read.
                if any(p.rstrip()[-1:] in ".!?" for p in body_paras):
                    header += [title] + paras
            elif articles and not scrap:
                articles[-1]["paras"] += [title] + paras
            elif not articles:
                header += [title] + paras
            continue
        # where each column of the article's text sits on the page, so it can be looked at again
        cols = [[{k: l[k] for k in ("text", "x", "y", "w", "h", "c") if k in l} for l in col] for col in _columns(g["lines"])]
        articles.append({"title": title, "paras": paras, "columns": cols, "front": len(paras) - len(body_paras)})
        prev_g = g
    if len(articles) < min_articles:
        return None
    return {"header": header, "articles": articles}


def drop_chart_titles(groups, body):
    """The title of a chart or table ("Funding holidays") is not the headline of an article. It is followed by a column of
    short labels (company names, years, figures), not by running text. The title and the chart's labels are removed, so
    they are neither read as an article nor glued into the story beside them."""
    out, gone = [], []
    body_h = statistics.median(l["h"] for l in body) if body else 0
    for g in groups:
        if g.get("deck_of") is not None or not body_h or g["h"] > 1.6 * body_h:   # a real headline is set much larger than a chart's title
            out.append(g)
            continue
        x0, x1 = g["x0"] - 0.02, g["x0"] + 0.34
        below = sorted([l for l in body if g["y1"] - 0.002 <= l["y"] <= g["y1"] + 0.09 and x0 <= l["x"] < x1], key=lambda l: l["y"])
        short = [l for l in below if l["w"] < 0.06 or re.fullmatch(r"[\d\s.,%$\u20b9()*-]+", l["text"].strip())]
        if len(below) >= 8 and len(short) >= 0.6 * len(below):
            gone.append((g, max(l["y"] for l in short) + 0.025, x0, x1))
        else:
            out.append(g)
    if not gone:
        return groups, body
    gone_ids = {id(g) for g, *_ in gone}
    out = [g for g in out if g.get("deck_of") is None or id(g.get("deck_of")) not in gone_ids]
    kept = []
    for l in body:
        if any(g["y0"] - 0.004 <= l["y"] <= end and lo <= l["x"] < hi for g, end, lo, hi in gone):
            continue
        kept.append(l)
    return out, kept


def drop_key_numbers(body):
    """A "Key numbers" box: a few large figures ("59%") each with a short caption under it. Those lines are not part of
    the story they sit beside, so the figures, their captions and the box's label are removed."""
    if len(body) < 20:
        return body
    body_h = statistics.median(l["h"] for l in body)
    bigs = [l for l in body if re.fullmatch(r"[\d.,]+\s?%?", l["text"].strip()) and l["h"] >= 1.5 * body_h and l["w"] < 0.12]
    if len(bigs) < 2:
        return body
    gone = set()
    for b in bigs:
        gone.add(id(b))
        cx = b["x"] + b["w"] / 2
        for l in body:
            if id(l) in gone or not (b["y"] < l["y"] <= b["y"] + 0.045):
                continue
            if abs((l["x"] + l["w"] / 2) - cx) < 0.07 and l["w"] < 0.14:
                gone.add(id(l))
    ys = [l["y"] for l in bigs]
    for l in body:                      # the box's label ("KEY NUMBERS", "mint") just above the first figure
        if min(ys) - 0.04 <= l["y"] < min(ys) and abs((l["x"] + l["w"] / 2) - (bigs[0]["x"] + bigs[0]["w"] / 2)) < 0.06 and l["w"] < 0.1:
            gone.add(id(l))
    return [l for l in body if id(l) not in gone]


def continuation(lines, colour_map=None):
    """A page that carries on an article begun elsewhere has no headline, so it cannot be split by headline. It is
    one run of text: read column by column, leaving out the running head and foot, the picture credits and any
    lettering set large (a name on a shirt in a photograph). Returns the same shape as split(), with one article
    marked as continued, or None when the page holds too little text to be a page of an article.
    A tinted sidebar on the page (take_tinted_boxes) is not part of the run: it follows as an item of its own."""
    lines, tinted = take_tinted_boxes([dict(l) for l in lines if l["text"].strip()], colour_map)
    lines = cleaned(lines, colour_map)
    if len(lines) < 25:
        return None
    lines = [l for l in lines if 0.045 <= l["y"] <= 0.965]            # the page's running head and foot
    groups, body, bylines = _find_headlines(lines)
    body = drop_floating_text(body)
    if len(body) < 25:
        return None
    columns = _columns(body)
    widths = sorted(l["w"] for l in body)
    full = widths[int(0.75 * (len(widths) - 1))]
    # A narrow block (a caption, a pull quote) is read after the text, not in the middle of it.
    main = [c for c in columns if statistics.median(l["w"] for l in c) >= 0.75 * full] or columns
    side = [c for c in columns if c not in main]
    paras = _text_from_columns(main) + [p for c in side for p in _join(c)]
    cols = [[{k: l[k] for k in ("text", "x", "y", "w", "h", "c") if k in l} for l in col] for col in main]
    return {"header": [], "articles": [{"title": "Continued", "paras": paras, "columns": cols, "front": 0, "continued": True}]
            + _box_articles(tinted)}


def from_numbers(lines, numbers):
    """Turn the AI's line-number grouping back into text. The words are always ours."""
    def paragraphs(ids):
        out, col = [], []
        for i in ids:
            line = lines[i]
            if col and (abs(line["x"] - col[-1]["x"]) > 0.045 or line["y"] < col[-1]["y"] - 0.02):
                out.append(col)                                    # moved to another column
                col = []
            col.append(line)
        if col:
            out.append(col)
        paras = []
        for c in out:
            joined = _join(c)
            if paras and joined and paras[-1][-1:] not in ".!?:\"”’":
                paras[-1] = paras[-1].rstrip("-") + ("" if paras[-1].endswith("-") else " ") + joined[0]
                joined = joined[1:]
            paras += joined
        return paras
    header = [lines[i]["text"] for i in numbers["header"]]
    articles = [{"title": re.sub(r"\s+", " ", " ".join(lines[i]["text"] for i in a["headline"])).strip(),
                 "paras": paragraphs(a["body"])} for a in numbers["articles"]]
    return {"header": header, "articles": articles}


# ---------------------------------------------------------------- pictures

AGENCIES = {"GETTY IMAGES", "WIKIMEDIA COMMONS", "ISTOCKPHOTO", "ISTOCK", "SHUTTERSTOCK", "ALAMY", "REUTERS",
            "BLOOMBERG", "ANI", "PTI", "AFP", "AP", "HT", "MINT", "HT PHOTO", "PTI PHOTO", "AFP PHOTO",
            "AP PHOTO", "FILE PHOTO", "GETTY", "UNSPLASH", "PEXELS", "PIXABAY", "IANS", "UNI"}


CREDIT = re.compile(r"(?i)\b(?:i?stock\s?photo|shutterstock|getty\s*images|for\s+representational|representational\s+purposes|"
                    r"file\s+photo|photo\s*:|image\s*:|courtesy\b)")


def _blocks(body, tol=0.012, overlap=0.0):
    """Runs of consecutive lines in one column: each starts a little below the last and is aligned with
    it on the left or the centre. Returns lists of lines. overlap: how far (in line heights) a line's box may reach into
    the one above (large type photographed at an angle comes back in boxes taller than its lines)."""
    used, out = set(), []
    for l in sorted(body, key=lambda l: (l["y"], l["x"])):
        if id(l) in used:
            continue
        run = [l]
        used.add(id(l))
        while True:
            last = run[-1]
            nxt = [p for p in body if id(p) not in used and -overlap * last["h"] <= p["y"] - (last["y"] + last["h"]) < 1.2 * last["h"]
                   and p["y"] > last["y"] and p["w"] <= 1.6 * last["w"]      # a much wider line starts something else
                   and (abs(p["x"] - last["x"]) < tol
                                              or abs((p["x"] + p["w"] / 2) - (last["x"] + last["w"] / 2)) < tol)]
            if not nxt:
                break
            p = min(nxt, key=lambda p: p["y"])
            run.append(p)
            used.add(id(p))
        out.append(run)
    return out


def _joined_rules(rules):
    """The detector often finds one printed rule in pieces (broken where a picture or a fold meets it). Pieces at the same
    height with a modest gap between them are taken as one rule."""
    joined = []
    for r in sorted(rules or [], key=lambda r: r["x0"]):
        for j in joined:
            if 0 <= r["x0"] - j["x1"] < 0.3 and abs(r["y0"] - j["y1"]) < 0.012:
                j.update(x1=r["x1"], y1=r["y1"])
                break
        else:
            joined.append(dict(r))
    return joined


def drop_advert_text(body, groups, rules=None):
    """Advertisement copy: short runs of short lines (names, job titles, a date and a venue, a slogan) with no column of
    running text near them and no headline they hang from. An article's text comes in long, even columns; an item list in a
    box ("Quick picks") hangs from the box's own heading in an unbroken column; an advert's text does neither.
    (Mint, 28 Nov 2026, p3: a conference advert's speaker names were read into "Unreasonable hospitality".)"""
    if len(body) < 30:
        return body
    typical = statistics.median(l["w"] for l in body)
    rules = _joined_rules(rules)                  # (so text on either side of a gap in a rule is still ruled off)

    def rule_between(xa, xb, ya, yb):
        for r in rules or []:
            a0, a1 = max(xa, r["x0"] - 0.01), min(xb, r["x1"] + 0.01)
            if a0 < a1 and min(ya, yb) < ruling.y_at(r, (a0 + a1) / 2) < max(ya, yb):
                return True
        return False
    runs = _blocks(body)
    prose = [l for run in runs if len(run) >= 5 for l in run]      # (narrow columns too: a sidebar's briefs are prose)
    if len(prose) < 20:
        return body

    def box(run):
        return (min(l["x"] for l in run), max(l["x"] + l["w"] for l in run), min(l["y"] for l in run), max(l["y"] + l["h"] for l in run))

    def near_prose(run):
        x0, x1, y0, y1 = box(run)
        return any(p["x"] < x1 + 0.03 and p["x"] + p["w"] > x0 - 0.03 and p["y"] < y1 + 0.05 and p["y"] + p["h"] > y0 - 0.05
                   and not rule_between(max(x0, p["x"]), min(x1, p["x"] + p["w"]) + 0.001, p["y"] + p["h"] / 2, (y0 + y1) / 2)
                   for p in prose)

    def hangs_from_headline(run):
        x0, x1, y0, y1 = box(run)
        col = [l for l in body if _overlap(l["x"], l["x"] + l["w"], x0, x1) > 0.4 * min(l["w"], x1 - x0)]
        y = y0
        for _ in range(200):
            heads = [g for g in groups if _overlap(g["x0"] - 0.02, g["x1"] + 0.02, x0, x1) > 0 and 0 <= y - g["y1"] < 0.03]
            if heads:
                return not rule_between(x0, x1, max(g["y1"] for g in heads), y)
            above = [l for l in col if l["y"] + l["h"] <= y + 0.002 and y - (l["y"] + l["h"]) < 0.03 and l["y"] < y - 0.001]
            if not above:
                return False
            nxt = max(above, key=lambda l: l["y"])
            if rule_between(x0, x1, nxt["y"] + nxt["h"], y):
                return False
            y = nxt["y"]
        return False
    def paragraph(run):
        """The run with the lines aligned above and below it (widths may differ: a short last line, a name over a bio)."""
        out = list(run)
        for step in (-1, 1):
            edge = run[0] if step < 0 else run[-1]
            while True:
                # (boxes on a tilted photo overlap a little: the next line need only start lower down)
                nxt = [p for p in body if p not in out and abs(p["x"] - edge["x"]) < 0.01
                       and (p["y"] > edge["y"] and -0.8 * edge["h"] <= p["y"] - (edge["y"] + edge["h"]) < 1.5 * edge["h"] if step > 0
                            else p["y"] < edge["y"] and -0.8 * edge["h"] <= edge["y"] - (p["y"] + p["h"]) < 1.5 * edge["h"])]
                if not nxt:
                    break
                edge = min(nxt, key=lambda p: abs(p["y"] - edge["y"]))
                out.append(edge)
        return sorted(out, key=lambda l: l["y"])

    def sentences(run):
        """Running text, not advert copy: a real sentence (six words or more, three of them in lower case: advert copy is
        names and titles in capitals), a line broken with a hyphen, or a line that starts in the middle of a sentence. On a
        warped photo an article's lines break into short runs, and these signs keep them (Mint 25 Nov: "rity questions
        remain", "a research firm ... and geo-"; Mint 24 Nov: the columnist's bio under his name)."""
        text = " ".join(l["text"] for l in paragraph(run))
        for seg in re.split(r"(?<=[.!?])\s+", text):
            words = seg.split()
            if seg.rstrip("\"\u201d\u2019 ")[-1:] in ".!?" and len(words) >= 6 and sum(w[:1].islower() for w in words) >= 3:
                return True
        for l in run:
            t = l["text"].strip()
            first = (t.split() or [""])[0]
            if t.endswith("-") or (first[:1].islower() and len(t.split()) >= 2      # (one lower-case word alone is a logo: "stirrup")
                                   and first.lower() not in ("by", "at", "and", "of", "for", "in", "on", "with", "&")):
                return True
        return False
    drop = set()
    for run in runs:
        if len(run) <= 4 and max(l["w"] for l in run) <= 1.2 * typical and not near_prose(run) and not hangs_from_headline(run) \
                and not sentences(run):
            drop.update(id(l) for l in run)
    return [l for l in body if id(l) not in drop]


def drop_floating_text(body):
    """Text that is not the article but sits among it: a pull quote (a sentence from the article set
    in a box, centred, in lines of unequal length) and a caption hanging under a picture (a short narrow
    block with a picture above it and open space around it). Both would be read in the wrong place."""
    if len(body) < 30:
        return body
    typical = statistics.median(l["w"] for l in body)
    drop = set()
    for run in _blocks(body, 0.008, overlap=0.3):
        if len(run) >= 3:
            centres = [l["x"] + l["w"] / 2 for l in run]
            lefts = [l["x"] for l in run]
            if max(centres) - min(centres) < 0.008 and max(lefts) - min(lefts) > 0.012 \
                    and max(l["w"] for l in run) <= 0.9 * typical:
                drop.update(id(l) for l in run)                   # a pull quote: centred, ragged both sides
    for run in _blocks(body):
        if not 1 <= len(run) <= 4 or any(id(l) in drop for l in run):
            continue
        narrow = max(l["w"] for l in run) <= 0.7 * typical
        picture = max(l.get("p_above_wide", 0) for l in run) >= 0.12
        top = run[0]
        # how far up the page one has to go to meet text again in this part of the page
        over = [p["y"] + p["h"] for p in body if p not in run and p["y"] + p["h"] <= top["y"]
                and p["x"] < top["x"] + top["w"] and p["x"] + p["w"] > top["x"]]
        space = top["y"] - max(over) if over else 1.0
        open_above = space >= 0.06 or not over
        text = " ".join(l["text"] for l in run)
        # Lines indented beside a drop capital: the text that follows steps back out to the left.
        tail = run[-1]
        if any(0 <= q["y"] - (tail["y"] + tail["h"]) < 1.5 * tail["h"] and q["x"] < top["x"] - 0.02
               and q["x"] + q["w"] > top["x"] for q in body if q not in run):
            continue
        # A picture is text-free space; the detector may not see every picture (white plates, pale
        # drawings), so a wide open space above a narrow block is a caption too.
        # (text that opens mid-sentence, in lower case, carries on from the column before: never a caption)
        if narrow and (picture or space >= 0.08) and open_above and len(text) >= 15 and not text.strip()[:1].islower():
            drop.update(id(l) for l in run)                       # a caption under a picture
    return [l for l in body if id(l) not in drop]


def picture_mask(colour_map, lines):
    """Which cells of the page's coarse colour map are part of a photograph or book cover.
    Returns (W, H, mask) or None.

    Paper is the brightness found under the text. A cell is picture if it is strongly
    coloured, or greyer than paper with no print there to explain it. Small specks are
    discarded, and so is anything joined to the edge of the photo (the desk around the page)."""
    if not colour_map or not lines:
        return None
    W, H = colour_map["w"], colour_map["h"]
    bright = [int(c) for c in colour_map["bright"]]
    colour = [int(c) for c in colour_map["colour"]]
    texty = [False] * (W * H)
    for l in lines:
        for y in range(max(0, int(l["y"] * H)), min(H, int((l["y"] + l["h"]) * H) + 1)):
            for x in range(max(0, int(l["x"] * W)), min(W, int((l["x"] + l["w"]) * W) + 1)):
                texty[y * W + x] = True
    under_text = [bright[i] for i in range(W * H) if texty[i] and colour[i] < 3]
    if len(under_text) < 50:
        return None
    paper = statistics.median(under_text)
    mark = [colour[i] >= 3 or (bright[i] <= paper - 1 and not texty[i]) for i in range(W * H)]
    keep, seen = [False] * (W * H), [False] * (W * H)
    for start in range(W * H):
        if not mark[start] or seen[start]:
            continue
        stack, cells, edge = [start], [], False
        seen[start] = True
        while stack:
            i = stack.pop()
            cells.append(i)
            x, y = i % W, i // W
            edge = edge or x == 0 or y == 0 or x == W - 1 or y == H - 1
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                j = ny * W + nx
                if 0 <= nx < W and 0 <= ny < H and mark[j] and not seen[j]:
                    seen[j] = True
                    stack.append(j)
        if not edge and len(cells) >= 0.06 * W * 0.03 * H:
            for i in cells:
                keep[i] = True
    return W, H, keep


def _share(mask, x0, y0, x1, y1):
    """Fraction of the cells in a box (page fractions) that are picture."""
    W, H, keep = mask
    xs = range(max(0, int(x0 * W)), min(W, max(int(x0 * W) + 1, int(x1 * W + 0.999))))
    ys = range(max(0, int(y0 * H)), min(H, max(int(y0 * H) + 1, int(y1 * H + 0.999))))
    cells = [keep[y * W + x] for y in ys for x in xs]
    return sum(cells) / len(cells) if cells else 0.0


def remove_picture_text(lines, colour_map):
    """Drops what is not the article: words printed inside pictures (book covers, signs,
    microphone flags), picture captions and photo credits. Returns (kept lines, number removed)."""
    mask = picture_mask(colour_map, lines)
    if mask is None:
        return lines, 0
    cell_h = 1.0 / mask[1]
    typical = statistics.median(l["w"] for l in lines)
    for l in lines:
        x0, x1, y0, y1 = l["x"], l["x"] + l["w"], l["y"], l["y"] + l["h"]
        band = max(2 * cell_h, 1.6 * l["h"])
        l["p_above"] = _share(mask, x0, y0 - band, x1, y0 - 0.2 * cell_h)
        l["p_above_wide"] = _share(mask, x0, y0 - max(3.2 * cell_h, 2.4 * l["h"]), x1, y0 - 0.2 * cell_h)
        l["p_below"] = _share(mask, x0, y1 + 0.2 * cell_h, x1, y1 + band)
        l["p_in"] = l["p_above"] >= 0.6 and l["p_below"] >= 0.6
    drop = set()
    body_h = statistics.median(l["h"] for l in lines)
    ordered = sorted(lines, key=lambda l: (l["y"], l["x"]))
    for l in ordered:
        text = l["text"].strip()
        caps = text.upper() == text and any(c.isalpha() for c in text)
        if l["p_in"]:
            drop.add(id(l))                                           # printed inside a picture
        elif text.upper().strip(" .:") in AGENCIES or (len(text) <= 70 and CREDIT.search(text)):
            drop.add(id(l))                                           # a photo credit
        elif caps and len(text) <= 30 and len(text.split()) <= 4 and max(l["p_above"], l["p_below"]) >= 0.3:
            drop.add(id(l))                                           # a credit beside a picture
        elif len(text) <= 6 and sum(c.isalpha() for c in text) < 3 and max(l["p_above"], l["p_below"]) >= 0.6:
            drop.add(id(l))                                           # a stray mark at a picture's edge
        elif len(text) <= 20 and l.get("c", 1) < 0.9 and max(l["p_above"], l["p_below"]) >= 0.5:
            drop.add(id(l))                                           # a half-read scrap beside a picture
    # A box can be tall without its type being big: two lines of a caption read as one, or a line on a tilted photo.
    # The width of a letter shows the real size of the type, whatever the box's height. Two caption lines under a wide
    # photo were read as one tall "line", kept as a headline, and split a story in two (Mint, 25 Nov 2026, p12).
    letter = lambda p: p["w"] / max(1, len(p["text"].strip()))
    letters = [letter(p) for p in lines if len(p["text"].strip()) >= 25]
    body_letter = statistics.median(letters) if letters else 0

    def stacked_small(p):
        return body_letter and len(p["text"].strip()) >= 40 and letter(p) <= 1.35 * body_letter

    for l in ordered:
        wide = l["w"] > 1.3 * typical
        if (l["w"] > 1.8 * typical and len(l["text"]) >= 30 and l["h"] <= 1.3 * body_h and id(l) not in drop):
            drop.add(id(l))                           # a caption running under a wide picture
            continue
        cue = bool(re.match(r"\((?:above|below|left|right|top|bottom|centre|center|from left|clockwise|l-r)\b", l["text"].strip(), re.I))
        under = l["p_above"] >= 0.45 or (wide and l["p_above"] >= 0.25) or (l["p_above_wide"] >= 0.3 and l["p_below"] < 0.2)
        if id(l) in drop or l["p_below"] >= 0.5 or not (under or cue):
            continue
        if not cue and l["h"] > 2.2 * statistics.median(p["h"] for p in lines) and not stacked_small(l):
            continue                                  # big type under a picture is a headline
        # The line sits directly under a picture. It is a caption if it is wider than a
        # column, or if it is a short block (up to three lines) with a gap after it.
        run = [l]
        while True:
            last = run[-1]
            nxt = [p for p in ordered if id(p) not in drop and p["y"] > last["y"]
                   and -0.8 * last["h"] <= p["y"] - (last["y"] + last["h"]) < 0.6 * last["h"]
                   and abs(p["x"] - last["x"]) < 0.02]
            if not nxt or len(run) > 3:
                break
            run.append(min(nxt, key=lambda p: p["y"]))
        if wide or cue or len(run) <= 3:
            for p in run[:3]:
                if p is l or len(run) <= 3 or p["w"] > 1.3 * typical:
                    drop.add(id(p))
    kept = [l for l in lines if id(l) not in drop]
    return kept, len(lines) - len(kept)
