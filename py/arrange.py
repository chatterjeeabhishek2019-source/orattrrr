# -*- coding: utf-8 -*-
"""Gemini arranges a photographed page; Google Vision's words are the only words ever read.

The same design as the Mac's "Tidy split" (server.refine_articles -> brain.segment -> layout.from_numbers): the AI is
shown the photo and the page's numbered lines, and answers with line numbers only. It also reads, on its own, every
money amount on the page, for a second look at the figures Google read:
  - Google and Gemini agree on the digits: the amount is read, with the currency sign Gemini saw if Google lost it
    ("464 pages, 899" -> "₹899"; Google drops or misreads the rupee sign of Indian print).
  - They disagree, or Gemini did not see an amount Google marked as money: Google's figure is marked "₹?" (amount
    unclear), so its article is held back, as on the Mac. Gemini's own figure is never put in the text.

Runs the same way in the browser and, for testing, on the Mac: `ask(body)` sends the request and returns Google's
reply. Without a Gemini key the Mac's rules split the page as before.
"""
import base64
import json
import re

# Tried in turn: a model may be busy for free users ("high demand"), slow, or retired. 3.5 Flash answered a page in
# about 25 s on 29 Nov 2026, when "gemini-flash-latest" was overloaded and 2.5 Flash closed to new users.
MODELS = ("gemini-3.5-flash", "gemini-flash-lite-latest", "gemini-flash-latest")   # Lite has its own free quota and is fast
MODEL = MODELS[0]
# Re-reading a column of a photo (proofreading) is plain copying: Flash-Lite does it well, in about 3 s, from its own
# free allowance, which keeps 3.5 Flash's (20 requests a day on 29 Nov 2026) for sorting pages, where judgement counts.
COPYING = ("gemini-flash-lite-latest", "gemini-3.5-flash", "gemini-flash-latest")

# Translating (15 Dec 2026). Google's free allowance is counted for each model (20 requests a day for most), and on a busy
# evening some models refuse everything while others answer in seconds, so there are several; worker.js goes to whichever
# is free, the better ones first. The short reading of the whole piece goes to the Lite ones, which have a larger allowance.
TRANSLATING = ("gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.6-flash", "gemini-3.7-flash",
               "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-flash-latest", "gemini-flash-lite-latest")
BRIEFING = ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash", "gemini-flash-lite-latest")


def model_order(models, spent, now, rest=900):
    """The models to try, in order: any whose free quota ran out in the last `rest` seconds left out (all of them, if
    every one has)."""
    return [m for m in models if now - spent.get(m, -1e9) > rest] or list(models)
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"

SYSTEM = """You sort the text lines of one photographed newspaper or magazine page into articles. The photo is attached. The lines were recognised from it by another program. Each line has a number "i", its text "t", its position on the page "x" and "y" (0 to 1 from the top-left corner), its width "w" and its type size "s" relative to normal body text (1.0).

Return one JSON object:
  "header": line numbers of the page's running head: section name, date line, edition, page number (these are not read aloud)
  "skip": line numbers that must not be read aloud: masthead or the newspaper's name, page numbers, advertisements, pull quotes that repeat the article's text, photo captions and photo credits, labels on pictures, numbers inside charts and tables, logos
  "articles": [{"headline": [line numbers of the headline, in order], "body": [line numbers of the article's text, in the order a person would read them], "kind": "article", "box", "highlights" or "quote" (see below), "with": for a box, the position in this list (0 = the first) of the article it goes with, else -1}]
  "amounts": every amount of money printed on the page, read from the photo yourself: [{"i": the line number it is on, "text": the amount exactly as printed, with its currency sign, e.g. "₹1,199" or "$6.39" or "Rs 450"}]

Rules:
- Use every line number exactly once across header, skip and the articles.
- "headline" holds only the headline itself: the lines in the article's largest type, usually one to three lines. The standfirst (a sentence or two in medium-size type under or beside the headline) and the byline are NOT headline: put them at the start of "body".
- Body text runs down one column, then continues at the top of the next column of the same article.
- A second story under its own headline is its own article.
- A box or panel of several short items under one label (for example "NEW ON SHELVES", "QUICK PICKS", "IN BRIEF") is ONE article: the label is its headline and all the items, in order, are its body. Do not make an article of each item.
- A box that goes with one article (a data or "key numbers" box, a table, a highlights list, a short side piece or note, a quotation set apart that is NOT repeated in the article's text), usually on a tint, in a frame, or in another typeface or colour: its own entry right after that article, with "kind" "box" ("highlights" for a list of key points, "quote" for such a quotation) and "with" the position of that article. Its label, if any, is its headline. Everything else has "kind" "article" and "with" -1.
- Do not rewrite or merge lines; return numbers only, except in "amounts"."""

_INTS = {"type": "ARRAY", "items": {"type": "INTEGER"}}
SCHEMA = {"type": "OBJECT", "properties": {
    "header": _INTS, "skip": _INTS,
    "articles": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {"headline": _INTS, "body": _INTS,
                                                                              "kind": {"type": "STRING", "enum": ["article", "box", "highlights", "quote"]},
                                                                              "with": {"type": "INTEGER"}},
                                             "required": ["headline", "body", "kind", "with"]}},
    "amounts": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {"i": {"type": "INTEGER"}, "text": {"type": "STRING"}},
                                            "required": ["i", "text"]}}},
    "required": ["header", "skip", "articles", "amounts"]}


# ---------------------------------------------------------------- boxes that go with an article (13 Dec 2026 d)
BOX_MARK = "\u2063box\u2063"                      # as books.BOX_MARK: books.finish_boxes() names the box and its heading


def _kind(k):
    return k if k in ("box", "highlights", "quote") else "article"


def _same_words(a, b):
    n = lambda t: re.sub(r"\W+", "", str(t or "")).lower()   # noqa: E731
    return bool(n(a)) and (n(a) == n(b) or (len(n(a)) > 12 and (n(b).startswith(n(a)) or n(a).startswith(n(b)))))


def with_boxes(articles, belongs):
    """Each box put right after the article it goes with (belongs(box, article)), or, if that is not named, after the
    article before it. A box with no article before it is read as an article of its own."""
    out, placed = [], set()
    for a in articles:
        if a.get("kind", "article") != "article":
            continue
        out.append(a)
        for b in articles:
            if id(b) not in placed and b.get("kind", "article") != "article" and belongs(b, a):
                out.append(dict(b, box=True))
                placed.add(id(b))
    for k, b in enumerate(articles):              # a box whose article was not named: after the article before it
        if id(b) in placed or b.get("kind", "article") == "article":
            continue
        before = next((m for m in reversed(articles[:k]) if m.get("kind", "article") == "article"), None)
        if before is None:
            out.insert(0, dict(b, kind="article"))
            continue
        at = out.index(before) + 1
        while at < len(out) and out[at].get("box"):
            at += 1
        out.insert(at, dict(b, box=True))
    return out


class ArrangeError(Exception):
    pass


def payload(lines):
    hs = sorted(l["h"] for l in lines)
    body_h = hs[len(hs) // 2] if hs else 1.0
    return [{"i": i, "t": l["text"], "x": round(l["x"], 3), "y": round(l["y"], 3), "w": round(l["w"], 3),
             "s": round(l["h"] / body_h, 2)} for i, l in enumerate(lines)]


def request_body(jpeg_b64, lines):
    return {"systemInstruction": {"parts": [{"text": SYSTEM}]},
            "contents": [{"role": "user", "parts": [{"inlineData": {"mimeType": "image/jpeg", "data": jpeg_b64}},
                                                    {"text": json.dumps(payload(lines), ensure_ascii=False)}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "responseSchema": SCHEMA,
                                 "thinkingConfig": {"thinkingLevel": "low"}}}


def parse(reply, n):
    """Google's reply -> {"header", "skip", "articles": [{"headline", "body"}], "amounts"}, every number checked."""
    try:
        text = "".join(p.get("text", "") for p in reply["candidates"][0]["content"]["parts"])
        data = json.loads(text[text.find("{"): text.rfind("}") + 1])
    except (KeyError, IndexError, TypeError, ValueError):
        raise ArrangeError("Gemini gave no usable arrangement of the page.")
    seen = set()

    def clean(numbers):
        out = []
        for i in numbers or []:
            if isinstance(i, int) and 0 <= i < n and i not in seen:
                seen.add(i)
                out.append(i)
        return out
    header, skip = clean(data.get("header")), clean(data.get("skip"))
    articles = []
    for item in data.get("articles") or []:
        if isinstance(item, dict):
            head, body = clean(item.get("headline")), clean(item.get("body"))
            if body:
                articles.append({"headline": head, "body": body, "kind": _kind(item.get("kind")),
                                 "with": item.get("with") if isinstance(item.get("with"), int) else -1, "at": len(articles)})
    if not articles or len(seen) < 0.85 * n:
        raise ArrangeError("Gemini's arrangement left out too much of the page.")
    left = [i for i in range(n) if i not in seen]          # anything not placed is read with the page's head, never lost
    amounts = [(a["i"], str(a["text"])) for a in data.get("amounts") or []
               if isinstance(a, dict) and isinstance(a.get("i"), int) and 0 <= a["i"] < n and a.get("text")]
    return {"header": header, "skip": skip, "articles": articles, "amounts": amounts, "left": left}


# ---------------------------------------------------------------- the second look at amounts
_SIGN = r"(?:₹\??|Rs\.?\s?|INR\s?|\$|US\$|£|€)"
_MONEY = re.compile(r"(?<![\w.,])(" + _SIGN + r")?\s?(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
                    r"(?=(\s?(?:crore|lakh|cr\b|bn\b|billion|million|trillion))?)", re.I)


def _digits(s):
    return re.sub(r"[^\d.]", "", s).rstrip(".")


def _sign_of(s):
    s = s.strip()
    if s.startswith("₹") or re.match(r"(?i)(rs|inr)\b", s):
        return "₹"
    for c in ("$", "£", "€"):
        if c in s[:3]:
            return c
    return ""


def _misread(ours, theirs):
    """Could Google's figure be Gemini's amount misread? The rupee sign read as a digit adds one in front
    ("₹699" -> "1699"); otherwise one character differs, is missing or is extra. Plain numbers like "240 pages"
    beside an amount are left alone."""
    a, b = ours.replace(",", ""), theirs.replace(",", "")
    if len(a) < 3 or a == b:
        return False
    if len(a) == len(b) + 1 and a.endswith(b):
        return True
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    short, long_ = sorted((a, b), key=len)
    return len(long_) - len(short) == 1 and any(long_[:k] + long_[k + 1:] == short for k in range(len(long_)))


def _judge(m, seen, left, count):
    """One figure Google read: as it stands, with the sign Gemini saw, or marked unclear ("₹?")."""
    sign, num, unit = m.group(1) or "", m.group(2), m.group(3) or ""
    if seen is None:
        # Google read money here, or Gemini saw an amount on this line that matched nothing Google read, about as
        # long as this figure ("₹4,550" read by Google as "14,550"): the figure is not trusted.
        if sign or unit or any(_misread(_digits(num), k) for k in left):
            count["held"] += 1
            return "\u20b9?" + num
        return m.group(0)                              # a plain number (pages, years): not an amount
    gs, ts = ("?" if sign.startswith("\u20b9?") else _sign_of(sign)), seen[1]
    if gs == "?" or not gs:
        if ts:
            count["restored"] += 1                     # same digits; the sign as Gemini saw it
            return ts + num
        count["held" if gs == "?" else "confirmed"] += 1
        return m.group(0)
    if ts and ts != gs:
        count["held"] += 1                             # same digits, a different currency
        return "\u20b9?" + num
    count["confirmed"] += 1
    return m.group(0)


def check_amounts(lines, amounts):
    """Changes the lines' text in place. Returns (confirmed, restored, held). Gemini may put an amount on the line next
    to the right one, so its amounts on the line itself are tried first, then those on the lines just above and below."""
    theirs = {}
    for i, text in amounts:
        d = _digits(text)
        if d:
            theirs.setdefault(i, []).append([d, _sign_of(text), False])     # digits, sign, used
    count = {"confirmed": 0, "restored": 0, "held": 0}

    def find(i, d):
        for j in (i, i - 1, i + 1):
            for item in theirs.get(j, []):
                if not item[2] and item[0] == d:
                    item[2] = True
                    return item
        return None

    for i, line in enumerate(lines):
        found = list(_MONEY.finditer(line["text"]))
        seen = [find(i, _digits(m.group(2))) for m in found]           # first every figure Gemini agrees with
        left = [it[0] for it in theirs.get(i, []) if not it[2]]
        out, at = [], 0
        for m, agreed in zip(found, seen):
            out.append(line["text"][at:m.start()])
            out.append(_judge(m, agreed, left, count))
            at = m.end()
        line["text"] = "".join(out) + line["text"][at:]
    return count["confirmed"], count["restored"], count["held"]


# ---------------------------------------------------------------- the page, arranged
def _columns_of(lines, ids):
    cols, col = [], []
    for i in ids:
        line = lines[i]
        if col and (abs(line["x"] - col[-1]["x"]) > 0.045 or line["y"] < col[-1]["y"] - 0.02):
            cols.append(col)
            col = []
        col.append({k: line[k] for k in ("text", "x", "y", "w", "h", "c") if k in line})
    if col:
        cols.append(col)
    return cols


def arrange(lines, numbers, layout):
    """The page in layout.split's shape, from Gemini's line numbers. `lines` are layout.cleaned lines."""
    # The running head (newspaper name, date line, page number, section label) is not read aloud (9 Dec 2026, the
    # user's request). Lines Gemini left unplaced are still read, so no words are lost.
    numbers["articles"] = with_boxes(numbers["articles"], lambda a, b: b["at"] == a.get("with"))
    found = layout.from_numbers(lines, {"header": numbers["left"],
                                        "articles": [{"headline": a["headline"], "body": a["body"]} for a in numbers["articles"]]})
    for art, a in zip(found["articles"], numbers["articles"]):
        art["columns"] = _columns_of(lines, a["body"])
        art["front"] = 0
        if a.get("box"):
            art["title"] = BOX_MARK + a["kind"] + BOX_MARK + (art["title"] or "")
        elif not art["title"]:
            art["title"] = (art["paras"][0][:60] + "…") if art["paras"] else "Article"
    return found


def photo_for_gemini(img, side=2048):
    """The upright photo, small enough to keep the request light (Gemini looks at it, it does not read words from it)."""
    import io
    from PIL import Image
    small = img.copy()
    if max(small.size) > side:
        small.thumbnail((side, side), Image.LANCZOS)
    buf = io.BytesIO()
    small.convert("RGB").save(buf, "JPEG", quality=85)
    return buf.getvalue()


def arranged_split(lines, colour_map, jpeg_b64, ask, layout):
    """layout.split's result made from Gemini's arrangement, plus what the amount check did.
    Raises ArrangeError when Gemini's answer cannot be used (the caller then uses the Mac's rules)."""
    clean = layout.cleaned(lines, colour_map)
    if len(clean) < 3:
        raise ArrangeError("Too little text on the page to arrange.")
    numbers = parse(ask(request_body(jpeg_b64, clean)), len(clean))
    checked = check_amounts(clean, numbers["amounts"])
    found = arrange(clean, numbers, layout)
    found["checked"] = {"confirmed": checked[0], "restored": checked[1], "held": checked[2],
                        "skipped": len(numbers["skip"]), "gemini_amounts": len(numbers["amounts"])}
    return found


# ================================================================ Gemini reads the page (8 Dec 2026)
# The user's finding: Gemini, given one photo of a whole page, reproduces it almost perfectly, while Google Vision's
# letter-by-letter reading (sorted by Gemini above) gave many misreadings. So, with a Gemini key, Gemini now READS the
# page from the full-size photo, and Google's reading only CHECKS it: an amount is kept only when Google read the same
# digits; a reading that shares too few words with Google's is not trusted (Gemini may have made text up), and the
# page falls back to the arrangement above. The strongest model goes first; when it is busy (503) or its free quota is
# spent (429) the next is tried. Each answer is kept, so the same photo always reads the same way. Flash-Lite is not a
# reader. Pro has no free allowance (limit 0 on the user's key, 8 Dec 2026). 3.5 Flash read the dense Mint TASTE page
# (three articles, recipe box) word-perfect in 83 s with high thinking and the full-size photo.
# 20 Dec 2026 (c): the three strongest readers first, then three more, so a busy evening no longer hands the page to
# Google's reading after three refusals. In the browser the worker asks them (worker.js readPage), moving on whenever
# one is busy or slow, and coming back to one whose busy spell has passed.
READERS = ("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-flash-latest",
           "gemini-flash-lite-latest")               # 22 Dec 2026: the light one last; it read a test page 99.6% the same
READ_TIMEOUT = 240000                              # a whole page with high thinking takes a minute or two
READ_HEDGE = 25                                    # seconds without an answer before a second model is asked as well
READ_LIMIT = 330                                   # seconds at most for one page, all models together

READ_SYSTEM = """You are the eyes of a reading tool for a listener in India with poor eyesight. The photo shows one printed newspaper or magazine page (sometimes two facing pages). Transcribe every article on it so that it can be read aloud.

Return one JSON object:
  "header": the page's running head and furniture, as short strings: the masthead or newspaper's name, the date line, edition, page number and section label at the top or foot of the page. These are NOT read aloud and must not appear in any article. May be empty
  "articles": [{"headline": the headline as printed, on one line, "paras": [the article's paragraphs in reading order], "kind": "article", "box", "highlights" or "quote" (see below), "with": for a box, the headline of the article it goes with, else ""}]

Copying rules (most important):
- Copy the words exactly as printed: the same spelling, names, numbers, dates, currency signs (₹, $, Rs) and punctuation. Do not correct, modernise, translate, summarise, shorten or add anything.
- Each printed paragraph is one string. Join a word broken by a hyphen at the end of a line ("hospi-" + "tality" -> "hospitality"); keep real hyphens ("well-known").
- If a word cannot be made out, write [?] in its place. Never guess a figure: an amount or number you cannot read clearly is [?].
- If text runs off the edge of the photo or is hidden, end that paragraph with [cut off].
- Hindi or other scripts: copy them in their own script.

What to include:
- Every article, in the order a reader would take them (top to bottom, left to right). A second story under its own headline is its own article.
- The standfirst (the sentence or two under the headline) and the byline are the first paragraphs of the article's "paras".
- Body text runs down one column, then continues at the top of the next column of the same article.
- A box or panel of several short items under one label (for example "NEW ON SHELVES", "IN BRIEF", a recipe's ingredients and method) is ONE article: the label is its headline, its items are its paragraphs, in order.
- A box that goes with one article (a data or "key numbers" box, a table, a highlights list, a short side piece or note, a quotation set apart that is NOT repeated in the article's text), usually on a tint, in a frame, or in another typeface or colour: its own entry right after that article, each row or item one paragraph, with "kind" "box" ("highlights" for a list of key points, "quote" for such a quotation) and "with" that article's headline. Its label, if any (e.g. "IN NUMBERS"), is its headline; otherwise the headline is "". Every other entry has "kind" "article" and "with" "".

What to leave out of the articles (put the first four in "header"): the masthead and newspaper's name, the date line, page numbers, section labels at the top or foot of the page, advertisements, photo captions and photo credits, pull quotes (large-type quotations that repeat the article's own words), labels on pictures, colour bars and printer's marks."""

READ_SCHEMA = {"type": "OBJECT", "properties": {
    "header": {"type": "ARRAY", "items": {"type": "STRING"}},
    "articles": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "headline": {"type": "STRING"}, "paras": {"type": "ARRAY", "items": {"type": "STRING"}},
        "kind": {"type": "STRING", "enum": ["article", "box", "highlights", "quote"]}, "with": {"type": "STRING"}},
        "required": ["headline", "paras", "kind", "with"]}}},
    "required": ["header", "articles"]}


TILE_W, TILE_H = 800, 1050                          # about this much of the photo per close-up
MAX_TILES = 16
OVERLAP_X, OVERLAP_Y = 0.06, 0.04                  # of the page, on each side of a close-up


def page_parts(img):
    """The request's pictures: the whole page (for the layout) and a grid of overlapping close-ups cut from the
    full-size photo (for the words). One whole-page picture alone is shrunk by Gemini to about 1,100 image tokens, too
    few for body type: on 8 Dec 2026 3.5 Flash then wrote "quit Ledbury" for "quit Noma" and reworded sentences. With
    the close-ups, the same model read the same page word-perfect."""
    import io

    def jpeg(im, q):
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "JPEG", quality=q)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    W, H = img.size
    cols, rows = max(1, round(W / float(TILE_W))), max(1, round(H / float(TILE_H)))
    while cols * rows > MAX_TILES:
        if W / cols < H / rows:
            rows -= 1
        else:
            cols -= 1
    whole = img.copy()
    whole.thumbnail((2048, 2048))
    parts = [{"text": "Picture 1 is the whole page. Use it for the layout: which articles there are, their columns, and the order to read them."},
             {"inlineData": {"mimeType": "image/jpeg", "data": jpeg(whole, 85)}}]
    if cols * rows > 1:
        n = 2
        for r in range(rows):
            for c in range(cols):
                box = (int(max(0.0, c / cols - OVERLAP_X) * W), int(max(0.0, r / rows - OVERLAP_Y) * H),
                       int(min(1.0, (c + 1.0) / cols + OVERLAP_X) * W), int(min(1.0, (r + 1.0) / rows + OVERLAP_Y) * H))
                parts.append({"text": "Picture %d: close-up of row %d of %d, column %d of %d of the page (it overlaps its neighbours)." % (n, r + 1, rows, c + 1, cols)})
                parts.append({"inlineData": {"mimeType": "image/jpeg", "data": jpeg(img.crop(box), 90)}})
                n += 1
        parts.append({"text": "Transcribe this page. Read every word from the close-ups, where the print is sharp. Text in the overlaps appears in two close-ups: write it once."})
    else:
        parts.append({"text": "Transcribe this page."})
    return parts


# 22 Dec 2026: low thinking. On a saved newspaper article it gave the same words as high (99.85% like the kept reading,
# both), in 17 s instead of 30 s: the close-ups are what make the words right, not the thinking.
def read_request(parts, thinking="low"):
    """The request that asks Gemini to read the whole page (parts: page_parts)."""
    return {"systemInstruction": {"parts": [{"text": READ_SYSTEM}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "responseSchema": READ_SCHEMA,
                                 "mediaResolution": "MEDIA_RESOLUTION_HIGH", "thinkingConfig": {"thinkingLevel": thinking}}}


def parse_reading(reply):
    """Gemini's reply -> {"header": [...], "articles": [{"headline", "paras"}]}. Raises ArrangeError when unusable."""
    try:
        cand = reply["candidates"][0]
        text = "".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought"))
        data = json.loads(text[text.find("{"): text.rfind("}") + 1])
    except (KeyError, IndexError, TypeError, ValueError):
        why = ""
        try:
            why = reply["candidates"][0].get("finishReason") or ""
        except Exception:
            pass
        raise ArrangeError("Gemini gave no usable reading of the page%s" % (" (%s)" % why if why else ""))
    clean = lambda s: re.sub(r"\s+", " ", str(s or "")).strip()
    articles = []
    for a in data.get("articles") or []:
        if not isinstance(a, dict):
            continue
        paras = [clean(p) for p in a.get("paras") or [] if clean(p)]
        if paras:
            articles.append({"headline": clean(a.get("headline")), "paras": paras, "kind": _kind(a.get("kind")), "with": clean(a.get("with"))})
    if not articles:
        raise ArrangeError("Gemini found no articles on the page")
    return {"header": [clean(h) for h in data.get("header") or [] if clean(h)], "articles": articles}


def ascii_digits(text):
    """Figures in other scripts (Hindi's १२, Bengali's ১২) as 12, so that two readings of them can be compared."""
    import unicodedata
    return "".join(str(unicodedata.decimal(ch)) if ord(ch) > 127 and unicodedata.decimal(ch, None) is not None else ch for ch in text)


def _tokens(text):
    return re.findall(r"[a-z]{3,}", text.lower().replace("’", "'"))


def support(reading, vision_text):
    """Share of Gemini's words (3+ letters) that Google also read somewhere on the page. Google reads more (adverts,
    captions), so this only measures whether Gemini made words up, never whether it left some out."""
    ours = set(_tokens(vision_text))
    words = [w for a in reading["articles"] for t in [a["headline"]] + a["paras"] for w in _tokens(t)]
    return (sum(1 for w in words if w in ours) / len(words)) if words else 0.0


MIN_SUPPORT = 0.6
MAX_UNSEEN = 0.002     # more of Gemini's words than this unseen by Google: not trusted (good tiled readings had 0-1 of
                       # 1,500-2,550; untiled readings had 4 ("Ledbury", listed) and 7 (sentences reworded, refused))
_DIGITISH = str.maketrans({"l": "1", "I": "1", "|": "1", "O": "0", "o": "0", "S": "5"})


class Seen:
    """Every word Google read on the page, so that each word Gemini wrote can be looked up. A word Google split across
    two lines ("accumu-" / "late") counts, though Google's lines of different columns are interleaved."""
    def __init__(self, lines):
        raw = ascii_digits(" ".join(l["text"] for l in lines))
        joined = re.sub(r"(\w)-\s+(\w)", r"\1\2", raw)
        self.vocab = set(w.lower() for w in re.findall(r"[A-Za-z0-9]+", raw + " " + joined))
        self.vocab |= set(w.translate(_DIGITISH) for w in re.findall(r"[A-Za-z0-9|]+", raw) if re.search(r"\d", w) or len(w) <= 3)
        self.squash = re.sub(r"[^a-z0-9]", "", raw.lower())
        # the last word of each line (its hyphen may be faint or lost) and the first word of each line
        self.heads, self.tails = set(), set()
        for l in lines:
            ws = re.findall(r"[A-Za-z0-9]+", l["text"])
            if ws:
                self.heads.add(ws[-1].lower())
                self.tails.add(ws[0].lower())

    def __contains__(self, word):
        w = word.lower()
        if w in self.vocab or w in self.squash:
            return True
        if any(w[:k] in self.heads and w[k:] in self.tails for k in range(2, len(w) - 1)):
            return True
        # a word broken at a line's end whose other half Google missed, or whose line the photo's edge cut short:
        # Google read a clear piece of it (4 letters or more) at the end of a line ("jour-") or the start of one ("mpted")
        return any(w.startswith(h) for h in self.heads if len(h) >= 4 and len(h) < len(w)) or \
            any(w.endswith(t) for t in self.tails if len(t) >= 4 and len(t) < len(w))


def unseen(reading, seen):
    """[(word, a few words around it)] for each word of Gemini's that Google did not read anywhere on the page.
    Social-media handles are left out (they are not read aloud)."""
    out = []
    for a in reading["articles"]:
        for t in [a["headline"]] + a["paras"]:
            t = re.sub(r"\(?@[A-Za-z0-9_.]+\)?", "", t)
            for m in re.finditer(r"[A-Za-z0-9]+", t):
                w = m.group(0)
                if (len(w) >= 3 or w.isdigit()) and w not in seen:
                    before, after = t[:m.start()], t[m.end():]
                    glued_left = re.search(r"\S*$", before).group(0)
                    glued_right = re.match(r"\S*", after).group(0)
                    left = before[:len(before) - len(glued_left)].split()[-3:]
                    right = after[len(glued_right):].split()[:3]
                    out.append((w, " ".join(left + [glued_left + w + glued_right] + right)))
    return out


# The figures the check looks at: a currency sign before digits, or digits before a money word.
_CHECKED = re.compile(r"(₹|Rs\.?\s?|INR\s?|US\$|\$|£|€)\s?(\d[\d,]*(?:\.\d+)?)|(?<![\d.,])(\d[\d,]*(?:\.\d+)?)"
                      r"(?=\s?(?:lakhs?|crores?|cr\b|million|billion|trillion|bn\b))", re.I)


def check_figures(reading, seen):
    """Every amount Gemini read is kept only when Google read the same digits somewhere on the page (Google often turns
    the rupee sign into a digit in front, "₹699" -> "7699", so that is allowed for); otherwise it is marked "₹?" and read
    aloud as "amount unclear". Any other number Google did not see is said as "number unclear". [?] and [cut off] are
    said as "word unclear" and "the rest is cut off". Changes `reading` in place; returns (confirmed, held)."""
    digits_seen = set(re.sub(r"[^\d.]", "", w) for w in seen.vocab if re.search(r"\d", w))
    count = {"confirmed": 0, "held": 0}

    def known(d):
        d = ascii_digits(d).replace(",", "")
        return d in digits_seen or d.replace(".", "") in digits_seen or any(
            len(s) == len(d) + 1 and s.endswith(d) for s in digits_seen)

    def judge(m):
        sign, digits = (m.group(1) or "").strip(), m.group(2) or m.group(3)
        if all(known(part) for part in re.findall(r"\d+", digits)):
            count["confirmed"] += 1
            return m.group(0)
        count["held"] += 1
        if not sign:
            return "(amount unclear)"
        return ("\u20b9?" if sign.upper().rstrip(". ") in ("₹", "RS", "INR") else sign + "?") + digits

    def other_numbers(t):
        def one(m):
            if all(known(part) for part in re.findall(r"\d+", m.group(0))):
                return m.group(0)
            count["held"] += 1
            return "(number unclear)"
        # numbers not already judged as amounts (no ₹? before them, not inside a word)
        return re.sub(r"(?<![\w?.,])\d[\d,]*(?:\.\d+)?(?![\w])", one, t)

    def fix(t):
        t = _CHECKED.sub(judge, t)
        t = other_numbers(t)
        t = t.replace("[cut off]", "(the rest is cut off in the photo)")
        return re.sub(r"\[\?\]", "(word unclear)", t)
    for a in reading["articles"]:
        a["headline"] = fix(a["headline"])
        a["paras"] = [fix(p) for p in a["paras"]]
    return count["confirmed"], count["held"]


def read_split(reading, lines):
    """layout.split's shape from Gemini's own reading of the page, after Google's check (lines: all of Google's lines).
    Raises ArrangeError when the reading is not supported by Google's (the caller then arranges Google's lines)."""
    vision_text = " ".join(l["text"] for l in lines)
    s = support(reading, vision_text)
    if s < MIN_SUPPORT:
        raise ArrangeError("Gemini's reading matched Google's for only %d%% of its words" % round(s * 100))
    seen = Seen(lines)
    doubts = unseen(reading, seen)
    words = sum(len(re.findall(r"[A-Za-z0-9]+", t)) for a in reading["articles"] for t in [a["headline"]] + a["paras"])
    if words and len(doubts) > max(3, MAX_UNSEEN * words):
        raise ArrangeError("%d of Gemini's words were not on the page as Google read it" % len(doubts))
    confirmed, held = check_figures(reading, seen)
    ordered = with_boxes(reading["articles"], lambda a, b: _same_words(a.get("with"), b["headline"]))
    arts = [{"title": (BOX_MARK + a["kind"] + BOX_MARK + a["headline"]) if a.get("box") else
             a["headline"] or ((a["paras"][0][:60] + "…") if a["paras"] else "Article"), "paras": a["paras"],
             "columns": [], "front": 0} for a in ordered]
    cut = sum(1 for a in reading["articles"] for p in a["paras"] if p.endswith("(the rest is cut off in the photo)"))
    words_only = [d for d in doubts if not d[0].isdigit()]
    return {"header": [], "articles": arts,                     # the running head is not read aloud (9 Dec 2026)
            "checked": {"support": round(s, 3), "confirmed": confirmed, "held": held, "cut": cut, "doubts": words_only}}
