# -*- coding: utf-8 -*-
"""Small repairs to text recognised from a photo or scan. Runs on this Mac.

Recognition makes three kinds of slip that a listener notices at once:
  - two words run together        "Weget" for "We get", "ofits" for "of its"
  - a name read two ways          "Santanu" twice and "Santann" once
  - a lost first letter           the large capital that opens an article is not read,
                                  leaving "n the 2004 film" for "In the 2004 film"

Each repair is applied only where the evidence is strong, and never to typed documents.
"""
import collections
import re

import director

DROP_CAP = "¤"          # put at the start of a paragraph that opened with a large capital

COMMON = set("""a i we of if it is in to on at as an be by he me my no or so up us do go the and for but not
are was has had its his her you all can who how why our out one two perhaps this that with from they them
have been were will what when even also more most than then there their which would could about after into
over such some only very just much many she him did get got may""".split())
# Words that can be found stuck to the front of the next word. Kept short on purpose:
# "be", "an", "can", "so" and the like begin too many real words (began, Anne, cancel, some).
LEADING = set("we of if it is in to on at as by he the and for she they you this that with from perhaps".split())

OPENERS = {"n": "In", "s": "As", "t": "It", "f": "If", "he": "The", "hen": "When", "hile": "While",
           "here": "There", "his": "This", "hat": "What", "hy": "Why", "or": "For", "ith": "With",
           "fter": "After", "nce": "Once", "ne": "One", "wo": "Two", "ome": "Some", "ost": "Most",
           "ow": "How", "ew": "New", "ust": "Just", "ver": "Over", "very": "Every", "ast": "Last",
           "ore": "More", "hey": "They", "hese": "These", "hose": "Those", "ach": "Each", "ll": "All",
           "ur": "Our", "ven": "Even", "et": "Yet", "ut": "But", "nd": "And", "o": "So", "t's": "It's",
           # several capitals make a word here; these are by far the likeliest at the head of a story or section
           "ack": "Back", "ive": "Five", "ight": "Right", "ow,": "Now,", "ix": "Six", "ine": "Nine", "en": "Ten",
           # a large "A" standing alone: what is left is a whole word (the Tips Music interview of 5 Dec 2026)
           "few": "A few", "lot": "A lot", "year": "A year", "decade": "A decade", "couple": "A couple",
           "string": "A string", "week": "A week", "month": "A month", "number": "A number"}

_proper = None


# Names the mending of glued words ("Weget" -> "We get") took apart, because the word list lacks them: "Indians" was read
# as "In dians" (found on the web 16 Dec 2026, mended here 27 Dec 2026).
_WHOLE = set("""indians andeans andover andreas andrias andries asas ascella ashas assamites asus ather atreides formica
hebrews hecate hehe hein hereford herefords hesiod incan incas ingram ingrams isander isis isoldes onan shean shekinah
shemite shemites sherani sheranis thea thebans theodore theodores theos tobias weis""".split())


def _is_word(token):
    """An ordinary word, a name, or a proper noun such as Italian or Indian."""
    global _proper
    if token[:1].isupper() and token.lower() in _WHOLE:
        return True
    if _proper is None:
        _proper = set()
        for path in ("/usr/share/dict/words", "/usr/share/dict/propernames"):
            try:
                with open(path) as f:
                    _proper.update(w.strip().lower() for w in f if w[:1].isupper())
            except OSError:
                pass
    low = token.lower().replace("’", "'")
    if low.endswith("'s"):
        low = low[:-2]
    if director._known(low) or low in director.NAMES_EN or low in _proper:
        return True
    # Endings the word list does not carry: began/begun are listed, cancelling and realise are not.
    for end, add in (("lling", "l"), ("lled", "l"), ("ise", "ize"), ("ised", "ized"), ("ising", "izing"),
                     ("isation", "ization"), ("our", "or"), ("oured", "ored"), ("ians", "ian"), ("ans", "an")):
        if low.endswith(end) and director._known(low[: len(low) - len(end)] + add):
            return True
    return False


def _split_glued(token):
    """'Weget' -> 'We get', 'ofits' -> 'of its', 'cleara' -> 'clear a'.
    Only when the whole is not a word, and it starts with an everyday word followed by
    another, or ends in a stray 'a'."""
    if len(token) < 4 or _is_word(token) or not token[1:].islower():
        return token
    low = token.lower()
    for n in (7, 4, 3, 2):
        left, right = low[:n], low[n:]
        if left not in LEADING or len(right) < 1:
            continue
        ok = right in COMMON or (_is_word(right) and len(right) >= (5 if n == 2 else 4))
        if not ok and right[:2] in ("it", "is") and right[2:] in COMMON:      # perhaps|it|is
            return token[:n] + " " + right[:2] + " " + right[2:]
        if ok and not (right in ("a", "i")):
            return token[:n] + " " + right
        if ok and right == "a":
            return token[:n] + " a"
    if token.islower() and low.endswith("a") and len(low) >= 6 and director._known(low[:-1]):
        return token[:-1] + " a"
    return token


_CYRILLIC = str.maketrans("аеорсухгіАВЕКМНОРСТХ", "aeopcyxriABEKMHOPCTX")


def latin_lookalikes(text):
    """A word in Cyrillic letters that look like Latin ones, inside English text ("1:00 ог 2:00" for "or"): the
    recogniser's slip. The voice would read it as Russian."""
    if not re.search(r"[A-Za-z]{3}", text):
        return text
    return re.sub(r"\b[а-яА-ЯіІ]{1,4}\b", lambda m: m.group(0).translate(_CYRILLIC)
                  if re.fullmatch(r"[A-Za-z]+", m.group(0).translate(_CYRILLIC)) else m.group(0), text)


def unglue_small(text):
    """Small slips at word joins: "Steve Miller'sson" (a space lost after 's), "ofTSOH" (after a short word, before a
    name in capitals), "(*The" (an opening quote read as an asterisk)."""
    text = re.sub(r"(\w['’]s)([a-z]{3,})\b", lambda m: m.group(1) + " " + m.group(2)
                  if director._known(m.group(2)) else m.group(0), text)
    text = re.sub(r"\b(of|in|to|on|at|by|for|and|the)([A-Z]{2,})\b", r"\1 \2", text)
    return re.sub(r"\(\*(?=[A-Z])", "(\u201c", text)


def split_glued(text):
    text = re.sub(r"\basa\b", "as a", text)
    return re.sub(r"[A-Za-z]{4,}", lambda m: _split_glued(m.group(0)), text)


def _one_letter_apart(a, b):
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def name_votes(paragraphs):
    """Where a name appears several times one way and once another way that differs by a
    single letter, the odd one out is a misreading. Returns {wrong: right}."""
    counts = collections.Counter(
        w for p in paragraphs for w in re.findall(r"\b[A-Z][a-z]{5,}\b", p) if not director._known(w))
    fixes = {}
    for rare, n in counts.items():
        if n != 1:
            continue
        better = [w for w, k in counts.items() if k >= 2 and _one_letter_apart(w, rare)]
        if len(better) == 1:
            fixes[rare] = better[0]
    return fixes


def restore_first_letter(paragraph):
    """A paragraph that opened with a large capital has lost it. Put back the letter when
    only one makes a word; otherwise leave the text as read."""
    if not paragraph.startswith(DROP_CAP):
        # Not flagged by the layout, but it plainly starts mid-word: a lone letter ("s the
        # story") or a fragment that is not a word ("ritten in 1294").
        first = re.match(r"([a-z][a-z'’]*)\s", paragraph)
        if not first or first.group(1) == "a" or (len(first.group(1)) > 1 and director._known(first.group(1))):
            return paragraph
        paragraph = DROP_CAP + paragraph
    text = paragraph[len(DROP_CAP):].lstrip()
    m = re.match(r"([a-z][a-z'’]*)", text)
    if not m:
        return text
    word = m.group(1)
    if word in OPENERS:
        return OPENERS[word] + text[len(word):]
    found = [c + word for c in "TIAWSOHBFMCDENPRLGJKUVYQZX" if _is_word(c + word)]
    if len(found) == 1 or (found and len(word) >= 4):
        return found[0] + text[len(word):]
    return text


def tidy_start(paragraph, seen=()):
    """Clears marks left where a large first letter stood: a stray quote, a bullet, or the
    letter itself read on its own ("W hen a Delhi matriarch", "mi Patel A has styled").
    `seen` is the set of capitalised words found elsewhere in the document."""
    marked = paragraph.startswith(DROP_CAP)
    text = paragraph[len(DROP_CAP):] if marked else paragraph
    text = re.sub(r"^[\s•·●▪■◆*|]+", "", text)
    stripped = re.sub(r"^['‘’\"“”`,.]+\s*(?=[a-z])", "", text)
    if stripped != text:
        marked = True                     # a stray mark where the big letter stood
    text = stripped
    # A byline sitting in front of the body: its big opening letter was lost, leaving a lone
    # letter ("Anjali Puri s the story"). Put the word back and set the byline apart.
    by = re.match(r"([A-Z][a-z]{2,}(?:\s+[A-Z]\.?)?\s+[A-Z][a-z]{2,})\s+([nst])\s+(?=[a-z]{2,})", text)
    if by and by.group(2) in OPENERS:
        text = by.group(1) + ". " + OPENERS[by.group(2)] + " " + text[by.end():]
    first = re.match(r"([a-z][a-z'’]*)\b", text)
    # A word that is not a word, or a very short one ("mi Patel") before a capitalised word:
    # a name that lost its first letter. Only a name seen elsewhere in the document is used,
    # and never an ordinary word ("he" is not turned into "The" here).
    short_name = (first and len(first.group(1)) <= 3 and first.group(1) not in COMMON
                  and re.match(r"[a-z]+\s+[A-Z][a-z]{2,}", text))
    if first and (not _is_word(first.group(1)) or short_name):
        made = [c + first.group(1) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if (c + first.group(1)) in seen]
        if len(made) == 1:
            text = made[0] + text[len(first.group(1)):]       # "mi Patel" where "Ami Patel" appears later
    # The big letter read as its own word a little way into the line: put it back in front.
    m = re.match(r"([a-z][a-z'’]*)((?:\s+\S+){0,4}?)\s+([A-Z])(?=\s)", text)
    if m and ((m.group(3) + m.group(1)) in seen or _is_word(m.group(3) + m.group(1))) and not _is_word(m.group(1)):
        text = m.group(3) + m.group(1) + m.group(2) + text[m.end():]
    return (DROP_CAP if marked else "") + text


def split_names_run_together(text, seen):
    """'Aditya ManiJha' -> 'Aditya Mani Jha', when both halves appear elsewhere as names."""
    def split(m):
        return m.group(1) + " " + m.group(2) if m.group(1) in seen and m.group(2) in seen else m.group(0)
    return re.sub(r"\b([A-Z][a-z]{2,})([A-Z][a-z]{2,})\b", split, text)


def split_initial(text):
    """'ManuS. Pillat' -> 'Manu S. Pillat': a middle initial read as part of the first name."""
    return re.sub(r"\b([A-Z][a-z]{2,})([A-Z])\.(?=\s+[A-Z])", r"\1 \2.", text)


def rejoin_capitals(text):
    """'W hen a Delhi matriarch' -> 'When a Delhi matriarch', wherever it occurs."""
    def join(m):
        whole = m.group(1) + m.group(2)
        return whole if _is_word(whole) and not _is_word(m.group(2)) or whole in ("When", "The", "This", "That", "There", "They", "What", "With") else m.group(0)
    return re.sub(r"\b([B-HJ-Z]) ([a-z]{2,})\b", join, text)


def rejoin_broken(text):
    """'In dians themselves' -> 'Indians themselves': a word broken at a line end where the
    hyphen was not read. Only when the second half is not a word and the whole is."""
    def join(m):
        left, right = m.group(1), m.group(2)
        # (or the first half is no word either: "folksy wis dom" for "wis-dom")
        if _is_word(left + right) and (not _is_word(right) or (len(left) >= 3 and not _is_word(left))):
            return left + right
        return m.group(0)
    return re.sub(r"\b([A-Za-z]{2,}) ([a-z]{3,})\b", join, text)


def rupees(text):
    """In a book listing the rupee sign is often misread as a digit or letter:
    '432 pages, 1799.' is '432 pages, ₹799.' Only at the end of the listing."""
    text = re.sub(r"(\bpages?,\s*)[tT₹]\s?(\d)\.(\d\d)(?=\.?(?:\s|$))", r"\1₹\2\3", text)
    return re.sub(r"(\bpages?,\s*)[17tT₹]\s?(\d{1,2},\d{3}|\d{3})(?=\.?(?:\s+[^a-z]|\s*$))", r"\1₹\2", text)


def fix(paragraphs):
    """paragraphs: the recognised paragraphs of one document, in order."""
    seen = set(re.findall(r"\b[A-Z][a-z]{2,}\b", " ".join(paragraphs)))
    out = [unglue_small(latin_lookalikes(split_glued(restore_first_letter(tidy_start(p, seen))))) for p in paragraphs]
    out = [split_initial(split_names_run_together(rupees(rejoin_broken(rejoin_capitals(p))), seen)) for p in out]
    votes = name_votes(out)
    if votes:
        pattern = re.compile(r"\b(%s)\b" % "|".join(re.escape(w) for w in votes))
        out = [pattern.sub(lambda m: votes[m.group(1)], p) for p in out]
    return [p.replace(DROP_CAP, "") for p in out]
