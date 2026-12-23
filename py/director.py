# -*- coding: utf-8 -*-
"""The rule-based reading director. Runs entirely on this Mac.

Given one sentence it decides how each number, code and abbreviation is read,
and (for masked reading) which pieces are sensitive and must never be sent out.

    lang, parts = parse(sentence, mask_names=True)

parts is a list of:
    {"t": "text", "s": "..."}                         ordinary wording
    {"t": "name", "raw": "..."}                       a person or proper name
    {"t": "item", "kind": ..., "raw": ..., "groups": [[(kind, token, lang)]],
     "sensitive": bool, "label": "[AMOUNT]"}          a number, code or date

This is the certain, never-guessing layer. Judgement calls that need real
understanding (is a bare number a price or an ID?) are approximated here and
are the job of the AI brain later.
"""
import os
import re
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
NAMES_FILE = os.path.join(HERE, "always_mask.txt")

# ---------------------------------------------------------------- English words

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
        "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
        "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
ORDINALS = ["", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth",
            "ninth", "tenth", "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth",
            "sixteenth", "seventeenth", "eighteenth", "nineteenth", "twentieth", "twenty-first",
            "twenty-second", "twenty-third", "twenty-fourth", "twenty-fifth", "twenty-sixth",
            "twenty-seventh", "twenty-eighth", "twenty-ninth", "thirtieth", "thirty-first"]
MONTHS = ["", "January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
UNITS_EN = {"cr": "crore", "crore": "crore", "crores": "crore", "lakh": "lakh", "lakhs": "lakh",
            "lac": "lakh", "lacs": "lakh", "thousand": "thousand", "million": "million",
            "billion": "billion", "trillion": "trillion"}

# ---------------------------------------------------------------- Hindi words

HI = ("शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस "
      "बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस "
      "तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस "
      "चालीस इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास "
      "पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ "
      "साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर "
      "सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी "
      "अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी "
      "नब्बे इक्यानवे बानवे तिरानवे चौरानवे पंचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे").split()
assert len(HI) == 100
MONTHS_HI = ["", "जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त",
             "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]
UNITS_HI = {"करोड़": "करोड़", "लाख": "लाख", "हज़ार": "हज़ार", "हजार": "हज़ार",
            "cr": "करोड़", "crore": "करोड़", "crores": "करोड़", "lakh": "लाख", "lakhs": "लाख",
            "lac": "लाख", "lacs": "लाख", "thousand": "हज़ार", "trillion": "ट्रिलियन"}


def unit_parts(unit):
    """"Lakh crore." -> ["lakh", "crore"]."""
    return [u for u in re.split(r"[\s\-]+", (unit or "").lower().rstrip(".")) if u]


def below_100(n):
    if n < 20:
        return [ONES[n]]
    return [TENS[n // 10]] + ([ONES[n % 10]] if n % 10 else [])


def amount_words(n):
    """400064 -> four lakh and sixty four (Indian system)."""
    if n == 0:
        return ["zero"]
    out = []
    for size, word in ((10000000, "crore"), (100000, "lakh"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            q, n = divmod(n, size)
            out += (amount_words(q) if q >= 100 else below_100(q)) + [word]
    if n:
        if out:
            out.append("and")
        out += below_100(n)
    return out


def amount_words_hi(n):
    if n == 0:
        return [HI[0]]
    out = []
    for size, word in ((10000000, "करोड़"), (100000, "लाख"), (1000, "हज़ार"), (100, "सौ")):
        if n >= size:
            q, n = divmod(n, size)
            out += (amount_words_hi(q) if q >= 100 else [HI[q]]) + [word]
    if n:
        out.append(HI[n])
    return out


def year_words(y):
    if 2000 <= y <= 2009:
        return ["two", "thousand"] + ([ONES[y - 2000]] if y > 2000 else [])
    head, tail = divmod(y, 100)
    out = below_100(head)
    if tail == 0:
        return out + ["hundred"]
    return out + (["oh", ONES[tail]] if tail < 10 else below_100(tail))


def year_words_hi(y):
    """A year the way Hindi newsreaders say it: 1968 -> उन्नीस सौ अड़सठ, 1900 -> उन्नीस सौ, 2024 -> दो हज़ार चौबीस.
    (Said as an amount, "एक हज़ार नौ सौ अड़सठ", it is heard as a count, not a year.)"""
    if 1100 <= y <= 1999:
        head, tail = divmod(y, 100)
        return [HI[head], "सौ"] + ([HI[tail]] if tail else [])
    return amount_words_hi(y)


def year_spoken(y, lang):
    return year_words_hi(y) if lang == "hi" else year_words(y)


def digit_groups(digits, groups, collapse):
    """Returns groups of English digit words. With collapse, 400064 -> four, triple zero, six, four."""
    result, pos = [], 0
    for size in groups:
        part = digits[pos: pos + size]
        pos += size
        if not part:
            break
        words, i = [], 0
        while i < len(part):
            run = 1
            while i + run < len(part) and part[i + run] == part[i]:
                run += 1
            d = ONES[int(part[i])]
            if collapse and run >= 3:
                words += ["triple", d]
                i += 3
            elif collapse and run == 2:
                words += ["double", d]
                i += 2
            else:
                words.append(d)
                i += 1
        result.append(words)
    return result


def code_groups(code):
    """MP/2024-25/AST -> [[M,P],[slash],[2,0,2,4],[hyphen],[2,5],[slash],[A,S,T]] as (kind, token)."""
    groups = []
    for part in re.findall(r"[A-Za-z]+|\d+|[^A-Za-z\d\s]", code):
        if part.isdigit():
            groups.append([("word", ONES[int(c)]) for c in part])
        elif part.isalpha():
            groups.append([("letter", c.upper()) for c in part])
        else:
            name = {"/": "slash", "-": "hyphen", ".": "dot", "_": "underscore", "#": "hash"}.get(part)
            if name:
                groups.append([("word", name)])
    return groups


# ---------------------------------------------------------------- finding items

AMOUNT = re.compile(
    r"(?:₹|Rs\.?|INR|रु\.?|रुपये)\s?(\d+(?:,\d+)*(?:\.\d+)?)"
    # one unit word, or an Indian pair taken together ("1.2 lakh crore", "5 thousand cr"): split, it would be read as
    # "one point two lakh rupees crore". A full stop is taken only as part of "cr." in mid-sentence.
    r"(?:\s?((?:(?:thousand|lakhs?|lacs?|लाख|हज़ार|हजार)(?:\s+|\s?-\s?)(?:crores?|cr|करोड़))|"
    r"crores?|cr|lakhs?|lacs?|thousand|million|billion|trillion|करोड़|लाख|हज़ार|हजार)"
    # not "\b": that fails after करोड़, which ends in a combining mark
    r"(?![A-Za-z\u0900-\u0963])(?:(?<=cr)\.(?=\s+(?-i:[a-z0-9(])))?)?"
    r"(?:\s?/-)?", re.I)
CODE = re.compile(
    r"(?<![A-Za-z0-9])(?=[A-Z0-9/\-]*[A-Z])(?=[A-Z0-9/\-]*\d)[A-Z0-9]+(?:[/\-][A-Z0-9]+)*(?![A-Za-z0-9])")
MON = (r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
       r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
DATE = re.compile(r"(?<![A-Za-z0-9/])(\d{1,2})\s?([/.\-])\s?(\d{1,2})\s?\2\s?(\d{4}|\d{2})(?![A-Za-z0-9/])")
DATE_ISO = re.compile(r"(?<![A-Za-z0-9/])((?:19|20)\d\d)-(\d{1,2})-(\d{1,2})(?![A-Za-z0-9/])")
DATE_DMY = re.compile(r"(?<![A-Za-z0-9/])(\d{1,2})(?:st|nd|rd|th)?[\s\-]+" + MON +
                      r"(?:\.(?=,?\s*['\d]))?(?:,?[\s\-]+((?:19|20)\d\d|'?\d\d)(?!\d))?(?![A-Za-z])")
DATE_MDY = re.compile(r"(?<![A-Za-z])" + MON + r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?!\d)(?:,?\s+((?:19|20)\d\d)(?!\d))?")
TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?:\s?([AaPp])(?:\.[Mm]\.|[Mm]\b))?(?![\d:])")
PHONE = re.compile(r"(?:\+91[\s\-]?)?(?<!\d)[6-9]\d{9}(?!\d)|(?<![\d.,/\-])0\d{2,4}\s?[\-\s]\s?\d{6,8}(?!\d)")   # a mobile, or 011-23456789
LONG = re.compile(r"(?<!\d)\d{4}(?:[ \-]\d{2,4}){1,4}(?!\d)|(?<!\d)\d{9,}(?!\d)")
YEAR_RANGE = re.compile(r"(?<![\d\-])((?:19|20)\d\d)[\-–](\d\d)(?![\d\-])")
PERCENT = re.compile(r"(?<![\d.,])(\d+(?:,\d+)*(?:\.\d+)?)\s?(?:%|percent\b|प्रतिशत)")
NUMBER = re.compile(r"(?<![\d.,A-Za-z])\d+(?:,\d+)*(?:\.\d+)?(?![\dA-Za-z])")
PIN_HINT = re.compile(r"(pin|postal|zip|पिन)[\s\w:.\-,]{0,22}$", re.I)


def _w(words, lang="en"):
    return [("word", w, lang) for w in words]


def _number_tokens(numtext, lang):
    """'1,25,000.50' -> cardinal words (+ point digits)."""
    whole, _, frac = numtext.replace(",", "").partition(".")
    n = int(whole or 0)
    if lang == "hi":
        out = amount_words_hi(n)
        if frac:
            out += ["दशमलव"] + [HI[int(c)] for c in frac]
    else:
        out = amount_words(n)
        if frac:
            out += ["point"] + [ONES[int(c)] for c in frac]
    return _w(out, lang)


def _digits(digits, groups, collapse, lang):
    if lang == "hi":
        out, pos = [], 0
        for size in groups:
            part = digits[pos: pos + size]
            pos += size
            if part:
                out.append(_w([HI[int(c)] for c in part], "hi"))
        return out
    return [_w(g) for g in digit_groups(digits, groups, collapse)]


def _item(kind, raw, groups, sensitive, label):
    # `sensitive` is kept for reference, but every number, date, time and code is now
    # treated as private: in a masked reading no figure ever leaves this Mac.
    return {"t": "item", "kind": kind, "raw": raw, "groups": groups, "sensitive": True, "label": label}


# An amount that was read from a photo and may have lost its rupee sign: written "₹?14,550" by extract.py.
# The figure may be wrong (the sign is often read as a digit), so it is never spoken: "amount unclear".
UNCLEAR = re.compile(r"\u20b9\?\s?\d+(?:,\d+)*(?:\.\d+)?")


def _make_unclear(m, lang, before):
    words = ["राशि", "साफ़", "नहीं", "है"] if lang == "hi" else ["amount", "unclear"]
    # the words say nothing about the figure, so they need no hiding: they go in with the sentence
    return dict(_item("unclear", m.group(0), [_w(words, lang)], True, "[AMOUNT UNCLEAR]"), sensitive=False)


def _make_amount(m, lang, before):
    tokens = _number_tokens(m.group(1), lang)
    words = [(UNITS_HI if lang == "hi" else UNITS_EN).get(u, u) for u in unit_parts(m.group(2))]
    if words:
        tokens += _w(words, lang)
    tokens += _w(["रुपये" if lang == "hi" else "rupees"], lang)
    return _item("amount", m.group(0), [tokens], True, "[AMOUNT]")


def _make_code(m, lang, before):
    groups = [[(k, t, "en") for k, t in g] for g in code_groups(m.group(0))]
    if len(m.group(0)) < 5:      # "Q2", "A4": too short to identify anything
        tokens = [t for g in groups for t in g]
        return _item("code", m.group(0), [tokens], False, "[CODE]")
    return _item("code", m.group(0), groups, True, "[CODE]")


def _date_item(raw, d, mo, y, lang):
    """y may be None for a date written without a year."""
    if not (1 <= d <= 31 and 1 <= mo <= 12):
        return None
    if y is not None and y < 100:
        y += 2000 if y < 70 else 1900
    if lang == "hi":
        groups = [_w([HI[d], MONTHS_HI[mo]], "hi")]
        if y is not None:
            groups.append(_w(year_words_hi(y), "hi"))
    else:
        groups = [_w(["the", ORDINALS[d], "of", MONTHS[mo]])]
        if y is not None:
            groups.append(_w(year_words(y)))
    return _item("date", raw, groups, True, "[DATE]")


def _month_number(name):
    return [m[:3] for m in MONTHS].index(name[:3])


def _make_date(m, lang, before):
    d, mo, y = int(m.group(1)), int(m.group(3)), int(m.group(4))
    if mo > 12 and d <= 12:          # written month first, American style
        d, mo = mo, d
    return _date_item(m.group(0), d, mo, y, lang)


def _make_date_iso(m, lang, before):
    return _date_item(m.group(0), int(m.group(3)), int(m.group(2)), int(m.group(1)), lang)


def _make_date_dmy(m, lang, before):
    y = int(m.group(3).lstrip("'")) if m.group(3) else None
    return _date_item(m.group(0), int(m.group(1)), _month_number(m.group(2)), y, lang)


def _make_date_mdy(m, lang, before):
    y = int(m.group(3)) if m.group(3) else None
    return _date_item(m.group(0), int(m.group(2)), _month_number(m.group(1)), y, lang)


def _make_time(m, lang, before):
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return None
    if lang == "hi":
        tokens = _w([HI[h], "बजे"] if mi == 0 else [HI[h], "बजकर", HI[mi], "मिनट"], "hi")
    else:
        words = below_100(h) + (["o'clock"] if mi == 0 and not m.group(3)
                                else [] if mi == 0
                                else ["oh", ONES[mi]] if mi < 10 else below_100(mi))
        tokens = _w(words)
        if m.group(3):
            tokens += [("letter", m.group(3).upper(), "en"), ("letter", "M", "en")]          # the server says a lone A as "A."
    return _item("time", m.group(0), [tokens], False, "[TIME]")


def _make_phone(m, lang, before):
    raw = m.group(0)
    digits = re.sub(r"\D", "", raw)
    groups = []
    if raw.startswith("+"):
        groups.append(_w(["plus"]) + _digits(digits[:2], [2], False, lang)[0])
        digits = digits[2:]
    code = len(re.match(r"\d+", raw).group(0)) if digits.startswith("0") and raw[0] == "0" else 0
    groups += _digits(digits, [code, 4, 4] if code else [3, 3, 4], not code, lang)
    return _item("phone", raw, groups, True, "[PHONE NUMBER]")


def _make_long(m, lang, before):
    digits = re.sub(r"\D", "", m.group(0))
    if len(digits) < 9:
        return None
    sizes = [4] * ((len(digits) + 3) // 4)
    return _item("digits", m.group(0), _digits(digits, sizes, False, lang), True,
                 "[NUMBER, %d digits]" % len(digits))


def _make_year_range(m, lang, before):
    if lang == "hi":
        groups = [_w(year_words_hi(int(m.group(1))), "hi"), _w([HI[int(m.group(2))]], "hi")]
    else:
        groups = [_w(year_words(int(m.group(1)))), _w(below_100(int(m.group(2))))]
    return _item("year", m.group(0), groups, False, "[YEAR]")


FY = re.compile(r"\bFY\s?'?((?:19|20)\d\d|\d\d)(?:\s?[\-–/]\s?((?:19|20)\d\d|\d\d))?(?![\w])")


def _make_fy(m, lang, before):
    y = int(m.group(1))
    y += 2000 if y < 100 else 0
    words = (["वित्त", "वर्ष"] if lang == "hi" else ["financial", "year"]) + year_spoken(y, lang)
    groups = [_w(words, lang)]
    if m.group(2):
        z = int(m.group(2)) % 100
        groups.append(_w([HI[z]] if lang == "hi" else below_100(z), lang))
    return _item("year", m.group(0), groups, False, "[YEAR]")


def _make_percent(m, lang, before):
    tokens = _number_tokens(m.group(1), lang) + _w(["प्रतिशत" if lang == "hi" else "percent"], lang)
    return _item("percent", m.group(0), [tokens], False, "[PERCENT]")


# Whether a four-digit number is a year or a count is decided by the words around it, as a reader would:
# "in 1968", "since 1857", "March 1968", "सन 1857" -> a year; "2024 visitors", "1500 km", "2000 से अधिक" -> a count.
_MONTH_NAMES = r"January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec"
YEAR_BEFORE = re.compile(r"(?:\b(?:[Ii]n|[Ss]ince|[Uu]ntil|[Tt]ill|[Bb]y|[Dd]uring|[Cc]irca|c\.|[Yy]ear|" + _MONTH_NAMES +
                         r")|सन|साल|वर्ष|ईस्वी)\.?,?\s*$")
YEAR_BEFORE_WEAK = re.compile(r"(?:\b(?:of|before|after|between|mid|early|late|summer|winter|spring|autumn|monsoon|"
                              r"batch|class|vintage|edition|season|the)|[\-–])\s*$", re.I)
COUNT_AFTER = re.compile(r"^\s*(?:(?:people|persons|men|women|children|kids|staff|police|personnel|crores?|lakhs?|thousand|"
                         r"million|billion|km|kms|kilomet(?:re|er)s?|met(?:re|er)s?|kg|kgs|kilos?|grams?|tonnes?|tons?|"
                         r"acres?|hectares?|feet|ft|sq|square|miles?|rupees?|dollars?|years?|months?|weeks?|days?|hours?|"
                         r"minutes?|seconds?|times|degrees?|per|percent|odd|plus)\b|%|-odd\b|"
                         r"(?:लोग|लोगों|व्यक्ति|रुपये|रुपए|रुपयों|किलोमीटर|किमी|किलो|मीटर|फ़ुट|फुट|एकड़|हेक्टेयर|साल|वर्ष|"
                         r"महीने|दिन|घंटे|मिनट|गुना|बार|प्रतिशत|से\s+(?:अधिक|ज़्यादा|ज्यादा|कम|ऊपर))(?![\u0900-\u097F]))")
_PLURAL_AFTER = re.compile(r"^\s+([a-z][a-z\-]*[a-z]s)\b")
_NOT_PLURAL = {"was", "is", "has", "does", "as", "its", "his", "hers", "this", "thus", "plus", "always", "perhaps",
               "across", "less", "unless", "whereas", "towards", "besides", "afterwards", "us", "yes", "sometimes",
               "nevertheless", "regardless", "ours", "theirs", "yours", "seems", "becomes", "remains", "marks",
               "sees", "saw", "brings", "gives", "makes", "takes", "means", "begins", "ends", "comes", "goes"}


def year_or_count(n, before, after):
    """'year', 'count' or None (no clue: the caller's default)."""
    after_count = bool(COUNT_AFTER.match(after))
    plural = _PLURAL_AFTER.match(after)
    if plural and plural.group(1) not in _NOT_PLURAL:
        after_count = True
    if 1000 <= n <= 2099 and YEAR_BEFORE.search(before) and not COUNT_AFTER.match(after):
        return "year"
    if after_count:
        return "count"
    if 1000 <= n <= 2099 and YEAR_BEFORE_WEAK.search(before):
        return "year"
    return None


def _make_number(m, lang, before, after=""):
    raw = m.group(0)
    plain = "," not in raw and "." not in raw
    n_digits = len(re.sub(r"\D", "", raw.split(".")[0]))
    if plain and n_digits == 6:
        # A bare six-digit number is nearly always a PIN code, OTP or reference.
        return _item("digits", raw, _digits(raw, [6], True, lang), True, "[NUMBER, 6 digits]")
    if plain and n_digits >= 7:
        sizes = [4] * ((n_digits + 3) // 4)
        return _item("digits", raw, _digits(raw, sizes, False, lang), True,
                     "[NUMBER, %d digits]" % n_digits)
    if plain and n_digits == 4 and PIN_HINT.search(before):
        return _item("digits", raw, _digits(raw, [4], False, lang), True, "[NUMBER, 4 digits]")
    if plain and n_digits == 4:
        kind = year_or_count(int(raw), before, after)
        if kind == "year" or (kind is None and 1900 <= int(raw) <= 2099):
            return _item("year", raw, [_w(year_spoken(int(raw), lang), lang)], False, "[YEAR]")
    value = int(raw.replace(",", "").split(".")[0])
    return _item("number", raw, [_number_tokens(raw, lang)], value >= 1000, "[NUMBER]")


FINDERS = [(UNCLEAR, _make_unclear), (AMOUNT, _make_amount), (DATE, _make_date), (DATE_ISO, _make_date_iso),
           (DATE_DMY, _make_date_dmy), (DATE_MDY, _make_date_mdy), (FY, _make_fy), (CODE, _make_code), (TIME, _make_time),
           (PHONE, _make_phone), (YEAR_RANGE, _make_year_range), (LONG, _make_long),
           (PERCENT, _make_percent), (NUMBER, _make_number)]

# ---------------------------------------------------------------- e-mail addresses, web links and handles
# Looked for only when masking. They often carry a person's name, so in a Masked reading they are never sent as wording
# (to Google or to the AI brain): they are spelled out from single letters, digits, signs and a few common endings.
# Unmasked readings say them exactly as before.

_ADDR = r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]"          # the characters a web address may hold
_ADDR_LAST = r"[A-Za-z0-9\-_~/#@$&*+=%]"                  # ... and may end on: a sentence's own punctuation is left out
_NOT_INSIDE = r"(?<![A-Za-z0-9@._\-/])"
# a full stop after one of these is an abbreviation, not the start of a web ending ("Rs.in lakh")
_ABBREVIATED = (r"(?!(?i:rs|no|nos|etc|viz|vs|sr|dr|mr|mrs|ms|st|jr|ltd|inc|govt|dept|approx|fig|vol|min|max|ref|amt|"
                r"qty)\.)")
_URL_SCHEME = re.compile(r"(?<![A-Za-z0-9])(?:https?|ftp)://%s*%s" % (_ADDR, _ADDR_LAST), re.I)
_URL_WWW = re.compile(_NOT_INSIDE + r"www\d?\.%s*%s" % (_ADDR, _ADDR_LAST), re.I)
_EMAIL = re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]+(?:@|\s@\s|@\s)[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*"
                    r"(?:\.\s?com(?![A-Za-z0-9\-])|\.[A-Za-z]{2,}(?![A-Za-z0-9\-]))")
# an identifier with no ending, such as a UPI ID ("name@okbank")
_AT_ID = re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9][A-Za-z0-9._\-]*@(?!(?i:rs|inr|usd)(?![A-Za-z]))"
                    r"[A-Za-z][A-Za-z0-9]+(?![A-Za-z0-9@])")
_URL_PATH = re.compile(_NOT_INSIDE + r"(?:[A-Za-z0-9\-]+\.)+(?:com|in|org|net|io|co|me|ee|ly|gg|gl|be|tv|ai|app|dev|edu|"
                       r"gov|info|biz|uk|us|page|link|site|online|xyz|so|am|to|bio)/(?:%s*%s)?" % (_ADDR, _ADDR_LAST), re.I)
# a bare site name; its ending must be in small letters, so that "done.In March" is not taken for one
_URL_BARE = re.compile(_NOT_INSIDE + _ABBREVIATED + r"(?:[A-Za-z0-9\-]*[A-Za-z][A-Za-z0-9\-]*\.)+(?<=[A-Za-z0-9\-]{2}\.)"
                       r"(?:co\.in|org\.in|gov\.in|nic\.in|ac\.in|net\.in|co\.uk|com|org|net|gov|edu|in|co|io|ai|app)"
                       r"(?![A-Za-z0-9\-])(?!\.[A-Za-z0-9])")
# not "@7.5%", "@5pm" or "@Rs 500"
_HANDLE = re.compile(r"(?<![A-Za-z0-9_@/])@(?!(?i:rs|inr|usd)(?![A-Za-z_]))"
                     r"(?!\d+(?:\.\d+)?(?i:am|pm|x|k|m|g|kg|l|cr|lakh|st|nd|rd|th|a\.m|p\.m)(?![A-Za-z0-9_]))"
                     r"(?=[0-9_.]*[A-Za-z])[A-Za-z0-9_](?:[A-Za-z0-9_.]*[A-Za-z0-9_])?")

SIGNS = {".": "dot", "@": "at", "_": "underscore", "-": "hyphen", "/": "slash", ":": "colon", "?": "question mark",
         "=": "equals", "&": "and", "#": "hash", "%": "percent", "+": "plus", "~": "tilde", "!": "exclamation mark",
         "$": "dollar", "'": "apostrophe", "(": "open bracket", ")": "close bracket", "[": "open square bracket",
         "]": "close square bracket", "*": "star", ",": "comma", ";": "semicolon"}
# said as words, and only in the part that names the site: everywhere else it is letter by letter
SAID_WHOLE = ("com org net gov edu in co gmail yahoo hotmail outlook rediffmail icloud linkedin instagram "
              "facebook twitter youtube").split()
ADDRESS_KINDS = ("email", "link", "handle")


def address_groups(raw, kind):
    """The spoken pieces of an address, in order: nothing in it is left out except spaces, a closing slash and a leading
    "https://"."""
    text = re.sub(r"\s", "", raw)
    text = re.sub(r"^(?:https?|ftp)://", "", text, flags=re.I).rstrip("/") or text
    if kind == "email":
        start, end = text.rfind("@") + 1, len(text)
    elif kind == "link":
        start, end = 0, len(re.match(r"[^/?#:]*", text).group(0))
    else:
        start = end = 0
    groups = []
    for m in re.finditer(r"[A-Za-z]+|[0-9]+|.", text):
        piece = m.group(0)
        if re.fullmatch(r"[A-Za-z]+", piece):
            if start <= m.start() < end and piece.lower() in SAID_WHOLE:
                groups.append([("word", piece.lower(), "en")])
            else:
                groups.append([("letter", c.upper(), "en") for c in piece])
        elif re.fullmatch(r"[0-9]+", piece):
            groups.append([("word", ONES[int(c)], "en") for c in piece])
        else:
            groups.append([("word", SIGNS[piece], "en")])
    return groups


def _address(kind, label):
    def make(m, lang, before):
        return _item(kind, m.group(0), address_groups(m.group(0), kind), True, label)
    return make


ADDRESS_FINDERS = [(_URL_SCHEME, _address("link", "[LINK]")), (_URL_WWW, _address("link", "[LINK]")),
                   (_EMAIL, _address("email", "[EMAIL]")), (_AT_ID, _address("email", "[EMAIL]")),
                   (_URL_PATH, _address("link", "[LINK]")), (_URL_BARE, _address("link", "[LINK]")),
                   (_HANDLE, _address("handle", "[HANDLE]"))]


def blank_addresses(text):
    """The text with addresses overwritten by full stops, the same length: for judging the wording around them."""
    for pattern, _ in ADDRESS_FINDERS:
        text = pattern.sub(lambda m: "." * len(m.group(0)), text)
    return text


def has_address(text):
    return blank_addresses(text) != text


# ---------------------------------------------------------------- abbreviations

ABBREVIATIONS = [
    (r"\bDr\.", "Doctor"), (r"\bMr\.", "Mister"), (r"\bMrs\.", "Missus"), (r"\bMs\.", "Miss"),
    (r"\bSmt\.", "Shrimati"), (r"\bProf\.", "Professor"),
    (r"\bapprox\.", "approximately"), (r"\bgovt\.", "government"), (r"\bGovt\.", "Government"),
    (r"\bi\.e\.,?", "that is,"), (r"\be\.g\.,?", "for example,"), (r"\bvs\.?(?=\s)", "versus"),
    (r"\betc\.", "et cetera"), (r"\bNo\.(?=\s?$)", "number"), (r"\bw\.e\.f\.?", "with effect from"),
    (r"\b[Aa]/[Cc]\b", "account"), (r"\bLtd\.?(?=\W|$)", "Limited"), (r"\bPvt\.?(?=\W|$)", "Private"),
    (r"\bFY\b", "financial year"), (r"\b[Dd]t\.", "dated"), (r"\b[Dd]td\.", "dated"),
    (r"\b[Rr]ef\.", "reference"), (r"\bNo\.(?=\s?[A-Z0-9\[{])", "number"), (r"\bNos\.", "numbers"),
    (r"\b[Dd]ept\.", "department"), (r"\b[Aa]mt\.", "amount"), (r"\bA/C\b", "account"),
    (r"\b[Ss]/[Oo]\b", "son of"), (r"\b[Dd]/[Oo]\b", "daughter of"), (r"\b[Ww]/[Oo]\b", "wife of"),
    (r"\b[Cc]/[Oo]\b", "care of"), (r"\b[Rr]/[Oo]\b", "resident of"), (r"\bno\.\s*$", "number "), (r"\s[–—]\s|\s-\s", ", "), (r"(?<=[a-z])/(?=[a-z])", " or "), (r"\bRs\.?(?=\W|$)", "rupees"), (r"\bcr\.", "crore"),
    (r"\s&\s", " and "),
]
ABBREVIATIONS = [(re.compile(p), r) for p, r in ABBREVIATIONS]
CAPS = re.compile(r"(?<![A-Za-z])[A-Z]{2,}(?![A-Za-z])")
ALWAYS_SPELL = {"US", "UK", "MP", "ID", "TV", "PC", "HR", "AC", "IT", "UP", "AI", "AR", "VR", "ML", "EV", "PR", "VP",
                "PM", "IP", "PG", "UG", "DM", "GM", "OS", "UX", "UI", "BI"}
# A lone "A" is swallowed or read as the article "a" ("uh"); respelled "ay" the voice says "eye". Measured with Google's
# voices and the Mac's own speech recogniser: "A." (with the full stop) is read as the letter name, for both voices.
LETTER_SOUND = {"A": "A."}


def spell_out(w):
    """RBI -> "R B I", AI -> "A. I.": the letters, one at a time. Once one letter needs its full stop, all of them take it."""
    letters = list(w.upper())
    if any(c in LETTER_SOUND for c in letters):
        return " ".join(c + "." if c not in LETTER_SOUND else LETTER_SOUND[c] for c in letters)
    return " ".join(letters)
SAY_AS_WORD = {"PIN", "PAN", "NASA", "ISRO", "SEBI", "NATO", "AIDS", "COVID", "SIM", "NEFT",
               "IMPS", "NRI", "OK"}
SPELLED = {"HDFC", "ICICI", "IFSC", "RTGS", "EPFO", "CBSE", "ICSE", "IRCTC", "UIDAI", "GSTIN",
           "NSDL", "CDSL", "NABARD", "IRDAI", "MSME", "KYC", "RBI", "SBI", "LIC", "UPI", "EMI",
           "ATM", "OTP", "GST", "TDS", "PPF", "EPF", "NPS", "FIR", "CEO", "CFO"}
SHORT_NAMES = {"LAL", "RAM", "DEV", "RAJ", "JAI", "OM", "DAS", "RAO", "ROY", "SEN", "DEY", "JHA", "ALI"}
_dictionary = None


def _known(word):
    """Is this an ordinary English word (allowing for common endings)?"""
    global _dictionary
    if _dictionary is None:
        _dictionary = set()
        try:
            with open("/usr/share/dict/words") as f:
                for line in f:
                    w = line.strip()
                    if w and w.islower():
                        _dictionary.add(w)
        except OSError:
            pass
        _dictionary.update(("ok", "okay", "email", "online", "website", "app", "mobile", "internet",
                            "percent", "crore", "lakh", "rupee", "rupees"))
    w = word.lower().replace("’", "'")
    if w.endswith("'s"):
        w = w[:-2]
    if w in _dictionary:
        return True
    for end, add in (("ies", "y"), ("es", ""), ("s", ""), ("ed", ""), ("ed", "e"), ("d", ""),
                     ("ing", ""), ("ing", "e"), ("ly", ""), ("er", ""), ("er", "e"), ("est", ""),
                     ("ment", ""), ("tion", "te")):
        if w.endswith(end) and len(w) - len(end) >= 3 and (w[: len(w) - len(end)] + add) in _dictionary:
            return True
    return False


def _is_word(caps):
    return _known(caps)


def _pronounceable(w):
    w = w.lower()
    return bool(re.search(r"[aeiou]", w)) and not re.search(r"[^aeiouy]{3,}", w)


PRON_FILE = os.path.join(HERE, "pronunciations.txt")
_pron = {"mtime": None, "rules": []}


def pronunciations():
    """User's own corrections, one per line:  written = how to say it"""
    try:
        mtime = os.path.getmtime(PRON_FILE)
    except OSError:
        return []
    if mtime != _pron["mtime"]:
        rules = []
        with open(PRON_FILE, encoding="utf-8") as f:
            for line in f:
                if "=" in line and not line.startswith("#"):
                    a, b = [x.strip() for x in line.split("=", 1)]
                    if a and b:
                        rules.append((re.compile(r"(?<!\w)%s(?!\w)" % re.escape(a), re.I), b))
        _pron.update(mtime=mtime, rules=rules)
    return _pron["rules"]


def respell(text):
    for pattern, spoken_form in pronunciations():
        text = pattern.sub(spoken_form, text)
    return text


def soften_capitals(text):
    """A heading or a name in capitals is read as normal words, not shouted or spelled out."""
    letters = [c for c in text if c.isalpha() and c.isascii()]
    if len(letters) < 8 or sum(c.isupper() for c in letters) / len(letters) < 0.8:
        return text

    def fix(m):
        w = m.group(0)
        if w in SAY_AS_WORD or w in SPELLED or w in ALWAYS_SPELL:
            return w
        if w.lower() in TITLES:
            return w.capitalize()                       # MR. -> Mr.
        if len(w) <= 3 and not (_known(w) or w in SHORT_NAMES):
            return w                                    # most likely initials
        return w.capitalize()
    return re.sub(r"[A-Z]{2,}", fix, text)


_CLOCK = re.compile(r"(?<=\d)\s?([AaPp])\.?\s?[Mm]\b\.?")
_CLOCK_WORD = re.compile(r"\b([ap])\.m\.?", re.I)
_PLURAL_CAPS = re.compile(r"(?<![A-Za-z])([A-Z]{2,6})(s)(?![A-Za-z])")
_CAPS_SLASH = re.compile(r"(?<=[A-Z])/(?=[A-Z])")


# Text recognition reads "AI" as "Al" (capital A, small L) all the time. Before a lower-case word or a hyphen it is almost
# certainly the acronym ("Al development", "Al-powered"); a person called Al is followed by a capitalised surname.
_OCR_AI = re.compile(r"\bAl(?=-[a-z]|\s+[a-z])")


def expand_abbreviations(text):
    text = _OCR_AI.sub("AI", text)
    text = soften_capitals(respell(text))
    text = re.sub(r"\b(MR|MRS|MS|DR|SMT|SHRI|PROF)\b", lambda m: m.group(0).capitalize(), text)
    for pattern, replacement in ABBREVIATIONS:
        text = pattern.sub(replacement, text)
    # times: "9 am", "5 PM", "10 a.m." -> "9 ay M"; and acronym plurals and slashes (OTAs, LTV/CAC)
    text = _CLOCK.sub(lambda m: " %s M" % LETTER_SOUND.get(m.group(1).upper(), m.group(1).upper()), text)
    text = _CLOCK_WORD.sub(lambda m: "%s M" % LETTER_SOUND.get(m.group(1).upper(), m.group(1).upper()), text)
    text = _CAPS_SLASH.sub(" slash ", text)
    text = _PLURAL_CAPS.sub(lambda m: spell_out(m.group(1)) + "'s" if m.group(1) not in SAY_AS_WORD and not _known(m.group(1)) else m.group(0), text)

    def spell(m):
        w = m.group(0)
        if w in SAY_AS_WORD:
            return w
        if w in ALWAYS_SPELL or w in SPELLED:
            return spell_out(w)
        if _known(w):
            return w if len(w) <= 5 else w.capitalize()
        if len(w) <= 3 and w not in SHORT_NAMES:
            return spell_out(w)                         # RBI, GDP: said letter by letter
        if _pronounceable(w):
            return w.capitalize()                       # KUMAR, RAVI: a name, said as a word
        return spell_out(w)
    return CAPS.sub(spell, text)



# ---------------------------------------------------------------- religious and mythological names (Hindi / Hinglish narration)
# A Hindi speaker does not sound the closing "a" of these names: Krishn, Arjun, Ram, Shiv. Written in Devanagari the voice
# says them that way (written "Krishna" in Latin letters it adds the "a"). Only used when narrating in Hindi or Hinglish.
MYTH = {
    "krishna": "कृष्ण", "arjuna": "अर्जुन", "rama": "राम", "ram": "राम", "shiva": "शिव", "siva": "शिव", "hanuman": "हनुमान",
    "ganesha": "गणेश", "ganesh": "गणेश", "lakshmi": "लक्ष्मी", "sita": "सीता", "radha": "राधा", "durga": "दुर्गा",
    "kali": "काली", "parvati": "पार्वती", "saraswati": "सरस्वती", "vishnu": "विष्णु", "brahma": "ब्रह्मा", "indra": "इंद्र",
    "bhima": "भीम", "bheema": "भीम", "yudhishthira": "युधिष्ठिर", "yudhisthira": "युधिष्ठिर", "nakula": "नकुल", "sahadeva": "सहदेव",
    "karna": "कर्ण", "drona": "द्रोण", "dronacharya": "द्रोणाचार्य", "bhishma": "भीष्म", "duryodhana": "दुर्योधन",
    "dhritarashtra": "धृतराष्ट्र", "gandhari": "गांधारी", "draupadi": "द्रौपदी", "kunti": "कुंती", "abhimanyu": "अभिमन्यु",
    "ravana": "रावण", "lakshmana": "लक्ष्मण", "laxman": "लक्ष्मण", "bharata": "भरत", "bharat": "भरत", "kaikeyi": "कैकेयी",
    "dasharatha": "दशरथ", "vibhishana": "विभीषण", "sugriva": "सुग्रीव", "jatayu": "जटायु", "valmiki": "वाल्मीकि",
    "vyasa": "व्यास", "narada": "नारद", "prahlada": "प्रह्लाद", "hiranyakashipu": "हिरण्यकशिपु", "balarama": "बलराम",
    "kamsa": "कंस", "yashoda": "यशोदा", "devaki": "देवकी", "vasudeva": "वासुदेव", "nandi": "नंदी", "kartikeya": "कार्तिकेय",
    "murugan": "मुरुगन", "ayyappa": "अय्यप्पा", "venkateswara": "वेंकटेश्वर", "balaji": "बालाजी", "jagannath": "जगन्नाथ",
    "mahavira": "महावीर", "buddha": "बुद्ध", "gautama": "गौतम", "ashoka": "अशोक", "nanak": "नानक", "kabir": "कबीर",
    "tulsidas": "तुलसीदास", "meera": "मीरा", "mirabai": "मीराबाई", "chaitanya": "चैतन्य", "ramakrishna": "रामकृष्ण",
    "vivekananda": "विवेकानंद", "shankaracharya": "शंकराचार्य", "ramanuja": "रामानुज", "mahabharata": "महाभारत",
    "ramayana": "रामायण", "bhagavad": "भगवद", "gita": "गीता", "puranas": "पुराण", "purana": "पुराण", "vedas": "वेद",
    "veda": "वेद", "upanishads": "उपनिषद", "upanishad": "उपनिषद", "ayodhya": "अयोध्या", "mathura": "मथुरा",
    "vrindavan": "वृंदावन", "dwarka": "द्वारका", "kurukshetra": "कुरुक्षेत्र", "hastinapur": "हस्तिनापुर", "lanka": "लंका",
    "kashi": "काशी", "kedarnath": "केदारनाथ", "badrinath": "बद्रीनाथ", "tirupati": "तिरुपति", "amarnath": "अमरनाथ",
    "diwali": "दिवाली", "dussehra": "दशहरा", "navratri": "नवरात्रि", "janmashtami": "जन्माष्टमी", "holi": "होली",
    "keshava": "केशव", "keshav": "केशव", "madhava": "माधव", "madhav": "माधव", "govinda": "गोविंद", "govind": "गोविंद",
    "gopala": "गोपाल", "mukunda": "मुकुंद", "murari": "मुरारी", "janardana": "जनार्दन", "narayana": "नारायण",
    "damodara": "दामोदर", "achyuta": "अच्युत", "hari": "हरि", "partha": "पार्थ", "parth": "पार्थ", "pandava": "पांडव",
    "pandavas": "पांडव", "kaurava": "कौरव", "kauravas": "कौरव", "pandu": "पांडु", "subhadra": "सुभद्रा", "uttara": "उत्तरा",
    "sanjaya": "संजय", "shalya": "शल्य", "drupada": "द्रुपद", "dhrishtadyumna": "धृष्टद्युम्न", "ashwatthama": "अश्वत्थामा",
    "kripa": "कृप", "kripacharya": "कृपाचार्य", "vidura": "विदुर", "shakuni": "शकुनि", "jayadratha": "जयद्रथ",
    "ghatotkacha": "घटोत्कच", "dharmaraja": "धर्मराज", "dharma": "धर्म", "pitamaha": "पितामह", "gandiva": "गांडीव",
    "vritra": "वृत्र", "kaushika": "कौशिक", "rajasuya": "राजसूय", "parva": "पर्व", "vaidya": "वैद्य", "nara": "नर",
    "mahadeva": "महादेव", "shankara": "शंकर", "shankar": "शंकर", "bhagwan": "भगवान", "bhagavan": "भगवान",
    "vasudev": "वासुदेव", "nakul": "नकुल", "sahadev": "सहदेव", "kunti": "कुंती", "madri": "माद्री", "radhe": "राधे",
    "shri": "श्री", "sri": "श्री", "swami": "स्वामी", "rishi": "ऋषि", "muni": "मुनि",
}
_MYTH_WORD = re.compile(r"[A-Za-z]+")


MYTH_HOOK = None          # set by the server: word -> Devanagari for names Claude has already spelt for this article


def _myth_word(w):
    d = MYTH.get(w.lower())
    if d is None and MYTH_HOOK is not None:
        try:
            d = MYTH_HOOK(w)
        except Exception:
            d = None
    return d


def devanagari_myth(raw):
    """"Lord Krishna" -> "Lord कृष्ण": religious and mythological words written the way Hindi says them. None if none apply."""
    hit = []

    def swap(m):
        d = _myth_word(m.group(0))
        if d:
            hit.append(d)
            return d
        return m.group(0)
    out = _MYTH_WORD.sub(swap, raw)
    return out if hit else None


def hindi_myth_parts(parts):
    """In Hindi / Hinglish narration, name parts that are gods, epic figures and sacred places are spoken in Devanagari."""
    out = []
    for p in parts:
        if p["t"] == "name":
            d = devanagari_myth(p["raw"])
            if d:
                out.append({"t": "text", "s": d})
                continue
        elif p["t"] == "text":                      # a capitalised word the translation left in Latin letters
            p = {"t": "text", "s": re.sub(r"\b[A-Z][a-z]+\b", lambda m: _myth_word(m.group(0)) or m.group(0), p["s"])}
        out.append(p)
    return out


# ---------------------------------------------------------------- names

NER_FILE = os.path.join(HERE, "ner_names.json")
TITLES = set("mr mrs ms miss dr prof shri smt sri kumari km md mohd late er adv justice col capt maj gen "
             "rev fr sir master mast baby".split())
NOT_NAMES = set("""The A An Dear This That These Those In On At For From To With Your Our My Please
Kindly If When We You He She They It And But Or As By Of Is Are Was Sir Madam Subject Ref Reference
Date Note Thank Thanks Regards Yours Sincerely Faithfully Monday Tuesday Wednesday Thursday Friday
Saturday Sunday January February March April May June July August September October November
December Mr Mrs Ms Dr Prof Shri Smt Sri Kumari An All Any Each No Not There Here What Which Who How
Why Where After Before During Since Until While Also However Therefore Quote Jan Feb Mar Apr Jun Jul
Aug Sep Sept Oct Nov Dec I Rs INR Name Address Mobile Phone Email Account Branch Bank Amount Total
Signature Page Flat House Road Street Lane Nagar Colony Floor Block Plot Sector Near Opp Dist State
India Indian Hindi English Government Limited Private Ltd Pvt Department Office""".split())
NAMES_EN = set(w.lower() for w in __import__("decoys").EN) | set("""mohammad mohammed muhammad ahmed
ahmad ali khan fatima ayesha imran salman abdul hussain hasan iqbal javed naseem rashid sultan yusuf
zakir taqi wali manto john mary joseph george thomas peter paul david maria anthony dsouza pinto
abhishek chatterjee mukherjee banerjee ganguly bhattacharya chakraborty sarkar mondal saha dey dutta
basu mitra nandi rajesh ramesh suresh mahesh naresh dinesh mukesh rakesh lokesh umesh yogesh ritesh
hitesh nilesh mohan sohan rohan lal chand prasad narayan shankar rajendra narendra surendra mahendra
dharmendra jitendra virendra devendra lakshmi saraswati parvati durga radha sita gita savitri kamla
vimla nirmala urmila sushila pushpa shakuntala rajeshwari venkataraman subramaniam harpreet debjani
krishnan venkataraghavan narasimhan deshmukh ahluwalia yashwantrao mumbai delhi kolkata chennai
bengaluru bangalore hyderabad pune ahmedabad jaipur lucknow kanpur nagpur patna bhopal indore
andheri bandra borivali thane dadar""".split())
NAMES_HI = set(__import__("decoys").HI) | set("""मोहम्मद मुहम्मद अहमद अली ख़ान खान फ़ातिमा आयशा इमरान
सलमान अब्दुल हुसैन हसन इक़बाल जावेद नसीम राशिद सुल्तान यूसुफ़ ज़ाकिर तक़ी वली मंटो अभिषेक चटर्जी
मुखर्जी बनर्जी गांगुली भट्टाचार्य चक्रवर्ती मंडल साहा दत्ता बसु मित्रा मोहन सोहन रोहन प्रसाद
नारायण शंकर राजेंद्र नरेंद्र सुरेंद्र महेंद्र धर्मेंद्र जितेंद्र वीरेंद्र देवेंद्र लक्ष्मी सरस्वती
पार्वती दुर्गा राधा सीता गीता सावित्री कमला विमला निर्मला उर्मिला सुशीला पुष्पा शकुंतला नरेश
लोकेश उमेश रितेश हितेश नीलेश राजीव संदीप मनीष नितिन सचिन रोहित अंकित अनुराग आशीष विकास
प्रदीप कौर देवी मुंबई दिल्ली कोलकाता चेन्नई बेंगलुरु हैदराबाद पुणे अहमदाबाद जयपुर लखनऊ कानपुर
नागपुर पटना भोपाल इंदौर""".split())
TITLES_HI = "श्रीमती|श्री|डॉ\\.?|डॉक्टर|कुमारी|सुश्री|स्वर्गीय|स्व\\.|पुत्र|पुत्री|मौलाना|पंडित|सरदार|मिस्टर|मिसेज़?"
HI_STOP = set("ने को से का की के में पर और या तथा एवं है हैं था थी थे कि जो तो भी ही व".split())
LABELS = re.compile(
    r"(?:(?:Applicant|Nominee|Customer|Patient|Father|Mother|Husband|Spouse|Guardian|Account Holder|"
    r"Beneficiary|Insured|Employee|Student|Full)(?:['’]s)?(?:\s+Name)?|Name|"
    r"पिता का नाम|माता का नाम|पति का नाम|नाम|खाताधारक|आवेदक|नामांकित)\s*[:\-–]\s*"
    r"(?P<value>[^,;:.\n।|()\[\]{}\d]{2,60})", re.I)
WORD = re.compile(r"[A-Za-z][A-Za-z'’]*\.?")
WORD_HI = re.compile("[%s]+" % "ऀ-ॿ")
_ner = {"mtime": None, "words": set(), "pattern": None}


def always_mask_list():
    try:
        with open(NAMES_FILE, encoding="utf-8") as f:
            return [l.strip() for l in f if l.strip() and not l.startswith("#")]
    except OSError:
        return []


def ner_words():
    """Names found by macOS's on-device language model in documents opened so far."""
    try:
        mtime = os.path.getmtime(NER_FILE)
    except OSError:
        return _ner["words"]
    if mtime != _ner["mtime"]:
        try:
            with open(NER_FILE, encoding="utf-8") as f:
                words = set(__import__("json").load(f))
            alt = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
            _ner.update(mtime=mtime, words=words,
                        pattern=re.compile(r"(?<![A-Za-z])(?:%s)(?![A-Za-z])" % alt) if alt else None)
        except (OSError, ValueError):
            pass
    return _ner["words"]


_hinglish = {"flag": False}


def is_hinglish(text):
    words = re.findall(r"\b[a-z]{3,}\b", text)
    return sum(1 for w in words if not _known(w)) >= 2


def _latin_spans(text, at_start):
    hinglish = _hinglish["flag"]
    toks = [(m.start(), m.end(), m.group(0)) for m in WORD.finditer(text)]
    flags, titled, prev_end = [], False, None
    for s, e, w in toks:
        core = w.rstrip(".")
        if prev_end is not None and text[prev_end:s].strip(" ") != "":
            titled = False
        is_title = core.lower() in TITLES and core[:1].isupper()
        first = at_start and text[:s].strip(' "“‘(') == ""
        low = core.lower().replace("’", "'")
        base = low[:-2] if low.endswith("'s") else low
        if is_title or not core[:1].isupper():
            name = False
        elif titled:
            name = core not in NOT_NAMES or len(core) == 1
        elif core in NOT_NAMES or core.capitalize() in NOT_NAMES:
            name = False
        elif base in NAMES_EN:
            name = True
        elif len(core) == 1:
            name = None                                   # an initial: decided by its neighbours
        elif core in SAY_AS_WORD or core in ALWAYS_SPELL or core in SPELLED:
            name = False
        elif core.isupper() and len(core) <= 3 and core not in SHORT_NAMES:
            name = False                                  # an acronym
        elif not _known(core):
            name = not (first and hinglish)               # not an English word: treat as a name
        else:
            name = False
        flags.append(name)
        titled = is_title or (titled and bool(name))
        prev_end = e

    def adjacent(i, j):
        return text[toks[i][1]:toks[j][0]].strip(" ") == ""
    for i, f in enumerate(flags):                          # initials next to a name belong to it
        if f is None:
            flags[i] = ((i > 0 and flags[i - 1] is True and adjacent(i - 1, i)) or
                        (i + 1 < len(flags) and flags[i + 1] is True and adjacent(i, i + 1)))
    spans, i = [], 0
    while i < len(toks):
        if flags[i]:
            j = i
            while j + 1 < len(toks) and flags[j + 1] and adjacent(j, j + 1):
                j += 1
            end = toks[j][1]
            if toks[j][2].endswith(".") and len(toks[j][2]) > 2:
                end -= 1                                   # leave the sentence's full stop alone
            spans.append((toks[i][0], end))
            i = j + 1
        else:
            i += 1
    return spans


def _hindi_spans(text):
    spans = []
    toks = [(m.start(), m.end(), m.group(0)) for m in WORD_HI.finditer(text)]
    for i, (s, e, w) in enumerate(toks):
        if w in NAMES_HI:
            spans.append((s, e))
        elif i + 1 < len(toks) and toks[i + 1][2] in ("साहब", "साहिब", "साहिबा", "बाबू") and w not in HI_STOP:
            spans.append((s, e))
    for m in re.finditer(r"(?:%s)\s+" % TITLES_HI, text):
        pos, taken = m.end(), 0
        for s, e, w in toks:
            if s < pos:
                continue
            if taken >= 3 or w in HI_STOP or text[pos:s].strip(" ") != "":
                break
            spans.append((s, e))
            pos, taken = e, taken + 1
    return spans


def split_names(text, lang, at_start=False):
    """Split ordinary wording into text and name parts. Errs on the side of masking."""
    spans = []
    for entry in always_mask_list():
        for m in re.finditer(r"(?<!\w)%s(?!\w)" % re.escape(entry), text, re.I):
            spans.append((m.start(), m.end()))
    for m in LABELS.finditer(text):
        value = m.group("value")
        spans.append((m.start("value"), m.start("value") + len(value.rstrip())))
    ner_words()
    if _ner["pattern"] is not None and not _hinglish["flag"]:
        spans += [(m.start(), m.end()) for m in _ner["pattern"].finditer(text)]
    spans += _hindi_spans(text) + _latin_spans(text, at_start)
    spans.sort()
    merged = []
    for s, e in spans:
        if merged and (s < merged[-1][1] or text[merged[-1][1]:s].strip(" ") == ""):
            merged[-1] = (merged[-1][0], max(e, merged[-1][1]))
        else:
            merged.append((s, e))
    parts, pos = [], 0
    for s, e in merged:
        if e <= s:
            continue
        if s > pos:
            parts.append({"t": "text", "s": text[pos:s]})
        parts.append({"t": "name", "raw": text[s:e]})
        pos = e
    if pos < len(text):
        parts.append({"t": "text", "s": text[pos:]})
    return parts


# ---------------------------------------------------------------- public API

# Languages other than English and Hindi are recognised by their script. The Google voices cover
# bn, mr, ta, te, kn, ml, gu, pa and ur; Assamese (as) and Odia (or) have no Google voice.
SCRIPTS = [("hi", "\u0900", "\u097F"), ("bn", "\u0980", "\u09FF"), ("pa", "\u0A00", "\u0A7F"),
           ("gu", "\u0A80", "\u0AFF"), ("or", "\u0B00", "\u0B7F"), ("ta", "\u0B80", "\u0BFF"),
           ("te", "\u0C00", "\u0C7F"), ("kn", "\u0C80", "\u0CFF"), ("ml", "\u0D00", "\u0D7F"),
           ("ur", "\u0600", "\u06FF")]
LANGUAGE_NAMES = {"en": "English", "hi": "Hindi", "bn": "Bengali", "as": "Assamese", "mr": "Marathi",
                  "ta": "Tamil", "te": "Telugu", "kn": "Kannada", "ml": "Malayalam", "gu": "Gujarati",
                  "pa": "Punjabi", "ur": "Urdu", "or": "Odia"}
_MARATHI = re.compile("ळ|(?<!\\w)(?:आहे|आहेत|आणि|नाही|मला|तुला|होता|होते)(?!\\w)")
_URDU_ONLY = re.compile("[ٹڈڑںےھگپچژۓ]")


def script_language(text):
    """The language a passage is written in, judged from its script: 'hi', 'bn', 'as', 'mr', 'ta' ...
    or None when it is not mainly in an Indian script (English letters, digits, symbols)."""
    latin = sum(1 for c in text if c.isascii() and c.isalpha())
    best, best_n = None, 0
    for code, lo, hi in SCRIPTS:
        n = sum(1 for c in text if lo <= c <= hi)
        if n > best_n:
            best, best_n = code, n
    if not best or best_n <= 3 or best_n <= latin * 0.5:
        return None
    if best == "hi" and _MARATHI.search(text):
        return "mr"
    if best == "bn" and ("\u09F0" in text or "\u09F1" in text):
        return "as"                                   # the letters ৰ and ৱ belong to Assamese
    if best == "ur" and not _URDU_ONLY.search(text):
        return None                                   # Arabic or Persian: no voice here
    return best


def language(text):
    """'en', 'hi' or another Indian language code (see script_language)."""
    return script_language(text) or "en"


# Lines of another Indian language typed in English letters (a song, a quotation) have no script to
# go by. They are recognised by being made of words that are not English, and set apart so that the
# brain can name the language and write them in their own script.
_FOREIGN_JOIN = re.compile(r"[,\u2019'\-\u2013\u2014 \n]*")


def foreign_spans(text):
    """[(start, end)] of runs of English-letter words that are mostly not English."""
    text = blank_addresses(text)                       # the words inside a web address are not a line of another language,
    toks =[(m.start(), m.end(), m.group(0)) for m in re.finditer(r"[A-Za-z][A-Za-z'’]*", text)]
    kind = []
    for s, e, w in toks:
        low = w.lower().replace("’", "'")
        if w[:1].isupper():
            kind.append("N")                           # a name, or the start of a sentence: neutral
        elif _known(low) and len(low) > 4:
            kind.append("E")
        elif _known(low):
            kind.append("s")                           # a short word that could be either language ("boro", "re", "cha")
        else:
            kind.append("F")
    spans, i = [], 0
    while i < len(toks):
        if kind[i] == "E":
            i += 1
            continue
        j = i                                          # a chain of non-English words, joined by spaces or commas
        while j + 1 < len(toks) and kind[j + 1] != "E" and _FOREIGN_JOIN.fullmatch(text[toks[j][1]:toks[j + 1][0]]):
            j += 1
        a, b = i, j
        while a < b and kind[a] == "s":                # not "is" in "the song is Chal Mini ..."
            a += 1
        while b > a and kind[b] != "F":
            b -= 1                                     # whatever follows the last foreign word belongs to the next sentence
        run = kind[a:b + 1]
        if run.count("F") >= 5:                        # no English word of five letters or more breaks the chain
            spans.append((toks[a][0], toks[b][1]))
        i = j + 1
    return spans


def split_scripts(text):
    """Cut a passage where sentences in another Indian script start or stop, so each stretch can be
    read in its own language. English and Hindi stay together (they are handled by the usual rules)."""
    sentences = [s for s in re.split(r"(?<=[.!?\u0964])\s+", text) if s.strip()]
    out, label = [], None
    for s in sentences:
        lang = script_language(s)
        mark = lang if lang not in (None, "hi") else "base"
        if out and mark == label:
            out[-1] += " " + s
        else:
            out.append(s)
            label = mark
    return out or [text]


def split_foreign(sentence):
    """Cut a sentence where a run of foreign words begins and ends, so it can be read in its own
    language. Returns the pieces in order (the whole sentence if there is no such run)."""
    spans = foreign_spans(sentence)
    if not spans:
        return [sentence]
    out, pos = [], 0
    for s, e in spans:
        if s > pos and sentence[pos:s].strip():
            out.append(sentence[pos:s].strip())
        out.append(sentence[s:e].strip())
        pos = e
    if pos < len(sentence) and sentence[pos:].strip():
        out.append(sentence[pos:].strip())
    return out


_parse_lock = threading.RLock()


def parse(sentence, mask_names=False, expand=True):
    with _parse_lock:               # the Hinglish flag below is shared: two threads at once could let a name go unmasked
        return _parse(sentence, mask_names, expand)


def _parse(sentence, mask_names=False, expand=True):
    # an address is not wording: it must not decide the language, nor make an English sentence look like Hinglish
    # (in which names are looked for less strictly)
    wording = blank_addresses(sentence)
    lang = language(wording if mask_names else sentence)
    if lang not in ("en", "hi"):
        return lang, [{"t": "text", "s": sentence}]
    _hinglish["flag"] = lang == "en" and is_hinglish(wording)
    found = []
    for pattern, make in (ADDRESS_FINDERS + FINDERS if mask_names else FINDERS):
        for m in pattern.finditer(sentence):
            if any(m.start() < e and s < m.end() for s, e, _ in found):
                continue
            if make is _make_number:            # a year or a count: the words after it count too ("2024 visitors")
                mk = (lambda mm, bf, af: lambda mm2, l, bf2: _make_number(mm, l, bf, af))(m, sentence[:m.start()], sentence[m.end():])
            else:
                mk = make
            item = mk(m, lang, sentence[:m.start()])
            if item:
                item["remake"] = (lambda mk, mm, bf: lambda l: mk(mm, l, bf))(mk, m, sentence[:m.start()])
                found.append((m.start(), m.end(), item))
    found.sort(key=lambda f: f[0])
    parts, pos = [], 0

    def add_text(chunk):
        if not chunk:
            return
        pieces = split_names(chunk, lang, at_start=not parts) if mask_names else [{"t": "text", "s": chunk}]
        for p in pieces:
            if p["t"] == "text" and expand:
                p["s"] = expand_abbreviations(p["s"])
            parts.append(p)

    for s, e, item in found:
        gap = sentence[pos:s]
        if parts and parts[-1]["t"] == "item" and re.fullmatch(r"\s*(?:[-–—]|to)\s*", gap):
            gap = " से " if lang == "hi" and False else " to "
        add_text(gap)
        parts.append(item)
        pos = e
    add_text(sentence[pos:])
    return lang, parts


def reread(item, lang, reading=None):
    """The same item, spoken in `lang`, optionally with the brain's decision on a bare number:
    'quantity' (four thousand), 'digits' (four zero zero zero) or 'year'."""
    raw = item["raw"]
    if reading and item["kind"] in ("digits", "number", "year") and raw.isdigit():
        if reading == "quantity":
            return dict(item, kind="number", groups=[_number_tokens(raw, lang)])
        if reading == "year" and len(raw) == 4:
            words = _w(year_words(int(raw))) if lang == "en" else _w(year_words_hi(int(raw)), "hi")
            return dict(item, kind="year", groups=[words])
        if reading == "digits":
            sizes = [len(raw)] if len(raw) <= 6 else [4] * ((len(raw) + 3) // 4)
            return dict(item, kind="digits", groups=_digits(raw, sizes, len(raw) == 6, lang))
    remade = item["remake"](lang) if "remake" in item else None
    if remade:
        remade["remake"] = item["remake"]
        return remade
    return item


def item_words(item):
    """The spoken form of an item as plain text."""
    return ", ".join(" ".join(tok for _, tok, _ in g) for g in item["groups"])


def tidy(text):
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.!?।;:])", r"\1", text)
    text = re.sub(r",\s*([,.!?।;:])", r"\1", text)
    return text.strip()


DEV = "\u0900-\u097F"
_AIN = re.compile("(?<=[%s])[’'‘ʼ`](?=[%s])" % (DEV, DEV))
_IZAFAT = re.compile("([%s]+)-(ए|ओ)-(?=[%s])" % (DEV, DEV))
_ELLIPSIS_MID = re.compile(r"\s*(?:\.{3,}|…)\s*(?=\S)")
_ELLIPSIS_END = re.compile(r"\s*(?:\.{3,}|…)\s*$")


def _izafat(m):
    word, link = m.group(1), m.group(2)
    last = ord(word[-1])
    if 0x915 <= last <= 0x939 or 0x958 <= last <= 0x95F or last == 0x93C:   # ends in a consonant
        return word + ("े " if link == "ए" else "ो ")
    return word + " " + link + " "


def polish(text, keep_quotes=False):
    """Small repairs that stop a voice stumbling, without changing any words.
    - Urdu words in Hindi script often carry an apostrophe for the letter ain
      (मा’लूमात, तअ’ल्लुक़). A voice treats it as a break in the word; it is dropped.
    - The izafat link (अह्ल-ए-ज़बान, लब-ओ-लहजे) is spoken joined to the first word
      (अह्ले ज़बान, लबो लहजे), not as three separate words.
    - Quotation marks are not spoken; unbalanced ones (a quote split across
      sentences) can throw the intonation, so they are removed.
    - A trailing-off "..." becomes a real pause."""
    text = _AIN.sub("", text)
    text = _IZAFAT.sub(_izafat, text)
    if not keep_quotes:                   # the expressive voice keeps them: they tell it where the dialogue is
        text = re.sub(r"[“”„\"]", "", text)
        text = re.sub(r"(?<![A-Za-z%s])[‘’']|[‘’'](?![A-Za-z%s])" % (DEV, DEV), "", text)
    text = _ELLIPSIS_END.sub("", text)
    text = _ELLIPSIS_MID.sub(", [pause short] ", text)
    return text


def pause_marks(text):
    """A short pause after a semicolon, a colon and a dash, which the standard voice otherwise runs straight through.
    (Not a colon inside a time such as 10:30, and never twice.)"""
    text = re.sub(r"([;:])\s+(?!\[pause)", r"\1 [pause short] ", text)
    text = re.sub(r"\s*[\u2014\u2013]\s*(?!\[pause)(?=\S)", ", [pause short] ", text)
    text = re.sub(r"(?<=\w)\s+-\s+(?=\w)", ", [pause short] ", text)
    return text


_MONEY_BEFORE = re.compile(r"(?:(?<![A-Za-z])U\s?S\s?)?([$€£])\s*$")
_MONEY_UNIT = re.compile(r"\s*(thousand|million|billion|trillion|crores?|lakhs?|mn|bn|m|हज़ार|लाख|करोड़|मिलियन|बिलियन)(?![A-Za-z\u0900-\u0963])", re.I)
_MONEY = {"en": {"$": "dollars", "€": "euros", "£": "pounds"}, "hi": {"$": "डॉलर", "€": "यूरो", "£": "पाउंड"}}
_MONEY_SHORT = {"mn": "million", "m": "million", "bn": "billion"}


def _foreign_money(parts):
    """"$1.5 billion": the sign is said after the figure and its unit, "one point five billion dollars"."""
    parts = [dict(p) for p in parts]
    for i, p in enumerate(parts[1:], 1):
        before = parts[i - 1]
        if p["t"] != "item" or p["kind"] != "number" or before["t"] != "text":
            continue
        m = _MONEY_BEFORE.search(before["s"])
        if not m:
            continue
        before["s"] = before["s"][:m.start()]
        lang = "hi" if any(t[2] == "hi" for g in p["groups"] for t in g) else "en"
        words = " " + _MONEY[lang][m.group(1)]
        after = parts[i + 1] if i + 1 < len(parts) and parts[i + 1]["t"] == "text" else None
        unit = _MONEY_UNIT.match(after["s"]) if after else None
        if unit:
            after["s"] = " " + _MONEY_SHORT.get(unit.group(1).lower(), unit.group(1)) + words + after["s"][unit.end():]
        elif after:
            after["s"] = words + after["s"]
        else:
            parts.append({"t": "text", "s": words})
    return parts


def spoken(parts, keep_quotes=False):
    """The full sentence as it should be said, for an unmasked reading."""
    out = []
    for p in _foreign_money(parts):
        if p["t"] == "text":
            out.append(p["s"])
        elif p["t"] == "name":
            out.append(p["raw"])
        elif p["kind"] in ADDRESS_KINDS:      # only found when masking; a reading that is not masked says it as printed
            out.append(p["raw"])
        elif p["kind"] in ("digits", "phone", "code"):
            out.append(", " + item_words(p) + ", ")
        else:
            out.append(" " + item_words(p) + " ")
    text = tidy(polish("".join(out), keep_quotes)).rstrip(", ")
    if text and text[-1] not in ".!?।:;,\"”')]":
        text += "।" if any("\u0900" <= c <= "\u097F" for c in text[-12:]) else "."
    return text


def collapse_for_masking(parts):
    """Fold non-sensitive items back into the wording; keep sensitive ones apart."""
    out = []
    for p in parts:
        if p["t"] == "item" and not p["sensitive"]:
            p = {"t": "text", "s": " " + item_words(p) + " "}
        if p["t"] == "text" and out and out[-1]["t"] == "text":
            out[-1] = {"t": "text", "s": out[-1]["s"] + p["s"]}
        else:
            out.append(p)
    return out


def masked_text(parts):
    """What leaves this Mac in a masked reading, shown to the user."""
    out = []
    for p in collapse_for_masking(parts):
        out.append(p["s"] if p["t"] == "text" else "[NAME]" if p["t"] == "name" else p["label"])
    return tidy("".join(out))


# ---------------------------------------------------------------- a translated sentence: names, figures and dates
# A translation comes back from Claude with placeholders. What goes in them is decided here, on this Mac, from the values
# as printed: Claude never writes a name that was hidden from it, and never writes a figure. Digits stay as printed; only
# the words beside them (crore, rupees, per cent, month names) are put in the language being shown.

_MONTHS = {
    "hi": MONTHS_HI[1:],
    "mr": "जानेवारी फेब्रुवारी मार्च एप्रिल मे जून जुलै ऑगस्ट सप्टेंबर ऑक्टोबर नोव्हेंबर डिसेंबर".split(),
    "bn": "জানুয়ারি ফেব্রুয়ারি মার্চ এপ্রিল মে জুন জুলাই আগস্ট সেপ্টেম্বর অক্টোবর নভেম্বর ডিসেম্বর".split(),
    "ta": "ஜனவரி பிப்ரவரி மார்ச் ஏப்ரல் மே ஜூன் ஜூலை ஆகஸ்ட் செப்டம்பர் அக்டோபர் நவம்பர் டிசம்பர்".split(),
    "te": "జనవరి ఫిబ్రవరి మార్చి ఏప్రిల్ మే జూన్ జూలై ఆగస్టు సెప్టెంబర్ అక్టోబర్ నవంబర్ డిసెంబర్".split(),
    "kn": "ಜನವರಿ ಫೆಬ್ರವರಿ ಮಾರ್ಚ್ ಏಪ್ರಿಲ್ ಮೇ ಜೂನ್ ಜುಲೈ ಆಗಸ್ಟ್ ಸೆಪ್ಟೆಂಬರ್ ಅಕ್ಟೋಬರ್ ನವೆಂಬರ್ ಡಿಸೆಂಬರ್".split(),
    "ml": "ജനുവരി ഫെബ്രുവരി മാർച്ച് ഏപ്രിൽ മേയ് ജൂൺ ജൂലൈ ഓഗസ്റ്റ് സെപ്റ്റംബർ ഒക്ടോബർ നവംബർ ഡിസംബർ".split(),
    "gu": "જાન્યુઆરી ફેબ્રુઆરી માર્ચ એપ્રિલ મે જૂન જુલાઈ ઑગસ્ટ સપ્ટેમ્બર ઑક્ટોબર નવેમ્બર ડિસેમ્બર".split(),
    "pa": "ਜਨਵਰੀ ਫ਼ਰਵਰੀ ਮਾਰਚ ਅਪ੍ਰੈਲ ਮਈ ਜੂਨ ਜੁਲਾਈ ਅਗਸਤ ਸਤੰਬਰ ਅਕਤੂਬਰ ਨਵੰਬਰ ਦਸੰਬਰ".split(),
    "ur": "جنوری فروری مارچ اپریل مئی جون جولائی اگست ستمبر اکتوبر نومبر دسمبر".split(),
}
# crore, lakh, thousand, million, billion (a pair is: after the figure 1, after any other figure), then the word for
# rupees, "the amount is not clear", and "Article" (spoken before each article when reading headlines).
_WORDS = {
    "hi": ("करोड़", "लाख", "हज़ार", "मिलियन", "बिलियन", "रुपये", "राशि साफ़ नहीं है", "लेख"),
    "mr": ("कोटी", "लाख", "हजार", "दशलक्ष", "अब्ज", "रुपये", "रक्कम स्पष्ट नाही", "लेख"),
    "bn": ("কোটি", "লক্ষ", "হাজার", "মিলিয়ন", "বিলিয়ন", "টাকা", "টাকার অঙ্ক স্পষ্ট নয়", "নিবন্ধ"),
    "ta": ("கோடி", "லட்சம்", "ஆயிரம்", "மில்லியன்", "பில்லியன்", "ரூபாய்", "தொகை தெளிவாக இல்லை", "கட்டுரை"),
    "te": (("కోటి", "కోట్ల"), ("లక్ష", "లక్షల"), ("వెయ్యి", "వేల"), "మిలియన్", "బిలియన్", "రూపాయలు", "మొత్తం స్పష్టంగా లేదు", "వ్యాసం"),
    "kn": ("ಕೋಟಿ", "ಲಕ್ಷ", "ಸಾವಿರ", "ಮಿಲಿಯನ್", "ಬಿಲಿಯನ್", "ರೂಪಾಯಿ", "ಮೊತ್ತ ಸ್ಪಷ್ಟವಾಗಿಲ್ಲ", "ಲೇಖನ"),
    "ml": ("കോടി", "ലക്ഷം", "ആയിരം", "ദശലക്ഷം", "ബില്യൺ", "രൂപ", "തുക വ്യക്തമല്ല", "ലേഖനം"),
    "gu": ("કરોડ", "લાખ", "હજાર", "મિલિયન", "અબજ", "રૂપિયા", "રકમ સ્પષ્ટ નથી", "લેખ"),
    "pa": ("ਕਰੋੜ", "ਲੱਖ", "ਹਜ਼ਾਰ", "ਮਿਲੀਅਨ", "ਬਿਲੀਅਨ", "ਰੁਪਏ", "ਰਕਮ ਸਾਫ਼ ਨਹੀਂ ਹੈ", "ਲੇਖ"),
    "ur": ("کروڑ", "لاکھ", "ہزار", "ملین", "بلین", "روپے", "رقم واضح نہیں ہے", "مضمون"),
}
_UNIT_AT = {"cr": 0, "crore": 0, "crores": 0, "करोड़": 0, "lakh": 1, "lakhs": 1, "lac": 1, "lacs": 1, "लाख": 1,
            "thousand": 2, "हज़ार": 2, "हजार": 2, "million": 3, "billion": 4}


_TRILLION = {"hi": "ट्रिलियन", "mr": "ट्रिलियन", "bn": "ট্রিলিয়ন", "ta": "டிரில்லியன்", "te": "ట్రిలియన్",
             "kn": "ಟ್ರಿಲಿಯನ್", "ml": "ട്രില്യൺ", "gu": "ટ્રિલિયન", "pa": "ਟ੍ਰਿਲੀਅਨ", "ur": "ٹریلین"}


def _unit_word(unit, number, lang):
    if unit == "trillion":
        return _TRILLION[lang]
    at = _UNIT_AT.get(unit)
    if at is None:
        return unit
    word = _WORDS[lang][at]
    if isinstance(word, tuple):
        word = word[0] if number == "1" else word[1]
    return word


def _date_values(raw):
    """(day, month, year as printed or None, whether the month was written as a word) or None."""
    m = DATE_DMY.fullmatch(raw)
    if m:
        return int(m.group(1)), _month_number(m.group(2)), m.group(3), True
    m = DATE_MDY.fullmatch(raw)
    if m:
        return int(m.group(2)), _month_number(m.group(1)), m.group(3), True
    m = DATE.fullmatch(raw)
    if m:
        d, mo = int(m.group(1)), int(m.group(3))
        if mo > 12 and d <= 12:
            d, mo = mo, d
        return d, mo, m.group(4), False
    m = DATE_ISO.fullmatch(raw)
    if m:
        return int(m.group(3)), int(m.group(2)), m.group(1), False
    return None


def shown_item(item, lang):
    """A figure or date as it appears on screen inside a translated sentence. `lang` is a code such as "hi" or "ta"."""
    raw, kind = item["raw"], item["kind"]
    if kind == "amount":
        m = AMOUNT.fullmatch(raw.strip().rstrip("."))
        if m:
            number = m.group(1)
            # in a pair, the second word counts many of the first, whatever the figure ("1 lakh crore")
            unit = "".join(" " + _unit_word(u, number if i == 0 else "", lang) for i, u in enumerate(unit_parts(m.group(2))))
            if lang == "hi":
                return "\u20b9%s%s" % (number, unit)
            return "%s%s %s" % (number, unit, _WORDS[lang][5])
    elif kind == "percent":
        m = PERCENT.search(raw)
        if m:
            return "%s %s" % (m.group(1), "प्रतिशत") if lang == "hi" else m.group(1) + "%"
    elif kind == "date":
        got = _date_values(raw)
        if got and got[3] and 1 <= got[1] <= 12:          # a month written as a word is put in this language
            d, mo, year, _ = got
            return " ".join(x for x in (str(d), _MONTHS[lang][mo - 1], year) if x)
    return raw                                          # everything else exactly as printed


def said_item(item, lang):
    """The same figure as handed to the voice of another Indian language. (Hindi and Hinglish do not use this: there the
    number rules above turn every figure into Hindi words.)"""
    raw, kind = item["raw"], item["kind"]
    if kind == "unclear":
        return _WORDS[lang][6]
    if kind == "date":
        got = _date_values(raw)
        if got and 1 <= got[1] <= 12:
            d, mo, year, _ = got
            return " ".join(x for x in (str(d), _MONTHS[lang][mo - 1], year) if x)
    if kind in ("phone", "digits"):                       # one digit at a time, in short groups
        digits = re.sub(r"\D", "", raw)
        plus = "+" if raw.strip().startswith("+") else ""
        sizes = [2, 3, 3, 4] if plus and len(digits) == 12 else [3, 3, 4] if len(digits) == 10 else [4] * ((len(digits) + 3) // 4)
        groups, pos = [], 0
        for size in sizes:
            if digits[pos:pos + size]:
                groups.append(" ".join(digits[pos:pos + size]))
                pos += size
        return plus + ", ".join(groups)
    if kind == "code":
        return " ".join(c for c in raw if not c.isspace())
    return shown_item(item, lang)


def announce(number, lang):
    """"Article 3." in the language being read."""
    if lang == "hi":
        return "%s %s।" % (_WORDS["hi"][7], " ".join(amount_words_hi(number)))
    return "%s %d%s" % (_WORDS[lang][7], number, "\u06d4" if lang == "ur" else ".")
