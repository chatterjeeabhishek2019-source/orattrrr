# -*- coding: utf-8 -*-
"""Reads a newspaper article the way a person would, after it has been recognised from a photo.

Text recognition copies what it sees, so a smudged letter becomes a wrong word, a name is spelt two ways,
and lines beside a large first letter go missing. A human proofreader would look at the photo again, and
then make sense of the whole article. This does both:

  1. Look again (Cloud mode only). Each column of the article is cut out of the photo and read, zoomed in,
     by Claude. Printed captions, pull quotes and photo credits are left out. The column text is joined
     into paragraphs again. If that reading does not agree with the first recognition, it is not used.
  2. Make sense of it. The article is read through for names spelt two ways, an author whose name differs
     between the byline and the sign-off, and words that are plainly wrong or missing.
  3. Never guess a figure. A rupee amount is kept only if two independent readings agree on its digits;
     otherwise it stays "amount unclear".

Everything that was changed is written to a short change log, so the listener can see what was done.
local_names() is the part that needs no cloud: it only compares spellings inside the article.
"""
import copy
import difflib
import json
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageOps

import brain
import director
import extract
import repair

PAD_X, PAD_Y = 0.010, 0.012           # a little extra around each column, as a fraction of the page
WORKERS = 4
MIN_AGREE = 0.55                      # share of the first reading's words that the zoomed reading must contain

LOOK_SYSTEM = """You are the eyes of a reading tool for a listener in India with poor eyesight. The picture is a tall crop from a photograph of a newspaper page: one column (or part of one) of a single article. Transcribe the article's text exactly as printed, in reading order, top to bottom.

Rules:
- Copy every word exactly as printed. Do not correct, paraphrase, summarise, translate or add anything. Keep the rupee sign ₹ where it is printed.
- Join a word split by a hyphen at the end of a line. A very large first letter (a drop capital) belongs to the word that follows it.
- If a word is blurred but you can make a good guess from the letters you see, write your best reading in square brackets, like [pomfret]. If you cannot make out even a guess, write [?]. For a figure or a money amount you are not sure of, write [?]: never guess a figure.
- Leave out: picture captions (small text under or beside a photograph), pull quotes (a sentence set large and apart from the text), photo credits, advertisements, page numbers, running heads, and half-cut fragments of the neighbouring columns at the left or right edge of the crop.
- If the crop holds no text of the article at all (only a picture, a caption or a neighbouring article), reply with the single word NOTHING. Never describe the picture or explain what you see: anything you write is read aloud as part of the article.
- Put a blank line between paragraphs. Begin a block with a label when it is one of these, otherwise with no label:
  DECK: the larger introductory text under the headline
  BYLINE: the author's name line near the headline
  SUB: a small bold subheading inside the text
  SIGNOFF: the italic note about the author at the very end
  VERSE: lines of a song, poem or saying set apart from the text (often in italics); keep each printed line on its own line
Output only the transcription."""

EDIT_SYSTEM = """You proof-read an article that was recognised from a photograph of a newspaper, before it is read aloud to a listener who cannot see the page. Read it as a thoughtful human editor would: understand what it says, and check that it makes sense.

Some words were marked while the photo was read again: [word] is a doubtful reading of a blurred word, and [?] is a word that could not be read at all. Settle each: confirm [word] if it fits the context (remove the brackets), correct it if the context or the first recognition (given below the article, noisier but independent) shows a better word, and fill a [?] only when the context or the first recognition makes the word certain. A figure or amount marked [?] stays [?].

Look for these, and only these:
1. A name (person, place, restaurant, brand, dish) spelt two different ways. Use the spelling that is repeated or that fits the context. Check that the author's name in the byline matches the author's name in the sign-off at the end.
2. A plain misrecognition: a stray symbol, a word split in two or two words joined, a letter swapped, where the intended word is obvious from the context.
3. A word that was clearly omitted, only when the missing word is certain.
Do not change style, grammar, spelling variants (British/American), quotations, numbers or money amounts. Do not add information that is not in the text. If something does not make sense and you cannot be sure how to repair it, list it under "doubts" instead.

Reply with ONLY a JSON object: {"fixes": [{"find": "...", "replace": "...", "why": "..."}], "doubts": ["..."]}
"find" must be copied exactly from the article (a few words are enough, as long as it is unique). "why" is under 12 words. If nothing needs fixing, reply {"fixes": [], "doubts": []}."""


FILL_SYSTEM = """You repair gaps in a newspaper article that was recognised from a photograph, before it is read aloud to a listener who cannot see the page. Each gap is written [?]: a word (or a few words) that could not be made out. Use the sentence, the article as a whole, and the first recognition (noisier, but independent; it may hold the word, garbled) to write the most likely plain words for each gap, so that the sentence reads naturally and says what the article plainly means.

Rules:
- Fill only ordinary words: verbs, adjectives, adverbs, nouns, connectives. If a gap may hide a name (person, place, brand, dish, title), a figure, an amount, a date, a number, an age or part of a quotation, do NOT fill it: give it the kind "unresolved". A wrong word is worse than no word.
- Fill a gap only when the word is a good fit for the sentence. If two quite different words would fit, it is "unresolved".
- Do not change anything else in the text.

Reply with ONLY a JSON object: {"fills": [{"find": "...", "replace": "...", "kind": "word" or "unresolved"}]}
"find" is copied exactly from the article: one [?] with two to four words on each side, unique in the article. "replace" is the same stretch with only the gap filled in."""


# ---------------------------------------------------------------- looking again at the photo

def column_box(col):
    """Where a column sits. A line recognised across the gutter would stretch the box into the next column, so the
    sides are taken from the typical lines (the 8th and 92nd percentile), not the extremes."""
    xs = sorted(l["x"] for l in col)
    xe = sorted(l["x"] + l["w"] for l in col)
    pick = lambda v, q: v[min(len(v) - 1, max(0, int(round(q * (len(v) - 1)))))]
    return pick(xs, 0.08), min(l["y"] for l in col), pick(xe, 0.92), max(l["y"] + l["h"] for l in col)


def crop_column(img, col, folder, name, others=()):
    """Cut one column out of the photo, a little generously, and save it. `others` are the boxes of the columns
    of other articles: the crop never reaches into them, so one article's text is not read as another's."""
    W, H = img.size
    x0, y0, x1, y1 = column_box(col)
    cx0, cx1 = x0 - PAD_X, x1 + PAD_X
    for ox0, oy0, ox1, oy1 in others:
        if min(y1, oy1) - max(y0, oy0) < 0.3 * (y1 - y0):
            continue                                              # not beside this column
        if x0 < ox0 < cx1 and ox0 - 0.003 > x0 + 0.05:
            cx1 = min(cx1, ox0 - 0.003)
        if cx0 < ox1 < x1 and ox1 + 0.003 < x1 - 0.05:
            cx0 = max(cx0, ox1 + 0.003)
    box = (max(0, int(cx0 * W)), max(0, int((y0 - PAD_Y) * H)), min(W, int(cx1 * W)), min(H, int((y1 + PAD_Y) * H)))
    crop = img.crop(box)
    if crop.width < 700:                              # small crops are enlarged so the type is easier to read
        scale = 700.0 / crop.width
        crop = crop.resize((700, int(crop.height * scale)), Image.LANCZOS)
    path = os.path.join(folder, name + ".jpg")
    crop.save(path, quality=92)
    return path


def merge_columns(columns):
    """On a photographed page, text that wraps around a picture is found as several fragments sitting over one
    another, and a sliver of the neighbouring page at the edge is found as a column. Fragments that overlap sideways
    are made one column; slivers are dropped. Returns the columns in reading order."""
    boxes = [(column_box(c), list(c)) for c in columns if len(c) >= 2]
    boxes = [b for b in boxes if b[0][2] - b[0][0] >= 0.08]                    # a sliver is not a column
    boxes.sort(key=lambda b: b[0][0])
    merged = []
    for box, lines in boxes:
        for m in merged:
            (mx0, my0, mx1, my1) = m["box"]
            overlap = min(box[2], mx1) - max(box[0], mx0)
            if overlap > 0.5 * min(box[2] - box[0], mx1 - mx0):
                m["lines"] += lines
                m["box"] = column_box(m["lines"])
                break
        else:
            merged.append({"box": box, "lines": lines})
    return [m["lines"] for m in merged]


# a remark about the picture instead of its text ("The crop contains only a picture caption and no article text, so
# there is nothing to transcribe."): it must never be read aloud as part of the article (Varanasi page, 5 Dec 2026)
REMARK = re.compile(r"(?i)(?:\b(?:the|this) crop\b|\btranscri(?:be|ption)\b|\bno (?:article|body) text\b|"
                    r"\b(?:the|this) (?:image|picture|photo) (?:contains|shows) only\b)")


def parse_reading(text):
    """The transcription as [(label, text)]; label is DECK, BYLINE, SUB, SIGNOFF or P. A reply that is a remark about
    the picture rather than its text gives nothing; such a remark run on after real text is cut off."""
    out = []
    text = text.replace("\r", "").strip()
    if re.fullmatch(r"(?i)\W*nothing\W*", text):
        return []
    for block in re.split(r"\n\s*\n", text):
        r = REMARK.search(block)
        if r:
            block = block[:r.start()].rstrip()
            block = re.sub(r"[\s(\[]*$", "", block)
            if len(block.split()) < 4:
                continue
        block = re.sub(r"\*{1,3}([^*\n]+?)\*{1,3}", r"\1", block.strip())     # italics marks are not text
        block = block.replace("*", "")
        if not block:
            continue
        m = re.match(r"^(DECK|BYLINE|SUB|SIGNOFF|VERSE)\s*:\s*(.*)$", block, re.S)
        label, body = (m.group(1), m.group(2).strip()) if m else ("P", block)
        body = re.sub(r"[ \t]*\n[ \t]*", "\n" if label == "VERSE" else " ", body)
        if label != "VERSE":
            # a word the AI left broken at a line's end ("contri- bution"): joined as the first reading joins it
            import layout
            body = re.sub(r"\b([A-Za-z]{2,})- ([a-z]{2,})\b", lambda m: layout.hyphen_join(m.group(1) + "-", m.group(2)), body)
        if body:
            out.append((label, body))
    return out


def _overlap(prev, nxt):
    """How many words at the start of nxt repeat the end of prev: the line at the cut between two crops of one column,
    read in both (Gemini on the Varanasi page, 6 Dec 2026: "The number of hands needed to meet that number of hands
    needed to meet that demand"). Up to four words must match exactly; a longer run may differ in one word."""
    a, b = prev.split(), nxt.split()
    for k in range(min(len(a), len(b), 16), 2, -1):
        x, y = [_norm(w) for w in a[-k:]], [_norm(w) for w in b[:k]]
        same = sum(1 for p, q in zip(x, y) if p and p == q)
        if same == k or (k >= 5 and same >= k - 1 and x[0] != y[0] and x[1:] == y[1:]) or (k >= 5 and same >= k - 1 and x[-1] != y[-1] and x[:-1] == y[:-1]):
            return k
    # The line at the cut read whole in one crop and half in the other: "...increasingly difficult to tell what has
    # been made" then "ingly difficult to tell what has been by hand" (Gemini, Varanasi, 6 Dec 2026). A run of five or
    # more words that ends the one and starts the other (give or take two words) is read once.
    x, y = [_norm(w) for w in a[-16:]], [_norm(w) for w in b[:16]]
    m = difflib.SequenceMatcher(None, x, y, autojunk=False).find_longest_match(0, len(x), 0, len(y))
    if m.size >= 5 and m.a + m.size >= len(x) - 2 and m.b <= 2:
        return m.b + m.size
    return 0


def join_columns(columns):
    """Items of every column in reading order. A paragraph that was cut at the foot of a column and has no
    full stop continues at the head of the next column, so they are joined. Words read twice at the cut between two
    crops are read once."""
    items = []
    for col in columns:
        for k, (label, text) in enumerate(col):
            if k == 0 and items and label == "P" and items[-1][0] == "P":
                cut = _overlap(items[-1][1], text)
                if cut:
                    text = " ".join(text.split()[cut:])
                    if not text:
                        continue
            if (k == 0 and label == "P" and items and items[-1][0] == "P"
                    and not re.search(r"[.!?\"”’)]$", items[-1][1].rstrip())):
                items[-1] = ("P", re.sub(r"-$", "", items[-1][1]) + ("" if items[-1][1].endswith("-") else " ") + text)
            else:
                items.append((label, text))
    return items


def _words(text):
    return re.findall(r"[a-z]{3,}", text.lower())


def agreement(first_text, second_text):
    """How much of the first reading's words the second reading contains (0..1), and the length ratio."""
    a, b = _words(first_text), set(_words(second_text))
    if not a:
        return 1.0, 1.0
    return sum(1 for w in a if w in b) / len(a), len(_words(second_text)) / len(a)


def sentence_case(text):
    letters = [c for c in text if c.isalpha()]
    if letters and sum(c.isupper() for c in letters) / len(letters) > 0.8:
        words = [w if (w.isupper() and len(w) <= 3 and not director._known(w.lower())) else w.lower() for w in text.split()]
        text = " ".join(words)
        text = text[:1].upper() + text[1:]
    return text if text[-1:] in ".!?" else text + "."


# ---------------------------------------------------------------- amounts

HANDLE = re.compile(r"\s*\(?@[A-Za-z0-9_.]{3,}\)?")           # a social-media handle: nonsense when read aloud
AMOUNT = re.compile("(?:₹|\\$|Rs\\.?)\\s?(\\d[\\d,]*(?:\\.\\d+)?)|(?<![\\d.,])(\\d[\\d,]*(?:\\.\\d+)?)(?=\\s?(?:lakhs?|crores?|million|billion|thousand|per cent|%))")


def _mark_holes(text, first_reading):
    """A hole the AI left ("[?]") is a word unclear, unless the first reading has a figure in that place (the words
    before it are followed there by digits): then it is an amount unclear, and is said so."""
    first = re.findall(r"\S+", first_reading)
    low = [w.lower().strip(".,;:!?\u201c\u201d\u2018\u2019'\"()") for w in first]

    def mark(m):
        before = [w.lower().strip(".,;:!?\u201c\u201d\u2018\u2019'\"()") for w in re.findall(r"\S+", text[:m.start()])][-3:]
        # the words just before, or all but the last of them (that one may itself be misread: "fol" for "for")
        for want, skip in ((before, 0), (before[:-1], 1)):
            k = len(want)
            if k < 2:
                continue
            for i in range(len(low) - k - skip):
                if low[i:i + k] == want and re.search(r"\d", first[i + k + skip]):
                    return "(amount unclear)"
        return "(word unclear)"
    return re.sub(r"\[\?\]", mark, text)


def settle_amounts(text, first_reading):
    """Keep a rupee amount only when the first reading has the same digits, ignoring its doubtful first
    character (recognition often turns the rupee sign into a digit). Otherwise mark it unclear."""
    seen = set(re.findall(r"\d[\d,]*(?:\.\d+)?", first_reading))
    ok, unclear = [], []

    def check(m):
        digits = m.group(1) or m.group(2)
        if digits in seen or any(s[1:] == digits for s in seen if len(s) > 2 and s[1:2] != ","):
            ok.append(m.group(0))
            return m.group(0)
        unclear.append(m.group(0))
        return "₹?" + digits if m.group(1) else "(amount unclear)"
    return AMOUNT.sub(check, text), ok, unclear


# ---------------------------------------------------------------- names

def _name_tokens(text):
    """Capitalised words that are not simply the start of a sentence."""
    found = []
    for m in re.finditer(r"(?<![.!?‘“\"'])\b([A-Z][a-z]{3,})\b", text):
        before = text[:m.start()].rstrip()
        if not before or before[-1:] in ".!?:“\"":
            continue
        found.append(m.group(1))
    return found


def name_variants(text):
    """Pairs of capitalised words that differ by a letter or two: [(commoner, n, rarer, m)]."""
    counts = {}
    for w in _name_tokens(text):
        counts[w] = counts.get(w, 0) + 1
    lower_seen = set(re.findall(r"\b[a-z]{4,}\b", text))
    words = [w for w in counts if w.lower() not in lower_seen]
    out = []
    for i, a in enumerate(words):
        for b in words[i + 1:]:
            if a[0] != b[0] or abs(len(a) - len(b)) > 2:
                continue
            if a.lower() + "s" == b.lower() or b.lower() + "s" == a.lower():
                continue                                  # a plural: Indian and Indians are not one name spelt two ways
            if repair._is_word(a) and repair._is_word(b):
                continue                                  # two ordinary words (Indian / India), not one name
            if difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio() >= 0.82:
                (x, nx), (y, ny) = sorted(((a, counts[a]), (b, counts[b])), key=lambda t: -t[1])
                out.append((x, nx, y, ny))
    return out


def local_names(paragraphs):
    """The part that works without the cloud. Returns (paragraphs, log): a name that is spelt two ways is
    unified only when one spelling is repeated and the other appears once and is not a real word."""
    text = "\n".join(paragraphs)
    log = []
    fixes = {}
    for common, n, rare, m in name_variants(text):
        # A spelling that merely has a few more or fewer letters on the end (Gujarat / Gujarati, Shahan / Shahani) can
        # be a different, real word, so it is reported and never changed on a guess.
        extension = rare.lower().startswith(common.lower()) or common.lower().startswith(rare.lower())
        if n >= 2 and m == 1 and not repair._is_word(rare) and not extension:
            fixes[rare] = common
            log.append("“%s” → “%s” (spelt that way %d times elsewhere)" % (rare, common, n))
        else:
            log.append("Check: “%s” (%d) and “%s” (%d) may be the same name" % (common, n, rare, m))
    if fixes:
        pattern = re.compile(r"\b(" + "|".join(map(re.escape, fixes)) + r")\b")
        paragraphs = [pattern.sub(lambda m: fixes[m.group(1)], p) for p in paragraphs]
    return paragraphs, log


# ---------------------------------------------------------------- reading it through

def edit_pass(paragraphs, first_reading=""):
    """Cloud: ask for corrections, apply those that match the text exactly. Returns (paragraphs, log, doubts)."""
    article = "\n\n".join(paragraphs)
    reply = brain.ask_claude("Article:\n\n" + article + "\n\n---\nFirst recognition of the same article (noisier):\n\n" + first_reading,
                             system=EDIT_SYSTEM, model="sonnet")
    m = re.search(r"\{.*\}", reply, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    log = []
    for fix in data.get("fixes") or []:
        find, replace = str(fix.get("find") or ""), str(fix.get("replace") or "")
        if len(find) < 3 or find == replace or abs(len(find) - len(replace)) > 60:
            continue
        hits = sum(p.count(find) for p in paragraphs)
        if not 1 <= hits <= 6 or (find.strip() in ("[?]",)):
            continue
        if AMOUNT.search(find) or AMOUNT.search(replace):
            continue
        paragraphs = [p.replace(find, replace) for p in paragraphs]
        log.append("“%s” → “%s” (%s)" % (find, replace, str(fix.get("why") or "context").rstrip(".")))
    doubts = [str(d)[:140] for d in (data.get("doubts") or [])][:5]
    return paragraphs, log, doubts


def fill_gaps(paragraphs, first_reading=""):
    """Rebuild unreadable ordinary words from context. Returns (paragraphs, log).
    Names, figures, amounts and dates are never filled: they stay [?] and the page is held back."""
    if not any("[?]" in p for p in paragraphs):
        return paragraphs, []
    reply = brain.ask_claude("Article:\n\n" + "\n\n".join(paragraphs) + "\n\n---\nFirst recognition of the same article (noisier):\n\n" + first_reading,
                             system=FILL_SYSTEM, model="sonnet")
    m = re.search(r"\{.*\}", reply, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    log = []
    for fill in data.get("fills") or []:
        if not isinstance(fill, dict) or fill.get("kind") != "word":
            continue
        find, replace = str(fill.get("find") or ""), str(fill.get("replace") or "")
        if find.count("[?]") != 1 or sum(p.count(find) for p in paragraphs) != 1:
            continue
        pre, post = find.split("[?]")
        if not (replace.startswith(pre) and replace.endswith(post)):
            continue
        middle = replace[len(pre):len(replace) - len(post)].strip()
        if not middle or len(middle) > 40 or re.search(r"[\d\u20b9\[\]]", middle):
            continue
        starts_sentence = not pre.strip() or pre.rstrip()[-1:] in ".!?:\u201c\""
        if any(w[:1].isupper() for w in middle.split()) and not (starts_sentence and len(middle.split()) == 1):
            continue                                        # looks like a name: not filled
        paragraphs = [p.replace(find, replace) for p in paragraphs]
        log.append("\u201c%s\u201d (in \u201c%s\u201d)" % (middle, replace.strip()))
    return paragraphs, log


# ---------------------------------------------------------------- the whole job

def _article_paras(doc, n):
    return [p for p in doc["paras"] if p.get("article") == n and not p.get("headline")]


def _look_all(jobs, progress):
    """Each crop (article, column, path) read by the AI. Returns {(article, column): items or None}."""
    done = [0]
    readings = {}

    def look(job):
        n, c, path = job
        try:
            out = parse_reading(brain.ask_vision("Transcribe this column.", path, LOOK_SYSTEM))
        except brain.BrainError as e:
            if str(e) == "not_signed_in":
                raise
            out = None
        done[0] += 1
        progress("Looking at the photo again: %d of %d columns read." % (done[0], len(jobs)))
        readings[(n, c)] = out
        return out

    progress("Looking at the photo again: 0 of %d columns read." % len(jobs))
    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(look, jobs))
    # a column the AI could not read (busy, or its limit for the minute reached) is asked once more at the end: one
    # failed column would otherwise leave the whole article with its first reading only
    again = [j for j in jobs if readings.get((j[0], j[1])) is None]
    if again:
        done[0] -= len(again)
        progress("Asking again for %d column%s." % (len(again), "" if len(again) == 1 else "s"))
        with ThreadPoolExecutor(WORKERS) as pool:
            list(pool.map(look, again))
    return readings


def proofread(doc, photo_path, progress=lambda message: None):
    """Returns a new document in which each article that could be looked at again has been re-read and
    proofread. The input document is not changed."""
    articles = doc.get("articles") or []
    img = ImageOps.exif_transpose(Image.open(photo_path)).convert("RGB")
    folder = tempfile.mkdtemp(prefix="voice_reader_crops_")
    jobs = []
    try:
        merged = [merge_columns(a.get("columns") or []) for a in articles]
        boxes = {(n, c): column_box(col) for n, cols in enumerate(merged) for c, col in enumerate(cols)}
        for n, cols in enumerate(merged):
            for c, col in enumerate(cols):
                if len(col) >= 2:
                    others = [b for (n2, c2), b in boxes.items() if n2 != n]
                    jobs.append((n, c, crop_column(img, col, folder, "a%dc%d" % (n, c), others)))
        readings = _look_all(jobs, progress)
    finally:
        for f in os.listdir(folder):
            os.remove(os.path.join(folder, f))
        os.rmdir(folder)
    return _rebuild(doc, {n: len(cols) for n, cols in enumerate(merged)}, readings)


def planned_crops(doc, resolve, folder, pieces=None):
    """A page read as a whole-page photo plus close-ups (pageplan.py): each article's column is cut out of the close-up
    that shows it whole, in the close-up's full detail. A column that runs over two close-ups is cut in two pieces,
    split between lines, so no line is read twice. Returns [(article, piece number, crop path)] in reading order."""
    import pageplan
    places = [(c["photo"], c.get("page", 1), pageplan.Similarity(*c["T"])) for c in doc.get("closeups") or [] if c.get("T")]
    pictures = {}
    jobs = []
    for n, a in enumerate(doc.get("articles") or []):
        page, piece = a.get("page", 1), 0
        for col in a.get("columns") or []:
            col = sorted(col, key=lambda l: l["y"])
            if len(col) < 2:
                continue
            x0, _, x1, _ = column_box(col)
            mh = sorted(l["h"] for l in col)[len(col) // 2]
            segs, i = [], 0
            while i < len(col):
                best = None
                for name, pg, T in places:
                    if pg != page:
                        continue
                    j = i
                    while j < len(col) and pageplan._inside(T, col[j], 0.012):
                        j += 1
                    if j > i and (best is None or j > best[0]):
                        best = (j, name, T)
                if best is None:
                    # in no close-up whole (the user chose to read on without a retake): this run of lines is cut
                    # from the whole-page photo, enlarged; its figures are held back (the first reading has none)
                    j = i + 1
                    while j < len(col) and not any(pg == page and pageplan._inside(T, col[j], 0.012) for _, pg, T in places):
                        j += 1
                    over = (doc.get("photos") or [None] * page)[page - 1] if len(doc.get("photos") or []) >= page else None
                    if over:
                        segs.append((over, None, col[i:j]))
                    i = j
                    continue
                segs.append((best[1], best[2], col[i:best[0]]))
                i = best[0]
            for s_no, (name, T, lines) in enumerate(segs):
                last = s_no == len(segs) - 1
                y0 = lines[0]["y"] - (0.6 if s_no == 0 else 0.25) * mh
                y1 = lines[-1]["y"] + lines[-1]["h"] + (1.4 if last else 0.25) * mh
                pts = [pageplan._inverse(T, x, y) if T is not None else (x, y)
                       for x in (x0 - PAD_X, x1 + PAD_X) for y in (y0, y1)]
                path = resolve(name)
                if not path:
                    continue
                if path not in pictures:
                    pictures[path] = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
                img = pictures[path]
                W, H = img.size
                box = (max(0, int(min(p[0] for p in pts) * W)), max(0, int(min(p[1] for p in pts) * H)),
                       min(W, int(max(p[0] for p in pts) * W)), min(H, int(max(p[1] for p in pts) * H)))
                if box[2] - box[0] < 20 or box[3] - box[1] < 20:
                    continue
                crop = img.crop(box)
                least = 700 if T is not None else 1400          # the whole page's small print, enlarged more
                if crop.width < least:
                    crop = crop.resize((least, int(crop.height * float(least) / crop.width)), Image.LANCZOS)
                out = os.path.join(folder, "a%dp%d.jpg" % (n, piece))
                crop.save(out, quality=92)
                jobs.append((n, piece, out))
                if pieces is not None:
                    pieces[(n, piece)] = lines
                piece += 1
    return jobs


def proofread_planned(doc, resolve, progress=lambda message: None):
    """The second reader for a page sent as a whole-page photo plus close-ups: the AI reads every column from the
    close-ups, and the Mac's own reading (pageplan's) checks it, as in proofread()."""
    folder = tempfile.mkdtemp(prefix="voice_reader_crops_")
    pieces = {}
    try:
        jobs = planned_crops(doc, resolve, folder, pieces)
        readings = _look_all(jobs, progress)
    finally:
        for f in os.listdir(folder):
            os.remove(os.path.join(folder, f))
        os.rmdir(folder)
    # a piece the AI would not read even when asked again (Gemini sometimes refuses to copy printed text) keeps the first
    # reading, with its money figures held back: the rest of the article is still checked by both readers
    one_reader = {}
    for n, c, _ in jobs:
        if readings.get((n, c)) is None:
            text = _piece_text(pieces.get((n, c)) or [])
            readings[(n, c)] = [("P", text)] if text else []
            one_reader[n] = one_reader.get(n, 0) + 1
    ncols = {}
    for n, c, _ in jobs:
        ncols[n] = max(ncols.get(n, 0), c + 1)
    new = _rebuild(doc, ncols, readings, drop=("BYLINE",))
    try:
        closer_look(doc, new, resolve, progress)
    except brain.BrainError as e:
        if str(e) == "not_signed_in":
            raise
    for n, k in one_reader.items():
        a = new["articles"][n]
        a["verified"] = False
        a["why"] = (a.get("why") or []) + ["%d part%s of a column read by one reader only" % (k, "" if k == 1 else "s")]
        new["notes"].append("%s: %d part%s of a column could not be read a second time, so %s the first reading, with any "
                            "amounts in %s held back." % (a["title"], k, "" if k == 1 else "s",
                                                           "it keeps" if k == 1 else "they keep", "it" if k == 1 else "them"))
    return new


_MONEY = re.compile(r"\u20b9\??\s?\d[\d,.]*|\b\d[\d,.]*(?=\s*(?:crore|lakh|million|billion|cr\b))")


def _piece_text(lines):
    """A piece of a column as the first reading has it, its money figures marked unreadable ([?])."""
    import layout
    text = ""
    for l in sorted(lines, key=lambda l: l["y"]):
        t = l["text"].strip()
        text = layout.hyphen_join(text, t) if text.endswith("-") else (text + " " + t).strip()
    return _MONEY.sub("[?]", text)


CHOOSE_SYSTEM = """The picture is a strip cut from a photograph of a newspaper column: one or two printed lines. Two readings of a few words in it disagree. Look closely and say which words are printed there. Reply with exactly the printed words, nothing else. If neither reading is right, reply with the printed words as you see them; if you cannot tell, reply [?]."""


def _norm(w):
    return re.sub(r"[^a-z0-9]", "", w.lower())


def disputes(first_words, second_words, context=False):
    """Where the two readings give different real words for the same place (each side at most three words): the
    places a closer look must settle. Garbled words are not disputes: the clean reading wins those. With context, each
    also carries the (up to three) words of the second reading just before it, so it is put back in its own place."""
    sm = difflib.SequenceMatcher(None, [_norm(w) for w in first_words], [_norm(w) for w in second_words], autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op != "replace" or i2 - i1 > 3 or j2 - j1 > 3:
            continue
        a, b = first_words[i1:i2], second_words[j1:j2]
        if "".join(map(_norm, a)) == "".join(map(_norm, b)):
            continue
        real = lambda ws: all(director._known(_norm(w)) or not _norm(w).isalpha() for w in ws if _norm(w))
        if real(a) and real(b):
            out.append((" ".join(a), " ".join(b)) + ((" ".join(second_words[max(0, j1 - 3):j1]),) if context else ()))
    return out


def closer_look(before, after, resolve, progress=lambda message: None, limit=12):
    """The Mac's reading checks the AI's word by word. Where they give different real words, the line is cut out of the
    close-up again, enlarged, and the AI is asked which is printed. The Mac's words are put back when the closer look
    says so; when it agrees with neither, the AI's reading stays and the place is listed as doubtful. Changes `after`."""
    import pageplan
    places = [(c["photo"], c.get("page", 1), pageplan.Similarity(*c["T"])) for c in before.get("closeups") or [] if c.get("T")]
    looked, changed, doubtful = 0, [], []
    settled = {}                                           # article -> unreadable places the closer look settled
    folder = tempfile.mkdtemp(prefix="voice_reader_look_")
    try:
        for n, a in enumerate(after.get("articles") or []):
            A = [w for p in _article_paras(before, n) for w in " ".join(p["sentences"]).split()]
            mine = [p for p in after["paras"] if p.get("article") == n and not p.get("headline")]
            B = [w for p in mine for w in " ".join(p["sentences"]).split()]
            lines = [l for col in (before["articles"][n].get("columns") or []) for l in col] if n < len(before.get("articles") or []) else []
            for first, second, lead_in in disputes(A, B, context=True)[:limit]:
                key = " ".join(_norm(w) for w in first.split())
                line = next((l for l in lines if key and key in " ".join(_norm(w) for w in l["text"].split())), None)
                spot = next(((name, T) for name, pg, T in places if line and pg == a.get("page", 1)
                             and pageplan._inside(T, line, 0.012)), None)
                if not spot or not resolve(spot[0]):
                    continue
                name, T = spot
                img = ImageOps.exif_transpose(Image.open(resolve(name))).convert("RGB")
                W, H = img.size
                pts = [pageplan._inverse(T, x, y) for x in (line["x"] - 0.01, line["x"] + line["w"] + 0.01)
                       for y in (line["y"] - 0.8 * line["h"], line["y"] + 1.8 * line["h"])]
                box = (max(0, int(min(p[0] for p in pts) * W)), max(0, int(min(p[1] for p in pts) * H)),
                       min(W, int(max(p[0] for p in pts) * W)), min(H, int(max(p[1] for p in pts) * H)))
                crop = img.crop(box)
                crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
                path = os.path.join(folder, "look%d.jpg" % looked)
                crop.save(path, quality=92)
                looked += 1
                progress("Looking closer where the two readings differ (%d)." % looked)
                said = brain.ask_vision('One reading says "%s", the other says "%s". Which words are printed?' % (first, second),
                                        path, CHOOSE_SYSTEM).strip().strip('"\u201c\u201d')
                if _norm(said.replace(" ", "")) == _norm(second.replace(" ", "")):
                    continue                                   # the AI's reading stands
                if _norm(said.replace(" ", "")) == _norm(first.replace(" ", "")):
                    # put back in its own place: after the words that come before it (the same "(amount unclear)"
                    # may stand twice in a paragraph, and the other one may still be unsettled)
                    for p in mine:
                        joined = " ".join(p["sentences"])
                        spot = (lead_in + " " + second) if lead_in else second
                        if spot in joined and joined.count(spot) == 1:
                            p["sentences"] = extract.sentences(joined.replace(spot, ((lead_in + " ") if lead_in else "") + first, 1))
                            changed.append("\u201c%s\u201d \u2192 \u201c%s\u201d" % (second, first))
                            if re.fullmatch(r"\((?:word|amount) unclear\)", second):
                                settled[n] = settled.get(n, 0) + 1
                            break
                    continue
                doubtful.append("%s: \u201c%s\u201d or \u201c%s\u201d?" % (a["title"], second, first))
    finally:
        for f in os.listdir(folder):
            os.remove(os.path.join(folder, f))
        os.rmdir(folder)
    if looked:
        note = "Where the two readings gave different words, the close-up was looked at again: %d place%s" % (looked, "" if looked == 1 else "s")
        if changed:
            note += "; the Mac's reading was right at %s" % ", ".join(changed)
        after["notes"].append(note + ".")
    for n, k in settled.items():
        a = after["articles"][n]
        why = []
        for r in a.get("why") or []:
            m = re.match(r"(\d+) places? that could not be read$", r)
            if m:
                left = int(m.group(1)) - k
                if left <= 0:
                    continue
                r = "%d place%s that could not be read" % (left, "" if left == 1 else "s")
            why.append(r)
        a["why"] = why
        if not why:
            a["verified"] = True
        after["notes"].append("%s: %d place%s that could not be read %s settled by the closer look, where both readings agree."
                              % (a["title"], k, "" if k == 1 else "s", "was" if k == 1 else "were"))
    if doubtful:
        after["notes"].append("Still doubtful, please check against the page: " + " | ".join(doubtful))
        for a in after.get("articles") or []:
            if any(d.startswith(a["title"] + ":") for d in doubtful):
                a["verified"] = False
                a["why"] = (a.get("why") or []) + ["a word the two readings disagreed on"]


def _pair_like_first(paragraphs, first, title):
    """A boxed panel (a Q&A "In brief"): the second reading gives each question and its answer as separate lines,
    while the first reading joined them ("A recent film he enjoyed: 'Ramayana'."). Two paragraphs in a row that
    together match one first-reading paragraph are joined the same way; a repeat of the box's title is dropped."""
    def sim(x, y):
        return difflib.SequenceMatcher(None, x.lower(), y.lower()).ratio()
    paragraphs = [p for p in paragraphs if p.strip().strip(".:").lower() != title.strip().lower()]
    out, i = [], 0
    while i < len(paragraphs):
        p = paragraphs[i]
        if i + 1 < len(paragraphs) and len(p) < 160:
            q, ans = p.strip(), paragraphs[i + 1].strip()
            both = q + " " + ans
            best_both = max((sim(both, f) for f in first), default=0)
            best_one = max((max(sim(q, f), sim(ans, f)) for f in first), default=0)
            if best_both >= 0.75 and best_both > best_one:
                if q[-1:] == "." and not q.endswith("..."):
                    q = q[:-1] + ":"
                elif q[-1:] not in "?:":
                    q += ":"
                out.append(q + " " + ans + ("" if ans[-1:] in ".!?" else "."))
                i += 2
                continue
        out.append(p)
        i += 1
    # the same words as a first-reading line, with its stops and colons lost ("A recent film he enjoyed 'Ramayana'",
    # Gemini on the Tips page, 6 Dec 2026): the first reading's punctuation is kept, so it is read aloud as a pair
    same = {tuple(_norm(w) for w in f.split()): f for f in first}
    return [same.get(tuple(_norm(w) for w in o.split()), o) for o in out]


def _rebuild(doc, ncols, readings, drop=()):
    articles = doc.get("articles") or []
    new = copy.deepcopy(doc)
    log, doubts_all = [], []
    rebuilt = {}
    why = {}                         # article -> plain-language reasons it could not be called double-checked
    verified = set()                 # articles whose second reading agreed and whose every figure both readings confirmed
    for n, a in enumerate(articles):
        title = a["title"]
        mine = _article_paras(doc, n)
        front = min(int(a.get("front") or 0), len(mine))
        first = [" ".join(p["sentences"]) for p in mine]
        cols = [readings.get((n, c)) for c in range(ncols.get(n, 0)) if (n, c) in readings]
        if not cols or any(c is None for c in cols):
            log.append("%s: could not be looked at again; the first reading is kept." % title)
            why[n] = ["its columns could not be read a second time"]
            continue
        items = [(l, t) for l, t in join_columns(cols) if l not in drop]
        # A paragraph whose words are found in another article's first reading and hardly in this one's was read
        # from a neighbouring column: it is left out.
        mine_words = set(_words(" ".join(first)))
        other_words = set(w for m in range(len(articles)) if m != n for w in _words(" ".join(" ".join(p["sentences"]) for p in _article_paras(doc, m))))
        kept_items, spill = [], 0
        for label, text in items:
            ws = _words(text)
            own = sum(w in mine_words for w in ws) / len(ws) if ws else 1.0
            foreign = sum(w in other_words and w not in mine_words for w in ws) / len(ws) if ws else 0.0
            if len(ws) >= 6 and own < 0.5 and foreign >= 0.2:
                spill += 1
            else:
                kept_items.append((label, text))
        items, seen_words, dupes = [], [], 0
        for label, text in kept_items:
            ws = set(_words(text))
            if label == "P" and len(ws) >= 8 and any(len(ws & s) >= 0.7 * len(ws) for s in seen_words):
                dupes += 1                                              # the same text read twice, from overlapping crops
                continue
            seen_words.append(ws); items.append((label, text))
        spill += dupes
        body_first = " ".join(first[front:])
        body_new = " ".join(t for l, t in items)
        agree, ratio = agreement(body_first, body_new)
        if agree < MIN_AGREE or ratio < 0.6 or ratio > 1.8:
            log.append("%s: the zoomed reading did not match the first one closely enough (%d%%), so the first reading is kept."
                       % (title, round(agree * 100)))
            why[n] = ["the second reading did not match the first closely enough"]
            continue
        # first-reading paragraphs before the body (decks, names) stay unless the zoomed reading has them too
        new_texts = []
        for label, text in items:
            if label == "SUB":
                text = sentence_case(text)
            new_texts.append((label, text))
        kept = []
        for k in range(front):
            best = max((difflib.SequenceMatcher(None, first[k].lower(), t.lower()).ratio() for l, t in new_texts), default=0)
            if best < 0.6:
                kept.append(first[k])
        paragraphs = kept + [t for l, t in new_texts]
        if a.get("box"):
            paragraphs = _pair_like_first(paragraphs, first, title)
        handles = sum(len(HANDLE.findall(p)) for p in paragraphs)
        paragraphs = [HANDLE.sub("", p) for p in paragraphs]
        # a byline's e-mail address, cut short by the edge of the column ("Pooja Singh pooja.s")
        paragraphs = [re.sub(r"\s+[a-z]+\.[a-z]{1,15}(?:@\S*)?$", "", p) if len(p) < 50 else p for p in paragraphs]
        joined, ok, unclear = settle_amounts(" ".join(paragraphs), " ".join(first))
        paragraphs = [settle_amounts(p, " ".join(first))[0] for p in paragraphs]
        article_log = []
        if spill:
            article_log.append("%d passage%s read from a neighbouring column was left out" % (spill, "" if spill == 1 else "s"))
        if handles:
            article_log.append("a social-media handle was left out")
        if ok:
            article_log.append("amounts confirmed by two readings: " + ", ".join(sorted(set(a.rstrip(",.") for a in ok))))
        if unclear:
            article_log.append("amounts left as unclear (the two readings disagree): " + ", ".join(sorted(set(a.rstrip(",.") for a in unclear))))
        try:
            paragraphs, fixes, doubts = edit_pass(paragraphs, "\n\n".join(first[front:]))
        except brain.BrainError as e:
            if str(e) == "not_signed_in":
                raise
            fixes, doubts = [], []
        # an unreadable ordinary word is rebuilt from context; names and figures are never invented
        try:
            paragraphs, rebuilt_words = fill_gaps(paragraphs, "\n\n".join(first[front:]))
        except brain.BrainError as e:
            if str(e) == "not_signed_in":
                raise
            rebuilt_words = []
        if rebuilt_words:
            article_log.append("%d unreadable word%s rebuilt from context, please check: %s"
                               % (len(rebuilt_words), "" if len(rebuilt_words) == 1 else "s", ", ".join(rebuilt_words[:8])))
        # what is left: a doubtful word is kept as read; whatever is still a hole is marked, and the article is held back
        guessed = sum(len(re.findall(r"\[[^\]?\[]+\]", p)) for p in paragraphs)
        holes = sum(p.count("[?]") for p in paragraphs)
        paragraphs = [_mark_holes(re.sub(r"\[([^\]?\[]+)\]", r"\1", re.sub("\\[?\u20b9\\s?\\[?\\?\\]\\]?", "(amount unclear)", p)), " ".join(first))
                      for p in paragraphs]
        if guessed:
            article_log.append("%d blurred word%s read from the photo with some doubt" % (guessed, "" if guessed == 1 else "s"))
        if holes:
            article_log.append("%d place%s could not be read or safely rebuilt (a name or figure): this article is held back, please upload a clearer photo" % (holes, "" if holes == 1 else "s"))
        article_log += fixes
        doubts_all += ["%s: %s" % (title, d) for d in doubts]
        rebuilt[n] = paragraphs
        # verified = two readings agree, every figure confirmed by both, and nothing was rebuilt, guessed or doubted
        reasons = []
        if unclear:
            reasons.append("%d amount%s the two readings disagreed on" % (len(set(unclear)), "" if len(set(unclear)) == 1 else "s"))
        if holes:
            reasons.append("%d place%s that could not be read" % (holes, "" if holes == 1 else "s"))
        if rebuilt_words:
            reasons.append("%d word%s rebuilt from context" % (len(rebuilt_words), "" if len(rebuilt_words) == 1 else "s"))
        if guessed:
            reasons.append("%d blurred word%s read with doubt" % (guessed, "" if guessed == 1 else "s"))
        if doubts:
            reasons.append("%d passage%s that may be garbled" % (len(doubts), "" if len(doubts) == 1 else "s"))
        if reasons:
            why[n] = reasons
        else:
            verified.add(n)
        words_changed = round(100 * (1 - difflib.SequenceMatcher(None, body_first.split(), " ".join(paragraphs).split(), autojunk=False).ratio()))
        log.append("%s: re-read from the photo (about %d%% of the words differ from the first reading)%s"
                   % (title, words_changed, ". Changes: " + "; ".join(article_log) if article_log else ""))

    out = []
    headed = {q.get("article") for q in new["paras"] if q.get("headline")}
    placed = set()
    for p in new["paras"]:
        n = p.get("article")
        if n in rebuilt and not p.get("headline"):
            if n not in headed and n not in placed:
                # a page that carries on an article has no headline: the new text goes where its first paragraph was
                placed.add(n)
                for text in rebuilt[n]:
                    out.append({"page": p["page"], "ocr": True, "sentences": extract.sentences(text), "article": n})
            continue
        out.append(p)
        if n in rebuilt and p.get("headline"):
            for text in rebuilt[n]:
                out.append({"page": p["page"], "ocr": True, "sentences": extract.sentences(text), "article": n})
    new["paras"] = out
    notes = [x for x in new.get("notes", []) if "may have lost the rupee sign" not in x and not x.startswith("Names in ")]
    for n in rebuilt:
        _, left = local_names(rebuilt[n])
        if left:
            doubts_all.append("%s: %s" % (articles[n]["title"], "; ".join(left)))
    notes.append("Proofread by the AI brain: each column was read again from the photo, then each article was read through "
                 "for names and sense.")
    notes += ["Proofread \u2013 " + x for x in log]
    if doubts_all:
        notes.append("Still doubtful, please check against the page: " + " | ".join(doubts_all))
    new["notes"] = notes
    new["proofread"] = True
    for n, a in enumerate(new.get("articles") or []):
        a["verified"] = n in verified
        a["why"] = [] if n in verified else why.get(n, ["it was not proofread"])
    return new
