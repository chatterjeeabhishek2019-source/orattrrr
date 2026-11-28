# -*- coding: utf-8 -*-
"""The AI brain: asks Claude how each sentence should be read aloud.

Privacy: Claude only ever receives the MASKED wording. Every name, amount,
account or phone number, code and date is replaced by a placeholder such as
{{X2}} before anything is sent, and put back on this Mac afterwards. Numbers
and codes are always turned into words by the rule-based director, never by
Claude, so a digit cannot be misread.

What Claude decides:
  - how abbreviations and acronyms are spoken
  - Hinglish: Hindi words typed in English letters are put back into Devanagari
  - where a careful reader pauses
  - for an ambiguous bare number, whether it is a quantity, a string of digits or a year

It runs through the Claude Code program that ships with the Claude desktop app,
on the user's own Claude sign-in. Results are cached on this Mac.
"""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import director

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(HERE, "brain_cache.json")
MODEL = "haiku"
BATCH = 24
VERSION = "v5"
TOKEN = re.compile(r"\{\{X(\d+)\}\}")
OTHER = ("bn", "as", "mr", "ta", "te", "kn", "ml", "gu", "pa", "ur")
SCRIPT_OF = {"bn": ("\u0980", "\u09FF"), "as": ("\u0980", "\u09FF"), "mr": ("\u0900", "\u097F"),
             "ta": ("\u0B80", "\u0BFF"), "te": ("\u0C00", "\u0C7F"), "kn": ("\u0C80", "\u0CFF"),
             "ml": ("\u0D00", "\u0D7F"), "gu": ("\u0A80", "\u0AFF"), "pa": ("\u0A00", "\u0A7F"),
             "ur": ("\u0600", "\u06FF")}
READINGS = ("quantity", "digits", "year")

SYSTEM = """You prepare text to be read aloud by a text-to-speech voice for a listener in India with poor eyesight. You never summarise and never answer questions. You only mark up how each sentence is spoken.

You receive a JSON object: "brief" (about the whole piece) and "sentences" (a list of sentences from it, in order). FIRST understand the whole piece: the brief says what the article is about, its tone, and how its key terms should be rendered. Translate for meaning in that context, never word by word: choose the sense that fits the article, keep pronouns and references consistent from one sentence to the next, and carry the register and rhythm of the original. A sentence may carry "before" and "after": its neighbouring sentences, for context only; do not return them. Private details have been replaced by placeholders like {{X1}}; the "tokens" object says what each placeholder stands for.

For every sentence return an object with:
  "i": the sentence number you were given
  "lang": "hi" if the sentence is Hindi or Hinglish (Hindi typed in English letters); otherwise "en"; or, for a sentence that is a line of another Indian language typed in English letters, that language's code: "bn" Bengali, "as" Assamese, "mr" Marathi, "ta" Tamil, "te" Telugu, "kn" Kannada, "ml" Malayalam, "gu" Gujarati, "pa" Punjabi, "ur" Urdu
  "text": the sentence as it should be spoken
  "readings": for each placeholder described as "bare number", one of "quantity" (a count, measure or sum of money), "digits" (an identifier read digit by digit: PIN code, account, OTP, reference, phone) or "year". Omit other placeholders.

Rules for "text":
1. Word for word. Do not add, drop, reorder, correct or paraphrase any words.
2. Keep every placeholder exactly as written, each exactly once, in its original position.
3. Expand abbreviations to what a person would say: "Dr." to "Doctor", "approx." to "approximately", "govt." to "government", "i.e." to "that is", "w.e.f." to "with effect from", "a/c" to "account", "FY" to "financial year", "Q2" to "second quarter", "St." to "Saint" or "Street" by context.
4. Acronyms said letter by letter are written as spaced capitals: "RBI" to "R B I", "KYC" to "K Y C". Acronyms said as a word stay as they are: "PAN", "NASA", "SEBI", "PIN".
5. Hinglish: write the Hindi words in Devanagari and leave genuinely English words in English letters. Example: "Kal main bank gaya tha KYC update karwane" becomes "कल मैं bank गया था K Y C update करवाने".
6. Another Indian language typed in English letters (a song, a quotation, a saying): only when the sentence is clearly that language, name it in "lang" and write the sentence in that language's own script, word for word ("deshe boro dukh re" in Assamese becomes দেশে বৰ দুখ ৰে). Placeholders stay as they are. Use the "before" and "after" sentences, when given, to judge which language it is (an article that says the song is Assamese makes it Assamese). If you are not sure of the language or of the spelling, return "en" and the sentence unchanged. Never translate.
7. Add pause marks where a careful human reader would pause for meaning: [pause short] for a brief beat, [pause] between distinct points, [pause long] before a change of topic. Ordinary commas and full stops already pause, so short sentences usually need none; a long sentence with several facts usually needs one or two.
8. Never write a digit. Every number has been replaced by a placeholder; leave the placeholders as they are.

Return only the JSON list, with no commentary and no code fence."""

_lock = threading.Lock()
_cache = None


class BrainError(Exception):
    pass


# ---------------------------------------------------------------- the Claude program

def cli_path():
    found = shutil.which("claude")
    if found:
        return found
    pattern = os.path.expanduser(
        "~/Library/Application Support/Claude/claude-code/*/*/claude.app/Contents/MacOS/claude")
    paths = sorted(glob.glob(pattern), key=os.path.getmtime)
    return paths[-1] if paths else None


def _env():
    # A clean environment: nothing from the app session that started this server.
    return {"HOME": os.path.expanduser("~"), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "USER": os.environ.get("USER", ""), "LANG": "en_US.UTF-8"}


def status():
    """'ready', 'not_signed_in' or 'not_installed'. Makes no request to Claude."""
    cli = cli_path()
    if not cli:
        return "not_installed"
    try:
        r = subprocess.run([cli, "auth", "status"], capture_output=True, text=True, env=_env(), timeout=30)
    except Exception:
        return "not_installed"
    out = (r.stdout + r.stderr).lower()
    if r.returncode != 0 or '"loggedin": false' in out or "not logged in" in out:
        return "not_signed_in"
    return "ready"


def login_command():
    cli = cli_path()
    return '"%s" auth login' % cli if cli else None


def ask_claude(prompt, system=None, model=None):
    cli = cli_path()
    if not cli:
        raise BrainError("not_installed")
    folder = tempfile.mkdtemp(prefix="voice_reader_brain_")
    try:
        r = subprocess.run(
            [cli, "-p", "--model", model or MODEL, "--max-turns", "1", "--output-format", "json",
             "--tools", "", "--strict-mcp-config", "--no-session-persistence",
             "--system-prompt", system or SYSTEM],
            input=prompt, capture_output=True, text=True, cwd=folder, env=_env(), timeout=180)
    except subprocess.TimeoutExpired:
        raise BrainError("Claude took too long to answer.")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    try:
        reply = json.loads(r.stdout)
    except ValueError:
        raise BrainError("Claude gave no usable answer.")
    text = str(reply.get("result") or "")
    if reply.get("is_error"):
        if "not logged in" in text.lower() or "/login" in text:
            raise BrainError("not_signed_in")
        if "limit" in text.lower():
            m = re.search(r"resets?\s+([^·\n]+)", text)
            raise BrainError("Your Claude usage limit is reached%s. The AI brain shares that limit."
                             % (" (it resets %s)" % m.group(1).strip() if m else ""))
        raise BrainError("Claude could not answer: %s" % text[:160])
    return text


def ask_vision(prompt, image_path, system, model="sonnet", timeout=240):
    """Ask Claude to look at one picture (a crop of a page). The picture is copied into a private
    temporary folder, read by Claude's Read tool, then deleted. Cloud mode only: it leaves this Mac."""
    cli = cli_path()
    if not cli:
        raise BrainError("not_installed")
    folder = tempfile.mkdtemp(prefix="voice_reader_look_")
    try:
        name = "page_crop" + os.path.splitext(image_path)[1].lower()
        shutil.copy(image_path, os.path.join(folder, name))
        r = subprocess.run(
            [cli, "-p", "--model", model, "--max-turns", "4", "--output-format", "json",
             "--tools", "Read", "--allowedTools", "Read", "--strict-mcp-config", "--no-session-persistence",
             "--system-prompt", system],
            input="%s\n\nThe picture is the file %s in the current folder. Read it." % (prompt, name),
            capture_output=True, text=True, cwd=folder, env=_env(), timeout=timeout)
    except subprocess.TimeoutExpired:
        raise BrainError("Claude took too long to read a part of the page.")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    try:
        reply = json.loads(r.stdout)
    except ValueError:
        raise BrainError("Claude gave no usable answer.")
    text = str(reply.get("result") or "")
    if reply.get("is_error"):
        if "not logged in" in text.lower() or "/login" in text:
            raise BrainError("not_signed_in")
        if "limit" in text.lower():
            raise BrainError("Your Claude usage limit is reached. The AI brain shares that limit.")
        raise BrainError("Claude could not answer: %s" % text[:160])
    return text


# ---------------------------------------------------------------- masking a sentence for Claude

def _describe(part):
    """What a placeholder stands for. Never includes the value itself."""
    if part["t"] == "name":
        return "a name"
    kind, raw = part["kind"], part["raw"]
    simple = {"amount": "a sum of money in rupees", "date": "a date", "phone": "a phone number",
              "percent": "a percentage", "year": "a year", "time": "a time of day",
              "code": "a reference code of letters and digits", "unclear": "an amount that could not be read",
              "email": "an e-mail address", "link": "a web address", "handle": "a social media handle"}
    if kind in simple:
        return simple[kind]
    digits = len(re.sub(r"\D", "", raw.split(".")[0]))
    plain = "," not in raw and "." not in raw
    if plain and 4 <= digits <= 8:
        return "bare number, %d digits" % digits
    if kind == "digits":
        return "an identifier, %d digits" % digits
    return "a number with %d digit%s" % (digits, "" if digits == 1 else "s")


POSSESSIVE = re.compile(r"(?:['\u2019]s|['\u2019])$", re.I)


def template(sentence):
    """Returns (masked text with {{Xn}} placeholders, {id: description}, {id: part}). For reading scripts;
    translation uses tr_template()."""
    _, parts = director.parse(sentence, mask_names=True, expand=False)
    text, tokens, held = [], {}, {}
    for p in parts:
        if p["t"] == "text":
            text.append(p["s"])
        else:
            key = "X%d" % (len(held) + 1)
            held[key] = p
            tokens[key] = _describe(p)
            text.append("{{%s}}" % key)
    return "".join(text), tokens, held


# ---------------------------------------------------------------- cache

def _key(sentence):
    return hashlib.sha1((VERSION + "|" + sentence).encode("utf-8")).hexdigest()


def _load():
    global _cache
    if _cache is None:
        try:
            with open(CACHE_FILE, encoding="utf-8") as f:
                _cache = json.load(f)
        except (OSError, ValueError):
            _cache = {}
    return _cache


def _save():
    tmp = CACHE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_cache, f, ensure_ascii=False)
    os.replace(tmp, CACHE_FILE)


def _script_key(sentence):
    # A script made before addresses were hidden has the address in its wording, so it must never be used again.
    return _key(("A|" if director.has_address(sentence) else "") + sentence)


def maskable(sentence):
    """Names can be hidden only in English and Hindi. A passage in another Indian language is not sent for a reading
    script or a masked overview."""
    return director.language(director.blank_addresses(sentence)) in ("en", "hi")


def script_for(sentence):
    """The cached reading script for a sentence, or None."""
    with _lock:
        return _load().get(_script_key(sentence))


# ---------------------------------------------------------------- preparing scripts

def _valid(entry, masked, tokens):
    """Reject anything that changed the placeholders or looks rewritten."""
    if not isinstance(entry, dict) or entry.get("lang") not in ("en", "hi") + OTHER:
        return None
    text = entry.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    got = TOKEN.findall(text)
    want = TOKEN.findall(masked)
    if got != want:                                   # same placeholders, same order, once each
        return None
    if re.search(r"\d", TOKEN.sub("", text)):         # rule 7: no digits written by Claude
        return None
    if entry["lang"] in OTHER:
        # written in its own script, not still in English letters
        lo, hi = SCRIPT_OF[entry["lang"]]
        body = TOKEN.sub("", text)
        letters = [c for c in body if c.isalpha()]
        native = sum(1 for c in letters if lo <= c <= hi)
        if not letters or native < 0.8 * len(letters):
            return None
    bare = re.sub(r"\[pause[^\]]*\]", "", text)
    if not 0.5 <= (len(bare) + 1) / (len(masked) + 1) <= 3.0:
        return None
    readings = {}
    for k, v in (entry.get("readings") or {}).items():
        if k in tokens and tokens[k].startswith("bare number") and v in READINGS:
            readings[k] = v
    return {"lang": entry["lang"], "text": text.strip(), "readings": readings}


def _parse_reply(reply):
    reply = re.sub(r"^```(?:json)?|```$", "", reply.strip(), flags=re.M).strip()
    a, b = reply.find("["), reply.rfind("]")
    if a < 0 or b < 0:
        raise BrainError("Claude gave no usable answer.")
    try:
        return json.loads(reply[a:b + 1])
    except ValueError:
        raise BrainError("Claude gave no usable answer.")


def prepare(sentences, neighbours=None):
    """Make sure every sentence has a reading script. Returns (ready, failed).
    neighbours: {sentence: (previous sentence, next sentence)}, used as context for lines that
    look like another language typed in English letters."""
    neighbours = neighbours or {}
    todo = []
    with _lock:
        cache = _load()
        for s in dict.fromkeys(sentences):
            if maskable(s) and _script_key(s) not in cache:
                todo.append(s)
    failed = 0
    for start in range(0, len(todo), BATCH):
        batch = todo[start:start + BATCH]
        made = [template(s) for s in batch]
        payload = []
        for i, m in enumerate(made):
            entry = {"i": i, "text": m[0], "tokens": m[1]}
            near = neighbours.get(batch[i])
            if near and director.foreign_spans(batch[i]):
                entry["before"] = template(near[0])[0] if near[0] and maskable(near[0]) else ""
                entry["after"] = template(near[1])[0] if near[1] and maskable(near[1]) else ""
            payload.append(entry)
        reply = _parse_reply(ask_claude(json.dumps(payload, ensure_ascii=False)))
        by_index = {e.get("i"): e for e in reply if isinstance(e, dict)}
        with _lock:
            for i, s in enumerate(batch):
                good = _valid(by_index.get(i), made[i][0], made[i][1])
                if good:
                    _cache[_script_key(s)] = good
                else:
                    failed += 1
            _save()
    return len(sentences) - failed, failed


# ---------------------------------------------------------------- translating a document

TR_MODEL = "sonnet"
TR_BATCH = 16
TR_PARALLEL = 3                 # batches sent to Claude side by side
TR_RETRIES = 2                  # further tries, one sentence at a time, each told why the last answer was refused
TR_VERSION = "t5"

# mode -> (language code, name given to Claude, its letters). Hindi and Hinglish can be read in Masked or Cloud mode,
# because this Mac's own rules speak their names and figures; the rest need Cloud mode.
_DEVANAGARI = (("ऀ", "ॿ"),)
TR_LANGS = {
    "hindi": ("hi", "Hindi", _DEVANAGARI),
    "hinglish": ("hi", "Hinglish", _DEVANAGARI),
    "bengali": ("bn", "Bengali", (("ঀ", "৿"),)),
    "marathi": ("mr", "Marathi", _DEVANAGARI),
    "tamil": ("ta", "Tamil", (("஀", "௿"),)),
    "telugu": ("te", "Telugu", (("ఀ", "౿"),)),
    "kannada": ("kn", "Kannada", (("ಀ", "೿"),)),
    "malayalam": ("ml", "Malayalam", (("ഀ", "ൿ"),)),
    "gujarati": ("gu", "Gujarati", (("઀", "૿"),)),
    "punjabi": ("pa", "Punjabi", (("਀", "੿"),)),
    "urdu": ("ur", "Urdu", (("؀", "ۿ"), ("ݐ", "ݿ"), ("ﭐ", "﷿"), ("ﹰ", "﻿"))),
}
TR_MODES = tuple(TR_LANGS)
MASKED_MODES = ("hindi", "hinglish")

TR_SYSTEM = """You translate text for a listener in India with poor eyesight. They will READ your translation on screen and HEAR it read aloud by a __VOICE__ text-to-speech voice. You translate only; you never summarise, comment or answer questions.

You receive a JSON object: "brief" (about the whole piece) and "sentences" (a list of sentences from it, in order). FIRST understand the whole piece: the brief says what the article is about, its tone, and how its key terms should be rendered. Translate for meaning in that context, never word by word: choose the sense that fits the article, keep pronouns and references consistent from one sentence to the next, and carry the register and rhythm of the original. A sentence may carry "before" and "after": its neighbouring sentences, for context only (so pronouns and tone stay consistent); do not return them. Private details, figures and web addresses have been replaced by placeholders like {{X1}}; the "tokens" object says what each placeholder stands for. The program puts them back itself, so they are never translated or changed. A sentence may carry "rejected": your previous answer for it was refused for that reason, so fix exactly that.

For every sentence return an object with:
  "i": the sentence number you were given
  "lang": always "__CODE__"
  "text": the translation
  "readings": for each placeholder described as "bare number", one of "quantity" (a count, measure or sum of money), "digits" (an identifier read digit by digit: PIN code, account, OTP, reference, phone) or "year". Omit other placeholders.

Rules for "text":
1. Translate faithfully and completely into __REGISTER__. Keep the meaning, the register (a newspaper stays a newspaper) and every fact. Do not add, drop, soften, explain or editorialise. Idioms may be rendered by their equivalent.
2. Keep every placeholder exactly as written, each exactly once. Build the grammar around it__EXAMPLE__; never inflect or alter the placeholder itself.
3. Never write a digit of your own: figures are already placeholders. If the sentence has digits that are part of a name or term (like "Nifty50" or "S&P500"), keep those same digits, written 0-9. A number written as an English word ("two", "third") is translated as a word.
4. Proper nouns that are not placeholders (people, places, organisations, brands, titles of books, films and songs, the names of laws and schemes) are not translated for meaning. __NAMES__
5. __MODE__
6. __ACRONYMS__
__EXTRA__8. Every sentence must come back in __LANGUAGE__. A headline, a caption, a fragment or a lone name is translated too (a name is written in __LANGUAGE__ letters). Only if there is truly nothing that can be put into __LANGUAGE__ may you return it unchanged.

Return only the JSON list, with no commentary and no code fence."""

_HINDI_EXTRA = """6a. Names of gods, deities, epic and religious figures (Krishna, Arjuna, Rama, Shiva, Hanuman, Ganesha, Lakshmi, Sita, Buddha, Mahavira...) are written in Devanagari the way a Hindi speaker says them, WITHOUT the final "a" sound: कृष्ण, अर्जुन, राम, शिव, हनुमान, गणेश, लक्ष्मी, सीता, बुद्ध, महावीर. Never write "कृष्णा" or "अर्जुना".
7. Add pause marks where a careful human reader would pause for meaning: [pause short] for a brief beat, [pause] between distinct points, [pause long] before a change of topic. Ordinary commas and the danda already pause, so short sentences usually need none.
7a. Keep every spoken sentence short enough to hear in one breath: no more than about 25 words. If the English sentence is long, with many clauses, split it into two or three Hindi sentences joined by the danda (।) at natural places, keeping every fact and the original order. Never leave a long run of clauses held together by commas alone, and never drop or merge content to shorten it.
"""

_OTHER_EXTRA = """7. Write no pause marks and no notes in brackets. Use ordinary __LANGUAGE__ punctuation. Keep every spoken sentence short enough to hear in one breath: if the English sentence is long, split it into two or three sentences at natural places, keeping every fact and the original order.
"""


def _tr_system(mode):
    code, language, _ = TR_LANGS[mode]
    if mode == "hindi":
        fill = {"VOICE": "Hindi", "REGISTER": "natural, spoken Hindi", "EXAMPLE": ' (for example "{{X1}} ने", "{{X2}} में", "{{X3}} को")',
                "NAMES": "Write them in Devanagari as they are pronounced, without an English possessive 's (\"Galle's fort\" becomes \"गाले का किला\").",
                "MODE": "Write in standard, everyday spoken Hindi in Devanagari. Common English loanwords may be written in Devanagari (बैंक, फ़ोन, मैच). Do not leave English words in English letters except acronyms (rule 6).",
                "ACRONYMS": 'Acronyms said letter by letter are written as their spoken letter names in Devanagari, spaced: "RBI" becomes "आर बी आई", "AI" becomes "ए आई". "am" after a time is "ए एम" and "pm" is "पी एम". Acronyms said as a word ("NASA", "SEBI", "PAN") stay as they are.',
                "EXTRA": _HINDI_EXTRA, "LANGUAGE": "Hindi"}
    elif mode == "hinglish":
        fill = {"VOICE": "Hindi", "REGISTER": "the Hinglish that educated urban Indians speak", "EXAMPLE": ' (for example "{{X1}} ने", "{{X2}} में", "{{X3}} को")',
                "NAMES": "Leave them in English letters, exactly as written (but drop an English possessive: \"Galle's fort\" becomes \"Galle का किला\").",
                "MODE": "Write the way an educated urban Indian speaks: Hindi grammar and Hindi words in Devanagari, with everyday English words and terms left in English letters (bank, phone, update, match, government, office, team). Do not force a Hindi word where people say the English one. Example: \"The bank asked him to update his KYC\" becomes \"बैंक ने उसे अपना K Y C update करने को कहा\".",
                "ACRONYMS": 'Acronyms said letter by letter are written as spaced capitals ("RBI" becomes "R B I"). Acronyms said as a word ("NASA", "SEBI", "PAN") stay as they are.',
                "EXTRA": _HINDI_EXTRA, "LANGUAGE": "Hinglish"}
    else:
        fill = {"VOICE": language, "REGISTER": "natural, everyday %s in its own script" % language, "EXAMPLE": "",
                "NAMES": "Write them in %s letters as %s speakers pronounce them, without an English possessive 's (add the %s possessive instead)." % (language, language, language),
                "MODE": "Write in standard, everyday %s in its own script. Common English loanwords that %s speakers use may be kept, written in %s letters. Do not leave English words in English letters, except acronyms that are said as a word." % (language, language, language),
                "ACRONYMS": 'Acronyms said letter by letter are written as their spoken letter names in %s letters, spaced. Acronyms said as a word ("NASA", "SEBI", "PAN") stay as they are. Names of gods and religious figures are written the way %s speakers say them.' % (language, language),
                "EXTRA": _OTHER_EXTRA.replace("__LANGUAGE__", language), "LANGUAGE": language}
    fill["CODE"] = code
    out = TR_SYSTEM
    for key, value in fill.items():
        out = out.replace("__%s__" % key, value)
    return out


# Web addresses, e-mail addresses, handles and hashtags: kept exactly as printed, and never part of what Claude is sent.
LITERAL = re.compile(
    r"(?:https?://|www\.)[^\s<>()\[\]\"']*[^\s<>()\[\]\"'.,;:!?]"
    r"|[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+"
    r"|(?<![\w@./])(?:[A-Za-z0-9\-]+\.)+(?:com|in|org|net|io|gov|edu|co)(?![A-Za-z0-9])(?:/[^\s<>()\[\]\"']*[^\s<>()\[\]\"'.,;:!?])?"
    r"|(?<![\w@#.])[@#](?=[0-9_]*[A-Za-z])[A-Za-z0-9_]{2,}")


def _listed_names(parts):
    """Cloud mode sends names to Claude, except those the user listed in Settings as always private."""
    entries = director.always_mask_list()
    if not entries:
        return parts
    listed = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(e) for e in sorted(entries, key=len, reverse=True)), re.I)
    out = []
    for p in parts:
        if p["t"] != "text":
            out.append(p)
            continue
        pos = 0
        for m in listed.finditer(p["s"]):
            if m.start() > pos:
                out.append({"t": "text", "s": p["s"][pos:m.start()]})
            out.append({"t": "name", "raw": m.group(0)})
            pos = m.end()
        if pos < len(p["s"]):
            out.append({"t": "text", "s": p["s"][pos:]})
    return out


def tr_template(piece, privacy):
    """The wording of a sentence as Claude receives it for translation: (masked text, {id: description}, {id: part}).
    Masked mode: every name, figure, date, code and web address is a placeholder.
    Cloud mode: names stay in the wording, so they can be written in the new language (except the always-private list);
    figures, dates, codes and web addresses are still placeholders, so Claude never writes one."""
    if privacy not in ("masked", "cloud"):
        raise BrainError("Translating sends the wording to Claude, so it needs Masked or Cloud.")
    chunks, pos = [], 0
    for m in LITERAL.finditer(piece):
        chunks.append((piece[pos:m.start()], None))
        chunks.append((None, m.group(0)))
        pos = m.end()
    chunks.append((piece[pos:], None))
    text, tokens, held = [], {}, {}

    def add(part, description):
        key = "X%d" % (len(held) + 1)
        held[key] = part
        tokens[key] = description
        text.append("{{%s}}" % key)

    for chunk, literal in chunks:
        if literal is not None:
            add({"t": "literal", "raw": literal}, "a web address, e-mail address or tag, kept exactly as printed")
            continue
        if not chunk:
            continue
        _, parts = director.parse(chunk, mask_names=(privacy == "masked"), expand=False)
        if privacy == "cloud":
            parts = _listed_names(parts)
        for p in parts:
            if p["t"] == "text":
                text.append(p["s"])
                continue
            poss = False
            if p["t"] == "name":                      # "Galle's": the possessive comes off, and the translation supplies its own
                bare = POSSESSIVE.sub("", p["raw"])
                if bare and bare != p["raw"] and not p["raw"].lower().endswith("ss'"):
                    p = dict(p, raw=bare)
                    poss = True
            add(p, _describe(p) + (" (it was a possessive in English, like \"X's\"; the possessive is not part of the placeholder, so write the possessive of your language after it)" if poss else ""))
    return "".join(text), tokens, held


def tr_needed(masked):
    """False when nothing is left to translate once the placeholders are taken out: the line is kept as printed."""
    return len(re.findall(r"[A-Za-z]", TOKEN.sub(" ", masked))) >= 2


def _tr_key(piece, mode, masked):
    # The wording actually sent is part of the key: if what gets hidden changes (a name learnt since, another privacy
    # mode), the old translation is simply not found and is made again, instead of being found and then refused.
    return _key("%s|%s|%s|%s" % (TR_VERSION, mode, piece, masked))


def translation_for(piece, mode, privacy):
    """The cached translation of a sentence for this privacy mode, or None."""
    masked = tr_template(piece, privacy)[0]
    with _lock:
        return _load().get(_tr_key(piece, mode, masked))


BRIEF_SYSTEM = """You prepare a translator. You are given the whole text of one printed article (private details are placeholders like {{X1}}). Read all of it and understand it before anything is translated.
Reply with ONLY a short plain-text brief of at most 120 words: what the article is about and who it is for, its tone and register (news report, analysis, feature, opinion), the main people, organisations, laws and schemes in play, any idioms, wordplay or technical terms that must be rendered by sense rather than word for word (and how), and anything that is easy to mistranslate. No JSON, no headings."""


def translation_brief(pieces, privacy):
    """One reading of the whole article, so the translation is made in context and never word by word."""
    text = "\n".join(tr_template(s, privacy)[0] for s in pieces)[:14000]
    if not text.strip():
        return ""
    try:
        return ask_claude(text, system=BRIEF_SYSTEM, model=TR_MODEL).strip()[:1200]
    except BrainError as e:
        if _fatal(e):
            raise
        return ""


MYTH_SYSTEM = """You prepare a Hindi text-to-speech voice. You are given an article. List every name in it, written in English letters, that belongs to religion, mythology, scripture or saints: gods and goddesses and their epithets (Keshava, Govinda), epic and Puranic characters, weapons and sacred things (Gandiva), scriptures, sacred places, festivals, and honorific religious words.
For each, give the Devanagari spelling exactly as a Hindi speaker pronounces it: the short final "a" is NOT sounded (Keshava -> केशव, Krishna -> कृष्ण, Arjuna -> अर्जुन, Yudhishthira -> युधिष्ठिर, Sanjaya -> संजय, Mahabharata -> महाभारत), while a long final vowel stays (Sita -> सीता, Radha -> राधा, Gita -> गीता, Ashwatthama -> अश्वत्थामा, Kunti -> कुंती).
Reply with ONLY a JSON object {"English spelling exactly as it appears": "देवनागरी"}. Include each distinct spelling that appears, including spelling variants. Do not include ordinary people, modern names or places."""


def myth_lookup(word):
    """The Devanagari Claude gave for a religious or mythological name earlier, or None."""
    with _lock:
        return (_load().get("myth|" + word.lower()) or None)


def learn_myth_names(pieces, privacy):
    """One look at the article for religious and mythological names; remembered on this Mac (cache) for reading.
    CLOUD MODE ONLY. In Masked mode there is nothing it could do without being shown the names, so it does nothing
    (the built-in list on this Mac still spells the well-known ones). Figures stay hidden even in Cloud mode."""
    if privacy != "cloud":
        return 0
    text = "\n".join(tr_template(s, "cloud")[0] for s in pieces)[:14000]
    if not text.strip():
        return 0
    try:
        reply = ask_claude(text, system=MYTH_SYSTEM, model=TR_MODEL)
    except BrainError:
        return 0
    m = re.search(r"\{.*\}", reply, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        return 0
    n = 0
    with _lock:
        cache = _load()
        for k, v in (data.items() if isinstance(data, dict) else []):
            if (isinstance(k, str) and isinstance(v, str) and re.fullmatch(r"[A-Za-z' -]{2,40}", k)
                    and re.fullmatch(r"[ऀ-ॿ ]{1,40}", v.strip())):
                for part_k, part_v in zip(k.split(), v.split()) if len(k.split()) == len(v.split()) else [(k, v)]:
                    cache["myth|" + part_k.lower()] = part_v.strip()
                    n += 1
        _save()
    return n


_PAUSE = re.compile(r"\[pause[^\]]*\]")


def _digit_runs(text):
    """Every run of digits, in any script, as plain 0-9."""
    return sorted("".join(str(unicodedata.digit(c)) for c in run) for run in re.findall(r"\d+", text))


def check_translation(entry, masked, tokens, mode):
    """(script, None) for a translation that can be used, or (None, (what to tell Claude, what to tell the user))."""
    def no(for_claude, for_user):
        return None, (for_claude, for_user)

    if not isinstance(entry, dict) or not isinstance(entry.get("text"), str) or not entry["text"].strip():
        return no("no translation was returned for this sentence", "Claude sent nothing back for it")
    code, language, ranges = TR_LANGS[mode]
    text = entry["text"].strip()
    if code != "hi":
        text = re.sub(r"\s+", " ", _PAUSE.sub(" ", text)).strip()       # only the Hindi voice path understands pause marks
    if sorted(TOKEN.findall(text)) != sorted(TOKEN.findall(masked)):    # word order differs: any order, each exactly once
        want = ", ".join("{{X%s}}" % t for t in TOKEN.findall(masked)) or "none"
        return no("the placeholders must each appear exactly once and nothing else may be added; this sentence has: %s" % want,
                  "a hidden name or figure was lost or repeated")
    bare = _PAUSE.sub("", TOKEN.sub(" ", text))
    source = TOKEN.sub(" ", masked)
    if any(c in bare and c not in source for c in "{}"):
        return no("a stray brace appeared outside the placeholders", "the answer was garbled")
    if _digit_runs(bare) != _digit_runs(source):
        return no("you wrote, dropped or changed a digit; the only digits allowed are the ones printed in the sentence outside the placeholders, copied exactly",
                  "a figure was added, dropped or changed")
    source_words = re.findall(r"[A-Za-z]+", source)
    # Unchanged is allowed only for a very short line with no ordinary word in it ("PTI", "NASA", "Nifty50").
    unchanged_ok = (re.sub(r"\W", "", bare).lower() == re.sub(r"\W", "", source).lower() and len(source_words) <= 2
                    and not any(director._known(w.lower()) and not w.isupper() for w in source_words))

    def in_script(c):
        return any(lo <= c <= hi for lo, hi in ranges)
    other = [c for c in bare if c.isalpha() and ord(c) >= 0x250 and not in_script(c) and c not in source]
    if len(other) > 1:                                                  # another script altogether (Hindi sent back for Tamil)
        return no("it is not in %s; write it in %s" % (language, language), "it came back in the wrong language")
    if sum(len(w) for w in source_words) >= 3 and not unchanged_ok:
        body = re.sub(r"(?<![A-Za-z])[A-Z]{2,}(?![A-Za-z])", " ", bare)  # SEBI, NASA may stay in English letters
        native = sum(1 for c in body if c.isalpha() and in_script(c))
        latin = sum(1 for c in body if c.isalpha() and ord(c) < 0x250)
        if mode == "hinglish":
            enough = native > 0 or len(source_words) < 5                # Hinglish keeps many English words, rightly
        else:
            enough = native > 0 and native >= 0.5 * (native + latin)
        if not enough:
            return no("it was returned unchanged or mostly in English letters; write it in %s%s" % (
                language, "" if mode == "hinglish" else ", spelling any names in %s letters" % language),
                "it came back mostly in English")
    shown = _PAUSE.sub("", text)
    upper = 4.0 if len(masked) >= 25 else 9.0
    if not 0.3 <= (len(shown) + 1) / (len(masked) + 1) <= upper:
        return no("the answer was far shorter or longer than the sentence; translate all of it and add nothing",
                  "the answer was cut short or far too long")
    readings = {}
    given = entry.get("readings")
    for k, v in (given.items() if isinstance(given, dict) else []):
        if k in tokens and tokens[k].startswith("bare number") and v in READINGS:
            readings[k] = v
    return {"lang": code, "text": text, "readings": readings}, None


def _fatal(e):
    """Errors that another try cannot fix."""
    text = str(e)
    return text in ("not_signed_in", "not_installed") or "usage limit" in text


class Cancelled(Exception):
    pass


def translate(pieces, mode, privacy, neighbours=None, brief="", progress=None, cancelled=None):
    """Make sure every sentence has a translation in the cache. Returns {sentence: why it could not be translated}
    for those that failed (empty when all succeeded). progress(sentence) is called as each one is settled.
    Claude only ever sees tr_template()'s wording: see there for what is hidden in each privacy mode."""
    if mode not in TR_LANGS:
        raise BrainError("Unknown language.")
    if privacy == "masked" and mode not in MASKED_MODES:
        raise BrainError("%s needs Cloud mode." % TR_LANGS[mode][1])
    neighbours = neighbours or {}
    system = _tr_system(mode)
    stop = threading.Event()
    failed = {}

    def wording(s):
        return tr_template(s, privacy)[0] if s else ""

    made = {s: tr_template(s, privacy) for s in dict.fromkeys(pieces)}      # worked out first, one at a time
    with _lock:
        cache = _load()
        todo = [s for s in made if _tr_key(s, mode, made[s][0]) not in cache]
    near = {s: (wording(neighbours[s][0]), wording(neighbours[s][1])) for s in todo if s in neighbours}

    def check_stop():
        if stop.is_set() or (cancelled and cancelled()):
            raise Cancelled()

    def ask(payload):
        check_stop()
        try:
            return _parse_reply(ask_claude(json.dumps({"brief": brief, "sentences": payload}, ensure_ascii=False),
                                           system=system, model=TR_MODEL)), None
        except BrainError as e:
            if _fatal(e):
                stop.set()
                raise
            return None, str(e)

    def entry_for(i, s, rejected=None):
        entry = {"i": i, "text": made[s][0], "tokens": made[s][1]}
        if s in near:
            entry["before"], entry["after"] = near[s]
        if rejected:
            entry["rejected"] = rejected
        return entry

    def settle(s, entry):
        good, why = check_translation(entry, made[s][0], made[s][1], mode)
        if good:
            with _lock:
                _load()[_tr_key(s, mode, made[s][0])] = good
                _save()
            if progress:
                progress(s)
        return why

    def one_batch(batch):
        reply, problem = ask([entry_for(i, s) for i, s in enumerate(batch)])
        by_index = {e.get("i"): e for e in reply or [] if isinstance(e, dict)}
        redo = []
        for i, s in enumerate(batch):
            why = settle(s, by_index.get(i)) if reply is not None else (None, problem)
            if why:
                redo.append((s, why))
        for s, why in redo:                                   # then one at a time, told what was wrong
            for _ in range(TR_RETRIES):
                reply, problem = ask([entry_for(0, s, why[0])])
                if reply is None:
                    why = (why[0], problem)
                    continue
                first = next((e for e in reply if isinstance(e, dict)), None)
                why = settle(s, first)
                if not why:
                    break
            if why:
                failed[s] = why[1]
                if progress:
                    progress(s)

    batches = [todo[i:i + TR_BATCH] for i in range(0, len(todo), TR_BATCH)]
    if batches:
        with ThreadPoolExecutor(max_workers=TR_PARALLEL) as pool:
            futures = [pool.submit(one_batch, b) for b in batches]
            error = None
            for f in futures:
                try:
                    f.result()
                except BrainError as e:
                    error = error or e
                    stop.set()
                except Cancelled as e:
                    error = error or e
        if error:
            raise error
    return failed


def parts_from_translation(piece, script, mode, privacy):
    """Rebuild director parts from a translation plus the real values held on this Mac. Returns (language code, parts),
    or None if the sentence no longer matches. Parts keep their kind, so they can be shown or spoken by the rules."""
    masked, _, held = tr_template(piece, privacy)
    if sorted(TOKEN.findall(script["text"])) != sorted(TOKEN.findall(masked)):
        return None
    parts, pos = [], 0
    for m in TOKEN.finditer(script["text"]):
        if m.start() > pos:
            parts.append({"t": "text", "s": script["text"][pos:m.start()]})
        key = "X" + m.group(1)
        parts.append(dict(held[key], reading=script["readings"].get(key)))
        pos = m.end()
    if pos < len(script["text"]):
        parts.append({"t": "text", "s": script["text"][pos:]})
    return TR_LANGS[mode][0], parts


def shown_translation(piece, script, mode, privacy):
    """The translated sentence as it appears on screen, or None."""
    rebuilt = parts_from_translation(piece, script, mode, privacy)
    if not rebuilt:
        return None
    code, parts = rebuilt
    out = []
    for p in parts:
        if p["t"] == "text":
            out.append(_PAUSE.sub(" ", p["s"]))
        elif p["t"] == "name":
            out.append((director.devanagari_myth(p["raw"]) if code == "hi" else None) or p["raw"])
        elif p["t"] == "literal":
            out.append(p["raw"])
        else:
            out.append(director.shown_item(p, code))
    text = re.sub(r"\s+", " ", "".join(out))
    return re.sub(r" +([,.!?;:।۔،])", r"\1", text).strip()


def spoken_translation(piece, script, mode, privacy):
    """What to hand to the reader: for Hindi and Hinglish, ("hi", director parts) with every figure turned into Hindi
    words by this Mac's rules; for other languages, (code, one text part)."""
    rebuilt = parts_from_translation(piece, script, mode, privacy)
    if not rebuilt:
        return None
    code, parts = rebuilt
    if code != "hi":
        text = "".join(p["s"] if p["t"] == "text" else p["raw"] if p["t"] in ("name", "literal")
                       else director.said_item(p, code) for p in parts)
        return code, [{"t": "text", "s": text}]
    out = []
    for p in parts:
        if p["t"] == "item":
            out.append(director.reread(p, "hi", p.get("reading")))
        elif p["t"] == "literal":                    # a web address is read as any other wording: names and figures stay hidden
            out += director.parse(p["raw"], mask_names=(privacy == "masked"), expand=True)[1]
        else:
            out.append(p)
    return code, director.hindi_myth_parts(out)


# ---------------------------------------------------------------- lines in another Indian language

FOREIGN_SYSTEM = """You help a reading aloud tool. You are given ONE line that appeared in an English article, plus the sentences before and after it for context. The line may be in another Indian language typed in English letters (a song lyric, a saying, a quotation).
Reply with ONLY a JSON object, no other text:
{"lang": "<code>", "text": "<the line in that language's own script>"}
Codes: "bn" Bengali, "as" Assamese, "mr" Marathi, "ta" Tamil, "te" Telugu, "kn" Kannada, "ml" Malayalam, "gu" Gujarati, "pa" Punjabi, "ur" Urdu, "hi" Hindi.
Rules: Write the line word for word in the native script of that language, keeping its own spelling and word order. Never translate. Keep the line breaks of the line exactly where they are (a \\n in the text stays a \\n in your answer). Use the surrounding sentences to decide the language (an article that says the song is Assamese makes it Assamese). If you are not sure of the language or cannot spell it properly, reply {"lang": "en", "text": ""}."""


def foreign_script(sentence, before="", after=""):
    """(lang, native-script text) for a romanised line of another Indian language, or None.
    Unmasked: used only in Cloud mode, where the text goes to the cloud voice anyway."""
    key = _key("F|" + sentence)
    with _lock:
        hit = _load().get(key)
    if hit is not None:
        return (hit["lang"], hit["text"]) if hit else None
    prompt = json.dumps({"before": before, "line": sentence, "after": after}, ensure_ascii=False)
    raw = ask_claude(prompt, FOREIGN_SYSTEM)
    a, b = raw.find("{"), raw.rfind("}")
    try:
        reply = json.loads(raw[a:b + 1])
    except ValueError:
        return None
    lang, text = reply.get("lang"), str(reply.get("text") or "").strip()
    good = lang in OTHER and text and not re.search(r"[0-9{}]", text)
    if good:
        lo, hi = SCRIPT_OF[lang]
        letters = [c for c in text if c.isalpha()]
        good = bool(letters) and sum(1 for c in letters if lo <= c <= hi) >= 0.8 * len(letters)
    with _lock:
        _load()[key] = {"lang": lang, "text": text} if good else {}
        _save()
    return (lang, text) if good else None


# ---------------------------------------------------------------- turning a script back into parts

CUE_SYSTEM = """You are the music supervisor for an audio edition of a printed article, working like the sound designer of a documentary or a podcast. A narrator reads the article aloud; you decide how music is used under it. Music is used with restraint: it should feel chosen for this piece, never like a blanket of mood music.

Choose the track by the piece's own subject, setting and tone, not by incidental place names or one passing theme: a story set in Scotland about industrial history is not an Indian-culture story because a fabric was sold in India. When two tracks could fit, prefer the more neutral one. Use each track only for what its description says.

You are given the article's paragraphs, numbered from 0, and a library of tracks (each with an id and what it is for). Decide:
- "music": true or false. Use NO music for hard news, crime, courts, accidents, disasters, obituaries, sharp political opinion, or dense facts and figures. Mythological, epic and scriptural storytelling (the Mahabharata, the Ramayana, the Puranas, sacred stories and their moral dilemmas) is NOT hard news even when it has war and killing: it is drama, and takes music with a full arc. Use music for features, food, culture, travel, memoir, human-interest and reflective writing.
- "track": the id of the library track that best fits the subject and tone.
- "intro": true if the music should come up alone for a few seconds under the headline before the narrator starts.
- "lifts": paragraph numbers where a new section begins or the story turns (the music rises a little in the pause before them). Few, only where it really helps; often none or two or three.
- "hush": paragraph numbers that are mostly a direct quotation or dialogue, where the music should drop lower.
- "scenes": the sound design of the WHOLE piece, planned as a shape from beginning to end, the way a film composer scores a sequence rather than sentence by sentence. A list of consecutive scenes, each {"from": n, "bed": b}, meaning "from paragraph n until the next scene begins, the music under the narrator is b". The first scene starts at 0. b is one of: "rest" (no music at all: the narrator stands alone, used for a grave or weighty passage, dense facts, a stretch of dialogue, and for a short silence just before the peak so that it lands), "low" (a quiet bed under ordinary exposition), "mid" (the normal bed), "high" (a fuller bed for the peak or the climax, used once or twice at most). Use 3 to 6 scenes for a long piece, 1 to 3 for a short one. Every scene except a short "rest" lasts at least 3 paragraphs: never change often, because changes are slow, gentle fades and a flickering score is worse than none. Think of the whole arc: how it opens, where it settles, where it builds, where it should go quiet, how it ends. Sudden effects and sound hits are not used.
- "outro": "swell" if the ending deserves the music rising after the last word, otherwise "fade".
- "why": one short sentence explaining your choice.

Reply with ONLY a JSON object with those keys."""


def cue_sheet(title, texts, tracks):
    """A cue sheet for one article. The article text goes to Anthropic, so callers use this only in Cloud mode."""
    library = "\n".join("- %s: %s Suits: %s." % (t["id"], t.get("style", ""), t.get("fits", "")) for t in tracks)
    paras = "\n".join("%d. %s" % (i, re.sub(r"\s+", " ", p)[:300]) for i, p in enumerate(texts))
    reply = ask_claude("Title: %s\n\nLibrary:\n%s\n\nParagraphs:\n%s" % (title, library, paras), system=CUE_SYSTEM, model="sonnet")
    m = re.search(r"\{.*\}", reply, re.S)
    try:
        raw = json.loads(m.group(0)) if m else None
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        raise BrainError("Claude gave an unexpected cue sheet.")
    return raw


def parts_from_script(sentence, script):
    """Rebuild director parts from Claude's wording plus the real values held on this Mac.
    Returns (lang, parts) or None if the sentence no longer matches the script."""
    masked, tokens, held = template(sentence)
    if TOKEN.findall(script["text"]) != TOKEN.findall(masked):
        return None
    lang = script["lang"]
    parts, pos = [], 0
    for m in TOKEN.finditer(script["text"]):
        if m.start() > pos:
            parts.append({"t": "text", "s": script["text"][pos:m.start()]})
        key = "X" + m.group(1)
        part = held[key]
        if part["t"] == "item":
            part = director.reread(part, lang, script["readings"].get(key))
        parts.append(part)
        pos = m.end()
    if pos < len(script["text"]):
        parts.append({"t": "text", "s": script["text"][pos:]})
    return lang, parts


# ---------------------------------------------------------------- overview of a document

OVERVIEW_SYSTEM = """You give a short overview of a document for a listener in India with poor eyesight, before it is read aloud to them.

You receive the document text. Private details may have been replaced by placeholders like {{NAME1}} or {{NUM3}}. If you need to refer to one, write the placeholder exactly as given; never guess what it stands for.

Return one JSON object and nothing else:
  "kind": a short phrase saying what sort of document this is (for example "bank letter about a fixed deposit", "short story", "newspaper front page")
  "topics": three to six short phrases naming what it covers
  "summary": exactly two sentences summarising it
  "articles": only if the text is divided by lines starting with "## ARTICLE n:", a list of {"n": n, "line": one sentence on that article}; otherwise omit

Write in the main language of the document: Hindi in Devanagari script for a Hindi or Hinglish document, English otherwise. State only what the text says. Do not add advice or opinions."""


def _tokenised(paragraphs):
    """Replace every name and number with a document-wide placeholder. Returns (text, {token: value})."""
    ids, back, out = {}, {}, []
    for para in paragraphs:
        # a headline is masked like any other line; only the "## ARTICLE n: " in front of it is kept as it is
        mark = re.match(r"## ARTICLE \d+: ", para)
        mark = mark.group(0) if mark else ""
        para = para[len(mark):]
        if not maskable(para):
            if mark:
                out.append(mark + "(headline in another language, not shown)")
            continue
        _, parts = director.parse(para, mask_names=True, expand=False)
        text = []
        for p in parts:
            if p["t"] == "text":
                text.append(p["s"])
                continue
            raw = p["raw"]
            kind = "NAME" if p["t"] == "name" else {"amount": "AMOUNT", "date": "DATE", "code": "CODE",
                                                    "phone": "PHONE", "email": "ADDRESS", "link": "ADDRESS",
                                                    "handle": "ADDRESS"}.get(p["kind"], "NUM")
            key = (kind, raw.lower())
            if key not in ids:
                ids[key] = "{{%s%d}}" % (kind, sum(1 for k in ids if k[0] == kind) + 1)
                back[ids[key]] = raw
            text.append(ids[key])
        out.append(mark + "".join(text))
    return "\n\n".join(out), back


def overview(paragraphs, masked):
    """paragraphs: the document's paragraphs in order (article headings as '## ARTICLE n: title')."""
    if masked:
        text, back = _tokenised(paragraphs)
        if not text.strip():
            raise BrainError("Masked cannot hide names in this language, so none of it was sent. Choose Cloud for an overview.")
    else:
        text, back = "\n\n".join(paragraphs), {}
    if len(text) > 26000:
        text = text[:20000] + "\n\n[... middle of the document left out ...]\n\n" + text[-5000:]
    reply = ask_claude(text, OVERVIEW_SYSTEM)
    a, z = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[a:z + 1])
    except ValueError:
        raise BrainError("Claude gave no usable overview.")

    def fill(value):
        value = str(value)
        for token, raw in back.items():
            value = value.replace(token, raw)
        return re.sub(r"\{\{[A-Z]+\d+\}\}", "", value).strip()
    result = {"kind": fill(data.get("kind", "")), "summary": fill(data.get("summary", "")),
              "topics": [fill(t) for t in (data.get("topics") or []) if str(t).strip()][:6], "articles": []}
    for item in data.get("articles") or []:
        if isinstance(item, dict) and isinstance(item.get("n"), int) and item.get("line"):
            result["articles"].append({"n": item["n"], "line": fill(item["line"])})
    if not result["summary"]:
        raise BrainError("Claude gave no usable overview.")
    return result


# ---------------------------------------------------------------- tidying a page's article split

SEGMENT_SYSTEM = """You sort the text lines of one newspaper page into articles. The lines were recognised from a photo. Each has a number "i", its text "t", its position on the page "x" and "y" (0 to 1 from the top-left corner), its width "w" and its type size "s" relative to normal body text (1.0).

Return one JSON object and nothing else:
  "header": [line numbers of the masthead, date, page number, adverts and other furniture]
  "articles": [{"headline": [line numbers of the headline, in order], "body": [line numbers of the article's text, in the order a person would read them]}]

Rules: use every line number exactly once. Headlines are in bigger type and sit above their article. Body text runs down one column, then continues at the top of the next column to the right, under the same headline. Captions and bylines belong to the body of their article. Do not rewrite, merge or skip any line; return numbers only."""


def segment(lines):
    """lines: mended page lines with positions. Returns {"header": [...], "articles": [...]} of
    line-number lists, or raises BrainError."""
    import statistics
    body_h = statistics.median(l["h"] for l in lines)
    payload = [{"i": i, "t": l["text"], "x": round(l["x"], 3), "y": round(l["y"], 3),
                "w": round(l["w"], 3), "s": round(l["h"] / body_h, 2)} for i, l in enumerate(lines)]
    reply = ask_claude(json.dumps(payload, ensure_ascii=False), SEGMENT_SYSTEM)
    a, z = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[a:z + 1])
    except ValueError:
        raise BrainError("Claude gave no usable article split.")
    seen, n = set(), len(lines)

    def clean(numbers):
        out = []
        for i in numbers or []:
            if isinstance(i, int) and 0 <= i < n and i not in seen:
                seen.add(i)
                out.append(i)
        return out
    articles = []
    for item in data.get("articles") or []:
        if isinstance(item, dict):
            head, body = clean(item.get("headline")), clean(item.get("body"))
            if head and body:
                articles.append({"headline": head, "body": body})
    header = clean(data.get("header"))
    if len(articles) < 2 or len(seen) < 0.85 * n:
        raise BrainError("Claude's article split left out too much of the page.")
    return {"header": header, "articles": articles}
