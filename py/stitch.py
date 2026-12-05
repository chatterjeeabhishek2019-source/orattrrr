# -*- coding: utf-8 -*-
"""Several overlapping photos of one long article become one clean reading. Runs entirely on this Mac.

Why (5 Dec 2026): a Mint Lounge feature photographed in five overlapping shots came back with the same columns read two
or three times, the boxed sidebar listed as four separate articles, half-columns cut off at a photo's edge read as
gibberish, and words left "unclear" in one photo that another photo shows plainly.

How: photo by photo, each paragraph is lined up word by word against the text gathered so far (difflib, on lower-case
words without punctuation).
  - A paragraph read in two photos is kept once. Where the readings differ word for word, each photo's reading is a vote
    and the word with most votes wins; a tie goes to a real English word over a misreading ("ecosystem", not "ecosvstem"),
    and an unreadable spot ("word unclear") always loses to a word read plainly in another photo.
  - Figures are never voted on. Two photos that read different digits for the same spot give "(amount unclear)", so the
    listener is told to check the print (data consistency comes first). A figure one photo could not read and another
    read plainly is taken from the one that read it, because that photo's own checks passed it.
  - A paragraph cut off at one photo's edge, then seen whole in the next, is extended to its full length.
  - A column cut off at a photo's left or right edge (most lines begin or end mid-word) is only used where no other photo
    has that text, and its leftovers are dropped.
  - Text that only repeats what the story already says (a pull quote, a caption read twice) is dropped.
  - Articles with the same headline in several photos (a boxed sidebar seen in three shots) are one article; a page
    with no headline carries on the story of the page before.
The result has the same shape as reader.html's mergeDocs, which remains its fallback."""
import difflib
import os
import re
import statistics

TRACE = bool(os.environ.get("STITCH_TRACE"))


def _say(*a):
    if TRACE:
        print(*a)

import director
import extract

WORD_GAP = "(word unclear)"
AMOUNT_GAP = "(amount unclear)"
_GAPS = re.compile(r"\((?:word|amount) unclear\)")
_SHORT = {"a", "i", "an", "as", "at", "be", "by", "do", "go", "he", "if", "in", "is", "it", "me", "my", "no", "of", "on",
          "or", "so", "to", "up", "us", "we", "am", "s"}


# ---------------------------------------------------------------- words

def _norm(tok):
    if _GAPS.fullmatch(tok) or "₹?" in tok:
        return "⁇"                                   # an unreadable spot matches nothing
    return re.sub(r"[^\w]", "", tok.lower().replace("’", "'").replace("'", ""))


def _tokens(text):
    """Words of a paragraph, keeping their punctuation; an "(x unclear)" gap is one word."""
    out, pos = [], 0
    for m in _GAPS.finditer(text):
        out += text[pos:m.start()].split()
        out.append(m.group(0))
        pos = m.end()
    return out + text[pos:].split()


def _known(word):
    w = word.lower()
    return w in _SHORT or (len(w) > 1 and director._known(w))


def _quality(tok):
    """How likely this reading of a word is right: a real word or a name beats a misreading; a gap is worst."""
    if _GAPS.fullmatch(tok) or "₹?" in tok:
        return -3.0
    core = re.sub(r"^[^\w]+|[^\w]+$", "", tok.replace("’", "'"))
    if not core:
        return 0.0
    if re.search(r"\d", core):
        return 0.5 if _clean_figures([core]) else -1.0          # "61st" is a number; "3aoli" is a misreading
    parts = [p for p in re.split(r"[-'—–/]", core) if p]
    if parts and all(_known(p) or (p[:1].isupper() and p[1:].islower() and len(p) > 1) or p.lower() in ("s", "t") for p in parts):
        return 1.0 if all(_known(p) for p in parts) else 0.6
    if core.isupper() and len(core) <= 6:
        return 0.5                                         # an acronym
    return -1.0


def _seg_quality(toks):
    return sum(_quality(t) for t in toks)


def _mean_quality(toks):
    return _seg_quality(toks) / len(toks) if toks else 0.0


CUT_VOTE = 0.4          # a reading from a column cut off at the photo's edge counts for less than a clean one


def _alike(a, b):
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio() >= 0.5


def _digits(toks):
    return "".join(re.findall(r"\d", " ".join(toks)))


_NUMBER = re.compile(r"^[(\"“‘'\u20b9$]*\d[\d,]*(?:\.\d+)?(?:st|nd|rd|th|s|%|km|kg|cr|bn|m)?[)\"”’',.;:!?]*$", re.I)


def _clean_figures(toks):
    """Every word with a digit in it is a well-formed number ("61st", "4,000-5,000", "\u20b9100"), not a garble ("6Ist")."""
    nums = [t for t in toks if re.search(r"\d", t)]
    return bool(nums) and all(all(_NUMBER.match(part) for part in re.split(r"[-\u2013]", t) if part) for t in nums)


_used = {}              # how often each word occurs across all the photos (set by stitch())


class Word:
    """One word of the joined text, with each photo's reading of it as a vote."""
    __slots__ = ("votes", "order")

    def __init__(self, text, weight=1.0):
        self.votes = {text: weight}
        self.order = [text]

    def vote(self, text, weight=1.0):
        if text not in self.votes:
            self.votes[text] = 0
            self.order.append(text)
        self.votes[text] += weight

    @property
    def text(self):
        # a reading that is plainly garbled ("3aoli", a gap) never beats one that reads as a word, whatever the votes
        pool = [t for t in self.order if self.votes[t] > 0 and _quality(t) > 0] or self.order
        # on equal votes: a word the piece itself uses again and again ("Biennale" over a cut-off "Bier", which a word
        # list may know), then the better-read word
        return max(pool, key=lambda t: (self.votes[t], _used.get(_norm(t), 0) >= 3, _quality(t), _used.get(_norm(t), 0),
                                        -self.order.index(t)))

    @property
    def norm(self):
        return _norm(self.text)


class Para:
    """cut: "" for a whole reading, else the photo edge ("left" or "right") that cut this paragraph's column off."""
    def __init__(self, text, meta, cut="", far=False):
        self.words = [Word(t, CUT_VOTE if cut or far else 1.0) for t in _tokens(text)]
        self.meta = dict(meta)
        self.cut = cut
        self.far = far         # read from a photo of the whole page, in small type: a weaker witness than a close-up
        self.head = bool(meta.get("headline"))

    def norms(self):
        return [w.norm for w in self.words]

    def text(self):
        return " ".join(w.text for w in self.words)


def _weak(p):
    return bool(p.cut or p.far)


def _subhead(p):
    t = p.text().strip()
    return len(t) <= 40 and t.upper() == t and any(c.isalpha() for c in t)


# ---------------------------------------------------------------- cut-off columns

def _cut_lines(lines):
    """Lines of a column cut off by the photo's left or right edge: they touch that edge and most begin (left) or end
    (right) partway through a word. A column that merely runs close to the edge, with whole words, is not cut."""
    out = []
    for side in ("left", "right"):
        if side == "left":
            touching = [l for l in lines if l["x"] < 0.015]
            edge_word = lambda l: (re.findall(r"[A-Za-z][A-Za-z'’]*", l["text"]) or [""])[0]
        else:
            touching = [l for l in lines if l["x"] + l["w"] > 0.985]
            edge_word = lambda l: "" if l["text"].rstrip().endswith("-") else (re.findall(r"[A-Za-z][A-Za-z'’]*", l["text"]) or [""])[-1]
        if len(touching) < 6:
            continue
        broken = [l for l in touching if edge_word(l) and not _known(edge_word(l)) and not edge_word(l)[:1].isupper()]
        if len(broken) >= 0.35 * len(touching):
            out += touching
    return out


def _letters(text):
    return re.sub(r"[^a-z]", "", text.lower())


def _cut_share(text, cut):
    """How much of a paragraph was read from cut-off lines."""
    body = _letters(text)
    if not body or not cut:
        return 0.0
    hit = 0
    for l in cut:
        key = _letters(l["text"])
        if len(key) >= 8 and key[2:10] in body:
            hit += len(key)
    return hit / len(body)


# ---------------------------------------------------------------- lining paragraphs up

def _blocks(a, b):
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return [m for m in sm.get_matching_blocks() if m.size >= 2 or (m.size == 1 and min(len(a), len(b)) <= 2)]


def _match(p, t):
    """(score, blocks) of how much of the shorter of two paragraphs is found in the other."""
    a, b = t.norms(), p.norms()
    if not a or not b:
        return 0.0, []
    shared = {x for x in a if len(x) >= 4} & {x for x in b if len(x) >= 4}
    if len(shared) < min(2, len(set(b))):
        return 0.0, []
    blocks = _blocks(a, b)
    got = sum(m.size for m in blocks)
    if got < min(3, len(a), len(b)):
        return 0.0, []
    return got / min(len(a), len(b)), blocks


def _reconcile(t, p, i0, i1, j0, j1, stats):
    """Fold p's reading of words p[j0:j1] into t's words t[i0:i1] (the stretch both photos show)."""
    a = [w.norm for w in t.words[i0:i1]]
    b = [w.norm for w in p.words[j0:j1]]
    pw_ = CUT_VOTE if _weak(p) else 1.0
    # a cut-off reading against a whole one, or a whole-page photo's small type against a close-up; two cut-off readings
    # are equals
    weak = (p.cut and not t.cut) or (p.far and not t.far)
    new = []
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for op, x0, x1, y0, y1 in sm.get_opcodes():
        tw, pw = t.words[i0 + x0:i0 + x1], p.words[j0 + y0:j0 + y1]
        ptexts = [w.text for w in pw]
        if op == "equal":
            for w, q in zip(tw, ptexts):
                w.vote(q, pw_)
            new += tw
            continue
        ttexts = [w.text for w in tw]
        dt, dp = _digits(ttexts), _digits(ptexts)
        t_gap = any("₹?" in x or x == AMOUNT_GAP for x in ttexts)
        p_gap = any("₹?" in x or x == AMOUNT_GAP for x in ptexts)
        if (dt or dp or t_gap or p_gap) and op != "delete":
            if dt and dp and dt != dp and _clean_figures(ttexts) != _clean_figures(ptexts):
                new += tw if _clean_figures(ttexts) else [Word(x) for x in ptexts]   # a clean number beats a garbled one
                stats["filled"] += not _clean_figures(ttexts)
            elif dt and dp and dt != dp:
                new.append(Word(AMOUNT_GAP))                  # two photos, two different figures: never guess
                stats["figures"] += 1
            elif (t_gap or not dt) and dp and not p_gap and _clean_figures(ptexts):
                new += [Word(x, pw_) for x in ptexts]          # the other photo read the figure plainly
                stats["filled"] += 1
            else:
                new += tw
            continue
        t_holes = any(_GAPS.fullmatch(x) for x in ttexts)
        if op == "replace" and len(tw) == len(pw) and all(_alike(w.text, q) or _GAPS.fullmatch(w.text) for w, q in zip(tw, ptexts)):
            for w, q in zip(tw, ptexts):                         # word for word: each photo's reading is a vote
                if _GAPS.fullmatch(w.text) and not _GAPS.fullmatch(q):
                    w.votes[w.text] = 0                          # a gap never outvotes a word that was read
                    stats["filled"] += 1
                w.vote(q, pw_)
            new += tw
        elif op == "replace":
            # different numbers of words ("commissioned" / "cor sioned"): the better-read side, judged word by word on
            # average; a cut-off column replaces a clean photo's reading only to fill a gap, or where that reading is
            # plainly garbled ("eventto") and the cut-off one is all real words ("event to")
            better = _mean_quality(ptexts) > _mean_quality(ttexts) + 0.3 and _mean_quality(ptexts) > 0
            plain = all(_quality(x) < 0 for x in ttexts) and all(_quality(x) >= 0.6 for x in ptexts)
            if (t_holes and not any(_GAPS.fullmatch(x) for x in ptexts) and _mean_quality(ptexts) > 0) or (better and (not weak or plain)):
                stats["filled"] += sum(1 for x in ttexts if _GAPS.fullmatch(x))
                new += [Word(x, pw_) for x in ptexts]
            else:
                new += tw
        elif op == "delete":
            if len(tw) <= 2 and _seg_quality(ttexts) < 0 and not any(_GAPS.fullmatch(x) for x in ttexts):
                continue                                         # a speck read as a word in one photo only
            new += tw
        else:                                                    # insert: words one photo missed
            # (a reading cut off at the photo's edge lost words at every line's end: the other photo's may be longer)
            if not weak and (len(pw) <= 3 or t.cut) and _seg_quality(ptexts) >= 0.8 * len(pw):
                new += [Word(x, pw_) for x in ptexts]
    t.words[i0:i1] = new


def _join_into(t, p, blocks, stats):
    """p and t are two readings of (parts of) one paragraph. Returns the paragraphs that replace t, and which of them
    now holds p's text."""
    i0, j0 = blocks[0].a, blocks[0].b
    i1, j1 = blocks[-1].a + blocks[-1].size, blocks[-1].b + blocks[-1].size
    la, lb = len(t.words), len(p.words)
    if _weak(t) and not _weak(p):
        # a cut-off reading gives way to the whole one; what lies outside the shared stretch stays as cut leftovers
        pre, post = Para("", t.meta, cut=t.cut, far=t.far), Para("", t.meta, cut=t.cut, far=t.far)
        pre.words, post.words = t.words[:i0], t.words[i1:]
        _reconcile(p, t, j0, j1, i0, i1, stats)
        stats["merged"] += 1
        out = [x for x in (pre, p, post) if x.words]
        return out, out.index(p)
    if _weak(p) and not _weak(t):
        # Only the stretch both show is voted on. A column clipped by just a letter or two at its edge may still carry
        # the paragraph on where the clean photo stops (at its top or bottom), but only when what it adds reads as
        # whole words.
        _reconcile(t, p, i0, i1, j0, j1, stats)
        end = i1 + len(t.words) - la
        if p.far and not p.cut:
            # a whole-page photo read in small type runs paragraphs together: it never carries a close-up's paragraph
            # on (Mint, 5 Dec 2026: the last four paragraphs read twice); its own unmatched paragraphs still come in
            stats["merged"] += 1
            return [t], 0
        if j1 < lb and end >= len(t.words) - 1 and _reads_whole(p.words[j1:]):
            t.words[end:] = p.words[j1:]
        if j0 > 0 and i0 <= 1 and _reads_whole(p.words[:j0]):
            t.words[:i0] = p.words[:j0]
        stats["merged"] += 1
        return [t], 0
    # the same paragraph: fold the shared stretch, then take any words one photo has beyond the other's edge
    _reconcile(t, p, i0, i1, j0, j1, stats)
    end = i1 + len(t.words) - la                                 # where the shared stretch now ends in t
    if j1 < lb and end >= len(t.words) - 1:
        t.words[end:] = p.words[j1:]
    if j0 > 0 and i0 <= 1:
        t.words[:i0] = p.words[:j0]
    if t.cut and p.cut and t.cut != p.cut:
        t.cut = ""                 # cut on the right in one photo, on the left in the other: together, the whole of it
    stats["merged"] += 1
    return [t], 0


def _reads_whole(words):
    """Words a clipped column adds beyond a clean reading: enough of them, and nearly all real words."""
    texts = [w.text for w in words]
    return len(texts) >= 5 and sum(1 for t in texts if _quality(t) < 0) <= 0.1 * len(texts)


# ---------------------------------------------------------------- articles

def _title_key(title):
    return " ".join(_norm(w) for w in str(title).split() if _norm(w))


def _same_title(a, b):
    a, b = _title_key(a), _title_key(b)
    if not a or not b:
        return False
    return a == b or a.startswith(b + " ") or b.startswith(a + " ") or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def _same_text(ps, arts):
    """The article already gathered that this photo's article shares its text with, or None. A photo cut off above the
    headline takes its first big type (a standfirst cut at the edge: "Tips Music's managing directo") as the title, so
    the title alone does not find the story (Mint, 5 Dec 2026: one interview became three articles)."""
    mine = [p for p in ps if not p.head and len(p.words) >= 8]
    if not mine:
        return None
    best, best_n = None, 0
    for a in arts:
        n = sum(1 for p in mine if any(_match(p, t)[0] >= 0.6 for t in a["T"] if not t.head))
        if n > best_n:
            best, best_n = a, n
    return best if best_n >= min(2, len(mine)) else None


def _contained(x, y):
    """Share of paragraph x's words found, in order, in paragraph y."""
    a, b = x.norms(), y.norms()
    if not a:
        return 1.0
    return sum(m.size for m in _blocks(b, a)) / len(a)


def _coverage(p, others):
    """Share of p's words of three letters or more that occur somewhere in the other paragraphs (as words or parts of
    words: a cut-off "enues" is part of "venues")."""
    pool = " " + " ".join(" ".join(o.norms()) for o in others) + " "
    words = [w for w in p.norms() if len(w) >= 3 and w != "⁇"]
    if not words:
        return 1.0
    return sum(1 for w in words if w in pool) / len(words)


def _merge_into(T, incoming, stats):
    """Line the paragraphs of one photo's article up with those already gathered (T, in reading order)."""
    pos, pending = None, []
    for p in incoming:
        if p.head:
            if not any(x.head for x in T):
                T.insert(0, p)
            elif p.far and not any(x.head and x.far for x in T):
                # the whole page shows the whole headline; a close-up cut off above it took its first big type as one
                T[next(j for j, x in enumerate(T) if x.head)] = p
            continue
        if _subhead(p):
            key = _letters(p.text())
            same = next((j for j, t in enumerate(T) if _subhead(t) and difflib.SequenceMatcher(None, _letters(t.text()), key).ratio() >= 0.85), None)
            if same is not None:
                if _seg_quality([w.text for w in p.words]) > _seg_quality([w.text for w in T[same].words]):
                    T[same].words = p.words                       # "NEW MODELS OF SUPPORT" over "NEW MODELS OFSUPPORT"
                stats["merged"] += 1
                continue
        cands = []
        for j, t in enumerate(T):
            if not t.head:
                score, blocks = _match(p, t)
                if score >= 0.5:
                    cands.append((score, j, blocks))
        best_j = best_blocks = None
        if cands:
            top = max(c[0] for c in cands)
            near = [c for c in cands if c[0] >= top - 0.1]
            # among about equally good matches, the one nearest after the last place matched (reading order)
            _, best_j, best_blocks = min(near, key=lambda c: (0, c[1] - pos) if pos is not None and c[1] >= pos - 1
                                         else (1, -c[0]))
        _say("  IN %s cut=%s  %r" % (p.meta.get("page"), p.cut, p.text()[:70]))
        if best_j is not None:
            _say("      -> match #%d %r" % (best_j, T[best_j].text()[:60]))
        if best_j is None:
            if _weak(p) and _coverage(p, T) >= (0.85 if p.far and not p.cut else 0.5):
                stats["cut"] += 1
                continue
            if pos is None:
                pending.append(p)
            else:
                T.insert(pos, p)
                pos += 1
            continue
        t = T[best_j]
        # A caption or pull quote found again is no guide to where this photo's text belongs: only a shared stretch of
        # the story itself is (a photo's captions and pull quotes come after its columns).
        solid = min(len(p.words), len(t.words)) >= 15 and sum(m.size for m in best_blocks) >= 12
        i0, j0 = best_blocks[0].a, best_blocks[0].b
        i1, j1 = best_blocks[-1].a + best_blocks[-1].size, best_blocks[-1].b + best_blocks[-1].size
        inner_t = i0 > 2 and i1 < len(t.words) - 2               # p sits in the middle of t
        inner_p = j0 > 2 and j1 < len(p.words) - 2               # t sits in the middle of p
        t_share = sum(m.size for m in best_blocks) / max(1, len(t.words))
        far = pos is not None and abs(best_j - pos) > 1                # not where this photo's reading has got to
        if (inner_p or far) and not _weak(t) and not (p.far and not t.far) and not inner_t and len(t.words) < 0.6 * len(p.words) and t_share >= 0.6:
            # t only repeats a stretch of p (a pull quote or caption read first): p takes over, here
            _reconcile(p, t, j0, j1, i0, i1, stats)
            at = pos if pos is not None else best_j
            del T[best_j]
            if at > best_j:
                at -= 1
            T.insert(at, p)
            stats["repeats"] += 1
            new_pos = at + 1
        elif inner_t and not t.cut and not p.cut and len(p.words) < 0.6 * len(t.words):
            _reconcile(t, p, i0, i1, j0, j1, stats)            # p only repeats a stretch of t
            stats["repeats"] += 1
            new_pos = best_j + 1
        else:
            parts, k = _join_into(t, p, best_blocks, stats)
            T[best_j:best_j + 1] = parts
            new_pos = best_j + k + 1
        if not solid:
            if pos is not None:
                pos = min(pos, len(T))
            continue
        if pending:                                             # what this photo showed before the first shared paragraph
            T[new_pos - 1:new_pos - 1] = pending
            new_pos += len(pending)
            pending = []
        pos = new_pos
    T.extend(pending)


def _tidy(T, stats):
    """After all photos: drop leftovers of cut-off columns, repeats of the story's own words, and specks."""
    keep = []
    for i, p in enumerate(T):
        others = [o for o in T if o is not p]
        if p.head or _subhead(p):
            keep.append(p)
            continue
        n = len(p.words)
        if n <= 6 and _seg_quality([w.text for w in p.words]) <= 0.25 * n:
            stats["specks"] += 1
            continue
        if p.cut and (n < 8 or _coverage(p, others) >= 0.5) or p.far and _coverage(p, others) >= 0.85:
            stats["cut"] += 1
            continue
        longer = [o for o in others if len(o.words) >= 1.5 * n and not o.head]
        if n <= 40 and any(_contained(p, o) >= 0.8 for o in longer):
            stats["repeats"] += 1
            continue
        # a scrap cut off mid-word at a photo's edge ("fleeting virality, a"), found letter for letter in a longer reading
        key = _letters(p.text())
        if n <= 6 and len(key) >= 10 and any(key in _letters(o.text()) for o in longer):
            stats["repeats"] += 1
            continue
        # The half of a paragraph that one photo broke in two (a line it could not read) is found again whole in the
        # paragraph beside it, made whole by another photo: whatever its length it is a repeat (Mint, 5 Dec 2026).
        beside = [T[k] for k in (i - 1, i + 1) if 0 <= k < len(T) and not T[k].head and len(T[k].words) > n]
        if n >= 8 and any(_contained(p, o) >= 0.85 for o in beside):
            stats["repeats"] += 1
            continue
        keep.append(p)
    T[:] = keep


def _mend_garbles(paras, stats):
    """A word read with a digit for a letter ("3aoli") is mended from the same word read cleanly elsewhere in the
    piece ("Baoli Art Sangam" two paragraphs on): the digits are wildcards, every other letter must agree, and
    exactly one such word must exist."""
    vocab = {}
    for p in paras:
        for w in p.words:
            t = w.text.strip(".,;:!?'\"()\u2018\u2019\u201c\u201d")
            if len(t) >= 4 and t.isalpha() and _quality(t) > 0:
                vocab.setdefault(t.lower(), t)
    for p in paras:
        for w in p.words:
            m = re.match(r"^([^\w]*)(\w+)(.*)$", w.text)
            if not m or not (re.search(r"\d", m.group(2)) and re.search(r"[A-Za-z]", m.group(2))):
                continue
            core = m.group(2)
            if _clean_figures([core]) or len(core) < 4:
                continue
            pat = re.compile("^" + "".join("[a-z]" if c.isdigit() else re.escape(c.lower()) for c in core) + "$")
            hits = [v for k, v in vocab.items() if pat.match(k)]
            if len(hits) == 1:
                w.votes = {m.group(1) + hits[0] + m.group(3): 1.0}
                w.order = list(w.votes)
                stats["filled"] += 1


def _paragraph_dicts(T, article):
    out = []
    for p in T:
        text = p.text()
        meta = {k: v for k, v in p.meta.items() if k not in ("sentences", "article")}
        if article is not None:
            meta["article"] = article
        sentences = [text.strip()] if p.head else extract.sentences(text)
        if sentences and sentences[0]:
            out.append(dict(meta, sentences=sentences))
    return out


def stitch(docs):
    """docs: the documents of the photos, in reading order (as /api/load returned them, perhaps proofread).
    Returns one document, like reader.html's mergeDocs."""
    stats = {"merged": 0, "filled": 0, "figures": 0, "cut": 0, "repeats": 0, "specks": 0}
    arts, header = [], []                 # arts: {"title", "box", "page", "verified", "issues", "why", "T": [Para]}
    pages, notes, layout, page_base = [], [], [], 0
    _used.clear()
    for d in docs:
        for para in d.get("paras") or []:
            for tok in _tokens(" ".join(para.get("sentences") or [])):
                k = _norm(tok)
                _used[k] = _used.get(k, 0) + 1
    # A photo of the whole page, taken with close-ups of its columns, shows the type at half the size or less: it reads
    # the headline whole but the small type worse. It is joined last, and its readings count for less.
    sizes = []
    for d in docs:
        hs = [l["h"] for lay in (d.get("layout") or []) for l in (lay.get("lines") or []) if l.get("h")]
        sizes.append(statistics.median(hs) if len(hs) >= 20 else None)
    overview = set()
    for i, h in enumerate(sizes):
        others = [x for k, x in enumerate(sizes) if k != i and x]
        if h and len(others) >= 2 and h < 0.6 * statistics.median(others):
            overview.add(i)
    bases, b = [], 0
    for d in docs:
        bases.append(b)
        b += (d.get("pages") or [1])[-1] or 1
    order = [i for i in range(len(docs)) if i not in overview] + sorted(overview)
    for i in order:
        d, page_base, far = docs[i], bases[i], i in overview
        lines = [l for lay in (d.get("layout") or []) for l in (lay.get("lines") or [])]
        cut = _cut_lines(lines)
        cut_sides = {"left": [l for l in cut if l["x"] < 0.015], "right": [l for l in cut if l["x"] >= 0.015]}
        own, header_here = {}, []                    # this photo's paragraphs, by its own article number
        for para in d.get("paras") or []:
            text = " ".join(para.get("sentences") or [])
            meta = dict(para, page=para.get("page", 1) + page_base)
            side = ""
            if para.get("ocr") and not para.get("headline"):
                shares = {k: _cut_share(text, ls) for k, ls in cut_sides.items()}
                side = max(shares, key=shares.get) if max(shares.values()) >= 0.35 else ""
            p = Para(text, meta, cut=side, far=far)
            if para.get("article") is None:
                header_here.append(p)
            else:
                own.setdefault(para["article"], []).append(p)
        amap = {}
        for n, a in enumerate(d.get("articles") or []):
            target = None
            if a.get("box"):
                target = next((x for x in arts if x["box"] and _same_title(x["title"], a["title"])), None)
            else:
                if not a.get("continued"):
                    target = next((x for x in arts if not x["box"] and _same_title(x["title"], a["title"])), None)
                if target is None:
                    target = _same_text(own.get(n) or [], [x for x in arts if not x["box"] and x["T"]])
                if target is None and a.get("continued"):
                    target = next((x for x in reversed(arts) if not x["box"]), None)
            if target is None:
                target = {"title": a["title"], "box": bool(a.get("box")), "page": a.get("page", 1) + page_base,
                          "verified": a.get("verified") is True, "issues": list(a.get("issues") or []),
                          "why": list(a.get("why") or []), "T": []}
                arts.append(target)
            else:
                if far and not a.get("box") and any(p.head for p in own.get(n) or []):
                    target["title"] = a["title"]          # the whole page's headline (see _merge_into)
                target["verified"] = target["verified"] and a.get("verified") is True
                target["issues"] += [x for x in (a.get("issues") or []) if x not in target["issues"]]
                target["why"] += [x for x in (a.get("why") or []) if x not in target["why"]]
            amap[n] = target
        incoming = {}
        header += header_here
        for n, ps in own.items():
            if n not in amap:
                header += ps
                continue
            for p in ps:
                incoming.setdefault(id(amap[n]), (amap[n], []))[1].append(p)
        for target, ps in incoming.values():
            if target["T"]:
                _merge_into(target["T"], ps, stats)
            else:
                target["T"] += ps
        for lay in d.get("layout") or []:
            layout.append(dict(lay, page=lay.get("page", 1) + page_base))
        story = next((x["title"] for x in arts if not x["box"]), None)
        for n in d.get("notes") or []:
            if story:                                    # a photo's own notes call the story it carries on "Continued"
                n = n.replace("\u201cContinued\u201d", "\u201c%s\u201d" % story)
            if n not in notes:
                notes.append(n)
        pages += [pg + page_base for pg in d.get("pages") or []]
    pages.sort()
    # A header line repeated in several photos (a running head) is read once.
    seen, head_paras = set(), []
    for p in header:
        k = " ".join(p.norms())
        if k and k not in seen:
            seen.add(k)
            head_paras.append(p)
    # The story first, then its boxes: a sidebar is read after the article it sits in.
    arts = [a for a in arts if not a["box"]] + [a for a in arts if a["box"]]
    out_paras = _paragraph_dicts(head_paras, None)
    articles = []
    for a in arts:
        _tidy(a["T"], stats)
    _mend_garbles([p for a in arts for p in a["T"]], stats)
    for a in arts:
        if not any(not p.head for p in a["T"]):
            continue
        if not any(p.head for p in a["T"]):
            a["T"].insert(0, Para(a["title"], {"headline": True, "page": a["page"], "ocr": True}))
        n = len(articles)
        articles.append({"title": a["title"], "page": a["page"], "verified": a["verified"], "issues": a["issues"],
                         "why": a["why"], **({"box": True} if a["box"] else {})})
        out_paras += _paragraph_dicts(a["T"], n)
    said = []
    if stats["merged"] or stats["repeats"]:
        said.append("%d paragraph%s seen in more than one photo %s read once" % (
            stats["merged"] + stats["repeats"], "" if stats["merged"] + stats["repeats"] == 1 else "s",
            "is" if stats["merged"] + stats["repeats"] == 1 else "are"))
    if stats["filled"]:
        said.append("%d unclear or misread spot%s filled in from another photo" % (stats["filled"], "" if stats["filled"] == 1 else "s"))
    if stats["cut"]:
        said.append("%d piece%s of columns cut off at a photo's edge left out (another photo shows them whole)"
                    % (stats["cut"], "" if stats["cut"] == 1 else "s"))
    if stats["figures"]:
        said.append("%d figure%s read differently in two photos, shown as “amount unclear”: check the print"
                    % (stats["figures"], "" if stats["figures"] == 1 else "s"))
    if said:
        notes.insert(0, "These %d photos overlap, so they were joined into one reading: %s." % (len(docs), "; ".join(said)))
    first = next((a["title"] for a in articles if not a.get("box")), None) or (articles[0]["title"] if articles else None)
    out = {"title": first or "%d pages" % len(docs), "source": "file", "paras": out_paras, "pages": pages, "notes": notes,
           "articles": articles, "layout": layout, "stitched": True}
    if not articles:
        del out["articles"]
        del out["layout"]
    out["verified"] = all(d.get("verified") is True or not any(p.get("ocr") for p in d.get("paras") or []) for d in docs)
    names = numbers = 0
    for para in out_paras:
        for s in para["sentences"]:
            for part in director.parse(s, mask_names=True, expand=False)[1]:
                if part["t"] == "name":
                    names += 1
                elif part["t"] == "item" and part.get("sensitive"):
                    numbers += 1
    out["sensitive"] = {"names": names, "numbers": numbers}
    out["stats"] = stats
    # Each photo's own checks judged its own text: a photo with a column cut off at its edge looked "broken into
    # fragments". The joined text is judged afresh (whether an article was verified is kept).
    import trust
    trust.annotate(out)
    return out
