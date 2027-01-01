#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Oratrr server.

Runs only on this Mac (127.0.0.1). Standard library only.

    python3 server.py            -> http://localhost:4190

What leaves the Mac: the text of each "say" segment and each kit clip
(single digits, number words, letters, one name at a time), sent to
Google Cloud Text-to-Speech. Audio is cached in ./cache so each piece
of text is only ever sent once per voice.
"""
import array
import base64
import glob
import hashlib
import http.client
import io
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import shutil
import urllib.parse

import random
import string

import brain
import decoys
import director
import extract
import hinglish
import layout
import listen
import score
import review
import regions
import trust

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(HERE, "cache")
KEY_FILE = os.path.join(HERE, "google_key.txt")
USAGE_FILE = os.path.join(HERE, "usage.json")
PORT = int(os.environ.get("ORATTRRR_PORT") or 4190)   # another port = a developer's second copy
RATE = 24000                      # samples per second, mono, 16-bit
MONTHLY_GUARD = 900000            # the usual stop, before the 1,000,000 free characters
GUARDS = (900000, 1200000, 1500000, 2000000)      # what the reader may set it to (22 Dec 2026); past 1,000,000 Google charges
ENDPOINT = "https://texttospeech.googleapis.com/v1/text:synthesize"
LOCALE = {"en": "en-IN", "hi": "hi-IN", "bn": "bn-IN", "mr": "mr-IN", "ta": "ta-IN", "te": "te-IN",
          "kn": "kn-IN", "ml": "ml-IN", "gu": "gu-IN", "pa": "pa-IN", "ur": "ur-IN",
          "as": "bn-IN"}            # Google has no Assamese voice; Bengali shares the script but not every sound
NO_VOICE = {"or"}                   # Odia: no Google voice at all
APPROXIMATE = {"as"}                # read with a neighbouring language's voice
FAKE = "--fake" in sys.argv       # developer test mode: no network, macOS `say`

FEMALE = ["Kore", "Aoede", "Leda", "Sulafat", "Achernar", "Autonoe", "Callirrhoe",
          "Despina", "Erinome", "Gacrux", "Laomedeia", "Pulcherrima", "Vindemiatrix", "Zephyr"]
MALE = ["Charon", "Puck", "Orus", "Algieba", "Achird", "Algenib", "Alnilam", "Enceladus",
        "Fenrir", "Iapetus", "Rasalgethi", "Sadachbia", "Sadaltager", "Schedar",
        "Umbriel", "Zubenelgenubi"]

_usage_lock = threading.Lock()


SETTINGS_FILE = os.path.join(HERE, "settings.json")
DEFAULTS = {"female": "Kore", "male": "Charon", "gender": "female", "pace": "unhurried",
            "theme": "auto", "textSize": 21, "contrast": "standard", "expressive": True,
            "narratorVoice": "indian", "monthlyStop": MONTHLY_GUARD, "voiceModel": ""}
# Unhurried is no longer a slowed voice (slowing Chirp flattens it): it reads at the natural speed with longer pauses
# between sentences and paragraphs (GAPS below, and the same numbers in reader.html).
PACES = {"unhurried": 1.0, "natural": 1.0, "brisk": 1.1}
GAPS = {"unhurried": 1.3, "natural": 1.0, "brisk": 0.85}
_settings = None


def load_settings():
    global _settings
    if _settings is None:
        _settings = dict(DEFAULTS)
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                _settings.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass
        use_voice_model()
    return _settings


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def save_settings(data):
    s = load_settings()
    if data.get("female") in FEMALE:
        s["female"] = data["female"]
    if data.get("male") in MALE:
        s["male"] = data["male"]
    if data.get("gender") in ("female", "male"):
        s["gender"] = data["gender"]
    if data.get("pace") in PACES:
        s["pace"] = data["pace"]
    if data.get("theme") in ("auto", "light", "dark"):
        s["theme"] = data["theme"]
    if isinstance(data.get("textSize"), (int, float)):
        s["textSize"] = max(16, min(48, int(data["textSize"])))
    if data.get("contrast") in ("standard", "high", "max"):
        s["contrast"] = data["contrast"]
    if isinstance(data.get("expressive"), bool):
        s["expressive"] = data["expressive"]
    if data.get("narratorVoice") in ("indian", "chosen"):
        s["narratorVoice"] = data["narratorVoice"]
    if isinstance(data.get("voiceModel"), str) and re.fullmatch(r"(gemini-[a-z0-9.\-]{3,60})?", data["voiceModel"]):
        s["voiceModel"] = data["voiceModel"]
        use_voice_model()
    if data.get("monthlyStop") in GUARDS:
        s["monthlyStop"] = data["monthlyStop"]
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(s, f)
    for key, path in (("pronunciations", director.PRON_FILE), ("alwaysMask", director.NAMES_FILE)):
        if isinstance(data.get(key), str):
            with open(path, "w", encoding="utf-8") as f:
                f.write(data[key].strip() + "\n")
    return s


director.MYTH_HOOK = brain.myth_lookup
_tl = threading.local()


def pace():
    """The reading pace: the user's setting times the sound design's per-paragraph nudge (0.88 to 1.12)."""
    return round(PACES.get(load_settings()["pace"], 1.0) * getattr(_tl, "mult", 1.0), 3)


def clamp_rate(v):
    try:
        return round(min(1.12, max(0.88, float(v))), 2)
    except (TypeError, ValueError):
        return 1.0


class SpeakError(Exception):
    def __init__(self, message, code=None):
        Exception.__init__(self, message)
        self.code = code


class Stopped(Exception):
    """The user pressed Cancel."""


# ---------------------------------------------------------------- key + usage

def read_key():
    try:
        with open(KEY_FILE, "r") as f:
            return f.read().strip()
    except OSError:
        return ""


def save_key(key):
    fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key.strip())
    os.chmod(KEY_FILE, 0o600)


def month():
    return time.strftime("%Y-%m")


def guard():
    """Characters a month after which the standard voice stops: the reader's own choice, never above the largest offered."""
    g = load_settings().get("monthlyStop")
    return g if g in GUARDS else MONTHLY_GUARD


def _indian(n):
    """900000 -> 9,00,000"""
    t = str(int(n))
    head, tail = t[:-3], t[-3:]
    return (re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head) + "," if head else "") + tail


def usage_this_month():
    try:
        with open(USAGE_FILE, "r") as f:
            return int(json.load(f).get(month(), 0))
    except (OSError, ValueError):
        return 0


def add_usage(chars):
    with _usage_lock:
        try:
            with open(USAGE_FILE, "r") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        data[month()] = int(data.get(month(), 0)) + chars
        with open(USAGE_FILE, "w") as f:
            json.dump(data, f)


# ---------------------------------------------------------------- audio helpers

def silence(ms):
    return bytes(2 * int(RATE * ms / 1000))


def pcm_from_wav(blob):
    """Pull raw samples out of a WAV blob. Walks the chunks and stops at the end of the "data" chunk: Gemini 3.8 puts a
    C2PA signature chunk after the sound, which played as a loud screech when everything after "data" was taken.
    A missing or impossible length (streamed WAVs write 0 or 0xFFFFFFFF) still falls back to the rest of the blob."""
    if blob[:4] != b"RIFF" or blob[8:12] != b"WAVE":
        return blob
    i = 12
    while i + 8 <= len(blob):
        cid, size = blob[i:i + 4], struct.unpack("<I", blob[i + 4:i + 8])[0]
        if cid == b"data":
            end = i + 8 + size
            if size == 0 or end > len(blob):
                end = len(blob)
                k = blob.rfind(b"C2PA", i + 8)  # a signature chunk that runs to the very end is not sound either
                if k > 0 and k + 8 <= len(blob) and k + 8 + struct.unpack("<I", blob[k + 4:k + 8])[0] == len(blob):
                    end = k
            pcm = blob[i + 8:end]
            return pcm[: len(pcm) // 2 * 2]
        i += 8 + size + (size & 1)
    j = blob.find(b"data")
    return blob[j + 8:] if j >= 0 else blob


def trim(pcm, threshold=260, pad_ms=14):
    """Cut the silence at both ends of a clip so splices sit tight."""
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    n = len(a)
    first = 0
    while first < n and abs(a[first]) < threshold:
        first += 1
    last = n - 1
    while last > first and abs(a[last]) < threshold:
        last -= 1
    pad = int(RATE * pad_ms / 1000)
    return a[max(0, first - pad): min(n, last + pad)].tobytes()


def wav_bytes(pcm):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return buf.getvalue()


# ---------------------------------------------------------------- synthesis

LOCAL_VOICES = {
    ("en", False): ["Isha (Premium)", "Isha (Enhanced)", "Veena", "Rishi"],
    ("en", True): ["Rishi (Enhanced)", "Rishi"],
    ("hi", False): ["Kiyara (Premium)", "Lekha (Enhanced)", "Lekha"],
    ("hi", True): ["Kiyara (Premium)", "Lekha (Enhanced)", "Lekha"],
}


def _local_tts(field, content, lang, speaker):
    """On-Mac voice for private reading. Nothing leaves the computer."""
    text = re.sub(r"<[^>]+>", " ", content)
    text = re.sub(r"\[pause[^\]]*\]", ", ", text)
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "o.wav")
        for voice in LOCAL_VOICES[(lang, speaker in MALE)]:
            r = subprocess.run(["say", "-v", voice, "-r", str(int(170 * pace())), "-o", out,
                                "--data-format=LEI16@%d" % RATE, text],
                               capture_output=True)
            if r.returncode == 0 and os.path.exists(out):
                with open(out, "rb") as f:
                    return pcm_from_wav(f.read())
    raise SpeakError("No on-Mac voice is installed for this language.")


GOOGLE_PASSING = (429, 500, 502, 503, 504)        # busy or briefly broken: worth another try
GOOGLE_WAITS = (1.0, 2.5, 6.0)                    # seconds before each further try


def _ask_google(body, key):
    """One request to Google's voice. A long download makes hundreds of these, so a passing fault (a busy server, a
    dropped or slow connection) is tried again instead of ending the whole file. A refusal is not tried again."""
    for attempt in range(len(GOOGLE_WAITS) + 1):
        req = urllib.request.Request(ENDPOINT, data=body, method="POST", headers={
            "Content-Type": "application/json; charset=utf-8",
            "X-Goog-Api-Key": key,
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode("utf-8"))
            if not data.get("audioContent"):
                raise ValueError("no audio in the reply")
            return data
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode("utf-8"))["error"]["message"]
            except Exception:
                msg = "HTTP %s" % e.code
            if e.code not in GOOGLE_PASSING or attempt == len(GOOGLE_WAITS):
                raise SpeakError("Google said: %s" % msg)
        except (OSError, http.client.HTTPException, ValueError) as e:       # OSError covers time-outs and network faults
            if attempt == len(GOOGLE_WAITS):
                raise SpeakError("Could not reach Google: %s" % (getattr(e, "reason", None) or e))
        time.sleep(GOOGLE_WAITS[attempt])


def _google_tts(field, content, lang, speaker):
    key = read_key()
    if not key:
        raise SpeakError("No Google key saved yet. Add it in Settings.")
    if usage_this_month() + len(content) > guard():
        raise SpeakError("The standard voice has reached the monthly stop you set in Settings (%s characters). This is Orator's own "
                         "stop, not Google's. Raise it in Settings to carry on, or wait for the 1st." % _indian(guard()), "limit")
    locale = LOCALE[lang]
    body = json.dumps({
        "input": {field: content},
        "voice": {"languageCode": locale, "name": "%s-Chirp3-HD-%s" % (locale, speaker)},
        "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": RATE, "speakingRate": pace()},
    }).encode("utf-8")
    data = _ask_google(body, key)
    add_usage(len(content))
    return pcm_from_wav(base64.b64decode(data["audioContent"]))


# ---------------------------------------------------------------- the expressive narrator (Gemini)
# In Cloud mode, prose in English, Hindi and Bengali is read by a Gemini voice that is told how to read it. It works on
# whole paragraphs and on the visitor's own free Gemini allowance, which is per model (gemini-3.8-flash-tts: 10
# requests a day). When one model cannot answer (its allowance is used up, it is busy or slow), that model rests and the
# next one reads. When every model rests, or the key is refused, the standard voice (Chirp) reads instead.
# Figures, codes and every other language stay with the standard voice, which never changes a word.
GEMINI_FILE = os.path.join(HERE, "gemini_key.txt")
GEMINI_FILE2 = os.path.join(HERE, "gemini_key2.txt")     # the paid key, for the voice only
# 22 Dec 2026: 3.8 Flash-Lite joins the chain, and a second key may be saved, for a project with billing on. A step is
# (model, which key). The second key speaks with the same model and voice as the first, so the change is not heard.
# It is not for a second free key: Google's terms forbid going round a limit, so a key Google counts as free rests.
GEMINI_STEPS = (("gemini-3.8-flash-tts", 1), ("gemini-3.8-flash-tts", 2),
                ("gemini-3.8-flash-lite-tts", 1), ("gemini-3.8-flash-lite-tts", 2),
                ("gemini-3.1-flash-tts-preview", 1), ("gemini-3.1-flash-tts-preview", 2),      # 29 Dec 2026: the paid key too,
                ("gemini-2.5-flash-preview-tts", 1), ("gemini-2.5-flash-preview-tts", 2))      # so Gemini reads throughout
GEMINI_KNOWN = GEMINI_STEPS                # what this version was made for; use_voice_model() may put a newer one first
GEMINI_SHORT = {"gemini-3.8-flash-tts": "3.8 Flash", "gemini-3.8-flash-lite-tts": "3.8 Flash-Lite",
                "gemini-3.1-flash-tts-preview": "3.1 Flash", "gemini-2.5-flash-preview-tts": "2.5 Flash"}
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"
GEMINI_TIMEOUT = 60                      # seconds; slower than this and the next voice reads (2.5 Flash is slow)
# Several paragraphs in one request (29 Dec 2026). Google counts requests, not minutes: 10 a day for each voice on a free
# key, 100 a day on a paid one (the user's own Rate Limit page, 29 Dec 2026). One request a paragraph used that up in minutes, and the standard voice
# took over. Now the paragraphs that come next are read in the same breath, about two minutes at a time, and the sound is
# cut back into paragraphs at the pauses between them (_paragraph_clips). Each is saved as a clip of its own, so the player, the
# bookmarks and the replays know nothing of it.
GROUP_CHARS, GROUP_LEAD, GROUP_MOST = 1800, 420, 12      # letters in one request; when the listener is waiting; paragraphs
GROUP_TIMEOUT = 150
GEMINI_NOTES = "n2"                      # change when the notes below change, so old clips are not reused
GEMINI_LANGS = {
    "en": ("English", "en-IN", "educated Indian English, as spoken by a polished Indian radio or audiobook narrator. "
                               "Not British, not American."),
    "hi": ("Hindi", "hi-IN", "a native Hindi speaker with clear, cultured diction."),
    "bn": ("Bengali", "bn-IN", "a native Bengali speaker with clear, cultured diction."),
    # 1 Jan 2027: Hinglish, the English lines in it included, is one voice throughout
    "hg": ("Hindi mixed with English", "hi-IN", "an educated Indian from Delhi. Every English word is said as Indians say it, "
                                                "never with an American or British accent."),
}
GEMINI_PACE = {
    "unhurried": "unhurried but never slow or flat. Let the commas breathe; give full stops, semicolons and "
                 "paragraph breaks a real pause.",
    "natural": "a natural reading pace, never flat. Let the commas breathe; give full stops and paragraph breaks "
               "a clear pause.",
    "brisk": "brisk and lively, every word still clear. Short pauses at commas, clear ones at full stops.",
}
# Gemini 3.8 reads its text word for word, so the notes above (kept for 3.1 and 2.5) are not sent to it: Google names
# such notes as the commonest cause of a drifting voice, and once they were read aloud. It takes one short, constant
# style beside the text instead, and a voice that is Indian to begin with rather than one told to sound so.
GEMINI_STYLE = {"unhurried": "warm, engaged storytelling", "natural": "warm, engaged storytelling, at a natural pace",
                "brisk": "warm, engaged storytelling, at a brisk pace"}
GEMINI_INDIAN = {("en", "female"): "en-in-storyteller-1", ("en", "male"): "en-in-storyteller-7",
                 ("hg", "female"): "en-in-storyteller-1", ("hg", "male"): "en-in-storyteller-7"}
# (Google's Hindi library voices speak Awadhi, Bhojpuri, Haryanvi, Bundeli or Urdu, so Hindi keeps the chosen voice.)
_gemini = {"rest": {}, "lock": threading.Lock(),    # step, or ("*", key) for a key itself -> (rest until, why)
           "misread": {},                            # (wording, language, voice) read wrongly twice -> not tried again until
           "making": {},                             # (wording, language, voice) -> (who is having it read, since when)
           "unfit": set(),                           # (voice, language) Google would not read: the chosen voice does
           "groups": {},                             # who -> the paragraphs of the request it is making
           "ungroup": [0, 0.0],                      # groups that went wrong lately, and until when none is made
           "docs": {}}                               # document being read -> index of the step it reads with now
# One voice per document (5 Dec 2026): a listener heard 3.8 Flash, then 3.1, then 3.8 again inside one article, because
# a model rested for a minute and came back, and because saved clips of any model were played. Now a document keeps the
# model it started with; it steps down only when that model cannot go on (its daily allowance is used up, the key is
# refused, it keeps failing) and never steps back up while that document is being read. A per-minute limit is waited
# out on the same model rather than switching voice. Only one or two readings are asked of Google at a time.
GEMINI_SLOTS = threading.BoundedSemaphore(2)


class GeminiPass(Exception):
    """The expressive voice could not read this piece; the standard voice reads it instead."""


class GeminiMisread(GeminiPass):
    """Gemini read this piece, but not as it is written: it is tried again sentence by sentence."""


def _gemini_wait(secs):
    """Waiting for Google inside a reading. The web app swaps in its own: there the page must not stand still."""
    time.sleep(secs)


def _gemini_idle():
    """Waiting until another request has read this paragraph along with its own."""
    time.sleep(0.4)


def gemini_key():
    return read_text(GEMINI_FILE).strip()


def gemini_key2():
    return read_text(GEMINI_FILE2).strip()


def _key_of(step):
    return gemini_key2() if step[1] == 2 else gemini_key()


def is_38(model):
    """3.8, and whatever comes after it: asked with a style beside the text, not with notes above it."""
    return not re.search(r"-(2\.5|3\.1)-", model)


# A better voice (1 Jan 2027). About once a day the app looks at Google's own list of models; a newer voice is offered to the
# reader, who hears both and decides. Nothing changes by itself: a changed voice is the thing this listener minds most.
def _model_version(model):
    m = re.match(r"gemini-(\d+)(?:\.(\d+))?-", model)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)


def voice_name(model):
    if model in GEMINI_SHORT:
        return GEMINI_SHORT[model]
    words = [w for w in re.sub(r"^gemini-", "", model).split("-") if w not in ("tts", "latest")]
    return " ".join("(preview)" if w == "preview" else w if w[:1].isdigit() else w.capitalize() for w in words)


def newer_voices(names):
    """Of the models Google lists, the reading voices better than ours: a later version, or a Pro of the same one."""
    ours, known = _model_version(GEMINI_KNOWN[0][0]), {m for m, _ in GEMINI_KNOWN}
    good = [n for n in {x.split("/")[-1] for x in names}
            if re.fullmatch(r"gemini-[a-z0-9.\-]{3,60}", n) and "-tts" in n and "lite" not in n and not n.endswith("-latest") and n not in known
            and (_model_version(n) > ours or (_model_version(n) == ours and "-pro" in n))]
    return [{"id": n, "name": voice_name(n)} for n in sorted(good, key=lambda n: (_model_version(n), "-pro" in n, "preview" not in n), reverse=True)]


def use_voice_model():
    """Put the voice model the reader chose first in the chain; the ones this version knows stay behind it."""
    global GEMINI_STEPS
    model = load_settings().get("voiceModel") or ""
    steps = tuple((model, w) for w in (1, 2)) + tuple(s for s in GEMINI_KNOWN if s[0] != model) if model else GEMINI_KNOWN
    if steps != GEMINI_STEPS:
        with _gemini["lock"]:
            _gemini["docs"].clear()                # they remember places in the old chain
        GEMINI_STEPS = steps


VOICE_TRY = {"en": "The monsoon reached Kerala two days early this year, and every fishing boat stayed home to watch it arrive.",
             "hg": "इस साल monsoon दो दिन पहले Kerala पहुँच गया, और सारी fishing boats घर पर ही रुक गईं।",
             "hi": "इस साल मानसून दो दिन पहले केरल पहुँच गया, और सारी नावें उसे देखने के लिए किनारे पर ही रुक गईं।",
             "bn": "এ বছর বর্ষা দুদিন আগেই কেরলে এসে পড়ল, আর সব মাছ ধরার নৌকা ঘাটেই রয়ে গেল।"}


def try_voice(model, lang, speaker):
    """One short sentence in a given voice model, so that two can be heard side by side. Raises SpeakError with the reason."""
    lang = lang if lang in VOICE_TRY else "en"
    text, why = VOICE_TRY[lang], "Add your Gemini key first."
    for which in (1, 2):
        step = (model, which)
        if not _key_of(step):
            continue
        if _rest_of(step)[0]:
            why = _rest_of(step)[1]
            continue
        try:
            return wav_bytes(silence(120) + trim(_ask_gemini(hinglish.spell(text) if lang == "hg" else text, lang, speaker, step)) + silence(200))
        except GeminiPass as e:
            why = _rest_of(step)[1] or str(e)
    raise SpeakError("This voice cannot be heard just now: %s." % why.rstrip("."))


def gemini_voice(model, lang, speaker):
    """The voice that reads: for 3.8, an Indian storyteller in English unless the reader prefers the chosen voice."""
    if is_38(model) and load_settings().get("narratorVoice") != "chosen":
        voice = GEMINI_INDIAN.get((lang, "male" if speaker in MALE else "female"), speaker)
        return speaker if (voice, lang) in _gemini["unfit"] else voice
    return speaker


def save_gemini_key(key):
    fd = os.open(GEMINI_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key.strip())
    os.chmod(GEMINI_FILE, 0o600)
    with _gemini["lock"]:                         # a new key deserves a fresh try
        _gemini["rest"].clear()


def expressive_on():
    return bool(load_settings().get("expressive")) and bool(gemini_key() or gemini_key2()) and not FAKE


def _rest_of(step):
    """(seconds left, why) if this step of the chain is resting, else (0, "")."""
    now, best = time.time(), (0, "")
    for k in (step, ("*", step[1])):
        until, why = _gemini["rest"].get(k, (0.0, ""))
        if until - now > best[0]:
            best = (until - now, why)
    return best


def _open_steps():
    """The steps whose key is saved, in order."""
    return [st for st in GEMINI_STEPS if _key_of(st)]


def gemini_step():
    """The step that would read next, or None when all are resting."""
    return next((st for st in _open_steps() if not _rest_of(st)[0]), None)


def gemini_resting():
    return gemini_step() is None


def gemini_rest_info():
    """While every step rests: (seconds until the first is back, why), else (0, "")."""
    if not gemini_resting():
        return 0, ""
    rests = [_rest_of(st) for st in _open_steps()]
    whys = []
    for _, why in rests:
        if why and why not in whys:
            whys.append(why)
    return min([r[0] for r in rests] or [0]), "; ".join(whys)


def _gemini_rest(step, secs, why):
    with _gemini["lock"]:
        until = max(_gemini["rest"].get(step, (0.0, ""))[0], time.time() + secs)
        _gemini["rest"][step] = (until, why)


def gemini_state():
    """What Settings says about the expressive voice."""
    step, first = gemini_step(), (_open_steps() or [None])[0]
    secs = _usage_read().get("paidvoice:" + month(), 0)
    return {"key": bool(gemini_key() or gemini_key2()), "key2": bool(gemini_key2()), "on": expressive_on(),
            "resting": int(gemini_rest_info()[0]), "why": gemini_rest_info()[1],
            "model": voice_name(step[0]) if step else "", "chosen": load_settings().get("voiceModel") or "", "main": voice_name(GEMINI_KNOWN[0][0]), "paid": bool(step and _is_paid(step[1])), "paid1": key1_paid(),
            "credit": _rest_of(("*", 1))[1] == CREDIT_OUT if gemini_key() else False,
            "backup": bool(step and step != first and step[0] != GEMINI_STEPS[0][0]), "today": gemini_today(),
            "steps": [{"name": voice_name(st[0]), "key": st[1], "resting": int(_rest_of(st)[0]), "why": _rest_of(st)[1]}
                      for st in _open_steps()],
            "paidMinutes": round(secs / 60.0, 1), "checkMinutes": round(_usage_read().get("paidcheck:" + month(), 0) / 60.0, 1), "why2": _gemini["rest"].get(("*", 2), (0, ""))[1] if gemini_key2() and _rest_of(("*", 2))[0] else ""}


def _until_pacific_midnight():
    """Seconds until Google's free daily allowance starts again: midnight, Pacific time (1:30 pm in India, 12:30 pm in the
    American summer). Worked out by rule: the web app's Python has no list of time zones (22 Dec 2026: it used to say 3 h)."""
    import datetime
    utc = datetime.datetime.utcfromtimestamp(time.time())
    def sunday(month_, nth):                          # the nth Sunday of a month: American clocks change at 2 am local time
        first = datetime.datetime(utc.year, month_, 1)
        return first + datetime.timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))
    summer = sunday(3, 2) + datetime.timedelta(hours=10) <= utc < sunday(11, 1) + datetime.timedelta(hours=9)
    local = utc - datetime.timedelta(hours=7 if summer else 8)
    nxt = (local + datetime.timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return max(600, (nxt - local).total_seconds())


def gemini_today():
    try:
        with open(USAGE_FILE, "r") as f:
            return int(json.load(f).get("gemini:" + time.strftime("%Y-%m-%d"), 0))
    except (OSError, ValueError):
        return 0


def _usage_read():
    try:
        with open(USAGE_FILE, "r") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _count_paid(what, secs):
    """Seconds of sound the paid key listened to this month, for the estimate in Settings."""
    with _usage_lock:
        data = _usage_read()
        k = "%s:%s" % (what, month())
        data[k] = round(data.get(k, 0) + secs, 1)
        with open(USAGE_FILE, "w") as f:
            json.dump(data, f)


def key1_paid():
    """True when Google has shown that the first key's project has billing (its credit ran out, or a paid limit was met)."""
    return bool(gemini_key()) and _usage_read().get("key1paid") == hashlib.sha1(gemini_key().encode("utf-8")).hexdigest()[:12]


def _note_key1_paid():
    if key1_paid() or not gemini_key():
        return
    with _usage_lock:
        data = _usage_read()
        data["key1paid"] = hashlib.sha1(gemini_key().encode("utf-8")).hexdigest()[:12]
        with open(USAGE_FILE, "w") as f:
            json.dump(data, f)


def _is_paid(which):
    return which == 2 or key1_paid()


def _count_gemini(model, which=1, secs=0):
    paid = _is_paid(which)
    with _usage_lock:
        try:
            with open(USAGE_FILE, "r") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        for k in ("gemini:" + time.strftime("%Y-%m-%d"), "gemini:%s:%s" % (time.strftime("%Y-%m-%d"), model)):
            data[k] = int(data.get(k, 0)) + 1
        if paid:                                      # seconds of sound made with a paid key, for the estimate in Settings
            data["paidvoice:" + month()] = round(data.get("paidvoice:" + month(), 0) + secs, 1)
        with open(USAGE_FILE, "w") as f:
            json.dump(data, f)


def gemini_prompt(text, lang):
    name, _, accent = GEMINI_LANGS[lang]
    pace_note = GEMINI_PACE.get(load_settings().get("pace"), GEMINI_PACE["natural"])
    # Laid out as director's notes above a transcript: written as plain instructions, the voice read them aloud.
    return ("# AUDIO PROFILE: Literary audiobook narrator\n"
            "Speak ONLY the transcript below, in %s. Never speak these notes.\n\n"
            "## DIRECTOR'S NOTES\n"
            "Accent: %s\n"
            "Style: a seasoned narrator reading to a discerning listener. Warm and engaged, alive to the meaning, "
            "irony and feeling of the text; dialogue gets the character it asks for.\n"
            "Pacing: %s\n\n"
            "## TRANSCRIPT\n%s") % (name, accent, pace_note, text)


# 29 Dec 2026: a project on Google's prepaid plan answers 402 when its credit is used up, and then everything asked with
# its key is refused, free models included. Orator used to pass over that in silence and read with the standard voice.
CREDIT_OUT = "the credit on your Gemini key has run out; add credit in Google AI Studio, under Billing"
CREDIT_OUT2 = "the credit on your second key has run out; add credit in Google AI Studio, under Billing"


def _credit_out(status, msg):
    return status == 402 or bool(re.search(r"prepay\w* credits?|credits are depleted", msg or "", re.I))


def _rest_no_credit(which):
    if which == 1:
        _note_key1_paid()
    _gemini_rest(("*", which), 600, CREDIT_OUT if which == 1 else CREDIT_OUT2)


def _retry_seconds(info):
    for d in (info.get("error") or {}).get("details") or []:
        if "RetryInfo" in d.get("@type", ""):
            m = re.match(r"([\d.]+)s", str(d.get("retryDelay", "")))
            if m:
                return float(m.group(1))
    return None


def _per_day(info):
    text = json.dumps(info)
    return "PerDay" in text or "per day" in text.lower()


def _gemini_post(url, body, key, timeout):
    """(HTTP status, reply text) for one request to Gemini; status 0 when it could not be reached or was too slow.
    The web app swaps in its own (a browser asks through XMLHttpRequest), so everything around this is shared."""
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json; charset=utf-8", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read().decode("utf-8", "replace")
        except Exception:
            return e.code, ""
    except (OSError, http.client.HTTPException, ValueError) as e:
        return 0, str(e)


LONG_PAUSE = " <long pause>\n\n"           # 3.8's own mark for a pause (Google, "Speech generation")


def _gemini_body(text, lang, speaker, model):
    """text: one stretch, or a list of paragraphs to be read one after another with a long pause between them."""
    several = list(text) if isinstance(text, (list, tuple)) else [text]
    text = "\n\n".join(several)
    if is_38(model):
        words = LONG_PAUSE.join(re.sub(r"\s{2,}", " ", re.sub(r"[<>|]", " ", t)).strip() if re.search(r"[<>|]", t) else t for t in several)   # its marks for sounds and overlaps
        part = {"text": words, "speech_metadata": {"style": GEMINI_STYLE.get(load_settings().get("pace"), GEMINI_STYLE["natural"])}}
    else:
        part = {"text": gemini_prompt(text, lang)}
    return json.dumps({
        "contents": [{"parts": [part]}],
        "generationConfig": {"responseModalities": ["AUDIO"],
                             "speechConfig": {"languageCode": GEMINI_LANGS[lang][1],
                                              "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": gemini_voice(model, lang, speaker)}}}},
    }).encode("utf-8")


def _ask_gemini(text, lang, speaker, step=GEMINI_STEPS[0]):
    """One reading from one step of the chain (a Gemini voice model and a key), as raw samples at RATE. Raises
    GeminiPass when it cannot, after setting that step (or, for a refused key, every step with that key) to rest."""
    model, which = step
    body = _gemini_body(text, lang, speaker, model)
    for attempt in range(4):
        voice = gemini_voice(model, lang, speaker)
        with GEMINI_SLOTS:
            status, reply = _gemini_post(GEMINI_ENDPOINT % model, body, _key_of(step), GEMINI_TIMEOUT if isinstance(text, str) else GROUP_TIMEOUT)
        if status == 200:
            try:
                data = json.loads(reply)
            except ValueError as e:
                _gemini_rest(step, 300, "Google’s expressive voice did not answer in time")
                raise GeminiPass(str(e))
            break
        if not status:                               # offline, blocked or too slow
            _gemini_rest(step, 300, "Google’s expressive voice did not answer in time")
            raise GeminiPass(reply or "no answer")
        try:
            info = json.loads(reply)
        except Exception:
            info = {}
        msg = (info.get("error") or {}).get("message") or "HTTP %s" % status
        if _credit_out(status, msg):
            _rest_no_credit(which)
        elif status == 400 and lang == "hg" and voice != speaker and "API key" not in msg and "API_KEY" not in reply:
            _gemini["unfit"].add((voice, lang))       # an English library voice that will not read Hindi
            body = _gemini_body(text, lang, speaker, model)
            continue
        elif status == 429:
            wait = _retry_seconds(info)
            if which == 1 and _per_day(info) and "FreeTier" not in json.dumps(info) and "free_tier" not in msg:
                _note_key1_paid()
            if which == 2 and "FreeTier" in json.dumps(info):
                _gemini_rest(("*", 2), 6 * 3600, "Google counts your second key as a free one: switch on billing for its project")
            elif _per_day(info):
                _gemini_rest(step, _until_pacific_midnight(), "today’s free Gemini allowance is used up" if not _is_paid(which) else "today’s limit on your Gemini key is used up" if which == 1 else "today’s limit on your paid key is used up")
            elif attempt < 3 and (wait is None or wait <= 60):
                _gemini_wait(min(wait if wait is not None else 10 * (attempt + 1), 60) + 0.5)
                continue                              # a per-minute limit: wait it out on the same voice
            else:
                _gemini_rest(step, max(wait or 60, 60), "Gemini’s per-minute limit was reached")
        elif status >= 500:
            _gemini_rest(step, 600, "Google’s expressive voice is busy")
        elif status in (401, 403) or "API key" in msg or "API_KEY" in json.dumps(info):
            _gemini_rest(("*", which), 6 * 3600, "the key saved for Gemini is your Google key, not a Gemini key" if wrong_box(_key_of(step), status, msg) else "Google refused the Gemini key (%s)" % msg[:120])
        elif status == 400 and model not in {m for m, _ in GEMINI_KNOWN}:      # a newer model that is asked in another way
            _gemini_rest(step, 24 * 3600, "the newer voice needs an update of this app")
        elif status == 404:                           # the model has been retired or renamed
            _gemini_rest(step, 24 * 3600, "a Gemini voice model is no longer offered")
        raise GeminiPass(msg)
    else:
        raise GeminiPass("no reply")
    try:
        inline = data["candidates"][0]["content"]["parts"][0]["inlineData"]
        blob = base64.b64decode(inline["data"])
    except (KeyError, IndexError, TypeError, ValueError):
        raise GeminiPass("no audio in the reply")
    if blob[:4] == b"RIFF":
        with wave.open(io.BytesIO(blob)) as w:
            if w.getframerate() != RATE or w.getsampwidth() != 2 or w.getnchannels() != 1:
                raise GeminiPass("unexpected audio format")
        blob = pcm_from_wav(blob)
        _count_gemini(model, which, len(blob) / (2.0 * RATE))
        return blob
    mime = inline.get("mimeType", "")
    if "rate=" in mime and "rate=%d" % RATE not in mime:
        raise GeminiPass("unexpected audio format: %s" % mime)
    _count_gemini(model, which, len(blob) / (2.0 * RATE))
    return blob


def _gemini_sane(pcm, text, pauses=0):
    """Catch a reading that read its notes aloud (far too long) or dropped words (far too short)."""
    secs, chars = len(pcm) / (2.0 * RATE), len(text)
    return chars / 30.0 <= secs <= chars / 7.0 + 4 + 3 * pauses


def _paragraph_clips(pcm, texts):
    """One reading of several paragraphs, cut back into one clip for each, or None when it cannot be told where they end.
    The reader was asked for a long pause between paragraphs, but does not always keep one, so a cut is chosen by how long
    the pause is and by how well the paragraphs on both sides then fit their share of the letters. Whatever is chosen lies
    in a silence and no sound is dropped or repeated, so heard one after another the clips are the reading as it was made."""
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    step = RATE // 100                                  # hundredths of a second
    loud = [max(map(abs, a[i:i + step:8]), default=0) for i in range(0, len(a) - step + 1, step)]
    if len(loud) < 50 * len(texts):
        return None
    floor = max(220, sorted(loud)[int(len(loud) * 0.95)] * 0.025)
    gaps, since = [], None                              # (middle, length), in seconds
    for i, x in enumerate(loud + [32767]):
        if x < floor:
            since = i if since is None else since
        elif since is not None:
            if i - since >= 18 and since > 0 and i < len(loud):
                gaps.append(((since + i) / 200.0, (i - since) / 100.0))
            since = None
    need = len(texts) - 1
    if len(gaps) < need:
        return None
    total, quiet = len(loud) / 100.0, sum(sorted((g[1] for g in gaps), reverse=True)[:need])
    size = [len(t) + 6.0 for t in texts]
    rate = max(0.1, total - quiet) / sum(size)

    def misfit(k, start, end):                          # how badly paragraph k fits between two cuts
        want, got = size[k] * rate, (end[0] - end[1] / 2) - (start[0] + start[1] / 2)
        if got < 0.15 or got > want * 2.2 + 2.5 or got < want * 0.4 - 0.6:
            return None
        return ((got - want) / (0.18 * want + 0.7)) ** 2

    first, last = (0.0, 0.0), (total, 0.0)
    best = {-1: (0.0, [])}                              # the cut chosen last -> (cost so far, all cuts)
    for k in range(need):
        now = {}
        for j, g in enumerate(gaps):
            for i, (cost, cuts) in best.items():
                if i >= j:
                    continue
                m = misfit(k, first if i < 0 else gaps[i], g)
                if m is None:
                    continue
                c = cost + m - 4.0 * min(g[1], 1.6)     # a long pause says "a paragraph ends here"
                if j not in now or c < now[j][0]:
                    now[j] = (c, cuts + [j])
        best = now
    ends = []
    for i, (cost, cuts) in best.items():
        m = misfit(need, gaps[i], last)
        if m is not None:
            ends.append((cost + m, cuts))
    if not ends:
        return None
    at = [0] + [int(gaps[j][0] * RATE) for j in min(ends)[1]] + [len(a)]
    return [a[at[k]:at[k + 1]].tobytes() for k in range(len(texts))]


# Listening back (22 Dec 2026). A reading with figures, or of a translation, is written down again by a light Gemini model
# that is never shown the text, and kept only if it says what the page says (listen.py). The paid key is asked first, so the
# free allowance stays for photos and translations: about 25 tokens a second, a few cents an hour.
LISTEN_MODELS = ("gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
LISTEN_ASK = ("Write down exactly what is said in this recording, word for word, in the language it is spoken in and that "
              "language's own script (Hindi in Devanagari, Bengali in Bengali script). "
              "Write numbers in digits. Give only those words.")
LISTEN_WHY = "the check on figures is not available just now"


def _listeners():
    return [st for st in [(m, w) for w in (2, 1) for m in LISTEN_MODELS] if _key_of(st) and not _rest_of(st)[0]]


def _heard(pcm, but=None):
    """(what a listener wrote down, its model), or (None, "") when none could. but: a model not to ask."""
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    half = io.BytesIO()                             # 12 kHz: half the size to send, still clear
    with wave.open(half, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE // 2)
        w.writeframes(a[::2].tobytes())
    body = json.dumps({"contents": [{"parts": [
        {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(half.getvalue()).decode("ascii")}}, {"text": LISTEN_ASK}]}],
        "generationConfig": {"temperature": 0}}).encode("utf-8")
    for step in _listeners():
        if step[0] == but:
            continue
        with GEMINI_SLOTS:
            status, reply = _gemini_post(GEMINI_ENDPOINT % step[0], body, _key_of(step), 30)
        try:
            info = json.loads(reply)
        except (TypeError, ValueError):
            info = {}
        if status == 200:
            try:
                text = "".join(p.get("text", "") for p in info["candidates"][0]["content"]["parts"] if not p.get("thought")).strip()
            except (KeyError, IndexError, TypeError, AttributeError):
                text = ""
            if text:
                if _is_paid(step[1]):
                    _count_paid("paidcheck", len(a) / float(RATE))
                return text, step[0]
            continue
        if _credit_out(status, (info.get("error") or {}).get("message") if isinstance(info.get("error"), dict) else ""):
            _rest_no_credit(step[1])
        elif status == 429:
            _gemini_rest(step, _until_pacific_midnight() if _per_day(info) else min(max(_retry_seconds(info) or 60, 20), 600), LISTEN_WHY)
        elif status in (401, 403):
            _gemini_rest(step, 6 * 3600, LISTEN_WHY)
        elif status == 404:
            _gemini_rest(step, 24 * 3600, LISTEN_WHY)
        else:
            _gemini_rest(step, 60, LISTEN_WHY)
    return None, ""


_PAUSE_SAID = re.compile("long pause|ल[ॉोौ]न?्?[नं]?ग पॉ?[जज़]|লং পজ", re.I)


def _misread(pcm, text, lang):
    """"" when the reading says the text, why not, or None when nobody could listen. A listener can mishear too
    ("fortieth" as "forty-eighth"), so before a reading is refused a second model listens: neither is shown the text, so
    if either writes down every figure and word of it, it was said."""
    heard, who = _heard(pcm)
    if heard is None:
        return None
    wrong = listen.misfit(text, heard, lang)
    if _PAUSE_SAID.search(heard) and not _PAUSE_SAID.search(text):      # the mark between paragraphs was read out
        return "words added"
    if wrong:
        again, _ = _heard(pcm, but=who)
        if again is not None and not listen.misfit(text, again, lang):
            return ""
    return wrong


def wrong_box(key, status, msg):
    """The Google key (standard voice, photos) pasted where the Gemini key belongs, 29 Dec 2026: Google then says only
    "Permission denied on the service.", which tells the listener nothing. Only Google's refusal decides: an older key can
    serve both."""
    return status == 403 and "denied on the service" in (msg or "").lower() and (key == read_key() or "." not in key)


def is_google_key(key):
    """True when the key about to be saved for Gemini is the saved Google key and Google refuses it for Gemini."""
    if not key or key != read_key():
        return False
    status, text = _gemini_post(GEMINI_ENDPOINT % "gemini-flash-lite-latest", json.dumps({"contents": [{"parts": [{"text": "Say yes."}]}]}).encode("utf-8"), key, 20)
    try:
        return wrong_box(key, status, json.loads(text)["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return False


WRONG_BOX = ("is your Google key, the one for the standard voice and photos. Gemini needs its own key: copy it in Google AI Studio, "
             "under API Keys, and paste it in Settings under Gemini.")


def check_keys():
    """In plain words, whether Google accepts each Gemini key just now. One word is asked of a small model, and every voice
    may try again."""
    out = []
    with _gemini["lock"]:
        _gemini["rest"].clear()
    for name, key, which in (("Your Gemini key", gemini_key(), 1), ("Your second key", gemini_key2(), 2)):
        if not key:
            continue
        status, text = 0, ""
        for model in ("gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-flash-latest"):
            status, text = _gemini_post(GEMINI_ENDPOINT % model, json.dumps({"contents": [{"parts": [{"text": "Say yes."}]}]}).encode("utf-8"), key, 20)
            if status not in (0, 404, 500, 503):
                break
        try:
            msg = json.loads(text)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            msg = ""
        if wrong_box(key, status, msg):
            out.append("The key saved as " + name[0].lower() + name[1:] + " " + WRONG_BOX)
        elif _credit_out(status, msg):
            _rest_no_credit(which)
            out.append(name + " is on Google’s pay-in-advance plan and its credit has run out, so Google refuses everything, the free allowance included. Add credit in Google AI Studio, under Billing.")
        elif status in (200, 429):
            out.append(name + " works." + (" It is a paid key." if _is_paid(which) else ""))
        elif not status:
            out.append("Google could not be reached. Check your connection.")
        else:
            out.append(name + " was not accepted. Google said: " + (msg or "HTTP %s" % status)[:160])
    return out or ["No Gemini key is saved."]


def _gemini_path(model, text, lang, speaker):
    tag = "|".join(["gemini", model, GEMINI_NOTES if is_38(model) else "n1", load_settings().get("pace", ""),
                    gemini_voice(model, lang, speaker), lang, text])
    return os.path.join(CACHE_DIR, hashlib.sha1(tag.encode("utf-8")).hexdigest() + ".pcm")


def _saved(models, text, lang, speaker):
    for model in models:
        try:
            with open(_gemini_path(model, text, lang, speaker), "rb") as f:
                return f.read()                 # a saved reading plays even while the voice is resting
        except OSError:
            pass
    return None


def _save_clip(model, text, lang, speaker, pcm):
    path = _gemini_path(model, text, lang, speaker)
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = "%s.%d.tmp" % (path, threading.get_ident())
    with open(tmp, "wb") as f:
        f.write(pcm)
    os.replace(tmp, path)


def _me():
    return getattr(_tl, "req", None) or threading.get_ident()


def _claimed(key):
    """True while another request is having this paragraph read (with its own, or by itself)."""
    who, since = _gemini["making"].get(key, (None, 0))
    return who is not None and who != _me() and time.time() - since < 2 * GROUP_TIMEOUT


def _release():
    with _gemini["lock"]:
        me = _me()
        _gemini["groups"].pop(me, None)
        for k in [k for k, v in _gemini["making"].items() if v[0] == me]:
            del _gemini["making"][k]


def _group(text, lang, speaker, check, models, more, limit):
    """[(wording, check)] to be read in one request: this paragraph and those that come next, as far as they fit."""
    kept = _gemini["groups"].get(_me())
    if kept and kept[0][0] == text:                     # (the web app comes back here after each answer from Google)
        return kept
    group, size = [(text, check)], len(text)
    if more and size < limit and _gemini["ungroup"][1] <= time.time():
        ears = bool(_listeners())
        for wording, its_lang, its_check in more():
            key = (wording, lang, speaker)
            if (its_lang != lang or size + len(wording) > limit or len(group) >= GROUP_MOST or (its_check == "must" and not ears)
                    or _claimed(key) or _gemini["misread"].get(key, 0) > time.time() or _saved(models, wording, lang, speaker) is not None):
                break
            if any(wording == g[0] for g in group):     # the same words twice: one clip serves both
                break
            group.append((wording, its_check))
            size += len(wording)
    with _gemini["lock"]:
        _gemini["groups"][_me()] = group
        for wording, _ in group:
            _gemini["making"][(wording, lang, speaker)] = (_me(), time.time())
    return group


def _group_went_wrong():
    n = _gemini["ungroup"]
    n[0] += 1
    if n[0] >= 3:                                       # it does not work just now: one paragraph at a time, as before
        n[0], n[1] = 0, time.time() + 3 * 3600


def _read_group(group, lang, speaker, steps):
    """{wording: clip} for the paragraphs of a group that were read rightly, and the step that read them; or ({}, None).
    The whole reading is listened to when a listener is free, and always where there are figures."""
    texts = [g[0] for g in group]
    for step in steps:
        if not _key_of(step) or _rest_of(step)[0]:
            continue
        try:
            got = trim(_ask_gemini(texts, lang, speaker, step))
        except GeminiPass:
            continue
        clips = _paragraph_clips(got, texts) if _gemini_sane(got, " ".join(texts), len(texts)) else None
        if not clips:
            _group_went_wrong()
            return {}, None
        wrong = _misread(got, " ".join(texts), lang)
        if wrong and "words" in wrong:                  # something said that is not there, or left out: none of it is used
            _group_went_wrong()
            return {}, None
        good = {}
        for (wording, check), clip in zip(group, clips):
            if check == "must" and wrong != "":         # a figure somewhere was not heard as written: each is listened to
                if wrong is None or _misread(trim(clip), wording, lang) != "":
                    continue
            good[wording] = trim(clip)
        _gemini["ungroup"][0] = 0
        return good, step
    return {}, None


def _keep_model(doc, step):
    if doc:
        with _gemini["lock"]:
            docs = _gemini["docs"]
            docs[doc] = max(docs.get(doc, 0), GEMINI_STEPS.index(step))
            for old in list(docs)[:-50]:        # remember a few recent documents, no more
                docs.pop(old, None)


def gemini_clip(text, lang, speaker, doc=None, check=None, more=None, limit=GROUP_CHARS):
    """The expressive reading of one stretch, cached on disk like every clip. doc: the document being read (see
    _gemini["docs"]): new readings come from one model throughout, from the main model down, never back up. Without doc: from
    the main model, else from the first back-up that is not resting. Raises GeminiPass when none can read it.
    check: "must" (figures: used only if a listener confirms every one), "may" (a translation: listened to when a listener
    is free), or None (by its length alone).
    more: gives the paragraphs that come next, [(wording, language, check)], to be read in the same request (see _group)."""
    while True:
        with _gemini["lock"]:
            floor = _gemini["docs"].get(doc, 0) if doc else 0
        steps = GEMINI_STEPS[floor:]
        # The document's own voice first, then a saved reading by any other: it has been paid for, and Google counts every
        # request (29 Dec 2026: a reopened book asked again, and with the day's requests used up the standard voice read).
        models = list(dict.fromkeys(m for m, _ in (steps[:1] if doc else ()) + GEMINI_STEPS))
        pcm = _saved(models, text, lang, speaker)
        if pcm is not None:
            _release()
            return pcm
        if not _claimed((text, lang, speaker)):
            break
        _gemini_idle()                              # it is being read together with the paragraph before it
    try:
        made = _make_clip(text, lang, speaker, doc, check, more, limit, steps, models)
    except Exception:
        _release()
        raise
    _release()                                      # (not when the web app only stops to ask Google: it comes back)
    return made


def _make_clip(text, lang, speaker, doc, check, more, limit, steps, models):
    if _gemini["misread"].get((text, lang, speaker), 0) > time.time():
        raise GeminiMisread("misread before")
    if check == "must" and not _listeners():
        _tl.why = LISTEN_WHY
        raise GeminiPass(LISTEN_WHY)
    group = _group(text, lang, speaker, check, models, more, limit)
    if len(group) > 1:
        good, used = _read_group(group, lang, speaker, steps)
        for wording, clip in good.items():
            _save_clip(used[0], wording, lang, speaker, clip)
        if good:
            _keep_model(doc, used)
            if text in good:
                return good[text]
        with _gemini["lock"]:                           # from here on this paragraph alone
            _gemini["groups"][_me()] = group[:1]
            for wording, _ in group[1:]:
                _gemini["making"].pop((wording, lang, speaker), None)
    pcm, used = None, None
    unfit, misread = set(), 0
    for step in steps:
        if not _key_of(step) or _rest_of(step)[0] or step[0] in unfit:
            continue
        try:
            got = trim(_ask_gemini(text, lang, speaker, step))
        except GeminiPass:
            continue                            # that step now rests; try the next
        if not _gemini_sane(got, text):         # a reading that does not fit the text: the next model tries,
            unfit.add(step[0])                  # and the same model is not asked again with the paid key
            continue
        if check:
            wrong = _misread(got, text, lang)
            if wrong is None and check == "must":
                _tl.why = LISTEN_WHY
                raise GeminiPass(LISTEN_WHY)
            if wrong:
                misread += 1
                if misread == 2:                # two wrong readings: sentence by sentence, without paying again on a replay
                    break
                continue
        pcm, used = got, step
        break
    if pcm is None:
        if misread:
            with _gemini["lock"]:
                if len(_gemini["misread"]) > 300:
                    _gemini["misread"].clear()
                _gemini["misread"][(text, lang, speaker)] = time.time() + 6 * 3600
            raise GeminiMisread("misread")
        raise GeminiPass("no Gemini voice could read it")
    if not misread and not unfit:               # one misread paragraph does not change the voice of the rest
        _keep_model(doc, used)
    _save_clip(used[0], text, lang, speaker, pcm)
    return pcm


def _by_sentence(wording, lang, speaker, doc):
    """A paragraph Gemini read wrongly twice, sentence by sentence (29 Dec 2026): only a sentence it still cannot read
    rightly goes to the standard voice, where before the whole paragraph did."""
    parts = [p for p in _END.split(wording) if p.strip()]
    step = gemini_step()
    if not 2 <= len(parts) <= (8 if step and _is_paid(step[1]) else 3):      # a free key has 10 requests a day to spend
        raise GeminiPass("misread")
    out, own = [], 0
    for part in parts:
        try:
            pcm = gemini_clip(part, lang, speaker, doc, "must")
            own += 1
        except GeminiPass:
            pcm = trim(pcm_from_wav(assemble([("clip", "markup", director.pause_marks(part), _plain_lang(part, lang), "cloud")], speaker)))
        out.append(pcm)
    if not own:
        raise GeminiPass("misread")
    return silence(260).join(out)


_YEAR = re.compile(r"(?<!\d)(1\d{3}|20\d{2})(?!\d)")


def has_figures(text):
    """Amounts, numbers, dates and codes stay with the standard voice; a plain year is fine."""
    return bool(re.search(r"\d", _YEAR.sub("", text)))


# Google's Chirp voices refuse a single sentence (text between full stops) that is too long: in Hindi, a sentence of about
# 1,150 bytes failed and one of 770 passed. Longer sentences are cut at their natural clause boundaries, never mid-phrase.
MAX_SENTENCE_BYTES = 480
_END = re.compile(r"(?<=[.!?\u0964\u0965\u06D4\u061F])\s+")
_CLAUSE = re.compile(r"(?<=[,;:\u2014\u2013\u060C\u061B])\s+")
_JOINER = re.compile(r"\s+(?=(?:\u0914\u0930|\u0932\u0947\u0915\u093f\u0928|\u092a\u0930|\u091c\u092c\u0915\u093f|\u0915\u094d\u092f\u094b\u0902\u0915\u093f|\u0924\u094b|\u091c\u094b|\u091c\u093f\u0938\u0938\u0947|and|but|while|which|because|although|so|or)\s)", re.I)


def _nbytes(t):
    return len(t.encode("utf-8"))


def _cut(sentence):
    """One over-long sentence -> pieces under the limit, each ending in a comma so the voice carries on."""
    pieces = [sentence]
    for splitter in (_CLAUSE, _JOINER, re.compile(r"\s+")):
        out = []
        for piece in pieces:
            if _nbytes(piece) <= MAX_SENTENCE_BYTES:
                out.append(piece)
                continue
            bits = [b for b in splitter.split(piece) if b]
            cur = ""
            for b in bits:
                if cur and _nbytes(cur + " " + b) > MAX_SENTENCE_BYTES:
                    out.append(cur)
                    cur = b
                else:
                    cur = (cur + " " + b).strip()
            if cur:
                out.append(cur)
        pieces = out
        if all(_nbytes(p) <= MAX_SENTENCE_BYTES for p in pieces):
            break
    return pieces


def voice_pieces(text):
    """The text as one or more requests. Normally one; a sentence too long for the voice is cut at clause boundaries."""
    held = re.sub(r"\[pause[^\]]*\]", lambda m: m.group(0).replace(" ", "\u2060"), text)     # never cut inside a pause mark
    out = _voice_pieces(held)
    return [text] if len(out) == 1 else [x.replace("\u2060", " ") for x in out]


def _voice_pieces(text):
    sentences = [x for x in _END.split(text) if x]
    if all(_nbytes(x) <= MAX_SENTENCE_BYTES for x in sentences):
        return [text]
    out, run = [], []
    for sent in sentences:
        if _nbytes(sent) <= MAX_SENTENCE_BYTES:
            run.append(sent)
            continue
        if run:
            out.append(" ".join(run))
            run = []
        parts = _cut(sent)
        for i, part in enumerate(parts):
            if i < len(parts) - 1 and not re.search(r"[,;:.!?\u0964\u0965]$", part):
                part += ","
            out.append(part)
    if run:
        out.append(" ".join(run))
    return out


def cache_path(field, content, lang, speaker, backend="cloud"):
    tag = "local" if (backend == "local" or FAKE) else "chirp3"
    if pace() != 1.0:
        tag += "@%s" % pace()
    h = hashlib.sha1("|".join([tag, speaker, lang, field, content]).encode("utf-8")).hexdigest()
    return os.path.join(CACHE_DIR, h + ".pcm")


# Google's voice now and then returns silence, or a mere click, for a very short request such as a lone letter (seen with
# F, H, K, M, Q, R, S, T, U, X and the word "two"; which one fails differs from try to try). Saved like that, the piece would
# drop out of every later reading with no warning: a letter of a PAN, or a digit of a sum.
MIN_SOUND = 0.2               # seconds of sound, after trimming: a spoken letter or short word lasts longer than this
BRIEF_SOUND = 0.15            # the least that is accepted from the last try, or from a clip saved earlier
PIECE_TRIES = 5


def must_sound(field, content):
    """True for a request that has to produce speech: a letter, word or name by itself, or any real stretch of wording.
    (Not a fragment such as the 's left over after a hidden name.)"""
    if field == "ssml" or (field == "text" and len(content.split()) == 1):
        return True
    return sum(c.isalnum() for c in re.sub(r"<[^>]+>|\[[^\]]*\]", " ", content)) >= 3


def sound_seconds(pcm):
    return len(pcm) / (2.0 * RATE)


def other_way(field, content):
    """The same piece asked for slightly differently."""
    if field == "ssml":
        return field, content.replace("</say-as>", "</say-as>.")
    if field == "text" and len(content.split()) == 1 and content.endswith(","):
        return field, content[:-1] + "."
    return field, content


def voiced(field, content, lang, speaker):
    """Google's voice for one request, checked. A piece that comes back silent is asked for again, and a silent one is
    never saved or played. Decoys and spelling pieces are treated exactly like the rest."""
    best = b""
    for attempt in range(PIECE_TRIES):
        asked = other_way(field, content) if attempt in (2, 4) else (field, content)
        pcm = trim(_google_tts(asked[0], asked[1], lang, speaker))
        if not must_sound(field, content) or sound_seconds(pcm) >= MIN_SOUND:
            return pcm
        if len(pcm) > len(best):
            best = pcm
    if sound_seconds(best) >= BRIEF_SOUND:
        return best
    raise SpeakError("Google\u2019s voice gave no sound for one short piece, %d times running, so nothing was read with "
                     "a piece missing. Press play to try again." % PIECE_TRIES)


def saved(field, content, lang, speaker, backend="cloud"):
    """Is a usable clip already on this Mac? A silent one saved by an earlier version does not count."""
    try:
        size = os.path.getsize(cache_path(field, content, lang, speaker, backend))
    except OSError:
        return False
    return backend == "local" or FAKE or not must_sound(field, content) or size / (2.0 * RATE) >= BRIEF_SOUND


def clip(field, content, lang, speaker, backend="cloud"):
    """One piece of audio for one piece of text. Cached on disk forever."""
    if FAKE:
        backend = "local"
    path = cache_path(field, content, lang, speaker, backend)
    if saved(field, content, lang, speaker, backend):
        with open(path, "rb") as f:
            return f.read()

    def make(f, text, l, s):
        return trim(_local_tts(f, text, l, s)) if backend == "local" else voiced(f, text, l, s)
    pieces = voice_pieces(content) if (field in ("text", "markup") and backend != "local") else [content]
    if len(pieces) == 1:
        pcm = make(field, pieces[0], lang, speaker)
    else:                                       # a long sentence, spoken as its clauses with only a breath between them
        breath = b"\x00\x00" * int(RATE * 0.09)
        pcm = breath.join(make(field, piece, lang, speaker) for piece in pieces)
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = "%s.%d.tmp" % (path, threading.get_ident())        # written whole or not at all: half a clip is never reused
    with open(tmp, "wb") as f:
        f.write(pcm)
    os.replace(tmp, path)
    return pcm


# ---------------------------------------------------------------- building audio from pieces

def kit_request(kind, token, final):
    """The exact text sent to the voice for one kit clip."""
    if kind == "letter":
        if token.upper() == "A":                          # spelt as SSML a lone A is swallowed; with a full stop it is the letter name
            return ("text", "A.")
        return ("ssml", '<speak><say-as interpret-as="characters">%s</say-as></speak>' % token)
    return ("text", token + ("." if final else ","))


DECOYS_PER_NAME = 7
_name_lock = threading.Lock()
_rng = random.SystemRandom()


def name_steps(raw, lang):
    """A name is spoken one word at a time, so the full name is never sent together."""
    steps = [("gap", 90)]
    words = [w for w in re.split(r"[\s.,]+", director.respell(raw)) if w]
    for i, word in enumerate(words):
        if len(word) == 1 and word.isascii() and word.isalpha():      # an initial
            steps.append(("kit",) + kit_request("letter", word.upper(), False) + ("en",))
        else:
            steps.append(("name", word + ",", lang))
        if i < len(words) - 1:
            steps.append(("gap", 35))
    return steps + [("gap", 200)]


def fetch_names(wanted, speaker):
    """Request each new name word hidden among decoy names, in shuffled order.
    Every word is cached, so a given name is only ever sent once."""
    if FAKE:
        return
    with _name_lock:
        batch = []
        for content, lang in sorted(wanted):
            if saved("text", content, lang, speaker):
                continue
            real = content.rstrip(",").lower()
            pool = [d + "," for d in decoys.LISTS[lang]
                    if d.lower() != real and not saved("text", d + ",", lang, speaker)]
            batch.append((content, lang))
            batch += [(d, lang) for d in _rng.sample(pool, min(DECOYS_PER_NAME, len(pool)))]
        if not batch:
            return
        batch = list(dict.fromkeys(batch))
        _rng.shuffle(batch)
        with ThreadPoolExecutor(max_workers=4) as pool_:
            for f in [pool_.submit(clip, "text", c, l, speaker) for c, l in batch]:
                f.result()


def spelling_kit():
    """Everything an address can be spelled from: the 26 letters, the ten digits, the signs and the common endings."""
    tokens = [("letter", c) for c in string.ascii_uppercase]
    tokens += [("word", w) for w in director.ONES[:10] + sorted(director.SIGNS.values()) + director.SAID_WHOLE]
    return list(dict.fromkeys(kit_request(kind, token, False) for kind, token in tokens))


def fetch_spelling_kit(speaker):
    """The first time an address is spelled in a voice, the whole spelling kit is made, in shuffled order, and kept.
    What Google is asked for therefore does not depend on which letters are in the address."""
    if FAKE:
        return
    with _name_lock:
        batch = [(f, c) for f, c in spelling_kit() if not saved(f, c, "en", speaker)]
        if not batch:
            return
        _rng.shuffle(batch)
        with ThreadPoolExecutor(max_workers=4) as pool_:
            for f in [pool_.submit(clip, field, content, "en", speaker) for field, content in batch]:
                try:
                    f.result()
                except SpeakError:
                    pass          # a piece this address needs is asked for again, and reported, when it is put together


def assemble(plan, speaker):
    """plan steps: ('gap', ms), ('clip', field, content, lang[, backend]), ('name', content, lang),
    ('kit', field, content, lang): one piece of a hidden figure, code or initial, or
    ('spell', field, content, lang): one piece of a spelled-out address.
    Names and these pieces are always voiced at the reading pace chosen in Settings, never with the music's small change
    of pace: so each is requested once, and a name is only ever requested among its decoys."""
    mult = getattr(_tl, "mult", 1.0)
    _tl.mult = 1.0              # the pace they are looked up and requested at here must be the one used below
    try:
        fetch_names({(s[1], s[2]) for s in plan if s[0] == "name"}, speaker)
        if any(s[0] == "spell" for s in plan):
            fetch_spelling_kit(speaker)
    finally:
        _tl.mult = mult
    plain, steps = set(), []
    for s in plan:
        if s[0] in ("name", "kit", "spell"):
            job = ("text", s[1], s[2], "cloud") if s[0] == "name" else (s[1], s[2], s[3], "cloud")
            plain.add(job)
            s = ("clip",) + job
        steps.append(s)
    plan = steps
    jobs = {step[1:] for step in plan if step[0] == "clip"}

    def make(j):
        _tl.mult = 1.0 if j in plain else mult
        return clip(j[0], j[1], j[2], speaker, *j[3:])
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {j: pool.submit(make, j) for j in jobs}
        clips = {j: f.result() for j, f in futures.items()}
    out = [silence(120)]
    for step in plan:
        out.append(silence(step[1]) if step[0] == "gap" else clips[step[1:]])
    out.append(silence(200))
    return wav_bytes(b"".join(out))


# ---------------------------------------------------------------- reading real documents

KIT_GAPS = {"digits": (45, 300), "phone": (45, 300), "code": (45, 200), "date": (25, 90),
            "email": (30, 170), "link": (30, 170), "handle": (30, 170)}


def pieces(text, limit=900):
    """Very long sentences are cut at commas so no request is oversized."""
    if len(text) <= limit:
        return [text]
    out, cur = [], ""
    for part in re.split(r"(?<=[,;:])\s+", text):
        while len(part) > limit:
            # never through the middle of a word: half an address or a name would no longer be recognised and hidden
            cut = part.rfind(" ", 1, limit + 1)
            if cut < 0:
                cut = part.find(" ", limit)
            if cut < 0:
                break
            out.append(part[:cut])
            part = part[cut + 1:]
        if len(cur) + len(part) + 1 > limit and cur:
            out.append(cur)
            cur = part
        else:
            cur = (cur + " " + part).strip()
    return out + ([cur] if cur else [])


def other_language_text(parts):
    """The wording of a passage in another Indian language, ready for its voice."""
    text = director.tidy("".join(p["s"] for p in parts if p["t"] == "text"))
    text = re.sub(r"[“”„\"]", "", text)
    if text and text[-1] not in ".!?।:;,":
        text += "।" if any("\u0980" <= c <= "\u09FF" or "\u0900" <= c <= "\u097F" for c in text[-8:]) else "."
    return text


# How long the reader waits after a piece, by the mark it ends on, and at a change of line.
LINE_GAP = 750
SENTENCE_GAP = 560
GAP_AFTER = {".": SENTENCE_GAP, "!": SENTENCE_GAP, "?": SENTENCE_GAP, "\u0964": SENTENCE_GAP, "\u2026": 600,
             ":": 420, ";": 420, "\u2014": 420, "\u2013": 420, ",": 300,
             "\u06D4": SENTENCE_GAP, "\u061F": SENTENCE_GAP, "\u061B": 420, "\u060C": 300}


def gap_after(piece):
    end = re.sub(r"[\"\u201d\u2019')\]\s]+$", "", piece)[-1:]
    return GAP_AFTER.get(end, 350)


def other_language_steps(text, lang):
    """A passage in another Indian language, as clips with the pauses its punctuation asks for.
    Google barely pauses at commas in these languages, so each sentence is its own clip, commas and
    similar marks become a short pause, and sentences are separated by a full stop's worth of silence."""
    text = re.sub(r"[\u201c\u201d\u201e\"]", "", text)
    steps = []
    for line_no, line in enumerate(l for l in re.split(r"\s*\n\s*", text) if l.strip()):
        if line_no:
            steps.append(("gap", LINE_GAP))
        steps += _language_line(director.tidy(line), lang, bool(steps))
    return steps


def _language_line(text, lang, after_clip):
    """Sentences, then clauses. Each clause is its own plain clip and the silence between clauses is
    laid in here, so a pause falls exactly where the punctuation is and nowhere else."""
    steps = []
    for sentence in [s for s in _END.split(text) if s.strip()]:
        sentence = sentence.strip()
        if sentence[-1] not in ".!?\u0964\u06D4\u061F:;,\u060C\u061B":
            sentence += ("\u0964" if any("\u0900" <= c <= "\u09FF" for c in sentence[-8:])
                         else "\u06D4" if any("\u0600" <= c <= "\u06FF" for c in sentence[-8:]) else ".")
        if steps:
            steps.append(("gap", SENTENCE_GAP))
        clauses = [c for c in _CLAUSE.split(sentence) if c.strip()]
        for i, clause in enumerate(clauses):
            steps.append(("clip", "text", clause, lang, "cloud"))
            if i + 1 < len(clauses):
                steps.append(("gap", GAP_AFTER.get(clause[-1], 300)))
    return steps


def reading_pieces(text):
    """The stretches a text is read in, and whether each ends at a line change inside its part."""
    all_pieces, broken = [], []
    for part in [q for p in pieces(text) for r in director.split_scripts(p) for q in director.split_foreign(r)]:
        if director.foreign_spans(part):
            made = [part.strip()]                                           # a run of another language: kept whole
        else:
            made = []
            for line in [l for l in re.split(r"\s*\n\s*", part) if l.strip()]:
                made.append(line)
        if made:
            all_pieces += made
            broken += [True] * (len(made) - 1) + [False]                    # a line change between the lines of a part
    return all_pieces, broken


def translatable(piece):
    """Plain English text with letters in it: not Hindi already, not a romanised foreign line."""
    return (director.language(director.blank_addresses(piece)) == "en" and bool(re.search(r"[A-Za-z]{2}", piece))
            and not director.foreign_spans(piece))


def needs_translation(piece, privacy):
    """True when this stretch is part of a translation: English wording with something left to translate."""
    return translatable(piece) and brain.tr_needed(brain.tr_template(piece, privacy)[0])


def indian(words, lang):
    """English words in a Hindi line, spelt as an Indian says them: for the voice, never for the page (hinglish.py)."""
    return hinglish.spell(words) if lang == "hi" else words


def _plain_lang(words, lang):
    """The language of a line of Hinglish, for everything but the Gemini voice: Hindi, or English when no Hindi is in it."""
    return lang if lang != "hg" else "hi" if re.search("[\u0900-\u097F]", words) else "en"


def reading_plan(text, privacy, use_brain=False, translate=None, voice_texts=None):
    """privacy: 'private' (on-Mac voice), 'masked' (wording to cloud, names and
    numbers built here), 'cloud' (everything to the cloud voice).
    translate: None, or a language in brain.TR_MODES (needs Masked or Cloud). The translation must already have been
    made (see translate_document), so what is read is exactly what the page shows.
    text: one string, or a list of sentences read one after another.
    voice_texts: a list that receives, per stretch, (wording with its quotation marks, language, gap after) for the
    expressive voice, or None for a stretch it cannot read."""
    plan = []
    all_pieces, broken = [], []
    for sentence in ([text] if isinstance(text, str) else text):
        got, breaks = reading_pieces(sentence)
        all_pieces += got
        broken += breaks
    for n, piece in enumerate(all_pieces):
        end_gap = 120 if n + 1 == len(all_pieces) else LINE_GAP if broken[n] else gap_after(piece)
        lang, parts = director.parse(piece, mask_names=(privacy == "masked"))
        foreign = False
        if use_brain and privacy == "cloud" and lang == "en" and director.foreign_spans(piece):
            # a romanised line of another Indian language: have Claude name it and write it in its own script
            try:
                found = brain.foreign_script(piece, all_pieces[n - 1] if n else "",
                                             all_pieces[n + 1] if n + 1 < len(all_pieces) else "")
            except brain.BrainError:
                found = None
            if found and found[0] in LOCALE:
                lang, parts, foreign = found[0], [{"t": "text", "s": found[1]}], True
        translated = False
        if translate and privacy != "private" and not foreign and lang == "en" and needs_translation(piece, privacy):
            script = brain.translation_for(piece, translate, privacy)
            made = brain.spoken_translation(piece, script, translate, privacy) if script else None
            if not made:                                        # never read the English by mistake, and never translate unseen
                raise SpeakError("This has not been translated yet.", "needs_translation")
            lang, parts = made
            translated = True
        if (use_brain and privacy != "private" and not foreign and not translated
                and not (privacy == "masked" and lang not in ("en", "hi"))):      # Claude cannot make it readable here
            script = brain.script_for(piece)
            rebuilt = brain.parts_from_script(piece, script) if script else None
            if rebuilt:
                lang, parts = rebuilt
        if lang not in ("en", "hi"):
            # Another Indian language. Masked reading cannot hide names in a language it has no name
            # list for, and the Mac has no voice for it, so it is read only in Cloud mode.
            if privacy == "cloud" and lang in LOCALE:
                plan += other_language_steps("".join(p["s"] for p in parts if p["t"] == "text"), lang)
            else:
                plan.append(("gap", 500))
            plan.append(("gap", end_gap if end_gap in (120, LINE_GAP) else max(end_gap, SENTENCE_GAP)))
            if voice_texts is not None:
                words = "".join(p["s"] for p in parts if p["t"] == "text").strip()
                voice_texts.append((director.polish(words, keep_quotes=True), lang, end_gap)
                                   if privacy == "cloud" and not foreign and words and lang in GEMINI_LANGS else None)
            continue
        if voice_texts is not None:
            voice_texts.append((indian(director.spoken(parts, keep_quotes=True), lang), lang, end_gap)
                               if privacy == "cloud" and not foreign else None)
        if privacy == "private":
            plan.append(("clip", "text", director.spoken(parts), lang, "local"))
        elif privacy == "cloud":
            plan.append(("clip", "markup", director.pause_marks(indian(director.spoken(parts), lang)), lang, "cloud"))
        else:
            for p in director.collapse_for_masking(parts):
                if p["t"] == "text":
                    wording = indian(director.tidy(director.polish(p["s"])).lstrip(",;:. "), lang)
                    if re.fullmatch(r"(?:\s*\[pause[^\]]*\]\s*)+", wording):
                        plan.append(("gap", 450))
                    elif re.search(r"\w", wording):
                        plan.append(("clip", "markup", director.pause_marks(wording), lang, "cloud"))
                    else:
                        plan.append(("gap", 140))
                elif p["t"] == "name":
                    plan += name_steps(p["raw"], director.language(p["raw"]))
                else:
                    in_gap, group_gap = KIT_GAPS.get(p["kind"], (25, 25))
                    spelled = p["kind"] in director.ADDRESS_KINDS
                    flat = [(gi, t) for gi, g in enumerate(p["groups"]) for t in g]
                    plan.append(("gap", 170))
                    for idx, (gi, (kind, token, tlang)) in enumerate(flat):
                        final = idx == len(flat) - 1
                        field, content = kit_request(kind, token, final and not spelled)   # one clip each in the spelling kit
                        plan.append(("spell" if spelled else "kit", field, content, tlang))
                        if not final:
                            plan.append(("gap", group_gap if flat[idx + 1][0] != gi else in_gap))
                    plan.append(("gap", 240))
        plan.append(("gap", end_gap))
    return plan


def _brain_message(e):
    code = str(e)
    return {"not_signed_in": "The AI brain is not signed in yet.",
            "not_installed": "The Claude program was not found on this Mac."}.get(code, code)


def read_aloud(text, privacy, speaker, use_brain=False, translate=None, rate=1.0, announce=None, session=None, ahead=None, waiting=False):
    """ahead: the paragraphs that come next ({"text"} or {"sentences"}, and "announce"), which the expressive voice may read in
    the same request. waiting: the listener is waiting for this one now, so the request is kept short."""
    _tl.mult = clamp_rate(rate)
    _tl.session = str(session)[:64] if session else None
    try:
        return _read_aloud(text, privacy, speaker, use_brain, translate, announce, ahead, waiting)
    finally:
        _tl.mult = 1.0


def check_language(translate, privacy):
    if not translate:
        return
    if translate not in brain.TR_MODES:
        raise SpeakError("Unknown language.")
    if privacy == "private":
        raise SpeakError("Translating sends the wording to Claude, so it needs Masked or Cloud.")
    if privacy == "masked" and translate not in brain.MASKED_MODES:
        raise SpeakError("%s needs Cloud mode." % brain.TR_LANGS[translate][1])


def _wording(text, privacy, use_brain, translate, announce):
    """(plan for the standard voice, (wording, language, check) for the expressive one, or None if it cannot read this)."""
    if isinstance(text, (list, tuple)):
        text = [t.strip() for t in text if isinstance(t, str) and t.strip()]
        if not translate:
            text = " ".join(text)
    else:
        text = (text or "").strip()
    if not text:
        raise SpeakError("Nothing to read.")
    voice_texts = []
    plan = reading_plan(text, privacy, use_brain, translate or None, voice_texts)
    announced = ""
    if translate and isinstance(announce, int) and 0 < announce < 1000:      # "Article 3." in the language being read
        code = brain.TR_LANGS[translate][0]
        words = director.announce(announce, code)
        plan = [("clip", "text", words, code, "cloud"), ("gap", 450)] + plan
        announced = words
    if privacy != "cloud" or not voice_texts or not all(voice_texts) or not {v[1] for v in voice_texts} <= set(GEMINI_LANGS):
        return plan, None
    sizes = {}
    for words, lang, _ in voice_texts:
        sizes[lang] = sizes.get(lang, 0) + len(words)
    lang = max(sizes, key=sizes.get)                    # a Hindi line quoted in an English paragraph: read in one breath
    wording = ""
    for i, (words, _, gap) in enumerate(voice_texts):
        words = re.sub(r"\s*\[pause[^\]]*\]\s*", " ", words).strip()
        wording += words + ("" if i + 1 == len(voice_texts) else "\n\n" if gap >= LINE_GAP else " ")
    if announced:
        wording = announced + "\n\n" + wording
    if not re.search(r"\w", wording):
        return plan, None
    check = "must" if has_figures(text if isinstance(text, str) else " ".join(text)) else "may" if translate else None
    if translate == "hinglish":                         # one voice for the mixed lines and the wholly English ones
        return plan, (listen.as_words(wording, _plain_lang(wording, "hg")), "hg", check)
    return plan, (listen.as_words(wording, lang), lang, check)


def _read_aloud(text, privacy, speaker, use_brain=False, translate=None, announce=None, ahead=None, waiting=False):
    if privacy not in ("private", "masked", "cloud"):
        raise SpeakError("Choose how this document should be read first.")
    if speaker not in FEMALE + MALE:
        raise SpeakError("Unknown voice.")
    check_language(translate, privacy)
    plan, spoken = _wording(text, privacy, use_brain, translate, announce)
    _tl.voice, _tl.why = "standard", ""

    def more():
        for u in (ahead or [])[:GROUP_MOST]:
            try:
                got = _wording(u.get("sentences") if translate else u.get("text") or u.get("sentences"), privacy, use_brain, translate, u.get("announce"))[1]
            except (SpeakError, AttributeError, TypeError):      # not translated yet, or nothing in it
                return
            if not got:
                return
            yield got

    if spoken and expressive_on():
        wording, lang, check = spoken
        doc = getattr(_tl, "session", None)
        try:
            try:
                pcm = gemini_clip(wording, lang, speaker, doc, check, more if ahead else None, GROUP_LEAD if waiting else GROUP_CHARS)
            except GeminiMisread:
                pcm = _by_sentence(wording, lang, speaker, doc)
            _tl.voice, _tl.why = "expressive", ""
            return wav_bytes(silence(120) + pcm + silence(200))
        except GeminiPass:
            if gemini_resting():
                _tl.why = gemini_rest_info()[1]
            _tl.voice = "resting" if _tl.why else "standard"
    return assemble(plan, speaker)


DOWNLOAD_MAX_SENTENCES = 4000
# Music levels, relative to the voice: the same numbers the player in reader.html uses.
M_VOICE_RMS = 0.11
M_LEVEL = {"up": 0.5, "lift": 0.26, "bed": 0.11, "hush": 0.065}
M_INTRO_S = 4.5
M_VOICE_PEAK = 0.5
_track_cache = {}


def _track_pcm(track_id):
    """A library track as float32 mono at RATE (decoded once with afconvert), plus its rms."""
    if track_id in _track_cache:
        return _track_cache[track_id]
    path = score.track_path(track_id)
    if not path:
        return None
    rms = next((t.get("rms") for t in score.library() if t["id"] == track_id), None) or 0.2
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "t.wav")
        r = subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@%d" % RATE, "-c", "1", path, out],
                           capture_output=True)
        if r.returncode != 0 or not os.path.exists(out):
            return None
        with open(out, "rb") as f:
            pcm = pcm_from_wav(f.read())
    import numpy as np
    arr = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768.0
    _track_cache[track_id] = (arr, float(rms))
    return _track_cache[track_id]


BED_GAIN = score.BED_GAIN                                       # the bed under each scene of the piece (rest = silent)
SCENE_FADE = 6.0                                                # seconds: scenes change slowly, never abruptly


def _looped(arr, n, xfade_s=4.0):
    """n samples of a track, cross-faded into itself where the piece is longer than the track."""
    import numpy as np
    if len(arr) >= n:
        return arr[:n].copy()
    x = min(int(xfade_s * RATE), len(arr) // 3)
    up = np.linspace(0, 1, x, dtype="float32")
    out = arr.copy()
    while len(out) < n:
        out[len(out) - x:] = out[len(out) - x:] * (1 - up) + arr[:x] * up
        out = np.concatenate([out, arr[x:]])
    return out[:n]


def unit_words(u):
    """What one entry of a download or a reading says: its sentences, or its text."""
    many = u.get("sentences")
    if isinstance(many, list) and many:
        return [str(x) for x in many if str(x).strip()]
    return str(u.get("text") or "")


def download_audio(units, privacy, speaker, use_brain=False, cues=None, music_gain=0.0, translate=None,
                   progress=None, stopped=None):
    """The selection as one AAC .m4a (plays on iPhone and Android).
    Each sentence goes through read_aloud, so privacy rules, masking and the clip cache apply exactly
    as in the player. If cues is given, music is laid under the voice the way the player does it:
    up for a few seconds under a headline, low under the voice, lower under quotations, a little
    higher before a new section, a swell at the close, none where the cue sheet says none."""
    session = "file-" + hashlib.sha1(os.urandom(8)).hexdigest()[:12]
    import numpy as np
    units = [u for u in units if isinstance(u, dict) and unit_words(u)]
    if not units:
        raise SpeakError("Nothing to save.")
    if len(units) > DOWNLOAD_MAX_SENTENCES:
        raise SpeakError("That is too long for one file. Tick fewer articles or pages.")
    cues = cues if (cues and music_gain > 0) else None

    def cue_of(u):
        return cues.get(str(u["article"]) if u.get("article") is not None else "all") if cues else None

    segs, cur, chunks, t = [], None, [], 0.0
    prev_bed = None

    def ramp(seg, at, level, secs):
        if at > seg["keys"][-1][0]:
            seg["keys"].append((at, seg["keys"][-1][1]))
        seg["keys"].append((seg["keys"][-1][0] + secs, level))

    def close(at, secs):
        nonlocal cur
        if cur:
            ramp(cur, at, 0.0, secs)
            cur = None

    def open_seg(track, at):
        nonlocal cur
        cur = {"track": track, "keys": [(at, 0.0)]}
        segs.append(cur)

    for i, u in enumerate(units):
        cue = cue_of(u)
        if cue and cue.get("music") and cue.get("track"):
            track = cue["track"]
            if u.get("headline") and cue.get("intro"):
                if not (cur and cur["track"] == track):
                    close(t, 1.5)
                    open_seg(track, t)
                ramp(cur, t, M_LEVEL["up"], 1.5)
                t += M_INTRO_S
            bed = (cue.get("scene") or {}).get(str(u.get("para")), "mid")
            level = M_LEVEL["bed"] * BED_GAIN.get(bed, 1.0)
            if level and u.get("para") in (cue.get("hush") or []):
                level = min(level, M_LEVEL["hush"])
            if cur is None or cur["track"] != track:
                close(t, 2.5)
                open_seg(track, t)
                ramp(cur, t, level, 2.5)
            elif abs(level - cur["keys"][-1][1]) > 1e-6:
                ramp(cur, t, level, SCENE_FADE if bed != prev_bed else 1.8)
            prev_bed = bed
        else:
            close(t, 2.0)
        if stopped and stopped():
            raise Stopped()
        if progress:
            progress(i, len(units))
        try:
            pcm = pcm_from_wav(read_aloud(unit_words(u), privacy, speaker, use_brain, translate, u.get("rate") or 1.0,
                                          u.get("announce"), session,       # one voice for the whole file
                                          [{"text" if isinstance(w, str) else "sentences": w, "announce": x.get("announce")}
                                           for x in units[i + 1:i + 1 + GROUP_MOST] for w in [unit_words(x)]]))
        except SpeakError as e:
            words = unit_words(u)
            begins = re.sub(r"\s+", " ", words if isinstance(words, str) else " ".join(words)).strip()
            shown = begins if len(begins) <= 80 else begins[:80].rstrip() + "\u2026"
            raise SpeakError("Stopped at part %d of %d, which begins \u201c%s\u201d. %s"
                             % (i + 1, len(units), shown, e), e.code)
        chunks.append((t, pcm))
        t += len(pcm) / 2.0 / RATE
        if i + 1 < len(units):
            nxt = units[i + 1]
            gap = 1.0 if (u.get("head") or nxt.get("head")) else 0.85 if nxt.get("para") != u.get("para") else 0.34
            t += gap * GAPS.get(load_settings().get("pace"), 1.0)
    if cur:
        last = cue_of(units[-1])
        if last and last.get("outro") == "swell":
            ramp(cur, t, M_LEVEL["up"], 1.5)
            ramp(cur, t + 3.5, 0.0, 3.5)
        else:
            close(t, 2.5)
    if stopped and stopped():
        raise Stopped()
    if progress:
        progress(len(units), len(units))
    total = max([t] + [sg["keys"][-1][0] for sg in segs])
    buf = np.zeros(int(total * RATE) + 1, dtype="float32")
    for at, pcm in chunks:
        o = int(at * RATE)
        v = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768.0
        buf[o:o + len(v)] += v[:len(buf) - o]
    for sg in segs:
        got = _track_pcm(sg["track"])
        if not got:
            continue
        arr, rms = got
        s0, s1 = sg["keys"][0][0], sg["keys"][-1][0]
        n = int((s1 - s0) * RATE)
        if n <= 0:
            continue
        o = int(s0 * RATE)
        n = min(n, len(buf) - o)
        times = s0 + np.arange(n, dtype="float32") / RATE
        env = np.interp(times, [k[0] for k in sg["keys"]], [k[1] for k in sg["keys"]])
        gain = np.clip(np.minimum(env * music_gain, 0.7) * M_VOICE_RMS / rms, 0.0, 1.0).astype("float32")
        buf[o:o + n] += _looped(arr, n) * gain
    pcm_all = (np.clip(buf, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    with tempfile.TemporaryDirectory() as d:
        src, out = os.path.join(d, "a.wav"), os.path.join(d, "a.m4a")
        with open(src, "wb") as f:
            f.write(wav_bytes(pcm_all))
        r = subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "64000", src, out],
                           capture_output=True)
        if r.returncode != 0 or not os.path.exists(out):
            raise SpeakError("Could not make the audio file on this Mac.")
        with open(out, "rb") as f:
            return f.read()


# ---------------------------------------------------------------- making the audio file, in the background
# A long article takes minutes. The page starts a job, watches it, and then offers a "Save audio file" link, so the
# save happens on the user's own click. Only the latest file is kept, in a temporary folder.

DOWNLOAD_JOBS = {}
_download_lock = threading.Lock()


def _download_prefix():
    return "oratrr_download_%d_" % PORT


def clear_downloads():
    """Cancel any file being made and delete any file already made."""
    with _download_lock:
        for job in DOWNLOAD_JOBS.values():
            job["stop"] = True
        DOWNLOAD_JOBS.clear()
        for folder in glob.glob(os.path.join(tempfile.gettempdir(), _download_prefix() + "*")):
            shutil.rmtree(folder, ignore_errors=True)


def file_name(name):
    """A safe file name that keeps Hindi, Tamil and other letters."""
    name = re.sub(r"[\x00-\x1f\x7f\\/:*?\"<>|]+", " ", str(name or ""))
    name = re.sub(r"\s+", " ", name).strip(" .")[:80].strip(" .")
    return (name or "Oratrr") + ".m4a"


def start_download(data):
    units = (data.get("units") or [])[:DOWNLOAD_MAX_SENTENCES + 1]
    privacy, speaker, translate = data.get("privacy"), data.get("speaker"), data.get("translate") or None
    if privacy not in ("private", "masked", "cloud"):
        raise SpeakError("Choose how this document should be read first.")
    if speaker not in FEMALE + MALE:
        raise SpeakError("Unknown voice.")
    check_language(translate, privacy)
    units = [u for u in units if isinstance(u, dict) and unit_words(u)]
    if not units:
        raise SpeakError("Nothing to save.")
    if len(units) > DOWNLOAD_MAX_SENTENCES:
        raise SpeakError("That is too long for one file. Tick fewer articles or pages.")
    music_gain = float(data.get("musicGain") or 0)
    clear_downloads()
    job_id = hashlib.sha1(os.urandom(16)).hexdigest()[:16]
    job = {"state": "running", "done": 0, "total": len(units), "message": "Starting\u2026", "stop": False,
           "name": file_name(data.get("filename"))}
    with _download_lock:
        DOWNLOAD_JOBS[job_id] = job

    def progress(done, total):
        job.update(done=done, total=total,
                   message="Mixing and saving the file\u2026" if done >= total else "Making the audio: %d of %d" % (done + 1, total))

    def run():
        try:
            audio = download_audio(units, privacy, speaker, bool(data.get("brain")), data.get("cues"), music_gain,
                                   translate, progress, lambda: job["stop"])
            with _download_lock:
                if job["stop"]:
                    raise Stopped()
                folder = tempfile.mkdtemp(prefix=_download_prefix())
                path = os.path.join(folder, "audio.m4a")
                with open(path, "wb") as f:
                    f.write(audio)
                job.update(state="done", path=path, size=len(audio), message="Ready")
        except Stopped:
            job.update(state="cancelled", message="Cancelled")
        except SpeakError as e:
            job.update(state="error", error=str(e), code=e.code)
        except Exception as e:
            job.update(state="error", error="Unexpected problem: %s" % e)
    threading.Thread(target=run, daemon=True).start()
    return job_id


def public_job(job):
    return {k: v for k, v in job.items() if k not in ("path", "stop")}


NER_HELPER = os.path.join(HERE, "names.js")
_ner_lock = threading.Lock()


def learn_names(doc):
    """Ask macOS's on-device language model which words in this document are people or
    places, and remember them (on this Mac) so Masked reading hides them."""
    lines = [s for p in doc["paras"] for s in p["sentences"]
             if director.language(s) == "en" and not director.is_hinglish(s)]
    if not lines:
        return
    fd, path = tempfile.mkstemp(prefix="oratrr_names_", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        r = subprocess.run(["osascript", "-l", "JavaScript", NER_HELPER, path],
                           capture_output=True, text=True, timeout=120)
        found = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else []
    except Exception:
        found = []
    finally:
        os.remove(path)
    new = set()
    for phrase, tag in found:
        words = phrase.split()
        while words and (words[0].lower().strip(".") in director.TITLES or words[0] in director.NOT_NAMES):
            words = words[1:]
        if not words:
            continue
        if len(words) == 1 and (len(words[0]) < 3 or (tag != "PersonalName" and director._known(words[0]))
                                or words[0] in director.NOT_NAMES):
            continue                                   # an ordinary word, not worth hiding everywhere
        new.add(" ".join(words))
    if not new:
        return
    with _ner_lock:
        words = set(director.ner_words()) | new
        with open(director.NER_FILE, "w", encoding="utf-8") as f:
            json.dump(sorted(words), f, ensure_ascii=False)


# Photographed pages are kept (in this folder, on this Mac only) so that the three most recent documents can be
# reopened and proofread from their photos. They are removed by "Forget these" and when newer ones push them out.
PHOTO_DIR = os.path.join(HERE, "recent_photos")
KEEP_PHOTOS = 12
PROOF_JOBS = {}
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".webp")


def clear_photos():
    shutil.rmtree(PHOTO_DIR, ignore_errors=True)
    _PHOTO_VIEWS.clear()


def keep_photo(path, doc):
    """A photographed page is kept on this Mac, in a temporary folder, so the listener can look at the print again
    ("See the photo") and a proofreading pass can read it again. It stays until the user chooses "Forget these", or
    newer pages push it out. (Until 28 Nov only pages split into articles were kept.)"""
    ext = os.path.splitext(path)[1].lower()
    if ext not in IMAGE_EXT or len(doc.get("pages") or []) != 1:
        return doc
    os.makedirs(PHOTO_DIR, exist_ok=True)
    name = hashlib.sha1(os.urandom(16)).hexdigest()[:16]
    shutil.copy(path, os.path.join(PHOTO_DIR, name + ext))
    doc["photo"] = name + ext
    old = sorted((os.path.join(PHOTO_DIR, f) for f in os.listdir(PHOTO_DIR)), key=os.path.getmtime, reverse=True)
    for f in old[KEEP_PHOTOS:]:
        try:
            os.remove(f)
        except OSError:
            pass
    return doc


def photo_path(name):
    if not re.fullmatch(r"[0-9a-f]{16}\.[a-z]{3,4}", name or ""):
        return None
    path = os.path.join(PHOTO_DIR, name)
    return path if os.path.exists(path) else None


_OCR_LINES = {}
_PHOTO_VIEWS = {}                                            # (name, width) -> JPEG, the last few only


def photo_view(name, width):
    """The kept photo, upright and scaled down for looking at (long side at most `width` pixels), as JPEG bytes."""
    from PIL import Image, ImageOps
    path = photo_path(name)
    if not path:
        return None
    width = max(600, min(4000, int(width or 2800)))
    key = (name, width)
    if key not in _PHOTO_VIEWS:
        img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        img.thumbnail((width, width), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=86, optimize=True)
        while len(_PHOTO_VIEWS) >= 4:
            _PHOTO_VIEWS.pop(next(iter(_PHOTO_VIEWS)))
        _PHOTO_VIEWS[key] = buf.getvalue()
    return _PHOTO_VIEWS[key]


def gap_crop(photos, near, after=""):
    """A zoomed crop of the kept photo around an unreadable spot, as JPEG bytes (or None when the spot is not found).
    The words before AND after the spot are matched, word for word, against the photo's lines (two lines at a time, in the
    same column). A weak match is refused: showing some other part of the page is worse than showing nothing.
    The photo is read again once (on this Mac, about 15 seconds) and its lines are remembered."""
    from difflib import SequenceMatcher
    from PIL import Image, ImageOps, ImageDraw
    norm = lambda t: re.findall(r"[a-z0-9]+", t.lower())
    mark = re.compile(r"\((?:word|amount) unclear\)|\u20b9\?|\[AMOUNT UNCLEAR\]")
    near = mark.split(near)[-1]                               # only the clean words next to the spot: other unclear words say nothing
    after = mark.split(after)[0]
    before_w, after_w = norm(near)[-7:], norm(after)[:5]
    target = before_w + after_w
    if len(target) < 3:
        return None
    best = None                                              # (score, photo name, line index)
    for name in photos[:6]:
        path = photo_path(name)
        if not path:
            continue
        if name not in _OCR_LINES:
            _OCR_LINES[name] = (extract._ocr(path) or [{}])[0].get("lines") or []
        lines = _OCR_LINES[name]
        for i, l in enumerate(lines):
            below = [m for m in lines if m is not l and m["x"] < l["x"] + l["w"] and m["x"] + m["w"] > l["x"]
                     and l["y"] < m["y"] <= l["y"] + 2.6 * l["h"]]
            nxt = min(below, key=lambda m: m["y"]) if below else None
            cand = norm(l["text"]) + (norm(nxt["text"]) if nxt else [])
            if len(cand) < 2:
                continue
            sm = SequenceMatcher(None, target, cand, autojunk=False)
            got = sum(bl.size for bl in sm.get_matching_blocks())
            score = got / float(len(target))
            if best is None or score > best[0]:
                best = (score, name, i)
    if not best or best[0] < 0.45:
        return None
    guess = best[0] < 0.7                                     # a weaker match is still shown, but said to be a guess
    _, name, i = best
    lines = _OCR_LINES[name]
    L = lines[i]
    col = [l for l in lines if l["x"] < L["x"] + L["w"] and l["x"] + l["w"] > L["x"]
           and l["w"] <= max(1.5 * L["w"], 0.2)                  # not a line that runs across into the next column
           and L["y"] - 2.2 * L["h"] <= l["y"] <= L["y"] + 4.2 * L["h"]]
    x0 = min(l["x"] for l in col) - 0.012
    x1 = max(l["x"] + l["w"] for l in col) + 0.012
    y0, y1 = L["y"] - 2.0 * L["h"], L["y"] + 4.2 * L["h"]
    img = ImageOps.exif_transpose(Image.open(photo_path(name))).convert("RGB")
    W, H = img.size
    box = (max(0, int(x0 * W)), max(0, int(y0 * H)), min(W, int(x1 * W)), min(H, int(y1 * H)))
    ImageDraw.Draw(img).rectangle((int(L["x"] * W) - 4, int(L["y"] * H) - 3, int((L["x"] + L["w"]) * W) + 4,
                                   int((L["y"] + L["h"]) * H) + 3), outline=(214, 64, 52), width=max(2, W // 700))
    crop = img.crop(box)
    if crop.width < 900:
        crop = crop.resize((900, max(1, int(crop.height * 900.0 / crop.width))), Image.LANCZOS)
    buf = io.BytesIO()
    crop.save(buf, "JPEG", quality=90)
    return buf.getvalue(), guess


def start_proofread(doc, path, figures=False):
    job = hashlib.sha1(os.urandom(16)).hexdigest()[:12]
    PROOF_JOBS[job] = {"state": "running", "message": "Starting\u2026"}

    def run():
        try:
            def progress(message):
                PROOF_JOBS[job]["message"] = message
            if doc.get("planned") and doc.get("closeups"):
                # a whole-page photo with close-ups (pageplan.py): every column is read again by the AI from the
                # close-up that shows it whole, and the Mac's own reading checks it word by word (review.py)
                PROOF_JOBS[job].update(state="done", doc=with_sensitivity(review.proofread_planned(doc, photo_path, progress)))
                return
            work = doc
            if not doc.get("relaid"):                        # boxed stories and figures first, so articles are right before they are read
                try:
                    work, _ = regions.relayout(doc, path, progress)
                except brain.BrainError as e:
                    if str(e) == "not_signed_in":
                        raise
                    work = doc
                except Exception:
                    work = doc
            result = review.proofread(work, path, progress)
            if figures and result.get("figures"):
                result, _ = regions.read_figures(result, path, progress)
            PROOF_JOBS[job].update(state="done", doc=with_sensitivity(result))
        except brain.BrainError as e:
            PROOF_JOBS[job].update(state="error", error=str(e))
        except Exception as e:
            PROOF_JOBS[job].update(state="error", error="Proofreading failed: %s" % e)
    threading.Thread(target=run, daemon=True).start()
    return job


def start_sense(doc, photos):
    """The sense check after proofreading (sense.py): the finished article read through again, and what does not make
    sense looked at again on the photo, or repaired. photos: {page number: photo path}. Same job list as proofreading."""
    import sense
    job = hashlib.sha1(os.urandom(16)).hexdigest()[:12]
    PROOF_JOBS[job] = {"state": "running", "message": "Reading it through for sense\u2026"}

    def run():
        try:
            def progress(message):
                PROOF_JOBS[job]["message"] = message
            result, _ = sense.check(doc, photos, progress)
            PROOF_JOBS[job].update(state="done", doc=with_sensitivity(result))
        except brain.BrainError as e:
            PROOF_JOBS[job].update(state="error", error=str(e))
        except Exception as e:
            PROOF_JOBS[job].update(state="error", error="The sense check failed: %s" % e)
    threading.Thread(target=run, daemon=True).start()
    return job


def with_sensitivity(doc):
    """Count what Masked reading would protect, so the page can recommend a mode.
    Also marks, for text recognised from a photo, which articles are verified and which have integrity issues."""
    trust.annotate(doc)
    learn_names(doc)
    names = numbers = 0
    for para in doc["paras"]:
        for sentence in para["sentences"]:
            for p in director.parse(sentence, mask_names=True, expand=False)[1]:
                if p["t"] == "name":
                    names += 1
                elif p["t"] == "item" and p["sensitive"]:
                    numbers += 1
    doc["sensitive"] = {"names": names, "numbers": numbers}
    counts = {}
    for para in doc["paras"]:
        for sentence in para["sentences"]:
            lang = director.script_language(sentence)
            if lang:
                counts[lang] = counts.get(lang, 0) + 1
    romanised = sum(1 for para in doc["paras"] for s in para["sentences"] if director.foreign_spans(s))
    if romanised:
        doc["notes"].append("%d line%s look%s like another Indian language typed in English letters. With the AI brain "
                            "on, Cloud mode names the language and reads %s in it; in other modes %s read in English, "
                            "so they will sound wrong." % (romanised, "" if romanised == 1 else "s",
                                                           "s" if romanised == 1 else "", "it" if romanised == 1 else "them",
                                                           "it is" if romanised == 1 else "they are"))
    for lang, n in sorted(counts.items()):
        if lang == "hi":
            continue
        name = director.LANGUAGE_NAMES.get(lang, lang)
        what = "%d passage%s in %s" % (n, "" if n == 1 else "s", name)
        if lang in NO_VOICE:
            doc["notes"].append("%s: Google has no %s voice, so these are skipped." % (what.capitalize(), name))
        else:
            how = ("Google has no Assamese voice, so the Bengali voice reads it; it shares the script but not every "
                   "sound, so some pronunciation will be off. ") if lang in APPROXIMATE else ""
            doc["notes"].append("%s. %sThey are read only in Cloud mode, because Masked cannot hide names in %s "
                                "and the Mac has no %s voice." % (what.capitalize(), how, name, name))
    return doc


def outline(paragraphs, titles):
    """Private mode: a plain description worked out on this Mac, with no summary."""
    body = [p for p in paragraphs if not p.startswith("## ARTICLE")]
    text = " ".join(body)
    words = len(text.split())
    hindi = sum(1 for c in text if "\u0900" <= c <= "\u097F")
    latin = sum(1 for c in text if c.isascii() and c.isalpha())
    language = "Hindi" if hindi > latin * 3 else "English" if latin > hindi * 3 else "a mix of Hindi and English"
    minutes = max(1, round(len(text) / (12.5 * pace()) / 60))
    names = numbers = 0
    for para in body:
        for p in director.parse(para, mask_names=True, expand=False)[1]:
            names += p["t"] == "name"
            numbers += p["t"] == "item"
    lines = ["About %d words in %s, roughly %d minute%s to read aloud." % (words, language, minutes, "" if minutes == 1 else "s")]
    if titles:
        lines.append("It has %d articles: %s." % (len(titles), "; ".join(titles[:8])))
    else:
        heads = [p for p in body if len(p) < 70 and p[-1:] not in ".!?।,;:"][:6]
        if heads:
            lines.append("Headings: %s." % "; ".join(heads))
    lines.append("It mentions about %d name%s and %d number%s, dates or codes."
                 % (names, "" if names == 1 else "s", numbers, "" if numbers == 1 else "s"))
    first = next((p for p in body if len(p) > 40), body[0] if body else "")
    if first:
        lines.append("It begins: %s" % (first[:170] + ("…" if len(first) > 170 else "")))
    return {"mode": "outline", "lines": lines}


def make_overview(paragraphs, titles, privacy):
    paragraphs = [p for p in paragraphs if isinstance(p, str) and p.strip()][:4000]
    if privacy == "private":
        return outline(paragraphs, titles)
    result = brain.overview(paragraphs, masked=(privacy != "cloud"))
    result["mode"] = "ai"
    return result


def layout_from_photos(names):
    """A page reopened from "Continue listening" keeps its text but not the photo's line positions (they are too big for
    the browser's store). Read the kept photo again on this Mac to get them back (about 15 seconds a page)."""
    out, base = [], 0
    for name in names[:12]:
        path = photo_path(name)
        if not path:
            continue
        d = extract.load_file(path, name)
        lay = d.get("layout") or [{"page": p["page"], "text": p.get("text", ""), "lines": p.get("lines") or [], "map": p.get("map")}
                                  for p in extract._ocr(path) if p.get("lines")]
        for p in lay:
            out.append(dict(p, page=p["page"] + base))
        base += max([p["page"] for p in lay] or [1])
    return out


def refine_articles(title, layout_pages):
    """Cloud mode only: ask the brain to tidy the article split. The page text goes to Anthropic."""
    pages, splits = [], []
    for p in layout_pages[:12]:
        lines = layout.cleaned(p.get("lines") or [], p.get("map"))
        pages.append({"page": p["page"], "ocr": True, "text": p.get("text", ""), "lines": p.get("lines") or [],
                      "map": p.get("map")})
        splits.append(layout.from_numbers(lines, brain.segment(lines)) if len(lines) >= 10 else None)
    notes = ["The article split was tidied by the AI brain. The words are exactly as recognised on this Mac."]
    return with_sensitivity(extract.article_document(title, "file", pages, splits, notes))


def prepare_scripts(sentences):
    """Ask the brain for reading scripts: the first stretch now, the rest in the background."""
    units = [p for s in sentences for p in pieces(s)]
    near = {u: (units[i - 1] if i else "", units[i + 1] if i + 1 < len(units) else "") for i, u in enumerate(units)}
    now, later = units[:48], units[48:]
    ready, failed = brain.prepare(now, near)
    if later:
        def rest():
            try:
                brain.prepare(later, near)
            except Exception:
                pass
        threading.Thread(target=rest, daemon=True).start()
    return {"ready": ready, "failed": failed, "pending": len(later)}


# ---------------------------------------------------------------- translating a document, in the background

TRANSLATE_JOBS = {}


def translate_document(sentences, mode, privacy, report=None, stopped=None):
    """Translate the WHOLE document before any of it is read or shown: first one reading of the entire piece (a brief of
    what it is about and how its terms should be rendered), then the sentences in order, in context.
    Returns one result per sentence given: {"ok", "text" (what to show), "why" (if it could not be translated)}."""
    layout_of = [reading_pieces(s) for s in sentences]
    units = list(dict.fromkeys(p for got, _ in layout_of for p in got
                               if director.language(p) == "en" and needs_translation(p, privacy)))
    ready = {u for u in units if brain.translation_for(u, mode, privacy)}
    if report:
        report(len(ready), len(units))
    failed = {}
    if len(ready) < len(units):
        near = {u: (units[i - 1] if i else "", units[i + 1] if i + 1 < len(units) else "") for i, u in enumerate(units)}
        with ThreadPoolExecutor(max_workers=2) as pool:       # the brief and (Cloud, Hindi) the religious-name spellings
            f_brief = pool.submit(brain.translation_brief, units, privacy)
            f_myth = pool.submit(brain.learn_myth_names, units, privacy) if mode in brain.MASKED_MODES else None
            brief = f_brief.result()
            if f_myth:
                f_myth.result()
        count = [len(ready)]
        lock = threading.Lock()

        def settled(_piece):
            with lock:
                count[0] += 1
                if report:
                    report(count[0], len(units))
        failed = brain.translate(units, mode, privacy, near, brief, settled, stopped)
    wanted = set(units)
    results = []
    for got, breaks in layout_of:
        shown, ok, why = [], True, ""
        for i, piece in enumerate(got):
            text = piece
            if piece in wanted:
                script = brain.translation_for(piece, mode, privacy)
                made = brain.shown_translation(piece, script, mode, privacy) if script else None
                if made is None:
                    ok, why = False, failed.get(piece) or "it could not be translated"
                else:
                    text = made
            shown.append(text + ("\n" if breaks[i] else " "))
        results.append({"ok": ok, "text": "".join(shown).strip(), "why": why})
    return results


def start_translation(data):
    sentences = [str(t) for t in (data.get("sentences") or [])][:6000]
    mode, privacy = data.get("mode"), data.get("privacy")
    if mode not in brain.TR_MODES:
        raise SpeakError("Unknown language.")
    if privacy not in ("private", "masked", "cloud"):
        raise SpeakError("Choose how this document should be read first.")
    check_language(mode, privacy)
    if not sentences:
        raise SpeakError("There is nothing to translate.")
    job_id = hashlib.sha1(os.urandom(16)).hexdigest()[:16]
    job = {"state": "running", "done": 0, "total": 0, "message": "Reading the whole piece first\u2026", "stop": False}
    for old in list(TRANSLATE_JOBS)[:-19]:                    # keep a handful of recent jobs, no more
        TRANSLATE_JOBS.pop(old, None)
    TRANSLATE_JOBS[job_id] = job

    def report(done, total):
        job.update(done=done, total=total)
        if done:
            job["message"] = "Translating: %d of %d sentences" % (done, total)

    def run():
        try:
            job.update(results=translate_document(sentences, mode, privacy, report, lambda: job["stop"]))
            job["state"] = "done"
        except brain.Cancelled:
            job.update(state="cancelled", message="Cancelled")
        except brain.BrainError as e:
            job.update(state="error", error=_brain_message(e), code=str(e))
        except Exception as e:
            job.update(state="error", error="Unexpected problem: %s" % e)
    threading.Thread(target=run, daemon=True).start()
    return job_id


# ---------------------------------------------------------------- voice commands (speech-to-text, on this Mac)

STT_PYTHON = os.path.expanduser("~/voice_steno/.venv/bin/python")
STT_WORKER = os.path.join(HERE, "stt_worker.py")
_stt = {"proc": None}
_stt_lock = threading.Lock()


def stt_available():
    return os.path.exists(STT_PYTHON)


def _stt_proc():
    """Start the speech worker once and keep it loaded. Call with _stt_lock held."""
    p = _stt["proc"]
    if p is None or p.poll() is not None:
        if not stt_available():
            raise SpeakError("Voice commands need the speech model installed with Voice Steno.")
        p = subprocess.Popen([STT_PYTHON, STT_WORKER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, bufsize=1)
        ready = p.stdout.readline()
        if '"ready"' not in ready:
            p.kill()
            raise SpeakError("The speech model could not be started.")
        _stt["proc"] = p
    return p


def warm_stt():
    def go():
        try:
            with _stt_lock:
                _stt_proc()
        except Exception:
            pass
    if stt_available():
        threading.Thread(target=go, daemon=True).start()


def transcribe(pcm16k):
    """pcm16k: raw 16 kHz, 16-bit mono audio. Returns the words heard."""
    if len(pcm16k) < 3200:
        return ""
    with _stt_lock:
        p = _stt_proc()
        fd, path = tempfile.mkstemp(prefix="voice_reader_cmd_", suffix=".pcm")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(pcm16k)
            p.stdin.write(path + "\n")
            p.stdin.flush()
            reply = json.loads(p.stdout.readline() or "{}")
        finally:
            os.remove(path)
    if "error" in reply:
        raise SpeakError("Could not understand the recording.")
    return reply.get("text", "")


# ---------------------------------------------------------------- web server

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (headers or {}):
            self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            with open(os.path.join(HERE, "reader.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path == "/capture.js":
            with open(os.path.join(HERE, "capture.js"), "rb") as f:
                return self._send(200, f.read(), "text/javascript; charset=utf-8")
        if path == "/logo.svg":
            with open(os.path.join(HERE, "logo.svg"), "rb") as f:
                return self._send(200, f.read(), "image/svg+xml")
        if path.startswith("/fonts/"):
            # only the bundled font files, by exact name (no paths)
            name = path[len("/fonts/"):]
            folder = os.path.join(HERE, "fonts")
            if name.endswith(".ttf") and name in os.listdir(folder):
                with open(os.path.join(folder, name), "rb") as f:
                    return self._send(200, f.read(), "font/ttf", {"Cache-Control": "max-age=604800"})
            return self._send(404, {"error": "No such font"})
        if path.startswith("/signature/"):
            # the signature sound (opening, closing, between articles) and its timing sheet: exact names only, no paths
            name = path[len("/signature/"):]
            folder = os.path.join(HERE, "signature")
            kinds = {".m4a": "audio/mp4", ".json": "application/json"}
            ext = os.path.splitext(name)[1]
            if ext in kinds and os.path.isdir(folder) and name in os.listdir(folder):
                with open(os.path.join(folder, name), "rb") as f:
                    return self._send(200, f.read(), kinds[ext], {"Cache-Control": "max-age=86400"} if ext == ".m4a" else None)
            return self._send(404, {"error": "No such sound"})
        if path == "/api/state":
            return self._send(200, {
                "hasKey": bool(read_key()) or FAKE,
                "testMode": FAKE,
                "voiceCommands": stt_available(),
                "used": usage_this_month(),
                "guard": guard(),
                "guards": GUARDS,
                "voices": {"female": FEMALE, "male": MALE},
                "settings": load_settings(),
                "expressive": gemini_state(),
                "pronunciations": read_text(director.PRON_FILE),
                "alwaysMask": read_text(director.NAMES_FILE),
            })
        if path == "/api/brain":
            return self._send(200, {"status": brain.status(), "login": brain.login_command()})
        if path == "/api/photo":
            q = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            try:
                jpg = photo_view((q.get("name") or [""])[0], (q.get("w") or ["2800"])[0])
            except Exception as e:
                return self._send(500, {"error": "Could not open the photo: %s" % e})
            if not jpg:
                return self._send(404, {"error": "The photo is no longer kept on this Mac."})
            return self._send(200, jpg, "image/jpeg", {"Cache-Control": "private, max-age=3600"})
        if path == "/api/track":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            file = score.track_path((q.get("id") or [""])[0])
            if not file:
                return self._send(404, {"error": "No such track"})
            with open(file, "rb") as f:
                return self._send(200, f.read(), "audio/mp4" if file.endswith(".m4a") else "audio/mpeg")
        if path in ("/api/translate-status", "/api/download-status"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            jobs = TRANSLATE_JOBS if path == "/api/translate-status" else DOWNLOAD_JOBS
            job = jobs.get((q.get("id") or [""])[0])
            return self._send(200, public_job(job)) if job else self._send(404, {"error": "No such job"})
        if path == "/api/download-file":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            job = DOWNLOAD_JOBS.get((q.get("id") or [""])[0])
            try:
                with open(job["path"], "rb") as f:
                    audio = f.read()
            except (TypeError, KeyError, OSError):
                return self._send(404, {"error": "That file is no longer here. Make it again."})
            return self._send(200, audio, "audio/mp4", {"Content-Disposition": "attachment; filename=\"oratrr.m4a\"; filename*=UTF-8''%s"
                                                        % urllib.parse.quote(job["name"])})
        if path == "/api/proofread-status":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            job = PROOF_JOBS.get((q.get("id") or [""])[0])
            return self._send(200, job) if job else self._send(404, {"error": "No such job"})
        if path == "/api/warm":
            warm_stt()
            return self._send(200, {"ok": True})
        self._send(404, {"error": "Not found"})

    def do_POST(self):
        # Only this Mac's own page may post here.
        origin = self.headers.get("Origin") or ""
        if origin and not re.match(r"^http://(localhost|127\.0\.0\.1):%d$" % PORT, origin):
            return self._send(403, {"error": "Forbidden"})
        if self.path == "/api/load":
            return self._load_file()
        if self.path == "/api/command":
            n = int(self.headers.get("Content-Length") or 0)
            if n > 16000 * 2 * 60:
                return self._send(400, {"error": "That recording is too long."})
            try:
                return self._send(200, {"heard": transcribe(self.rfile.read(n))})
            except SpeakError as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:
                return self._send(500, {"error": "Unexpected problem: %s" % e})
        try:
            data = self._body()
        except ValueError:
            return self._send(400, {"error": "Bad request"})
        if self.path in ("/api/load-url", "/api/load-text"):
            try:
                if self.path == "/api/load-url":
                    return self._send(200, with_sensitivity(extract.load_url(data.get("url") or "")))
                return self._send(200, with_sensitivity(extract.load_text(data.get("text") or "")))
            except extract.LoadError as e:
                return self._send(400, {"error": str(e)})
        if self.path == "/api/stitch":
            # Several overlapping photos of one article read as one (stitch.py). The page falls back to its own simple
            # merge if this fails, so a problem here never stops the reading.
            docs = [d for d in (data.get("docs") or []) if isinstance(d, dict)][:40]
            if len(docs) < 2:
                return self._send(400, {"error": "Two or more pages are needed."})
            try:
                # A photo of the whole page followed by close-ups of its columns: the whole page is the map, the
                # close-ups give the text (pageplan.py). Anything else is joined as overlapping photos (stitch.py).
                if not data.get("noplan"):
                    try:
                        import pageplan
                        planned = pageplan.plan(docs, photo_path, partial=bool(data.get("partial")))
                    except Exception as e:
                        print("pageplan failed, joining instead: %s" % e)
                        planned = None
                    if planned and planned.get("retake"):
                        return self._send(200, planned)      # a column no close-up shows whole: the page asks for one
                    if planned:
                        return self._send(200, with_sensitivity(planned))
                import stitch
                return self._send(200, stitch.stitch(docs))
            except Exception as e:
                return self._send(500, {"error": "Could not join the photos: %s" % e})
        if self.path == "/api/score":
            paras = [{"text": str(p.get("text") or "")[:1500], "article": p.get("article"), "headline": bool(p.get("headline"))}
                     for p in (data.get("paras") or [])][:800]
            use_ai = data.get("privacy") == "cloud" and bool(data.get("brain"))
            return self._send(200, score.make_cues(paras, brain.cue_sheet if use_ai else None))
        if self.path == "/api/proofread":
            if data.get("privacy") != "cloud":
                return self._send(400, {"error": "Proofreading from the photo sends parts of the page to Anthropic. Choose Cloud first."})
            doc = data.get("doc") or {}
            path = photo_path(doc.get("photo"))
            if not path or not doc.get("articles"):
                return self._send(400, {"error": "The photo is no longer available. Load the page again."})
            return self._send(200, {"job": start_proofread(doc, path, bool(data.get("figures")))})
        if self.path == "/api/sense":
            if data.get("privacy") != "cloud":
                return self._send(400, {"error": "The sense check sends the article to Anthropic. Choose Cloud first."})
            doc = data.get("doc") or {}
            photos = {}
            for k, name in enumerate(data.get("photos") or []):
                path = photo_path(name) if name else None
                if path:
                    photos[k + 1] = path
            if not doc.get("paras"):
                return self._send(400, {"error": "Nothing to check."})
            return self._send(200, {"job": start_sense(doc, photos)})
        if self.path in ("/api/overview", "/api/refine"):
            try:
                if self.path == "/api/overview":
                    if data.get("privacy") not in ("private", "masked", "cloud"):
                        return self._send(400, {"error": "Choose how private this document is first."})
                    return self._send(200, make_overview(data.get("paragraphs") or [], data.get("titles") or [],
                                                         data.get("privacy")))
                lay = data.get("layout") or layout_from_photos([str(x) for x in (data.get("photos") or [])])
                if not lay:
                    return self._send(400, {"error": "The photo of this page is no longer kept on this Mac, so the split cannot be tidied. Upload the photo again."})
                return self._send(200, refine_articles(data.get("title") or "Page", lay))
            except brain.BrainError as e:
                code = str(e)
                msg = {"not_signed_in": "The AI brain is not signed in yet.",
                       "not_installed": "The Claude program was not found on this Mac."}.get(code, code)
                return self._send(400, {"error": msg})
            except extract.LoadError as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:
                return self._send(500, {"error": "Unexpected problem: %s" % e})
        if self.path == "/api/prepare":
            try:
                return self._send(200, prepare_scripts([t for t in (data.get("sentences") or []) if t][:5000]))
            except brain.BrainError as e:
                code = str(e)
                msg = {"not_signed_in": "The AI brain is not signed in yet.",
                       "not_installed": "The Claude program was not found on this Mac."}.get(code, code)
                return self._send(400, {"error": msg, "code": code})
            except Exception as e:
                return self._send(500, {"error": "Unexpected problem: %s" % e})
        if self.path == "/api/gap-crop":
            try:
                got = gap_crop([str(x) for x in (data.get("photos") or [])], str(data.get("near") or ""), str(data.get("after") or ""))
                jpg, guess = got if got else (None, False)
            except Exception as e:
                return self._send(500, {"error": "Could not cut the photo: %s" % e})
            if not jpg:
                return self._send(404, {"error": "This spot could not be matched to the photo with confidence. The text may be cut off at the photo\u2019s edge."})
            return self._send(200, jpg, "image/jpeg", {"X-Oratrr-Guess": "1"} if guess else None)
        if self.path in ("/api/translate", "/api/download"):
            try:
                job = start_translation(data) if self.path == "/api/translate" else start_download(data)
            except SpeakError as e:
                return self._send(400, {"error": str(e), "code": e.code})
            except Exception as e:
                return self._send(500, {"error": "Unexpected problem: %s" % e})
            return self._send(200, {"job": job})
        if self.path in ("/api/translate-cancel", "/api/download-cancel"):
            jobs = TRANSLATE_JOBS if self.path == "/api/translate-cancel" else DOWNLOAD_JOBS
            job = jobs.get(str(data.get("job") or ""))
            if job:
                job["stop"] = True
            return self._send(200, {"ok": True})
        if self.path == "/api/preview":
            masked = [director.masked_text(director.parse(t, mask_names=True)[1])
                      for t in (data.get("sentences") or [])[:5000]]
            return self._send(200, {"masked": masked})
        if self.path == "/api/read":
            try:
                words = data.get("sentences") if isinstance(data.get("sentences"), list) else data.get("text")
                audio = read_aloud(words, data.get("privacy"), data.get("speaker"), bool(data.get("brain")),
                                   data.get("translate") or None, data.get("rate") or 1.0, data.get("announce"),
                                   data.get("session"), data.get("ahead") if isinstance(data.get("ahead"), list) else None,
                                   bool(data.get("waiting")))
            except SpeakError as e:
                return self._send(400, {"error": str(e), "code": e.code})
            except Exception as e:
                return self._send(500, {"error": "Unexpected problem: %s" % e})
            note = {"X-Orattrrr-Voice": getattr(_tl, "voice", "standard")}
            if note["X-Orattrrr-Voice"] == "resting":
                note["X-Orattrrr-Why"] = urllib.parse.quote(getattr(_tl, "why", "") or gemini_rest_info()[1])
            return self._send(200, audio, "audio/wav", note)
        if self.path == "/api/gemini-check":
            return self._send(200, {"lines": check_keys()})
        if self.path == "/api/key":
            key = (data.get("key") or "").strip()
            if len(key) < 20 or " " in key:
                return self._send(400, {"error": "That does not look like an API key."})
            if "." in key:                                  # a Gemini-only key: it serves the expressive narrator
                save_gemini_key(key)
                return self._send(200, {"ok": True, "gemini": True})
            save_key(key)
            return self._send(200, {"ok": True})
        if self.path == "/api/settings":
            return self._send(200, save_settings(data))
        if self.path == "/api/sample":
            try:
                audio = read_aloud("Namaste. This is how I sound when I read to you, clearly and without hurry.",
                                   "cloud", data.get("speaker"))
            except SpeakError as e:
                return self._send(400, {"error": str(e)})
            return self._send(200, audio, "audio/wav")
        if self.path == "/api/forget":
            clear_photos()
            clear_downloads()
            return self._send(200, {"ok": True})
        if self.path == "/api/quit":
            clear_downloads()
            self._send(200, {"ok": True})
            threading.Timer(0.3, lambda: os._exit(0)).start()
            return
        self._send(404, {"error": "Not found"})


def _load_file(self):
    """The uploaded file is written to a temporary folder on this Mac, read, then deleted."""
    n = int(self.headers.get("Content-Length") or 0)
    if n <= 0 or n > 60000000:
        return self._send(400, {"error": "The file is empty or larger than 60 MB."})
    name = os.path.basename(urllib.parse.unquote(self.headers.get("X-Filename") or "document"))
    folder = tempfile.mkdtemp(prefix="voice_reader_")
    try:
        path = os.path.join(folder, "upload" + os.path.splitext(name)[1].lower())
        with open(path, "wb") as f:
            remaining = n
            while remaining > 0:
                chunk = self.rfile.read(min(1 << 20, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        return self._send(200, keep_photo(path, with_sensitivity(extract.load_file(path, name))))
    except extract.LoadError as e:
        return self._send(400, {"error": str(e)})
    except Exception as e:
        return self._send(500, {"error": "Could not read this file: %s" % e})
    finally:
        shutil.rmtree(folder, ignore_errors=True)


Handler._load_file = _load_file


def main():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    if PORT == 4190:                                    # a second copy on another port leaves the first one's files
        clear_downloads()                               # anything left from last time (done after the port is ours)
    print("Oratrr: http://localhost:%d%s" % (PORT, "  (test mode)" if FAKE else ""))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
