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


def parse_reading(text):
    """The transcription as [(label, text)]; label is DECK, BYLINE, SUB, SIGNOFF or P."""
    out = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        block = re.sub(r"\*{1,3}([^*\n]+?)\*{1,3}", r"\1", block.strip())     # italics marks are not text
        block = block.replace("*", "")
        if not block:
            continue
        m = re.match(r"^(DECK|BYLINE|SUB|SIGNOFF|VERSE)\s*:\s*(.*)$", block, re.S)
        label, body = (m.group(1), m.group(2).strip()) if m else ("P", block)
        body = re.sub(r"[ \t]*\n[ \t]*", "\n" if label == "VERSE" else " ", body)
        if body:
            out.append((label, body))
    return out


def join_columns(columns):
    """Items of every column in reading order. A paragraph that was cut at the foot of a column and has no
    full stop continues at the head of the next column, so they are joined."""
    items = []
    for col in columns:
        for k, (label, text) in enumerate(col):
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
    finally:
        for f in os.listdir(folder):
            os.remove(os.path.join(folder, f))
        os.rmdir(folder)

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
        cols = [readings.get((n, c)) for c in range(len(merged[n])) if (n, c) in readings]
        if not cols or any(c is None for c in cols):
            log.append("%s: could not be looked at again; the first reading is kept." % title)
            why[n] = ["its columns could not be read a second time"]
            continue
        items = join_columns(cols)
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
        paragraphs = [re.sub(r"\[([^\]?\[]+)\]", r"\1", re.sub("\\[?\u20b9\\s?\\[?\\?\\]\\]?", "(amount unclear)", p)).replace("[?]", "(word unclear)")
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
