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
import json
import re

# Tried in turn: a model may be busy for free users ("high demand"), slow, or retired. 3.5 Flash answered a page in
# about 25 s on 29 Nov 2026, when "gemini-flash-latest" was overloaded and 2.5 Flash closed to new users.
MODELS = ("gemini-3.5-flash", "gemini-flash-lite-latest", "gemini-flash-latest")   # Lite has its own free quota and is fast
MODEL = MODELS[0]
# Re-reading a column of a photo (proofreading) is plain copying: Flash-Lite does it well, in about 3 s, from its own
# free allowance, which keeps 3.5 Flash's (20 requests a day on 29 Nov 2026) for sorting pages, where judgement counts.
COPYING = ("gemini-flash-lite-latest", "gemini-3.5-flash", "gemini-flash-latest")


def model_order(models, spent, now, rest=900):
    """The models to try, in order: any whose free quota ran out in the last `rest` seconds left out (all of them, if
    every one has)."""
    return [m for m in models if now - spent.get(m, -1e9) > rest] or list(models)
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"

SYSTEM = """You sort the text lines of one photographed newspaper or magazine page into articles. The photo is attached. The lines were recognised from it by another program. Each line has a number "i", its text "t", its position on the page "x" and "y" (0 to 1 from the top-left corner), its width "w" and its type size "s" relative to normal body text (1.0).

Return one JSON object:
  "header": line numbers of the page's running head worth hearing once (section name, date), in reading order
  "skip": line numbers that must not be read aloud: masthead, page numbers, advertisements, pull quotes that repeat the article's text, photo captions and photo credits, labels on pictures, numbers inside charts and tables, logos
  "articles": [{"headline": [line numbers of the headline, in order], "body": [line numbers of the article's text, in the order a person would read them]}]
  "amounts": every amount of money printed on the page, read from the photo yourself: [{"i": the line number it is on, "text": the amount exactly as printed, with its currency sign, e.g. "₹1,199" or "$6.39" or "Rs 450"}]

Rules:
- Use every line number exactly once across header, skip and the articles.
- "headline" holds only the headline itself: the lines in the article's largest type, usually one to three lines. The standfirst (a sentence or two in medium-size type under or beside the headline) and the byline are NOT headline: put them at the start of "body".
- Body text runs down one column, then continues at the top of the next column of the same article.
- A second story under its own headline is its own article.
- A box or panel of several short items under one label (for example "NEW ON SHELVES", "QUICK PICKS", "IN BRIEF") is ONE article: the label is its headline and all the items, in order, are its body. Do not make an article of each item.
- Do not rewrite or merge lines; return numbers only, except in "amounts"."""

_INTS = {"type": "ARRAY", "items": {"type": "INTEGER"}}
SCHEMA = {"type": "OBJECT", "properties": {
    "header": _INTS, "skip": _INTS,
    "articles": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {"headline": _INTS, "body": _INTS},
                                             "required": ["headline", "body"]}},
    "amounts": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {"i": {"type": "INTEGER"}, "text": {"type": "STRING"}},
                                            "required": ["i", "text"]}}},
    "required": ["header", "skip", "articles", "amounts"]}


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
                articles.append({"headline": head, "body": body})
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
    found = layout.from_numbers(lines, {"header": numbers["header"] + numbers["left"],
                                        "articles": [{"headline": a["headline"], "body": a["body"]} for a in numbers["articles"]]})
    for art, a in zip(found["articles"], numbers["articles"]):
        art["columns"] = _columns_of(lines, a["body"])
        art["front"] = 0
        if not art["title"]:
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
