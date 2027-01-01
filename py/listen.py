"""Does a reading say what the page says? (22 Dec 2026)
Gemini's voice can misread a figure, or make up a sentence. So a reading with figures, or of a translation, is written
down again by a second, light Gemini model that is never shown the text (server._heard), and compared with it here:
- every number must be there, in the same order, whether it was written in digits or in words;
- the wording must match closely: nothing added, nothing dropped.
Also here: figures in Bengali, and English ordinals, turned into words before they are read."""
import re
import unicodedata
from decimal import Decimal
from difflib import SequenceMatcher

import director
import hinglish

BN = ("শূন্য এক দুই তিন চার পাঁচ ছয় সাত আট নয় দশ এগারো বারো তেরো চোদ্দো পনেরো ষোলো সতেরো আঠারো উনিশ "
      "কুড়ি একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আঠাশ ঊনত্রিশ "
      "তিরিশ একত্রিশ বত্রিশ তেত্রিশ চৌত্রিশ পঁয়ত্রিশ ছত্রিশ সাঁইত্রিশ আটত্রিশ ঊনচল্লিশ "
      "চল্লিশ একচল্লিশ বিয়াল্লিশ তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ ঊনপঞ্চাশ "
      "পঞ্চাশ একান্ন বাহান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন ঊনষাট "
      "ষাট একষট্টি বাষট্টি তেষট্টি চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি ঊনসত্তর "
      "সত্তর একাত্তর বাহাত্তর তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর সাতাত্তর আটাত্তর ঊনআশি "
      "আশি একাশি বিরাশি তিরাশি চুরাশি পঁচাশি ছিয়াশি সাতাশি অষ্টআশি ঊননব্বই "
      "নব্বই একানব্বই বিরানব্বই তিরানব্বই চুরানব্বই পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই").split()
assert len(BN) == 100
_BN_HUNDRED = {2: "দুশো", 6: "ছশো", 9: "নশো"}


# ---------------------------------------------------------------- figures as words, before the reading

def _bn_count(n):
    if n == 0:
        return [BN[0]]
    out = []
    for size, word in ((10000000, "কোটি"), (100000, "লক্ষ"), (1000, "হাজার")):
        if n >= size:
            q, n = divmod(n, size)
            out += (_bn_count(q) if q >= 100 else [BN[q]]) + [word]
    if n >= 100:
        q, n = divmod(n, 100)
        out.append(_BN_HUNDRED.get(q, BN[q] + "শো"))
    if n:
        out.append(BN[n])
    return out


def _bn_number(m):
    raw = m.group(1).translate(_ASCII)
    whole, _, frac = raw.replace(",", "").partition(".")
    if len(whole) > 1 and whole[0] == "0" or len(whole) > 7 and "," not in raw:       # a code: digit by digit
        words = [BN[int(c)] for c in whole]
    elif len(whole) == 4 and "," not in raw and 1100 <= int(whole) <= 1999:             # 1968: উনিশশো আটষট্টি
        head, tail = divmod(int(whole), 100)
        words = [BN[head] + "শো"] + ([BN[tail]] if tail else [])
    else:
        words = _bn_count(int(whole))
    if frac:
        words += ["দশমিক"] + [BN[int(c)] for c in frac]
    after = m.group(2) or ""
    if after.startswith("ট") and words[-1] == "দুই":                                    # ২টি: দুটি
        words[-1] = "দু"
    return " ".join(words) + after


_ASCII = {ord(c): str(i % 10) for i, c in enumerate("০১২৩৪৫৬৭৮৯०१२३४५६७८९")}
_BN_FIGURE = re.compile(r"(?<![A-Za-z\d.,])([\d]+(?:,\d+)*(?:\.\d+)?)(টি|টা|টে|জন)?")
_ORDINAL = re.compile(r"(?<![A-Za-z\d.,])(\d+(?:,\d+)*)(?:st|nd|rd|th)\b")


def _ordinal(m):
    words = director.amount_words(int(m.group(1).replace(",", "")))
    last = words[-1]
    if last in director.ONES[1:]:
        words[-1] = director.ORDINALS[director.ONES.index(last)]
    else:
        words[-1] = last[:-1] + "ieth" if last.endswith("y") else last + "th"
    return " ".join(words)


def as_words(text, lang):
    """The last figures in a wording, put into words (the rules in director.py have already done the rest)."""
    if lang == "en":
        return _ORDINAL.sub(_ordinal, text)
    if lang == "bn":
        text = re.sub(r"(?<=\d)\s?%", " শতাংশ", text)
        text = re.sub(r"₹\s?(\d+(?:,\d+)*(?:\.\d+)?(?:\s(?:কোটি|লক্ষ|লাখ|হাজার))*)", r"\1 টাকা", text)
        text = re.sub(r"(?<![\d:])(\d{1,2}):(\d\d)(?![\d:])", lambda m: m.group(1) + "টা" + ("" if m.group(2) == "00" else " " + m.group(2)), text)
        text = re.sub(r"(?<=\d)\s?[-–]\s?(?=\d)", " থেকে ", text)
        return _BN_FIGURE.sub(_bn_number, text)
    return text


# ---------------------------------------------------------------- the comparison, after it

def _plain(word):
    """One spelling for the forms a transcript may choose between: dots under letters, nasal signs, long u."""
    w = unicodedata.normalize("NFD", word.lower())
    for a, b in (("\u093c", ""), ("\u09bc", ""), ("\u0901", "\u0902"), ("\u0981", ""), ("ঊ", "উ"), ("\u200c", ""), ("\u200d", "")):
        w = w.replace(a, b)
    return w


_UNIT = {}                                                    # word -> 0 to 99
for _list in (director.ONES, director.HI, BN):
    for _i, _w in enumerate(_list):
        _UNIT[_plain(_w)] = _i
for _i, _w in enumerate(director.TENS):
    if _w:
        _UNIT[_w] = _i * 10
for _i, _w in enumerate(director.ORDINALS):
    if _w and "-" not in _w:
        _UNIT[_w] = _i
for _i, _w in enumerate("fortieth fiftieth sixtieth seventieth eightieth ninetieth".split()):
    _UNIT[_w] = 40 + 10 * _i
for _w, _i in (("छः", 6), ("छ", 6), ("छे", 6), ("पांच", 5), ("दू", 2), ("দু", 2), ("বিশ", 20), ("ত্রিশ", 30), ("এগার", 11), ("তের", 13),
               ("চোদ্দ", 14), ("চৌদ্দ", 14), ("পনের", 15), ("ষোল", 16), ("সতের", 17), ("আঠার", 18), ("ঊনাশি", 79), ("উনআশি", 79),
               ("অষ্টাশি", 88), ("পয়ত্রিশ", 35), ("পয়তাল্লিশ", 45), ("পয়ষট্টি", 65), ("इक्यावान", 51), ("उन्यासी", 79), ("नवासी", 89)):
    _UNIT[_plain(_w)] = _i
# English number words in a Hindi line may come back in either script (1 Jan 2027)
for _i, _w in enumerate("थ्री फोर फाइव सिक्स सेवन एट नाइन टेन".split()):
    _UNIT[_plain(_w)] = 3 + _i
for _i, _w in enumerate("फर्स्ट सेकंड थर्ड फोर्थ फिफ्थ".split()):
    _UNIT[_plain(_w)] = 1 + _i
_SCALE = {}
for _n, _words in ((100, "hundred hundredth सौ শত"), (1000, "thousand thousandth हज़ार হাজার"), (100000, "lakh lac लाख লাখ লক্ষ"),
                   (10000000, "crore cr करोड़ কোটি"), (1000000, "million मिलियन মিলিয়ন"), (1000000000, "billion बिलियन अरब বিলিয়ন"),
                   (1000000000000, "trillion ट्रिलियन ট্রিলিয়ন")):
    for _w in _words.split():
        _SCALE[_plain(_w)] = _n
_PLURAL_SCALE = {"lakhs": 100000, "lacs": 100000, "crores": 10000000}                    # numbers only after a number
_POINT = {_plain(w) for w in ("point", "दशमलव", "দশমিক")}
_REPEAT = {"double": 2, "triple": 3}
_ROMAN = {"II": 2, "III": 3, "IV": 4, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "XI": 11, "XII": 12, "XIII": 13, "XIV": 14, "XV": 15}
_TOKEN = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?|[^\W\d_]+(?:[\u0900-\u0963\u0971-\u09E3\u200c\u200d’']*[^\W\d_]*)*", re.U)
_BN_END = re.compile(r"^(.+?)(টি|টা|টে|জন|টির|টায়|টার)$")


def _unit_of(word):
    w = _plain(word)
    if w in _UNIT:
        return _UNIT[w]
    m = _BN_END.match(w)
    if m and m.group(1) in _UNIT:
        return _UNIT[m.group(1)]
    return None


def _bn_hundreds(word):
    """পাঁচশো, উনিশশো, একশ -> 5, 19, 1."""
    w = _plain(word)
    for end in (_plain("শো"), "শ"):
        if w.endswith(end) and len(w) > len(end):
            stem = w[:-len(end)]
            n = _UNIT.get(stem) or {"ছ": 6, "ন": 9}.get(stem)
            if n:
                return n
    return None


def split(text):
    """(numbers, words): every number in the text as one string of digits, in order, whatever way it was written
    ("₹5,900 crore", "five thousand nine hundred crore rupees" -> the same), and all the other words."""
    text = unicodedata.normalize("NFC", text).translate(_ASCII)
    numbers, words = [], []
    total = cur = None                    # the number being put together: total + cur
    last = 0                              # the size of the last piece added to cur: only a smaller one may follow
    point = None                          # digits after a spoken point
    repeat = 1

    def close():
        nonlocal total, cur, last, point
        if total is not None or cur is not None:
            n = (total or 0) + (cur or 0)
            if point:
                n = n + Decimal("0." + point)
            numbers.append(format(Decimal(n).normalize(), "f"))
        total = cur = point = None
        last = 0

    ended = 0
    for m in _TOKEN.finditer(text):
        tok = m.group(0)
        if last and re.search(r"[,.;:!?\u0964]", text[ended:m.start()]):      # "nineteen hundred, two thousand"
            close()
        ended = m.end()
        if tok[0].isdigit():
            if total is not None and cur is None and "," not in tok and "." not in tok and tok[0] != "0" and int(tok) < last:
                cur, last = Decimal(tok), 1                       # "2 lakh 50 thousand"
                continue
            close()
            digits = tok.replace(",", "")
            zeros = len(digits) - len(digits.lstrip("0"))
            if "." not in digits and zeros:                       # 007, 011: the noughts are said
                numbers.extend("0" * (zeros if digits.strip("0") else len(digits)))
                digits = digits.lstrip("0")
                if not digits:
                    continue
            cur, last = Decimal(digits), 1
            continue
        w = _plain(tok)
        busy = total is not None or cur is not None
        if w in _REPEAT:
            close()
            repeat = _REPEAT[w]
            words.append(w)
            continue
        if w in _POINT and busy and point is None:
            point = ""
            continue
        if w == "and" and busy and last >= 100 and point is None:  # "nine hundred and sixty"
            words.append(w)
            continue
        if w == "oh" and busy:
            close()
            numbers.append("0")
            continue
        unit = _ROMAN.get(tok) if tok in _ROMAN else _unit_of(tok)
        if unit is not None:
            if repeat > 1 and unit < 10:
                close()
                numbers.extend([str(unit)] * repeat)
                words.pop()
                repeat = 1
                continue
            if point is not None and unit < 10:
                point += str(unit)
                continue
            fits = busy and point is None and (last >= 100 or (last >= 20 and last % 10 == 0 and 0 < unit < 10)) and unit > 0
            if not fits:
                close()
            cur = (cur or 0) + unit
            last = unit or 1
            continue
        repeat = 1
        hundreds = _bn_hundreds(tok)
        if hundreds:
            if not (busy and last >= 1000 and point is None):
                close()
            cur, last = (cur or 0) + hundreds * 100, 100
            continue
        scale = _SCALE.get(w) or (_PLURAL_SCALE.get(w) if busy else None)
        if scale:
            if point:
                cur = (cur or 0) + Decimal("0." + point)
            point = None
            if scale == 100:
                cur = (cur if cur is not None else 1) * 100
            elif total is None or scale > total:
                whole = (total or 0) + (cur or 0)
                total, cur = (whole or 1) * scale, None
            else:
                total, cur = total + (cur if cur is not None else 1) * scale, None
            last = scale
            continue
        close()
        words.append(w)
    close()
    merged = []                           # "E P F O" and "EPFO" are the same word
    single = False
    for w in words:
        one = len(w) == 1 and w.isascii()
        if one and single:
            merged[-1] += w
        else:
            merged.append(w)
        single = one
    return "".join(numbers), merged


_LATIN = re.compile("[a-z]")
_BLOCK = 5                                # this many words in a row added or dropped: not the text


def misfit(wording, heard, lang="en"):
    """"" when what was heard is what was to be read, else why not."""
    if lang in ("hi", "hg"):                                 # a listener may write an English word in either script
        wording, heard = hinglish.spell(wording), hinglish.spell(heard)
    want_n, want = split(wording)
    got_n, got = split(heard)
    if want_n != got_n:
        return "figures differ"
    if not want:
        return "" if len(got) < _BLOCK else "words added"
    if abs(len(got) - len(want)) > max(_BLOCK, len(want) * 0.15):
        return "words added" if len(got) > len(want) else "words dropped"
    same = 0.0
    for op, a, b, c, d in SequenceMatcher(None, want, got, autojunk=False).get_opcodes():
        if op == "equal":
            same += b - a
            continue
        if (d - c) - (b - a) >= _BLOCK:
            return "words added"
        if (b - a) - (d - c) >= _BLOCK:
            return "words dropped"
        x, y = "".join(want[a:b]), "".join(got[c:d])            # spelt another way, or split in two
        if x and y:
            near = SequenceMatcher(None, x, y, autojunk=False).ratio()
            if lang in ("hi", "hg") and _LATIN.search(x + y):        # compared by sound: Shillong, शिलॉन्ग
                near = max(near, SequenceMatcher(None, hinglish.sound(x), hinglish.sound(y), autojunk=False).ratio())
            same += (b - a) * near
    return "" if same / len(want) >= 0.75 else "words differ"
