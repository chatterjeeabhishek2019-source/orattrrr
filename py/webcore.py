# -*- coding: utf-8 -*-
"""Orator web: the Mac app's own server, running inside the browser (Pyodide, in a background worker).

The page calls fetch("/api/...") exactly as on the Mac. webapi.js passes each call to handle() here, which hands it to
the Mac's server.Handler. So the reading rules, pauses, long-sentence cutting, silent-clip checks, the clip cache and
the monthly character guard are the Mac's own code. Only what a browser cannot do is replaced, below.
"""
import array
import base64
import copy
import datetime
import hashlib
import importlib
import io
import json
import math
import os
import re
import shutil
import sys
import types
import wave
import zipfile
import email.message
import urllib.parse
import urllib.error as _urlerror
import urllib.request as _urlrequest
import xml.etree.ElementTree as ET

# A browser cannot start threads: the Mac code's thread pools run their work one item after another.
import concurrent.futures as _cf


class _SerialPool:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def map(self, fn, *its):
        return [fn(*args) for args in zip(*its)]

    def submit(self, fn, *a, **k):
        f = _cf.Future()
        try:
            f.set_result(fn(*a, **k))
        except Exception as e:  # noqa: BLE001
            f.set_exception(e)
        return f

    def shutdown(self, *a, **k):
        pass


_cf.ThreadPoolExecutor = _SerialPool
# The Mac reads each photo a second time in close-up tiles (extract.zoom_pass). Here that would send dozens of tiles
# to Google for every photo; Google reads small print well, so it is not done.
os.environ["ORATRR_NO_ZOOM"] = "1"

# The image libraries are large, so they are loaded only when a first photo is opened (photo_kit, below). Until then,
# stand-ins keep the Mac modules' imports working.
_rules = types.ModuleType("rules")
_rules.rules = lambda path: []
sys.modules["rules"] = _rules
_pil = types.ModuleType("PIL")
for _n in ("Image", "ImageFilter", "ImageOps"):
    setattr(_pil, _n, types.SimpleNamespace())
    sys.modules["PIL." + _n] = getattr(_pil, _n)
sys.modules["PIL"] = _pil
sys.modules["numpy"] = types.ModuleType("numpy")

import director  # noqa: E402
import vision    # noqa: E402
import arrange   # noqa: E402
import layout    # noqa: E402
import extract   # noqa: E402
import books     # noqa: E402
import brain     # noqa: E402
import server    # noqa: E402
import repair    # noqa: E402

# Names that the mending of glued words ("Weget" -> "We get") took apart, because the word list has no names: "Indians"
# was read as "In dians" (found with a real page, 16 Dec 2026).
_WHOLE = set("""indians andeans andover andreas andrias andries asas ascella ashas assamites asus ather atreides formica
hebrews hecate hehe hein hereford herefords hesiod incan incas ingram ingrams isander isis isoldes onan shean shekinah
shemite shemites sherani sheranis thea thebans theodore theodores theos tobias weis""".split())
_plain_is_word = repair._is_word
repair._is_word = lambda t: (t[:1].isupper() and t.lower() in _WHOLE) or _plain_is_word(t)

HERE = server.HERE
GEMINI_FILE = os.path.join(HERE, "gemini_key.txt")
GEMINI_FILE2 = server.GEMINI_FILE2         # 22 Dec 2026: the paid key, used for the voice only
SPENT_FILE = os.path.join(HERE, "gemini_day.json")
STATE_FILES = {"key": server.KEY_FILE, "settings": server.SETTINGS_FILE, "usage": server.USAGE_FILE,
               "pronunciations": director.PRON_FILE, "photoUse": os.path.join(HERE, "photo_use.json"),
               "gemini": GEMINI_FILE, "gemini2": GEMINI_FILE2, "geminiDay": SPENT_FILE}
CACHE_LIMIT = 160 * 1024 * 1024          # saved voice clips kept in this browser; the oldest go first
# 13 Dec 2026 (b): translations are kept in this browser too (with the clips, in its own storage), so a page made ready
# to play with no signal can still be shown and read in its language after the app was closed. Forget clears them.
brain.CACHE_FILE = os.path.join(server.CACHE_DIR, "brain_cache.json")
JINA = "https://r.jina.ai/"

# ------------------------------------------------------------------ what needs the Mac

server.DEFAULTS.update({"female": "Sulafat", "male": "Achird"})
server.learn_names = lambda doc: None              # the name finder is only for Masked mode, which the web app does not have
server.stt_available = lambda: False
server.warm_stt = lambda: None
brain.status = lambda: "not_installed"
brain.login_command = lambda: None

_mac_sensitivity = server.with_sensitivity


def with_sensitivity(doc):
    """The Mac's notes about a page, without the parts about Masked mode, the Mac's voice or the AI brain."""
    doc = books.finish_boxes(_mac_sensitivity(doc))     # boxes found by the photo and link readers (13 Dec 2026 d)
    notes = []
    for note in doc["notes"]:
        note = reword(note)
        if "typed in English letters" in note:
            note = note.split(" With the AI brain on,")[0] + " They are read as English for now, so they will sound wrong."
        note = re.sub(r" They are read only in Cloud mode, because .*$", "", note)
        notes.append(note)
    while _arranged:
        note = _arranged.pop(0)
        if note.startswith("Gemini sorted"):        # the rules' own "best guess" note no longer applies
            notes = [n for n in notes if not n.startswith("This looks like a page with several articles")]
        if note.startswith("Gemini ("):            # Gemini read the page: the notes about Google's own reading do not apply
            notes = [n for n in notes if not n.startswith(("This looks like a page with several articles",
                                                           "Most of the small print could not be read",
                                                           "About ")) and "photo reader" not in n
                     and "amount" not in n.lower()[:40]]
        notes.append(note)
    doc["notes"] = notes
    return doc


server.with_sensitivity = with_sensitivity


def reword(note):
    note = note.replace("Oratrr Lab", "Orator")
    note = note.replace("Read with on-Mac text recognition (English only)", "Read by Google's photo reader (English)")
    note = re.sub(r"(rupee signs?) that the first reading took for a digit", r"\1 that Google read as a star", note)
    return note.replace("read with on-Mac text recognition (English only)", "read by Google's photo reader (English)")


# ------------------------------------------------------------------ Google's voice, asked straight from the browser

TEST_VOICE = False                                 # only ever switched on for a page served from this computer
LOG = []                                           # test mode: what would have been sent


def _tone(text, most=12.0):
    """The stand-in voice for testing: a soft hum, about as long as the words would take. Nothing is sent anywhere."""
    n = int(server.RATE * min(most, max(0.5, 0.062 * len(re.sub(r"<[^>]+>", "", text)))))
    ramp = server.RATE // 20
    a = array.array("h", (int(2200 * math.sin(2 * math.pi * 196 * i / server.RATE) * min(1.0, i / ramp, (n - i) / ramp))
                          for i in range(n)))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(server.RATE)
        w.writeframes(a.tobytes())
    return {"audioContent": base64.b64encode(out.getvalue()).decode("ascii")}


# 31 Dec 2026: in the Mac app (build_mac.py switches this on) the key kept on the Mac is used first, through mac.py, which
# never shows it to the page. A key saved in the browser is the spare. On the web there is only the browser's key.
ON_MAC = False
_MAC_KEY = "the-key-kept-on-this-mac"              # stands for it where the engine only asks whether there is a key
_mac_saved = [False]


def mac_has_key():
    if ON_MAC and not _mac_saved[0]:
        _mac_saved[0] = '"saved": true' in _send("GET", "/mac/key", None, "", 5)[1]
    return _mac_saved[0]


def _send(method, url, body, key, timeout):
    """(status, reply); status 0 when offline, blocked or timed out. A background worker may wait for a reply."""
    from js import XMLHttpRequest
    try:
        x = XMLHttpRequest.new()
        x.open(method, url, False)
        x.timeout = int(timeout * 1000)
        if body is not None:
            x.setRequestHeader("Content-Type", "application/json; charset=utf-8")
        if key:
            x.setRequestHeader("X-Goog-Api-Key", key)
        x.send(body) if body is not None else x.send()
        return x.status, x.responseText
    except Exception:
        return 0, ""


def key_refused(status, text):
    """Google does not take this key (as against: busy, over a limit, or a request it cannot use)."""
    return status in (401, 403) or (status == 400 and "api key" in (text or "").lower())


def _google(kind, url, body, key, timeout):
    if mac_has_key():
        status, text = _send("POST", "/mac/google/" + kind, body, "", timeout + 10)
        if key in ("", _MAC_KEY) or not (key_refused(status, text) or status == 404):
            return status, text
    return _send("POST", url, body, key, timeout)


def own_words(text):
    """What mac.py itself says (its monthly stop, no connection), as against what Google says."""
    try:
        err = json.loads(text)["error"]
        return err["message"] if err.get("orator") else ""
    except (ValueError, KeyError, TypeError, AttributeError):
        return ""


def check_google_key(key):
    """"" when Google takes this key for the standard voice, or cannot be asked just now; else what is wrong with it. Asks
    for a list of voices, which is free."""
    if TEST_VOICE:
        return ""
    status, text = _send("GET", server.ENDPOINT.rsplit("/", 1)[0] + "/voices?languageCode=ta-IN", None, key, 15)
    if not key_refused(status, text):
        return ""
    try:
        return explain(status, json.loads(text)["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return "Google did not accept this key."


def gemini_takes(key):
    """(True, "") when Google takes this key for Gemini, or cannot be asked just now; (True, CREDIT_OUT) when it is a good key
    whose credit is spent; else (False, what Google said). One word is asked of a small model."""
    if TEST_VOICE:
        return True, ""
    status, text = 0, ""
    for model in ("gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-flash-latest"):
        status, text = server._gemini_post(server.GEMINI_ENDPOINT % model, json.dumps({"contents": [{"parts": [{"text": "Say yes."}]}]}).encode("utf-8"), key, 20)
        if status not in (404, 500, 503):
            break
    try:
        msg = json.loads(text)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        msg = ""
    if server._credit_out(status, msg):
        return True, server.CREDIT_OUT
    if status in (400, 401, 403):
        return False, "Google did not accept this key" + (": " + msg[:160] if msg else ".")
    return True, ""


def voice_news(pretend=None):
    """What Google's own list says about newer reading voices (server.newer_voices). Asking for the list is free, and is
    answered even when the credit is spent. None when it could not be had."""
    if TEST_VOICE:
        return server.newer_voices(pretend or [m for m, _ in server.GEMINI_KNOWN])
    names, page = [], ""
    for _ in range(5):
        status, text = _send("GET", "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000" + ("&pageToken=" + urllib.parse.quote(page) if page else ""), None, gemini_key(), 20)
        if status != 200:
            return None
        try:
            got = json.loads(text)
        except ValueError:
            return None
        names += [m.get("name", "") for m in got.get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
        page = got.get("nextPageToken") or ""
        if not page:
            break
    return server.newer_voices(names) if names else None


def explain(code, msg):
    """Google's refusals, with what to do about the common ones."""
    low = msg.lower()
    if "denied on the service" in low:
        return ("The key under “Your Google key” in Settings may not use Google's standard voice, so it is the wrong key for that box "
                "(it may be a Gemini key). Paste your Google Cloud key there instead.")
    if "api key not valid" in low:
        return "Google did not accept this key. Check it in Settings."
    if "referer" in low or "referrer" in low:
        return "This key is limited to other websites. In Google Cloud, add this page's address to the key's website list."
    if "billing" in low:
        return "Google says billing is not switched on for this key's project. Switch it on in Google Cloud, then try again."
    if "has not been used" in low or "is disabled" in low:
        return "The Cloud Text-to-Speech API is not switched on for this key's project. Switch it on in Google Cloud, wait a few minutes, then try again."
    if "are blocked" in low:
        return "This key is not allowed to use Google's voice. In the key's API restrictions, allow the Cloud Text-to-Speech API."
    if code == 429:
        return "Google's limit for this key was reached. Wait a few minutes and try again."
    return "Google said: %s" % msg[:240]


def _ask_google(body, key):
    """The same retries as the Mac. A background worker may wait for a reply, so the Mac's code needs no changes."""
    if TEST_VOICE:
        asked = json.loads(body.decode("utf-8"))
        LOG.append(asked)
        return _tone(asked["input"].get("text") or asked["input"].get("markup") or asked["input"].get("ssml") or "")
    for attempt in range(len(server.GOOGLE_WAITS) + 1):
        status, text = _google("voice", server.ENDPOINT, body.decode("utf-8"), key, 60)
        if status == 200:
            try:
                data = json.loads(text)
            except ValueError:
                data = {}
            if data.get("audioContent"):
                return data
            if attempt == len(server.GOOGLE_WAITS):
                raise server.SpeakError("Google sent no audio. Try again in a moment.")
        elif status:
            try:
                msg = json.loads(text)["error"]["message"]
            except Exception:
                msg = "HTTP %s" % status
            if status not in server.GOOGLE_PASSING or attempt == len(server.GOOGLE_WAITS):
                raise server.SpeakError(own_words(text) or explain(status, msg), "limit" if status == 409 else None)
        elif attempt == len(server.GOOGLE_WAITS):
            raise server.SpeakError("Could not reach Google. Check your internet connection.")
        server.time.sleep(server.GOOGLE_WAITS[attempt])


server._ask_google = _ask_google


def _gemini_voice_post(url, body, key, timeout):
    """The expressive narrator (Gemini's voice), asked from the browser. Everything else about it is the Mac's own:
    the order of models and keys (server.GEMINI_STEPS), each resting by itself, the checks on the reading, the saved clips and
    the standard voice when none can read. (status, text); status 0 when Gemini could not be reached or was too slow."""
    if TEST_VOICE:                                 # test mode: a higher hum than the standard voice's, nothing sent
        asked = json.loads(body.decode("utf-8"))
        if "inlineData" in asked["contents"][0]["parts"][0]:        # the listener writes down what was last read
            LOG.append({"geminiListen": url.split("/models/")[-1].split(":")[0]})
            long = len(asked["contents"][0]["parts"][0]["inlineData"]["data"]) * 0.75 / server.RATE      # seconds (12 kHz, 2 bytes)
            heard = min(_gemini_voice_post.said, key=lambda x: abs(x[0] - long))[1] if _gemini_voice_post.said else ""
            return 200, json.dumps({"candidates": [{"content": {"parts": [{"text": heard}]}}]})
        words = asked["contents"][0]["parts"][0]["text"].split("## TRANSCRIPT", 1)[-1]
        parts = [p.strip() for p in words.split("<long pause>")]
        LOG.append({"geminiVoice": url.split("/models/")[-1].split(":")[0], "second": bool(key) and key == server.gemini_key2()})
        a = array.array("h")
        for part in parts:                         # a hum for each paragraph, and a silence between them, as the real voice keeps
            hum = base64.b64decode(_tone(part, 60.0)["audioContent"])
            n = (len(hum) - 44) // 2
            _gemini_voice_post.said.append((n / server.RATE, part))
            if a:
                a.extend([0] * int(server.RATE * 0.9))
            a.extend(int(2200 * math.sin(2 * math.pi * 294 * i / server.RATE) * min(1.0, i / 1200, (n - i) / 1200)) for i in range(n))
        if len(parts) > 1:
            _gemini_voice_post.said.append((len(a) / server.RATE, " ".join(parts)))
        del _gemini_voice_post.said[:-200]
        LOG[-1]["paragraphs"] = len(parts)
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(server.RATE)
            w.writeframes(a.tobytes())
        return 200, json.dumps({"candidates": [{"content": {"parts": [{"inlineData": {
            "mimeType": "audio/wav", "data": base64.b64encode(out.getvalue()).decode("ascii")}}]}}]})
    from js import XMLHttpRequest
    try:
        x = XMLHttpRequest.new()
        x.open("POST", url, False)
        x.timeout = int(timeout * 1000)
        x.setRequestHeader("Content-Type", "application/json; charset=utf-8")
        x.setRequestHeader("x-goog-api-key", key)
        x.send(body.decode("utf-8"))
        return x.status, x.responseText
    except Exception as e:                         # offline, blocked or timed out
        return 0, str(e)


_gemini_voice_post.said = []                       # (seconds, words): what the stand-in read, for the stand-in listener


# 29 Dec 2026: the voice is asked by the worker, not from inside the engine. A reading of two minutes can take Google most of
# a minute, and while the engine waited for it nothing else in the app moved. Now the engine stops (VoicePending) with what
# is to be asked, the worker asks (two readings side by side), and the same call is made again and finds the answer. All
# answers a call has had are kept until it is done, in the order it asked, so each pass takes the same path.
class VoicePending(BaseException):
    def __init__(self, want):
        BaseException.__init__(self, "waiting for the voice")
        self.want = want


_calls = {}                                        # id of a call -> {"got": {tag: answer}, "used": set()}
_call = [None, None]                               # the call being answered now, and how often each question was put


def _voice_question(what, make):
    """The answer to a question put before in this call, else stop and have the worker put it. -> (answer, first time)"""
    mine, seen = _calls[_call[0]], _call[1]
    seen[what] = seen.get(what, 0) + 1
    tag = "%s/%d" % (what, seen[what])
    if tag not in mine["got"]:
        raise VoicePending(dict(make(), tag=tag))
    first = tag not in mine["used"]
    mine["used"].add(tag)
    return mine["got"][tag], first


_first_time = [True]                               # the answer just used is new: only then is it counted in the usage


def _voice_from_worker(url, body, key, timeout):
    if _call[0] is None:                           # a sound file, a sample: asked from here, as before
        _first_time[0] = True
        return _gemini_voice_post(url, body, key, timeout)
    what = hashlib.sha1(url.encode("utf-8") + key.encode("utf-8") + body).hexdigest()
    got, _first_time[0] = _voice_question(what, lambda: {"url": url, "key": key, "body": body.decode("utf-8"), "timeout": timeout})
    return got


def _wait_in_worker(secs):
    if _call[0] is None:
        return server.time.sleep(secs)
    _voice_question("wait", lambda: {"wait": secs})


def _idle_in_worker():
    if _call[0] is None:
        return server.time.sleep(0.4)
    raise VoicePending({"wait": 0.4, "idle": True, "tag": ""})


def voice_answer(call, tag, status, text):
    """What the worker got (or that it has waited): kept for the call, which is now made again."""
    if tag and call in _calls:
        _calls[call]["got"][tag] = (int(status), text or "")


def voice_done(call):
    _calls.pop(call, None)


def test_voice(url, body):                         # test mode: a stand-in for Google's answer
    return json.dumps(_gemini_voice_post(url, body.encode("utf-8"), "", 0))


server._gemini_post = _voice_from_worker
server._gemini_wait, server._gemini_idle = _wait_in_worker, _idle_in_worker
_count_gemini, _count_paid = server._count_gemini, server._count_paid
server._count_gemini = lambda *a, **k: _count_gemini(*a, **k) if _first_time[0] else None
server._count_paid = lambda *a, **k: _count_paid(*a, **k) if _first_time[0] else None
server.gemini_key = lambda: gemini_key() or ("test-voice-needs-no-key" if TEST_VOICE else "")
_mac_read_key = server.read_key
server.read_key = lambda: _mac_read_key() or ("test-voice-needs-no-key" if TEST_VOICE else _MAC_KEY if mac_has_key() else "")

# ------------------------------------------------------------------ web pages (a browser may not fetch another site itself)
# A reader service fetches the page and hands back its own HTML. The Mac's loader then runs on it unchanged, so a page is
# cleaned exactly as on the Mac (menus, banners, tables and footnote marks left out).


class _Fetched(io.BytesIO):
    headers = {"Content-Type": "text/html; charset=utf-8"}


def _fetch_through_reader(request, timeout=45):
    url = request.full_url
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if "." not in host or host.endswith((".local", ".localhost")) or re.match(r"^(10|127|192\.168|169\.254)\.", host):
        raise extract.LoadError("That is not a public web page.")
    from js import XMLHttpRequest
    x = XMLHttpRequest.new()
    x.open("GET", JINA + url, False)
    x.timeout = 60000
    x.setRequestHeader("X-Return-Format", "html")
    x.send()
    if x.status != 200:
        raise _urlerror.HTTPError(url, x.status, "refused", None, None)
    page = re.sub(r"(?is)<svg\b.*?</svg>", "", x.responseText)      # drawings carry their own <title>s, which are not the page's
    return _Fetched(page.encode("utf-8")[:6000000])


extract.urllib = types.SimpleNamespace(error=_urlerror, request=types.SimpleNamespace(Request=_urlrequest.Request, urlopen=_fetch_through_reader))


# ------------------------------------------------------------------ a web article without its pictures' captions (13 Dec 2026)
# The Mac's link reader leaves out <figure> and <figcaption>, but most news sites put a picture's caption and credit in
# an ordinary <div class="caption"> or <p class="image-credit">, and their "Also read" boxes, related links and share
# bars in classed <div>s too, so all of these were read aloud. It also dropped every short line without a full stop,
# which threw away the subheadings. This reader skips an element by what its class, id or role says it is, skips lists
# and paragraphs that are mostly links, keeps the subheadings (h2-h4), and keeps to the article's body when the page
# marks one (itemprop="articleBody", class "article-body", "story-content"...).
from html.parser import HTMLParser as _HTMLParser

_SKIP_TAGS = {"script", "style", "nav", "header", "footer", "aside", "form", "noscript", "svg", "button", "figure",
              "figcaption", "picture", "video", "audio", "iframe", "select", "template", "table", "sup", "dialog", "menu"}
_SKIP_PARTS = {"caption", "captions", "figcaption", "credit", "credits", "photo", "photos", "image", "images", "img", "picture",
               "figure", "gallery", "slideshow", "carousel", "video", "embed", "related", "recommended", "recommendation",
               "recommendations", "promo", "newsletter", "subscribe", "subscription", "signup", "share", "sharing", "social",
               "advert", "advertisement", "ad", "ads", "adslot", "sponsored", "sponsor", "outbrain", "taboola", "comments",
               "comment", "breadcrumb", "breadcrumbs", "trending", "popular", "sidebar", "widget", "cookie", "consent",
               "paywall", "disclaimer", "alsoread", "readmore", "readalso", "tags", "toolbar", "byline-image", "author-bio",
               "authorbio", "bio", "references", "reflist", "footnotes", "citation", "mw-references-wrap", "navbox", "sr-only", "visually-hidden", "screen-reader-text", "print-only", "nav", "menu"}
_BODY_PARTS = {"articlebody", "article-body", "articlecontent", "article-content", "story-body", "storybody", "story-content",
               "storycontent", "entry-content", "post-content", "post-body", "content-body", "article__body", "article-text",
               "story-details", "story_details", "full-details", "artText", "arttext"}
_BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "li", "blockquote", "dd"}
# Boxes that go with the article (13 Dec 2026 d): a fact box, highlights, a data panel. Read after the article, announced.
# Pull quotes (the article's own words again, set big) are left out.
_BOX_PARTS = {"factbox", "fact-box", "facts", "factfile", "fact-file", "keyfacts", "key-facts", "quickfacts", "quick-facts",
              "infobox", "info-box", "highlights", "story-highlights", "keypoints", "key-points", "takeaways", "key-takeaways",
              "tldr", "explainer", "inset", "boxout", "callout", "databox", "data-box", "at-a-glance", "ataglance",
              "glance", "summary-box", "storybox", "story-box", "sidebox", "side-box", "textbox", "text-box"}
_PULL_PARTS = {"pullquote", "pull-quote", "pullout", "pull-out", "pulled-quote", "pq"}
_VOID_TAGS = {"br", "img", "hr", "input", "meta", "link", "source", "wbr", "area", "base", "col", "embed", "param", "track"}
_JUNK_HEAD = re.compile(r"^(related|more (from|on|stories|news)|read (more|also|next)|also read|recommended|trending|popular|"
                        r"share|comments?|follow us|newsletter|subscribe|advertisement|you may also like|top stories|latest( news)?|"
                        r"most (read|popular)|watch|listen|in pictures|photos?|videos?|tags?|topics?)\b", re.I)
_END_HEAD = re.compile(r"^(references|notes( and references)?|footnotes|see also|external links|further reading|bibliography|"
                       r"sources|citations|works cited)$", re.I)        # the article is over: back matter follows
_JUNK_LINE = re.compile(r"^\W*(also read|read also|read more|read:|also see|see also|advertisement|subscribe|click here|"
                        r"follow us|sign up|download the app|watch:|listen:|story continues below|continue reading)", re.I)
_CREDIT_LINE = re.compile(r"^\W*(photo|image|picture|pic|file photo|representational( image)?|credit|courtesy|illustration)s?\b"
                          r"[^.]{0,80}([:|/]|\bby\b|\(|$)|\((photo|image|pic|credit)s?\s*:[^)]*\)\s*$|\b(getty images|reuters photo|"
                          r"pti photo|ani photo|afp photo|ians photo|shutterstock)\W*$", re.I)


def _class_parts(value):
    """The words of an element's class or id ("image-caption", "relatedStories" -> image, caption, related, stories).
    A long token of many words ("vector-feature-main-menu-pinned-disabled") is a setting of the page, not what the
    element is, so it counts only as a whole."""
    parts = set()
    for token in re.split(r"\s+", value or ""):
        token = token.strip()
        if not token:
            continue
        parts.add(token.lower())
        bits = [b for b in re.split(r"[-_:]+|(?<=[a-z])(?=[A-Z])", token) if b]
        if len(bits) <= 3:
            parts.update(b.lower() for b in bits)
    return parts


class _WebArticle(_HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []                            # (tag, skips, article, body) for each open element
        self.skip = self.article = self.body = 0
        self.cur, self.links, self.kind = None, 0, "p"
        self.blocks = []                           # {"t", "kind", "article", "body", "links"}
        self.title, self.in_title, self.in_a, self.meta_title = "", False, 0, ""
        self.box = self.boxes = 0                  # the box being read (1, 2, ...), 0 outside one

    def handle_starttag(self, tag, attrs):
        a = dict((k, v or "") for k, v in attrs)
        if tag == "meta" and a.get("property") in ("og:title", "twitter:title") and not self.meta_title:
            self.meta_title = a.get("content", "")
        if tag in _VOID_TAGS:
            if tag == "br" and self.cur is not None:
                self.cur.append(" ")
            return
        if tag == "title":
            self.in_title = True
        parts = _class_parts(a.get("class")) | _class_parts(a.get("id"))
        role = a.get("role", "").lower()
        page = tag in ("html", "body", "main", "article")
        own_head = tag == "header" and self.article > 0          # an article's own header: its headline and standfirst
        skips = ((tag in _SKIP_TAGS and not own_head) or (bool(parts & _SKIP_PARTS) and not page) or role in ("navigation", "complementary", "banner", "contentinfo", "dialog")
                 or a.get("aria-hidden") == "true" or "hidden" in a or a.get("itemprop") in ("caption", "associatedMedia", "image"))
        inside = self.article > 0 or self.body > 0
        boxy = inside and bool(parts & _BOX_PARTS) and not (parts & (_SKIP_PARTS - {"sidebar", "widget", "aside"}))
        if boxy and not self.skip:
            skips = False                          # an aside in the article that is a box: kept, apart
        if parts & _PULL_PARTS or ({"pull", "quote"} <= parts):
            skips = True
        art = tag in ("article", "main") or role == "main"
        body = a.get("itemprop") == "articleBody" or bool(parts & {p.lower() for p in _BODY_PARTS})
        if boxy and not self.skip and not self.box:
            self._flush()
            self.boxes += 1
            self.box = self.boxes
        else:
            boxy = False
        if tag in _BLOCK_TAGS and not self.skip and not skips:
            self._flush()
            self.cur, self.links, self.kind = [], 0, ("h" if tag in ("h2", "h3", "h4", "h5") else "h1" if tag == "h1" else "p")
        if tag == "a":
            self.in_a += 1
        self.stack.append((tag, skips, art, body, boxy))
        self.skip += skips
        self.article += art
        self.body += body

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in _VOID_TAGS or not any(e[0] == tag for e in self.stack):
            return
        while self.stack:
            t, skips, art, body, boxy = self.stack.pop()
            if (t in _BLOCK_TAGS or boxy) and not self.skip:
                self._flush()
            if boxy:
                self.box = 0
            self.skip -= skips
            self.article -= art
            self.body -= body
            if t == "a":
                self.in_a = max(0, self.in_a - 1)
            if t == tag:
                break

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif self.cur is not None and not self.skip:
            self.cur.append(data)
            if self.in_a:
                self.links += len(data.strip())

    def _flush(self):
        if self.cur is not None:
            text = re.sub(r"\s+", " ", "".join(self.cur)).strip()
            if text:
                self.blocks.append({"t": text, "kind": self.kind, "article": self.article > 0, "body": self.body > 0 or bool(self.box),
                                    "links": self.links / max(1, len(text)), "box": self.box})
        self.cur = None


def web_article(html, url=""):
    """(title, paragraphs) of the article in a page's HTML."""
    parser = _WebArticle()
    parser.feed(html)
    parser._flush()
    blocks = parser.blocks
    for scope in ("body", "article"):              # the narrowest part of the page that holds the article
        inside = [b for b in blocks if b[scope] or (scope == "body" and b["kind"] == "h1")]
        if sum(len(b["t"]) for b in inside if b["kind"] == "p") > 500:
            blocks = inside
            break
    h1 = next((b["t"] for b in blocks if b["kind"] == "h1"), "")
    title = re.sub(r"\s+", " ", h1 or parser.meta_title or parser.title).strip()
    if not h1:                                     # "Headline | The Site" -> "Headline"
        title = re.sub(r"\s+[|–—-]\s+[^|–—-]{2,40}$", "", title)
    out, boxes = [], {}
    for n, b in enumerate(blocks):
        t = b["t"]
        if b.get("box"):                           # a box: kept for after the article (13 Dec 2026 d)
            if not (b["links"] > 0.6 and len(t) < 300) and not _JUNK_LINE.match(t):
                boxes.setdefault(b["box"], []).append(b)
            continue
        if b["links"] > 0.6 and len(t) < 300:      # a related link, a list of links
            continue
        if _JUNK_LINE.match(t) or (len(t) < 160 and _CREDIT_LINE.search(t)):
            continue
        if b["kind"] in ("h", "h1"):
            if _END_HEAD.match(t.strip(" :")):
                break
            if b["kind"] == "h1" and (not out or _same(t, title)):
                continue                           # the headline is the document's title, not read twice
            if len(t) > 160 or _JUNK_HEAD.match(t):
                continue
            later = [x for x in blocks[n + 1:n + 4] if x["kind"] == "p" and (len(x["t"]) > 60 or re.search(r"[.!?।:]$", x["t"]))]
            if later:                              # a subheading is kept only when text follows it
                out.append(t.rstrip(":"))
            continue
        if len(t) > 60 or re.search(r"[.!?।:\"”’)]$", t):
            out.append(t)
    while out and len(out[-1]) < 70 and not re.search(r"[.!?।]$", out[-1]):
        out.pop()                                  # a heading left at the end with nothing under it
    story = " ".join(out)
    for group in boxes.values():
        own = group[0]["t"] if len(group) > 1 and (group[0]["kind"] in ("h", "h1") or (len(group[0]["t"]) <= 60
                                                     and not re.search(r"[.!?।]$", group[0]["t"]))) else ""
        texts = [b["t"] for b in (group[1:] if own else group)]
        if not texts or sum(len(t) for t in texts) < 40 or books._repeats(" ".join(texts), story) > 0.8:
            continue                               # empty, or the article's own words again
        kind = books.box_kind(own, texts)
        out.append(BoxHead(books.box_heading(kind, own.rstrip(":"), texts)))
        out.extend(texts)
    return title or url, out


class BoxHead(str):
    """The spoken heading before a box (a heading paragraph of its own)."""


def _same(a, b):
    n = lambda t: re.sub(r"\W+", "", t).lower()   # noqa: E731
    return bool(n(a)) and n(a) == n(b)


def _load_url(url):
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    try:
        page = _fetch_through_reader(_urlrequest.Request(url)).read().decode("utf-8", "replace")
    except _urlerror.HTTPError as e:
        raise extract.LoadError("The website refused the request (error %s). Copy the text and paste it instead." % e.code)
    except extract.LoadError:
        raise
    except Exception:
        raise extract.LoadError("The page could not be reached. Check the link, or paste the text instead.")
    title, texts = web_article(page, url)
    if sum(len(t) for t in texts) < 200:
        return _mac_load_url(url)                 # the Mac's reader, as before
    return extract.build(title, "web", [(1, False, t, None, True) if isinstance(t, BoxHead) else (1, False, t) for t in texts])


_mac_load_url = extract.load_url
extract.load_url = _load_url

# ------------------------------------------------------------------ photographed pages
# Google Cloud Vision stands where macOS's text reader stands on the Mac; vision.py gives its results the same shape, so
# the Mac's own layout, hold-back and "See the photo" code run on them.

PHOTOS = os.path.join(HERE, "photos")              # kept in this browser: the pages, their lines and Google's replies
server.PHOTO_DIR = os.path.join(PHOTOS, "kept")
REPLIES = os.path.join(PHOTOS, "replies")
LINES = os.path.join(PHOTOS, "lines")
USE_FILE = os.path.join(HERE, "photo_use.json")
PHOTO_LIMIT = 900                                  # Google lists the first 1,000 pages a month as free
VISION_URL = "https://vision.googleapis.com/v1/images:annotate"
_turned = []                                       # what was done to the photo just read


def photo_kit():
    """Swap the stand-ins for the real image libraries, once the worker has loaded them."""
    if getattr(sys.modules.get("PIL"), "__version__", None):
        return
    for name in [m for m in list(sys.modules) if m in ("PIL", "numpy", "rules") or m.startswith("PIL.")]:
        del sys.modules[name]
    importlib.invalidate_caches()
    real = importlib.import_module("rules")
    extract.rules = real
    extract.layout.ruling = real
    from PIL import Image, ImageOps
    server.review.Image, server.review.ImageOps = Image, ImageOps


def photo_use():
    month = datetime.date.today().strftime("%Y-%m")
    try:
        with open(USE_FILE, encoding="utf-8") as f:
            use = json.load(f)
    except (OSError, ValueError):
        use = {}
    return use if use.get("month") == month else {"month": month, "count": 0}


def explain_photo(code, msg):
    low = msg.lower()
    if "api key not valid" in low:
        return "Google did not accept this key. Check it in Settings."
    if "referer" in low or "referrer" in low:
        return "This key is limited to other websites. In Google Cloud, add this page's address to the key's website list."
    if "billing" in low:
        return "Google says billing is not switched on for this key's project. Photos need it. Switch it on in Google Cloud, then try again."
    if code == 403:
        return ("This key may not read photos yet. In Google Cloud, switch on the Cloud Vision API for the key's project, "
                "and if the key is limited to certain APIs, add Cloud Vision to them. Then wait a few minutes.")
    if code == 429:
        return "Google's limit for this key was reached. Wait a few minutes and try again."
    return "Google could not read this photo: %s" % msg[:240]


def _test_file(name):
    """Test mode only: a file kept beside the page (web/site/_test/), or None."""
    from js import XMLHttpRequest
    x = XMLHttpRequest.new()
    x.open("GET", "_test/" + name, False)
    x.send()
    return json.loads(x.responseText) if x.status == 200 else None


def _nearest(index, jpeg):
    """The entry of a stand-in index kept for this picture (matched by its fingerprint), or None."""
    fp = vision.fingerprint(jpeg)
    best = min(((vision.fingerprint_distance(fp, e["fp"]), e) for e in index), key=lambda t: t[0], default=(None, None))
    return best[1] if best[0] is not None and best[0] < 6 else None


def _stand_in_reply(jpeg):
    """Test mode only (a page served from this computer): a reply kept beside the page, instead of asking Google. With
    several photos (a whole page and its close-ups) each picture has its own, found by its fingerprint."""
    index = _test_file("index.json")
    if index:
        e = _nearest(index, jpeg)
        if e is None:
            LOG.append({"photo": "no stand-in"})
            raise extract.LoadError("Test mode has no stand-in reply for this picture.")
        LOG.append({"photo": e["file"]})
        return _test_file(e["file"])
    reply = _test_file("vision.json")
    if reply is None:
        raise extract.LoadError("Test mode has no stand-in reply for this photo.")
    LOG.append({"photo": True})
    return reply


def _ask_vision(jpeg):
    """One picture to Google, once: the same picture asked again is answered from what was kept."""
    if TEST_VOICE:
        return _stand_in_reply(jpeg)
    kept = os.path.join(REPLIES, hashlib.sha1(jpeg).hexdigest() + ".json")
    try:
        with open(kept, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        pass
    key = server.read_key()
    if not key:
        raise extract.LoadError("Add your Google key first. It is in Settings.")
    use = photo_use()
    if use["count"] >= PHOTO_LIMIT:
        raise extract.LoadError("This browser has sent %d photos to Google this month, its limit. It resets next month." % PHOTO_LIMIT)
    status, text = _google("photo", VISION_URL, json.dumps(vision.request_body(base64.b64encode(jpeg).decode("ascii"))), key, 120)
    if not status or own_words(text):
        raise extract.LoadError("Could not reach Google. Check your internet connection.")
    try:
        data = json.loads(text)
    except ValueError:
        data = {}
    if status != 200:
        raise extract.LoadError(explain_photo(status, (data.get("error") or {}).get("message") or "HTTP %s" % status))
    reply = (data.get("responses") or [{}])[0]
    if reply.get("error"):
        raise extract.LoadError(explain_photo(reply["error"].get("code") or 0, reply["error"].get("message") or "no reason given"))
    use["count"] += 1
    with open(USE_FILE, "w", encoding="utf-8") as f:
        json.dump(use, f)
    os.makedirs(REPLIES, exist_ok=True)
    with open(kept, "w", encoding="utf-8") as f:
        json.dump({"fullTextAnnotation": reply.get("fullTextAnnotation") or {}}, f)
    return reply


def _read_photo(path):
    pages, what = vision.read(path, _ask_vision)
    if not pages[0]["lines"]:
        raise extract.LoadError("No print could be read in this photo. Take it closer, in good light, with the page flat.")
    _turned.append(what)
    _read_photo.lines = pages[0]["lines"]
    _photo_jpeg.clear()
    _page_photo.clear()
    if gemini_key() or TEST_VOICE:
        from PIL import Image
        jpeg = arrange.photo_for_gemini(Image.open(path))
        for l in pages[0]["lines"]:
            _photo_jpeg[id(l)] = jpeg
        if not _in_set[0]:                         # vision.read has saved the photo upright, full size: Gemini reads that
            _page_photo.append((path, pages[0]["lines"]))
    return pages


extract._ocr = _read_photo
# A closer look at parts of a photo (pageplan.py: a line no close-up read cleanly, a price): the parts are cut out,
# stacked on one sheet and sent to Google as one picture (vision.read_regions).
# As on the Mac, a closer look that fails (offline, the month's photo limit reached) finds nothing: the page is still read
# as a whole page with close-ups, never handed back to the old joining of photos.


def _read_regions(path, regions):
    try:
        return vision.read_regions(path, regions, _ask_vision)
    except Exception:
        return [[] for _ in regions]


extract.read_regions = _read_regions
import pageplan  # noqa: E402
pageplan.GOOGLE_READER = True                      # how Google reads the rupee sign (pageplan._decide)

# ------------------------------------------------------------------ Gemini sorts a photographed page (arrange.py)
_arranged = []                                     # notes for the page being loaded: how it was sorted, what was held


def gemini_key():
    try:
        with open(GEMINI_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def explain_gemini(code, msg):
    low = (msg or "").lower()
    if server._credit_out(code, msg):
        return "The credit on your Gemini key has run out, so Google refuses it. Add credit in Google AI Studio, under Billing."
    if server.wrong_box(gemini_key(), code, msg):
        return "The key saved for Gemini " + server.WRONG_BOX
    if code in (400, 401, 403) and ("api key" in low or "permission" in low or "not valid" in low):
        return "Gemini did not accept your Gemini key (Settings)."
    if code == 429:
        return "Gemini's limit for your key was reached; try again in a minute."
    return "Gemini said: %s" % (msg or "HTTP %s" % code)[:200]


_spent = {}                                        # model -> time its free quota ran out: skipped for a while
# 22 Dec 2026: a model whose free allowance for the DAY is used up is left alone until Google's day begins again (about
# 1:30 pm in India), and that is kept with the settings, so opening the app again does not ask it (8 seconds each time).
_spent_file = [None]


def _load_spent():
    if _spent_file[0] is None:
        _spent_file[0] = {}
        try:
            with open(SPENT_FILE, encoding="utf-8") as f:
                _spent_file[0] = {str(k): float(v) for k, v in json.load(f).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        for m, until in _spent_file[0].items():
            if until > server.time.time():
                _spent[m] = until - 900                # arrange.model_order leaves a model out for 900 s after this


def _day_spent(model):
    _load_spent()
    until = server.time.time() + server._until_pacific_midnight()
    _spent[model] = until - 900
    _spent_file[0][model] = until
    try:
        with open(SPENT_FILE, "w", encoding="utf-8") as f:
            json.dump(_spent_file[0], f)
    except OSError:
        pass


def _forget_spent():                               # another key: another allowance
    _spent.clear()
    _spent_file[0] = {}
    try:
        os.remove(SPENT_FILE)
    except OSError:
        pass


def _order(models):
    _load_spent()
    return arrange.model_order(models, _spent, server.time.time())

# 20 Dec 2026: a PDF's pages checked against its text (webproof.js). Quick, careful readers first; the worker moves a
# request on to the next model whenever one is slow or busy, and the first good answer wins.
CHECKERS = ("gemini-3.8-flash", "gemini-3.5-flash", "gemini-4-hydrogen", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-flash-latest")


def page_check_models():
    return json.dumps(_order(CHECKERS))


def note_spent(spent_json):
    for x in json.loads(spent_json or "[]"):
        _day_spent(x)


def _post_gemini(data, timeout=60000, models=None):
    """(status, text) of the first model that answers. A model whose free quota is used up (429), that is busy (503),
    retired (404) or too slow is passed over for the next; one that ran out of quota is skipped for 15 minutes."""
    from js import XMLHttpRequest
    order = _order(models or arrange.MODELS)
    status, text = 0, ""
    for model in order:
        try:
            x = XMLHttpRequest.new()
            x.open("POST", arrange.ENDPOINT % model, False)
            x.timeout = timeout
            x.setRequestHeader("Content-Type", "application/json; charset=utf-8")
            x.setRequestHeader("x-goog-api-key", gemini_key())
            x.send(data)
            status, text = x.status, x.responseText
        except Exception:                          # offline, blocked or timed out
            status = 0
        if status == 429:
            _spent[model] = server.time.time()
        if status == 200 or status not in (0, 404, 429, 500, 502, 503, 504):     # 502/504: busy too (20 Dec 2026)
            break
    _post_gemini.model = model
    return status, text


def _ask_gemini(body):
    if TEST_VOICE:
        from js import XMLHttpRequest
        x = XMLHttpRequest.new()
        x.open("GET", "_test/gemini.json", False)
        x.send()
        if x.status != 200:
            raise arrange.ArrangeError("test mode has no stand-in Gemini reply")
        LOG.append({"gemini": True})
        return json.loads(x.responseText)
    kept = os.path.join(REPLIES, "gemini-" + hashlib.sha1(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest() + ".json")
    try:
        with open(kept, encoding="utf-8") as f:       # the same page asked again: Gemini's answer was kept
            return json.load(f)
    except (OSError, ValueError):
        pass
    status, text = _post_gemini(json.dumps(body, ensure_ascii=False), 90000)
    if status != 200:
        if not status:
            raise arrange.ArrangeError("Gemini could not be reached")
        try:
            msg = json.loads(text)["error"]["message"]
        except Exception:
            msg = ""
        raise arrange.ArrangeError(explain_gemini(status, msg))
    reply = json.loads(text)
    os.makedirs(REPLIES, exist_ok=True)
    with open(kept, "w", encoding="utf-8") as f:
        json.dump(reply, f, ensure_ascii=False)
    return reply


_mac_split = layout.split


class ReadPending(BaseException):
    """Not an error (20 Dec 2026, c). A photo needs Gemini's reading of the whole page, and the worker can ask for it
    with its model-switching asker (worker.js readPage: busy or slow models passed over, several tried side by side,
    a model asked again once its busy spell has passed). The request is handed back to the worker, which asks, keeps
    the answer (keep_reading) and sends the same call again; that time the reading is found here. A BaseException, so
    the Mac code's `except Exception` lets it through to handle()."""
    def __init__(self, request):
        BaseException.__init__(self)
        self.request = request


_defer_reads = [False, False]                      # [the worker can ask for readings, this call may hand one back]
_read_failed = {}                                  # reading's key -> why the worker got no reading (not asked twice)
_test_read_done = set()                            # test mode: readings the worker has pretended to ask for


def allow_defer(on=True):
    """worker.js turns this on: photo readings are then asked by the worker, not here."""
    _defer_reads[0] = bool(on)


def keep_reading(key, status, text, model, spent="[]"):
    """What the worker's asker got for a reading handed back (ReadPending): kept, so the call sent again finds it."""
    note_spent(spent)
    if TEST_VOICE:
        _test_read_done.add(key)
        return
    reply = None
    if status == 200:
        try:
            reply = json.loads(text)
        except ValueError:
            reply = None
    if reply is not None:
        os.makedirs(REPLIES, exist_ok=True)
        with open(os.path.join(REPLIES, "gemini-read-" + key + ".json"), "w", encoding="utf-8") as f:
            json.dump({"reply": reply, "model": model}, f, ensure_ascii=False)
        return
    try:
        msg = json.loads(text)["error"]["message"]
    except Exception:
        msg = ""
    if status and status != 200:
        _read_failed[key] = explain_gemini(status, msg)
    else:
        _read_failed[key] = "every Gemini model was busy or too slow" if gemini_key() else "there is no Gemini key"


def _ask_gemini_read(body):
    """Gemini reads a whole page: the strongest reader first (arrange.READERS), answered once per photo (kept)."""
    key = hashlib.sha1(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()
    if TEST_VOICE:
        if _defer_reads[0] and _defer_reads[1] and key not in _test_read_done:
            LOG.append({"gemini_read_handed": True})
            raise ReadPending(json.dumps({"key": key, "body": "", "models": ["test"]}))
        _test_read_done.discard(key)
        reply = _test_file("gemini_read.json")
        if reply is None:
            raise arrange.ArrangeError("test mode has no stand-in reading")
        LOG.append({"gemini_read": True})
        return reply, "test"
    kept = os.path.join(REPLIES, "gemini-read-" + key + ".json")
    try:
        with open(kept, encoding="utf-8") as f:
            got = json.load(f)
            return got["reply"], got["model"]
    except (OSError, ValueError, KeyError):
        pass
    if key in _read_failed:                        # the worker asked every model and got no reading
        raise arrange.ArrangeError(_read_failed.pop(key))
    if _defer_reads[0] and _defer_reads[1]:
        raise ReadPending(json.dumps({"key": key, "body": json.dumps(body, ensure_ascii=False), "limit": arrange.READ_LIMIT,
                                      "hedge": arrange.READ_HEDGE,
                                      "models": _order(arrange.READERS)}, ensure_ascii=False))
    status, text = _post_gemini(json.dumps(body, ensure_ascii=False), arrange.READ_TIMEOUT, models=arrange.READERS)
    if status != 200:
        if not status:
            raise arrange.ArrangeError("Gemini could not be reached, or took too long")
        try:
            msg = json.loads(text)["error"]["message"]
        except Exception:
            msg = ""
        raise arrange.ArrangeError(explain_gemini(status, msg))
    reply = json.loads(text)
    model = _post_gemini.model
    os.makedirs(REPLIES, exist_ok=True)
    with open(kept, "w", encoding="utf-8") as f:
        json.dump({"reply": reply, "model": model}, f, ensure_ascii=False)
    return reply, model


def _gemini_reads(lines):
    """layout.split's shape from Gemini's own reading of the page just photographed, or None (then Google's lines are
    arranged as before). A note says which model read the page and what Google's check did."""
    if not _page_photo or _in_set[0] or _rules_only[0] or not (gemini_key() or TEST_VOICE):
        return None
    path, google_lines = _page_photo.pop()
    try:
        from PIL import Image
        reply, model = _ask_gemini_read(arrange.read_request(arrange.page_parts(Image.open(path))))
        found = arrange.read_split(arrange.parse_reading(reply), google_lines)
    except arrange.ArrangeError as e:
        _arranged.append("Gemini could not read this page itself (%s), so Google's reading was used." % str(e).rstrip("."))
        return None
    c = found.pop("checked")
    note = "Gemini (%s) read this page; Google's reading checked it." % _MODEL_NAMES.get(model, model)
    if c["confirmed"] + c["held"]:
        note += " Amounts: %d confirmed" % c["confirmed"]
        note += (", %d held back as \"amount unclear\" because Google read different digits." % c["held"]) if c["held"] else "."
    if c["cut"]:
        note += " %d paragraph%s run%s off the edge of the photo." % (c["cut"], "" if c["cut"] == 1 else "s", "s" if c["cut"] == 1 else "")
    if c["doubts"]:
        shown = c["doubts"][:6]
        note += (" Google did not see %s Gemini read; check %s against the page: %s%s." % (
            "this word" if len(c["doubts"]) == 1 else "these %d words" % len(c["doubts"]),
            "it" if len(c["doubts"]) == 1 else "them",
            "; ".join("\u201c%s\u201d (%s)" % (w, ctx) for w, ctx in shown),
            "" if len(c["doubts"]) <= 6 else "; and %d more" % (len(c["doubts"]) - 6)))
    _arranged.append(note)
    return found


_MODEL_NAMES = {"gemini-4-hydrogen": "4 Hydrogen", "gemini-3.7-flash": "3.7 Flash", "gemini-3.6-flash": "3.6 Flash", "gemini-3.8-flash": "3.8 Flash", "gemini-3.5-flash": "3.5 Flash",
                "gemini-flash-latest": "Flash (latest)", "test": "test stand-in"}


def split(lines, colour_map=None, rules=None, min_articles=2):
    """A photographed page with a Gemini key: Gemini reads the page itself from the full-size photo, and Google's
    reading checks it (8 Dec 2026). If that fails, Gemini sorts Google's lines and checks the amounts. Without a key,
    or if both fail, the Mac's rules, as before."""
    jpeg = next((_photo_jpeg[id(l)] for l in lines[:50] if id(l) in _photo_jpeg), None)
    if jpeg is not None and (gemini_key() or TEST_VOICE) and not _rules_only[0]:
        _photo_jpeg.clear()
        found = _gemini_reads(lines)
        if found is not None:
            return found
        try:
            found = arrange.arranged_split(lines, colour_map, base64.b64encode(jpeg).decode("ascii"), _ask_gemini, layout)
        except arrange.ArrangeError as e:
            _arranged.append("Gemini could not sort this page (%s), so Orator's own rules did." % str(e).rstrip("."))
        else:
            c = found.pop("checked")
            note = "Gemini sorted this page into articles; every word is as Google read it."
            if c["confirmed"] + c["restored"] + c["held"]:
                note += " Amounts read a second time: %d agree" % (c["confirmed"] + c["restored"])
                note += (", %d held back because Gemini read them differently." % c["held"]) if c["held"] else "."
            _arranged.append(note)
            return found
    return _mac_split(lines, colour_map, rules, min_articles)


layout.split = split
_rules_only = [False]                              # True while a page's photos are sorted again by the rules (below)
_in_set = [False]                                  # True while a photo sent as one of several is read (X-Photo-Set)
_page_photo = []                                   # (full-size upright JPEG, Google's text) of a photo for Gemini to read
_photo_jpeg = {}                                   # id of each line of the photo just read -> the photo for Gemini
extract._straighten = lambda path, pages: (pages, "")      # vision.py has already turned the photo, without asking Google again

_mac_keep_photo = server.keep_photo
server.KEEP_PHOTOS = 24                            # up to 20 photos are marked together (26 Dec 2026)


def keep_photo(path, doc):
    """As on the Mac, and the page's lines are kept beside it, so zooming on a spot never sends the photo again."""
    what = _turned[-1] if _turned else ""
    del _turned[:]
    if what:
        doc["notes"].insert(0, "This photo was %s, so Orator turned it upright." % what)
    doc = _mac_keep_photo(path, doc)
    if doc.get("photo"):
        os.makedirs(LINES, exist_ok=True)
        with open(os.path.join(LINES, doc["photo"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(_read_photo.lines, f)
        server._OCR_LINES[doc["photo"]] = _read_photo.lines
        names = set(os.listdir(server.PHOTO_DIR))
        for f in os.listdir(LINES):                        # lines of photos that have been pushed out
            if f[:-5] not in names:
                os.remove(os.path.join(LINES, f))
        replies = sorted((os.path.join(REPLIES, f) for f in os.listdir(REPLIES)), key=os.path.getmtime, reverse=True) if os.path.isdir(REPLIES) else []
        for old in replies[server.KEEP_PHOTOS:]:
            os.remove(old)
    return doc


server.keep_photo = keep_photo


def recall_lines(names):
    for name in names:
        if name in server._OCR_LINES or not re.fullmatch(r"[0-9a-f]{16}\.[a-z]{3,4}", name or ""):
            continue
        try:
            with open(os.path.join(LINES, name + ".json"), encoding="utf-8") as f:
                server._OCR_LINES[name] = json.load(f)
        except (OSError, ValueError):
            pass


def forget_photos():
    server.clear_photos()
    server._OCR_LINES.clear()
    for folder in (REPLIES, LINES):
        shutil.rmtree(folder, ignore_errors=True)


# ------------------------------------------------------------------ files

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_T = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


def office_text(name, data):
    """Paragraph text out of a .docx or .odt (both are zip files of XML)."""
    z = zipfile.ZipFile(io.BytesIO(data))
    out = []
    if name.lower().endswith(".docx"):
        for p in ET.fromstring(z.read("word/document.xml")).iter(_W + "p"):
            buf = []
            for el in p.iter():
                if el.tag == _W + "t":
                    buf.append(el.text or "")
                elif el.tag == _W + "tab":
                    buf.append("\t")
                elif el.tag == _W + "br":
                    buf.append("\n")
            out.append("".join(buf))
    else:
        for p in ET.fromstring(z.read("content.xml")).iter():
            if p.tag in (_T + "p", _T + "h"):
                out.append("".join(p.itertext()))
    return "\n\n".join(out)


def decode(data):
    for enc in ("utf-8-sig", "utf-16"):
        try:
            return data.decode(enc)
        except UnicodeError:
            pass
    return data.decode("cp1252", "replace")


def html_document(data, title):
    parser = extract._Article()
    parser.feed(decode(data))
    parser._flush()
    inside = [t for a, t in parser.blocks if a]
    texts = inside if sum(len(t) for t in inside) > 500 else [t for _, t in parser.blocks]
    if not texts:
        raise extract.LoadError("No text was found in this file.")
    return extract.build(re.sub(r"\s+", " ", parser.title).strip() or title, "file", [(1, False, t) for t in texts])


def load_file(name, data):
    title, ext = os.path.splitext(os.path.basename(name))
    ext = ext.lower()
    if ext == ".epub":
        return books.epub_document(data, title)
    if ext == ".docx":
        try:
            return books.docx_document(data, title)
        except extract.LoadError:
            raise
        except Exception:
            pass
    if ext in (".docx", ".odt"):
        try:
            text = office_text(name, data)
        except Exception:
            raise extract.LoadError("This Word file could not be opened. Save it as .docx and try again.")
        return books.split_by_headings(extract.load_text(text, title, "file"))
    if ext in (".txt", ".md", ".text"):
        return books.split_by_headings(extract.load_text(decode(data), title, "file"))
    if ext in (".html", ".htm"):
        return html_document(data, title)
    raise extract.LoadError("This kind of file cannot be opened here. Use PDF, EPUB, Word (.docx), text or a web page.")


def scan_page(jpeg, W, H):
    """One page of a scanned PDF (drawn as a picture by the page) -> its printed lines, read by Google Vision. Only the
    lines' words and places come back: books.py then leaves out running heads and finds chapters, as for a PDF with text.
    Counts as one photo against the month's limit; the same page asked again is answered from what was kept."""
    if not (server.read_key() or TEST_VOICE):
        raise extract.LoadError("Add your Google key first (Settings). Google reads scanned pages.")
    if not W or not H:
        raise extract.LoadError("The page picture had no size.")
    words = vision.words_of(_ask_vision(jpeg))
    deg = vision.turn_of(words)
    if deg:
        words = vision.turned_words(words, deg, W, H)
        if deg in (90, -90):
            W, H = H, W
    lines = [l for l in vision.lines_of(words, W, H) if l.get("c", 1) >= 0.4 and l["text"].strip()]
    return {"w": W, "h": H, "lines": [{"t": l["text"], "x": l["x"], "y": l["y"], "w": l["w"], "h": l["h"]} for l in lines]}


def load_pages(title, pages, geo=None, outline=None):
    """The text of each page of a PDF, one printed line per line (taken out by the page with PDF.js). With `geo` (each
    line's place on its page) the page furniture is left out and the book is split into chapters (books.py)."""
    if geo and any(p.get("lines") for p in geo):
        return books.book_document(title, geo, outline)
    blocks, notes = [], []
    for n, text in enumerate(pages, 1):
        for para in extract.paragraphs_from_lines(text):
            blocks.append((n, False, para))
    if not blocks:
        raise extract.LoadError("This PDF has no text in it. It may be a scan, which this version cannot read yet.")
    if extract.looks_garbled(" ".join(pages)):
        notes.append("This text looks garbled. The file may use an old Hindi font that cannot be read reliably.")
    return extract.build(title, "file", blocks, notes)


# ------------------------------------------------------------------ state kept in this browser

def restore(state_json):
    state = json.loads(state_json or "{}")
    for name, path in STATE_FILES.items():
        value = state.get(name)
        if value:
            with open(path, "w", encoding="utf-8") as f:
                f.write(value)


def take_keys(state_json):
    """The keys as another open page has just saved them, or forgotten them (30 Dec 2026). Nothing else is taken over."""
    state = json.loads(state_json or "{}")
    for name in ("key", "gemini", "gemini2"):
        path, value = STATE_FILES[name], (state.get(name) or "").strip()
        if value == server.read_text(path).strip():
            continue
        if value:
            with open(path, "w", encoding="utf-8") as f:
                f.write(value)
        else:
            os.remove(path)
        if name != "key":                          # another Gemini key: every voice and model may try again
            server._gemini["rest"].clear()
            server._gemini["docs"].clear()
            _forget_spent()


def snapshot():
    return json.dumps({name: server.read_text(path) for name, path in STATE_FILES.items()})


def prune_cache():
    try:
        files = [os.path.join(server.CACHE_DIR, f) for f in os.listdir(server.CACHE_DIR) if not f.startswith("brain_cache")]
        stats = sorted(((os.path.getmtime(f), os.path.getsize(f), f) for f in files), reverse=True)
    except OSError:
        return
    total = 0
    for _, size, path in stats:
        total += size
        if total > CACHE_LIMIT:
            os.remove(path)


def clear_cache():
    brain._cache = None
    try:
        for f in os.listdir(server.CACHE_DIR):
            os.remove(os.path.join(server.CACHE_DIR, f))
    except OSError:
        pass


# ------------------------------------------------------------------ the AI brain: Gemini, with the visitor's own key
# The Mac asks Claude through two functions (brain.ask_claude for text, brain.ask_vision for a crop of the photo). Here
# both go to Gemini, so the Mac's translation and proofreading run unchanged: names, numbers and amounts are still
# masked or checked by the Mac's rules, and nothing the AI writes is read as a figure.
AI_WAITS = (15.0, 30.0, 60.0)                          # every model's free limit reached: wait, then try them all again


def _text_body(parts, system):
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.2, "thinkingConfig": {"thinkingLevel": "low"}}}
    if system and _is_tr_system(system) and system not in (brain.BRIEF_SYSTEM, brain.MYTH_SYSTEM):
        body["generationConfig"]["responseMimeType"] = "application/json"      # a translation: always well-formed
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    return json.dumps(body, ensure_ascii=False)


def _reply_text(text):
    """The words of a Gemini answer, or None."""
    try:
        reply = json.loads(text)
        return "".join(p.get("text", "") for p in reply["candidates"][0]["content"]["parts"] if not p.get("thought"))
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _gemini_text(parts, system, models=None):
    if len(parts) == 1 and "text" in parts[0]:       # asked for ahead, side by side with the others (see "translating fast")
        got = _PREFETCH.get(_ask_key(parts[0]["text"], system))
        if got is not None:
            return got
        if _NO_ASK[0] is not None and _is_tr_system(system):       # asked for already, side by side: never one by one
            try:                                       # a sentence whose answers were refused: say why
                told = _NO_ASK[0]["told"].get(json.loads(parts[0]["text"])["sentences"][0]["text"])
            except (ValueError, KeyError, IndexError, TypeError):
                told = None
            raise brain.BrainError(told or _NO_ASK[0]["trouble"] or "Gemini gave no usable translation")
        if TEST_VOICE and (_is_tr_system(system) or _proof_system(system)):
            return _stand_in_text(parts[0]["text"], system)
    key = gemini_key()
    if not key:
        raise brain.BrainError("Add your Gemini key in Settings to use this.")
    data = _text_body(parts, system)
    for attempt in range(len(AI_WAITS) + 1):
        status, text = _post_gemini(data, models=models)
        if status == 200:
            try:
                reply = json.loads(text)
                return "".join(p.get("text", "") for p in reply["candidates"][0]["content"]["parts"] if not p.get("thought"))
            except (KeyError, IndexError, TypeError, ValueError):
                try:                               # RECITATION: Gemini will not copy some printed text word for word
                    why = reply["candidates"][0].get("finishReason") or (reply.get("promptFeedback") or {}).get("blockReason")
                except Exception:
                    why = None
                raise brain.BrainError("Gemini gave no usable answer%s." % (" (%s)" % why if why else ""))
        if status == 429 and attempt < len(AI_WAITS):
            server.time.sleep(AI_WAITS[attempt])
            continue
        if not status:
            raise brain.BrainError("Gemini did not answer in time, or could not be reached. Try again in a minute.")
        try:
            msg = json.loads(text)["error"]["message"]
        except Exception:
            msg = ""
        raise brain.BrainError(explain_gemini(status, msg))
    raise brain.BrainError("Gemini's free limit for your key was reached. Wait a minute and try again.")


def _ask_text(prompt, system=None, model=None):
    system = system or brain.SYSTEM
    if _PLANNING[0] is not None:                   # working out a proofread's questions (see "proofreading fast")
        return _plan_ask(_ask_key(prompt, system), [{"text": prompt}], system, arrange.MODELS)
    return _gemini_text([{"text": prompt}], system)


def _pic_key(prompt, system, data):
    return hashlib.sha1(((system or "") + "\0" + prompt + "\0" + data).encode("utf-8")).hexdigest()


def _ask_picture(prompt, image_path, system, model=None, timeout=None):
    with open(image_path, "rb") as f:
        data = base64.b64encode(f.read()).decode("ascii")
    kind = "image/png" if image_path.lower().endswith(".png") else "image/jpeg"
    parts = [{"inlineData": {"mimeType": kind, "data": data}}, {"text": prompt}]
    key = _pic_key(prompt, system, data)
    if _PLANNING[0] is not None:
        return _plan_ask(key, parts, system, arrange.COPYING)
    got = _PREFETCH.get(key)                       # asked for ahead, side by side with the others
    if got is not None:
        return got
    if TEST_VOICE:
        try:
            return _stand_in_look(prompt, image_path)
        except brain.BrainError:
            if not _proof_system(system):
                raise
            return _stand_in_text(prompt, system)
    return _gemini_text(parts, system, arrange.COPYING)


def _stand_in_look(prompt, image_path):
    """Test mode only: Gemini's look at a crop of a photo, answered from web/site/_test/looks.json (made on the Mac by
    web/tools/plan_standin.py, matched by the crop's fingerprint). Nothing is sent anywhere."""
    with open(image_path, "rb") as f:
        jpeg = f.read()
    index = _test_file("looks.json") or []
    e = _nearest(index, jpeg)
    fp = vision.fingerprint(jpeg)
    near = sorted((round(min(999.0, vision.fingerprint_distance(fp, x["fp"])), 1), x["fp"][:2]) for x in index)[:2]
    LOG.append({"look": prompt[:60], "found": e is not None, "size": fp[:2], "near": near})
    if e is None:
        raise brain.BrainError("Test mode has no stand-in answer for this crop.")
    return e["answer"]


brain.ask_claude = _ask_text
brain.ask_vision = _ask_picture
brain.status = lambda: "ready" if gemini_key() else "not_installed"
# Gemini has already sorted a photographed page into articles (boxed stories included), so the Mac's second sorting
# pass before proofreading is not needed and would cost a request for every box on the page.
server.regions.relayout = lambda doc, path, progress=None, find_figures=False: (doc, "")

_AI_WORDS = (("the Mac's reading", "Google's reading"), ("Claude", "Gemini"), ("Anthropic", "Google"), ("the AI brain", "Gemini"), ("The AI brain", "Gemini"),
             ("this Mac", "this browser"))


def _ai_words(obj, key=None):
    """What the Mac says about Claude, said about Gemini, in messages only (never in the text being read)."""
    if isinstance(obj, str):
        if key in ("error", "why", "message", "notes", "note"):
            for a, b in _AI_WORDS:
                obj = obj.replace(a, b)
        return obj
    if isinstance(obj, list):
        return [_ai_words(x, key) for x in obj]
    if isinstance(obj, dict):
        return {k: (_ai_words(v, k) if k in ("error", "why", "message", "notes", "note", "results", "doc") else v)
                for k, v in obj.items()}
    return obj


# ------------------------------------------------------------------ background jobs (translation, proofreading)
# A browser worker cannot start threads. A job the Mac would start in a thread is kept and run as soon as the call that
# started it has been answered; the worker is busy until it ends. Meanwhile the page's progress questions are answered
# by the page itself from the progress sent out here (webapi.js), so the progress still shows.
_DEFERRED = []


class _Later:
    def __init__(self, target=None, args=(), kwargs=None, daemon=None, **_):
        self.target, self.args, self.kwargs = target, args, kwargs or {}

    def start(self):
        _DEFERRED.append(self)


import threading as _real_threading
_threading = types.ModuleType("threading")         # the real module (locks, get_ident...) with Thread made "later"
_threading.__dict__.update({k: v for k, v in _real_threading.__dict__.items() if not k.startswith("__")})
_threading.Thread = _Later
server.threading = _threading
_progress_out = [None]                             # set by worker.js: posts progress to the page


def set_progress(fn):
    _progress_out[0] = fn


def _emit(kind, message, done=None, total=None, **more):
    if _progress_out[0] is not None:
        try:
            _progress_out[0](json.dumps(dict({"kind": kind, "message": message, "done": done, "total": total}, **more), ensure_ascii=False))
        except Exception:
            pass


def has_deferred():
    return bool(_DEFERRED)


def run_deferred():
    while _DEFERRED:
        job = _DEFERRED.pop(0)
        try:
            job.target(*job.args, **job.kwargs)
        except Exception:                          # the job records its own failure
            pass


# ------------------------------------------------------------------ translating fast (13 Dec 2026; rebuilt 15 Dec 2026)
# The Mac sends a translation to Claude in batches, three side by side. A browser worker has no threads, so here the
# whole translation is asked for by worker.js, many batches at once, BEFORE the Mac's code runs:
#   round 0  a short brief of the whole piece, and the religious names (at most BRIEF_WAIT seconds: if Gemini is too
#            busy, the opening of the piece stands in for the brief, and nothing waits for it);
#   round 1  every sentence, in batches; each answer is checked by the Mac's own rules and kept as it arrives;
#   then     only the sentences with no usable answer, together, told what was wrong, up to three times.
# The Mac's code then finds every translation kept, and only puts the document together. It never asks Gemini itself
# here: asking one sentence at a time is what made 390 sentences take over 10 minutes when Gemini was busy. What is
# still missing after TR_TIME seconds is reported, and "Try again" asks for those sentences only.
TR_TIME = 115                                      # seconds for a whole translation, whatever Gemini does
BRIEF_WAIT = 8                                     # (12 until 22 Dec 2026; the light models answer in 2 to 5 seconds)
BATCH_SENTENCES, BATCH_LETTERS = 36, 4500          # a batch this size comes back in about 10 to 15 seconds
_PREFETCH = {}                                     # (system, prompt) fingerprint -> Gemini's words
_NO_ASK = [None]                                   # while a planned translation is put together: why nothing more is asked
_mac_start_translation = server.start_translation
_mac_template, _mac_save = brain.tr_template, brain._save


def _ask_key(prompt, system):
    return hashlib.sha1(((system or brain.SYSTEM) + "\0" + prompt).encode("utf-8")).hexdigest()


class _quick_engine:
    """For one step of a translation: each sentence's hidden wording is worked out once (the Mac's code asks for it many
    times over), and the kept translations are written to storage once, not after every sentence."""
    def __enter__(self):
        made, self.dirty = {}, False

        def template(piece, privacy):
            got = made.get((piece, privacy))
            if got is None:
                got = made[(piece, privacy)] = _mac_template(piece, privacy)
            return got[0], dict(got[1]), dict(got[2])

        def save():
            self.dirty = True
        brain.tr_template, brain._save = template, save

    def __exit__(self, *_):
        brain.tr_template, brain._save = _mac_template, _mac_save
        if self.dirty:
            _mac_save()


def _start_translation(data):
    job = _mac_start_translation(data)
    if _DEFERRED:
        _DEFERRED[-1].plan = {"kind": "translate", "sentences": [str(t) for t in (data.get("sentences") or [])][:6000],
                              "mode": data.get("mode"), "privacy": data.get("privacy"), "stage": 0, "job": job,
                              "batches": {}, "why": {}, "told": {}, "refused": {}, "trouble": "", "began": server.time.time()}
    return job


server.start_translation = _start_translation


def _tr_plan():
    plan = getattr(_DEFERRED[0], "plan", None) if _DEFERRED else None
    return plan if plan and plan.get("kind") == "translate" else None


def job_stopped():
    """True when the page has given up the translation being asked for (worker.js then sends nothing more)."""
    plan = _tr_plan()
    return bool(plan and (server.TRANSLATE_JOBS.get(plan["job"]) or {}).get("stop"))


def _tr_units(plan):
    """The stretches translate_document will ask for, in its order, and those not yet translated."""
    if "units" not in plan:
        plan["units"] = list(dict.fromkeys(p for s in plan["sentences"] for p in server.reading_pieces(s)[0]
                                           if director.language(p) == "en" and server.needs_translation(p, plan["privacy"])))
    units = plan["units"]
    return units, [u for u in units if not brain.translation_for(u, plan["mode"], plan["privacy"])]


def _request(prompt, system, models, hedge, limit):
    return {"key": _ask_key(prompt, system), "body": _text_body([{"text": prompt}], system), "models": list(models),
            "quick": True, "list": system not in (brain.BRIEF_SYSTEM, brain.MYTH_SYSTEM), "hedge": hedge, "limit": limit}


def _tr_batches(plan, units, todo, most, letters):
    """The sentences still to translate as Gemini requests, in order; neighbours outside a batch go along as context."""
    at = {u: i for i, u in enumerate(units)}
    mode, privacy = plan["mode"], plan["privacy"]
    system, left = brain._tr_system(mode), TR_TIME - (server.time.time() - plan["began"])
    groups, size = [], 0
    for u in todo:
        # (22 Dec 2026: smaller first batches were tried and measured slower: more answers were refused and asked again)
        if not groups or len(groups[-1]) >= most or size + len(u) > letters:
            groups.append([])
            size = 0
        groups[-1].append(u)
        size += len(u)
    out = []
    for group in groups:
        entries = []
        for i, u in enumerate(group):
            text, tokens, _ = brain.tr_template(u, privacy)
            e = {"i": i, "text": text}
            if tokens:
                e["tokens"] = tokens
            n = at[u]
            if n and (i == 0 or group[i - 1] != units[n - 1]):
                e["before"] = brain.tr_template(units[n - 1], privacy)[0]
            if n + 1 < len(units) and (i + 1 == len(group) or group[i + 1] != units[n + 1]):
                e["after"] = brain.tr_template(units[n + 1], privacy)[0]
            if u in plan["why"]:
                e["rejected"] = plan["why"][u]
            entries.append(e)
        r = _request(json.dumps({"brief": plan["brief"], "sentences": entries}, ensure_ascii=False), system,
                     sorted(arrange.TRANSLATING, key=lambda m: sum(m in plan["refused"].get(u, ()) for u in group)),
                     10, max(5, round(left)))      # a model whose answer was refused is the last to be asked again
        plan["batches"][r["key"]] = group
        out.append(r)
    return out


def _tr_requests(plan):
    """deferred_requests() for a translation: the next round, or [] when there is nothing more to ask."""
    units, todo = _tr_units(plan)
    mode, privacy, stage = plan["mode"], plan["privacy"], plan["stage"]
    left = TR_TIME - (server.time.time() - plan["began"])
    if not todo or mode not in brain.TR_LANGS or stage > 4 or job_stopped() or (stage > 1 and left < 8):
        plan["stage"] = 9
        return []
    plan["stage"] = stage + 1
    if stage == 0:
        words = [brain.tr_template(u, privacy)[0] for u in units]
        text = "\n".join(words)
        plan["brief"] = "The piece opens: " + " ".join(words)[:600]
        plan["first"] = [_request(text[:40000], brain.BRIEF_SYSTEM, arrange.BRIEFING, 3, BRIEF_WAIT)]
        if mode in brain.MASKED_MODES and privacy == "cloud":
            plan["first"].append(_request(text[:14000], brain.MYTH_SYSTEM, arrange.BRIEFING, 3, BRIEF_WAIT))
        _emit("translate", "Reading the whole piece first\u2026", len(units) - len(todo), len(units))
        if len(units) > 3:
            return plan["first"]
        plan["stage"] = 2                          # a line or two (a title) needs no brief
        stage = 1
    if stage == 1:
        brief = (_PREFETCH.get(plan["first"][0]["key"]) or "").strip()
        if brief:
            plan["brief"] = brief[:1200]
        if len(plan["first"]) > 1 and plan["first"][1]["key"] in _PREFETCH:
            brain.learn_myth_names(units, privacy)
        _emit("translate", "Translating: %d of %d sentences" % (len(units) - len(todo), len(units)), len(units) - len(todo), len(units))
        return _tr_batches(plan, units, todo, BATCH_SENTENCES, BATCH_LETTERS)
    out = _tr_batches(plan, units, todo, 12, 1500)         # refused or unanswered: smaller, so they come back soon
    if stage > 2 and len(out) <= 3:                        # a stubborn few: two models at once, either will do
        out += [dict(r, models=r["models"][1:] + r["models"][:1]) for r in out]
    return out


def _tr_settle(plan, group, text, model):
    """Check one batch's answer by the Mac's rules and keep what passes."""
    try:
        reply = brain._parse_reply(text)
    except brain.BrainError:
        return
    by_index = {e.get("i"): e for e in reply if isinstance(e, dict)}
    mode, privacy = plan["mode"], plan["privacy"]
    for i, u in enumerate(group):
        masked, tokens, _ = brain.tr_template(u, privacy)
        good, why = brain.check_translation(by_index.get(i), masked, tokens, mode)
        if good:
            with brain._lock:
                brain._load()[brain._tr_key(u, mode, masked)] = good
            brain._save()
            plan["why"].pop(u, None)
        else:
            # both rules every time: told only of its last slip, Gemini mends that one and makes the other
            held, digits = brain.TOKEN.findall(masked), re.findall(r"\d+", brain.TOKEN.sub(" ", masked))
            plan["why"][u] = why[0] + "".join((
                ". Use each of these exactly once: %s" % ", ".join("{{X%s}}" % t for t in held) if held else "",
                ". These figures are not placeholders; write each as it is, in 0-9, never as a word: %s" % ", ".join(digits) if digits else ""))
            plan["told"][masked] = why[1]
            plan["refused"].setdefault(u, set()).add(model)
    units, todo = _tr_units(plan)
    done = len(units) - len(todo)
    if plan["job"] in server.TRANSLATE_JOBS:
        server.TRANSLATE_JOBS[plan["job"]].update(done=done, total=len(units))
    _emit("translate", "Translating: %d of %d sentences" % (done, len(units)), done, len(units),
          job=plan["job"], ready=_tr_ready(plan))


def _tr_ready(plan):
    """[index, result] of each sentence finished since the last time: the page shows and reads an article as soon as all
    of its own sentences are in, without waiting for the others (22 Dec 2026)."""
    units, todo = _tr_units(plan)
    todo, sent = set(todo), plan.setdefault("sent", set())
    if "parts" not in plan:
        plan["parts"] = [server.reading_pieces(s)[0] for s in plan["sentences"]]
    new = [i for i, parts in enumerate(plan["parts"]) if i not in sent and not any(p in todo for p in parts)]
    if not new:
        return []
    sent.update(new)
    made = server.translate_document([plan["sentences"][i] for i in new], plan["mode"], plan["privacy"])
    return [[i, r] for i, r in zip(new, made) if r["ok"]]


def deferred_requests():
    """JSON list of the Gemini requests the next job will make that can be asked now, side by side; [] for none."""
    if not _DEFERRED or not getattr(_DEFERRED[0], "plan", None) or not (gemini_key() or TEST_VOICE):
        return "[]"
    plan = _DEFERRED[0].plan
    if plan.get("kind") == "check":                # proofreading or the sense check after it
        return _proof_requests(plan)
    if plan["stage"] == 9:
        return "[]"
    try:
        with _quick_engine():
            return json.dumps(_tr_requests(plan), ensure_ascii=False)
    except Exception as e:                         # nothing is lost: the job asks the usual way
        LOG.append({"translation plan": repr(e)})
        plan["stage"], plan["broken"] = 9, True
        return "[]"


def supply(replies_json):
    """The answers worker.js got for deferred_requests(): kept for the job to find."""
    plan = _tr_plan()
    for r in json.loads(replies_json or "[]"):
        if r.get("model"):
            _post_gemini.model = r["model"]
        for m in r.get("spent") or []:
            _day_spent(m)
        if r.get("status") == 200:
            text = _reply_text(r.get("text") or "")
            if text is not None and plan and r["key"] in plan["batches"]:
                with _quick_engine():
                    _tr_settle(plan, plan["batches"][r["key"]], text, r.get("model"))
            elif text is not None:
                _PREFETCH[r["key"]] = text
        elif plan:
            try:
                msg = json.loads(r.get("text") or "")["error"]["message"]
            except Exception:
                msg = ""
            plan["trouble"] = ("today's free Gemini allowance for your key is used up" if "PerDay" in (r.get("text") or "") else
                               "Gemini is very busy just now" if r.get("status") in (0, 500, 502, 503, 504) else
                               explain_gemini(r.get("status"), msg))


def stand_in_answer(body_json):
    """Test mode only (worker.js): Gemini's answer to one request, made up here. Nothing is sent anywhere."""
    body = json.loads(body_json)
    parts = body["contents"][0]["parts"]
    prompt = parts[-1].get("text", "")
    system = ((body.get("systemInstruction") or {}).get("parts") or [{}])[0].get("text")
    picture = next((p["inlineData"] for p in parts if "inlineData" in p), None)
    if picture:
        path = "/tmp/stand_in_look.jpg"
        with open(path, "wb") as f:
            f.write(base64.b64decode(picture["data"]))
        try:
            text = _stand_in_look(prompt, path)
        except brain.BrainError:
            text = _stand_in_text(prompt, system, wait=False)
    else:
        text = _stand_in_text(prompt, system, wait=False)
    return json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}, ensure_ascii=False)


def _is_tr_system(system):
    return system in (brain.BRIEF_SYSTEM, brain.MYTH_SYSTEM) or any(system == brain._tr_system(m) for m in brain.TR_LANGS)


def _stand_in_text(prompt, system, wait=True):
    """Test mode only: a made-up Gemini answer (a brief, no religious names, or every word written as "शब्द"), taking
    about 3 seconds like a real one, so the speed of asking side by side can be seen. Nothing is sent anywhere."""
    if wait:
        server.time.sleep(3)
    LOG.append({"stand_in_text": (system or "")[:40], "one_by_one": wait})
    if system == brain.BRIEF_SYSTEM:
        return "A test brief: a short article."
    if system == brain.MYTH_SYSTEM:
        return "{}"
    if _proof_system(system):
        return _stand_in_proof(prompt, system)
    try:
        got = json.loads(prompt)["sentences"]
    except (ValueError, KeyError, TypeError):
        return "परीक्षण उत्तर।"
    out = [{"i": e["i"], "text": re.sub(r"(?<![{X\d])[A-Za-z]+(?![}\d])", "शब्द", e["text"])} for e in got]
    return json.dumps(out, ensure_ascii=False)


def run_one_deferred():
    """Run the next job only (worker.js asks ahead for each job before it runs)."""
    if _DEFERRED:
        plan = _tr_plan()
        job = _DEFERRED.pop(0)
        if plan and not plan.get("broken") and (gemini_key() or TEST_VOICE):
            _NO_ASK[0] = plan
        try:
            if plan:
                with _quick_engine():
                    job.target(*job.args, **job.kwargs)
            else:
                job.target(*job.args, **job.kwargs)
        except Exception:                          # the job records its own failure
            pass
        finally:
            _NO_ASK[0] = None
    _PREFETCH.clear()


# ------------------------------------------------------------------ proofreading fast (13 Dec 2026)
# The user found proofreading a photographed page took ages: every Gemini question (each column read again, the edit
# and gap passes for each article, each closer look, then the sense check's read-through, looks and decisions) waited
# for the one before, and the engine could answer nothing else meanwhile. Now, before a proofreading or sense-check
# job runs, its own steps are run here with the answers got so far ("planning"): each question still without an
# answer is noted and given a stand-in answer that changes nothing, so the steps go on and the other questions of the
# same kind are found too. worker.js asks those side by side, four at a time, while the engine stays free; the steps
# are run again with the answers, which brings out the next round (the edit pass needs the columns, the decision needs
# the looks), until nothing is missing. Then the job itself runs, as on the Mac, and finds every answer waiting.
# Only questions whose wording is complete are asked: one built from a stand-in answer is not (see _plan_ask).
_PLANNING = [None]                                 # during a planning run: what it has found
_MARK = "⁣⁣"                             # in a stand-in answer, so a question built from it is not asked


def _proof_system(system):
    import sense
    r = server.review
    return system in (r.LOOK_SYSTEM, r.EDIT_SYSTEM, r.FILL_SYSTEM, r.CHOOSE_SYSTEM,
                      sense.READ_SYSTEM, sense.LOOK_SYSTEM, sense.DECIDE_SYSTEM)


def _stand_in(system):
    """An answer that changes nothing, given while planning to a question not yet answered."""
    import sense
    r = server.review
    return {r.EDIT_SYSTEM: '{"fixes": [], "doubts": []}', r.FILL_SYSTEM: '{"fills": []}',
            sense.READ_SYSTEM: '{"problems": []}', sense.LOOK_SYSTEM: '{"printed": "%s"}' % _MARK,
            sense.DECIDE_SYSTEM: '{"items": []}'}.get(system, _MARK)


def _plan_ask(key, parts, system, models):
    """While planning: the answer if it is here, else a stand-in, noting the question if it can be asked now.
    It can be asked now when its wording holds no stand-in answer, it was not asked in an earlier round (one that
    failed is left for the job to ask in the usual way), and either no stand-in has been given yet in this run or it
    is the same kind of question as the first one noted (so the edit pass of one article and the gap pass that needs
    its answer are never asked together, while every article's edit pass is)."""
    if key in _PREFETCH:
        return _PREFETCH[key]
    p = _PLANNING[0]
    words = " ".join(x.get("text", "") for x in parts)
    if (_MARK not in words and key not in p["asked"] and key not in p["keys"]
            and (not p["held"] or system == p["first"])):
        p["keys"].add(key)
        p["out"].append({"key": key, "body": _text_body(parts, system),
                         "models": _order(models)})
        if p["first"] is None:
            p["first"] = system
    p["held"] = True
    return _stand_in(system)


def _proof_requests(plan):
    """deferred_requests() for a proofreading or sense-check job."""
    if plan.get("stage") == 9:
        return "[]"
    _PLANNING[0] = {"out": [], "first": None, "held": False, "asked": plan.setdefault("asked", set()), "keys": set()}
    try:
        plan["steps"]()
    except Exception:                              # nothing is lost: the job asks the usual way
        pass
    finally:
        out = _PLANNING[0]["out"]
        _PLANNING[0] = None
    plan["asked"].update(r["key"] for r in out)
    plan["rounds"] = plan.get("rounds", 0) + 1
    if not out:
        plan["stage"] = 9
        return "[]"
    if plan["what"] == "proofread":
        _emit("proofread", "Asking Gemini %d question%s about the photo, four at a time…" % (len(out), "" if len(out) == 1 else "s"))
    else:
        _emit("proofread", "Reading it through for sense: %d question%s to Gemini, four at a time…" % (len(out), "" if len(out) == 1 else "s"))
    return json.dumps(out, ensure_ascii=False)


_mac_start_proofread = server.start_proofread


def _start_proofread(doc, path, figures=False):
    job = _mac_start_proofread(doc, path, figures)

    def steps():                                   # the job's own steps (server.start_proofread), its answers unused
        if doc.get("planned") and doc.get("closeups"):
            _mac_proofread_planned(copy.deepcopy(doc), server.photo_path)
            return
        if _no_columns(doc):
            return
        result = _mac_proofread(copy.deepcopy(doc), path)
        if figures and result.get("figures"):
            server.regions.read_figures(result, path)
    if _DEFERRED:
        _DEFERRED[-1].plan = {"kind": "check", "what": "proofread", "steps": steps}
    return job


server.start_proofread = _start_proofread
_mac_start_sense = server.start_sense


def _start_sense(doc, photos):
    import sense
    job = _mac_start_sense(doc, photos)
    if _DEFERRED:
        _DEFERRED[-1].plan = {"kind": "check", "what": "sense", "steps": lambda: sense.check(copy.deepcopy(doc), photos)}
    return job


server.start_sense = _start_sense


def _stand_in_proof(prompt, system):
    """Test mode only: made-up answers for proofreading and the sense check. The read-through finds one passage in the
    first paragraph, so a look at the photo and a decision follow, as on a real page. Nothing is sent anywhere."""
    import sense
    r = server.review
    if system == sense.READ_SYSTEM:
        m = re.search(r"\[P1\] (\S+(?: \S+){7})", prompt)
        if m:
            return json.dumps({"problems": [{"para": 1, "find": m.group(1), "why": "test", "repair": ""}]})
        return '{"problems": []}'
    return {r.LOOK_SYSTEM: "NOTHING", r.EDIT_SYSTEM: '{"fixes": [], "doubts": []}', r.FILL_SYSTEM: '{"fills": []}',
            r.CHOOSE_SYSTEM: "[?]", sense.LOOK_SYSTEM: '{"printed": ""}', sense.DECIDE_SYSTEM: '{"items": []}'}.get(system, "")


_mac_translate_document = server.translate_document


def _translate_document(sentences, mode, privacy, report=None, stopped=None):
    def told(done, total):
        if report:
            report(done, total)
        _emit("translate", ("Translating: %d of %d sentences" % (done, total)) if done else "Reading the whole piece first…", done, total)
    _emit("translate", "Reading the whole piece first…")
    try:
        return _mac_translate_document(sentences, mode, privacy, told, stopped)
    finally:
        _emit("translate", None)


server.translate_document = _translate_document
_mac_proofread = server.review.proofread


_UNREAD = re.compile(r"\((?:word|amount|number) unclear\)|\u20b9\?|\(the rest is cut off in the photo\)")


def _no_columns(doc):
    """A page Gemini read itself (8 Dec 2026): it has no columns of Google's lines to cut out and read again. The
    articles marked by the listener (17 Dec 2026) keep their lines, for "See photo" only."""
    return bool(doc.get("marked")) or not any(len(col) >= 2 for a in doc.get("articles") or [] for col in a.get("columns") or [])


def _already_two_readers(doc):
    """Proofreading a page Gemini read itself. Gemini read it from close-ups and Google's own reading checked every
    word and every figure, so it has had its two readings: there is no column to read a third time, and the Mac's
    column pass would only say, wrongly, that each column was read again. Each article counts as double-checked
    unless a place in it could not be read or it holds a word Google did not see; the read-through for sense
    (sense.py) follows, as after any proofread."""
    new = copy.deepcopy(doc)
    if doc.get("marked"):                          # each marked article was checked inside its own boundary as it came
        new["proofread"] = True
        return new
    unseen = [w for x in new.get("notes", []) if x.startswith("Gemini (") and "Google did not see" in x
              for w in re.findall(r"\u201c([^\u201d]+)\u201d \(", x)]
    for n, a in enumerate(new.get("articles") or []):
        body = " ".join(" ".join(p["sentences"]) for p in new["paras"] if p.get("article") == n and not p.get("headline"))
        k = len(_UNREAD.findall(body))
        u = sum(1 for w in unseen if re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", body))
        a["why"] = (["%d place%s that could not be read" % (k, "" if k == 1 else "s")] if k else []) + (
            ["%d word%s Google's reading did not see" % (u, "" if u == 1 else "s")] if u else [])
        a["verified"] = not a["why"]
    new["notes"] = [x for x in new.get("notes", []) if not x.startswith("Proofread")] + [
        "Proofread: Gemini read this page from close-ups, and Google's reading checked every word and figure."]
    new["proofread"] = True
    return new


def _proofread(doc, photo_path, progress=lambda message: None):
    if _no_columns(doc):
        return _already_two_readers(doc)

    def told(message):
        progress(message)
        _emit("proofread", message)
    _emit("proofread", "Starting…")
    try:
        return _mac_proofread(doc, photo_path, told)
    finally:
        _emit("proofread", None)


server.review.proofread = _proofread
_mac_proofread_planned = server.review.proofread_planned


def _proofread_planned(doc, resolve, progress=lambda message: None):
    """A whole page with close-ups (pageplan.py): Gemini reads every column from the close-up that shows it whole, and
    Google's reading checks it word by word (review.py), as on the Mac with Claude."""
    def told(message):
        progress(message)
        _emit("proofread", message)
    _emit("proofread", "Starting…")
    try:
        return _mac_proofread_planned(doc, resolve, told)
    finally:
        _emit("proofread", None)


server.review.proofread_planned = _proofread_planned


# ------------------------------------------------------------------ the bridge

def _reply(code, obj):
    return code, {"Content-Type": "application/json"}, json.dumps(obj, ensure_ascii=False).encode("utf-8")


# ------------------------------------------------------------------ background music (8 Dec 2026)
# score.py reads the music manifest from a folder beside it on the Mac; here it is one of the engine's files.

def _music_library():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "music_manifest.json"), encoding="utf-8") as f:
            return json.load(f)["tracks"]
    except (OSError, ValueError, KeyError):
        return []


server.score.library = _music_library


# ------------------------------------------------------------------ articles marked by the listener (17 Dec 2026, marks.py)
# /api/outline reads the photo once with Google and answers with the printed lines and suggested outlines; the listener
# corrects them (webmark.js). /api/marked then starts the reading: worker.js asks for one request per article
# (marked_request), sends them side by side while this engine stays free, and hands each answer to marked_answer, which
# checks it against Google's words inside the same boundary and makes a document of that one article. The page joins
# them as they come, in order. Kept in memory only: if the app is closed, what was not read yet is marked afresh.
import marks  # noqa: E402
_outlined = {}                                     # photo's name -> its printed words and size (the last few only)
_marking = {}                                      # job -> {"photo", "articles", "lines", "loose", "title"}


def outline(name, data):
    if not (server.read_key() or TEST_VOICE):
        return _reply(400, {"error": "Add your Google key first (Settings). Google reads the photo.", "code": "no_key"})
    ext = os.path.splitext(name)[1].lower()
    path = os.path.join("/tmp", "outline" + ext)
    with open(path, "wb") as f:
        f.write(data)
    seen = {}
    del _turned[:]
    try:
        pages, what = vision.read(path, _ask_vision, seen)
        lines = pages[0]["lines"]
        if not lines:
            raise extract.LoadError("No print could be read in this photo. Take it closer, in good light, with the page flat.")
        _read_photo.lines = lines
        doc = keep_photo(path, {"pages": [1], "notes": []})
        from PIL import Image
        with Image.open(path) as img:
            W, H = img.size
        found = None
        try:
            ruled = extract.rules.rules(path)
            copies = lambda: [dict(l) for l in lines]                               # noqa: E731
            found = _mac_split(copies(), pages[0]["map"], ruled) or _mac_split(copies(), pages[0]["map"], ruled, 1) \
                or layout.continuation(copies(), pages[0]["map"])
        except Exception as e:                     # no suggestions: the page starts without outlines
            LOG.append({"outline": repr(e)})
        while len(_outlined) > 23:                 # several photos are marked together (26 Dec 2026)
            _outlined.pop(next(iter(_outlined)))
        _outlined[doc["photo"]] = {"tokens": seen["tokens"], "size": seen["size"], "map": pages[0]["map"], "what": what,
                                   "title": os.path.splitext(os.path.basename(name))[0], "page": extract._printed_page(pages[0])}
        return _reply(200, {"photo": doc["photo"], "w": W, "h": H, "turned": seen["turned"],
                            "lines": [[round(l["x"], 4), round(l["y"], 4), round(l["w"], 4), round(l["h"], 4), l["text"][:80]] for l in lines],
                            "articles": marks.suggest(lines, found)})
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def start_marked(body):
    page = _outlined.get(body.get("photo"))
    arts = marks.clean_articles(body.get("articles"))
    if not page or not server.photo_path(body.get("photo")):
        return _reply(400, {"error": "This photo is no longer open. Choose it again."})
    if not arts:
        return _reply(400, {"error": "Mark at least one article first."})
    lines, loose = marks.assign(page["tokens"], page["size"], arts)
    job = hashlib.sha1(os.urandom(16)).hexdigest()[:12]
    for old in [k for k in _marking if _marking[k].get("stop")]:
        del _marking[old]
    _marking[job] = {"photo": body["photo"], "articles": arts, "lines": lines, "loose": loose, "page": page, "tried": {}, "kept": {}}
    return _reply(200, {"job": job, "count": len(arts), "words": [sum(len(l["text"].split()) for p in a for l in p) for a in lines]})


def stop_marked(job):
    if job in _marking:
        _marking[job]["stop"] = True


def marked_count(job):
    return len(_marking[job]["articles"]) if job in _marking else 0


def marked_stopped(job):
    return job not in _marking or bool(_marking[job].get("stop"))


def marked_request(job, n):
    """JSON of the request for article n: {"body", "models"}; "" when there is nothing to ask (no Gemini key, no print
    inside the boundary, or this very cut was read before and its answer kept)."""
    m = _marking[job]
    if not (gemini_key() or TEST_VOICE) or not any(m["lines"][n]):
        return ""
    from PIL import Image
    with Image.open(server.photo_path(m["photo"])) as img:
        photo = img.convert("RGB")
    cuts = []
    for k, part in enumerate(m["articles"][n]["parts"]):
        mine = m["lines"][n][k]
        others = m["loose"] + [l for i, a in enumerate(m["lines"]) for j, p in enumerate(a) if (i, j) != (n, k) for l in p]
        cuts.append(marks.cut_out(photo, part, mine, others))
        part.pop("cut", None)
    body = json.dumps(marks.request(cuts), ensure_ascii=False)
    m["kept"][n] = os.path.join(REPLIES, "gemini-mark-" + hashlib.sha1(body.encode("utf-8")).hexdigest() + ".json")
    LOG.append({"marked_request": n, "pictures": body.count('"inlineData"'), "size": len(body)})
    if os.path.exists(m["kept"][n]) and not TEST_VOICE:
        return ""
    return json.dumps({"body": body, "models": _order(marks.READERS)}, ensure_ascii=False)


def _stand_in_marked(m, n):
    """Test mode only: Google's own words inside the boundary, as if Gemini had read them. Nothing is sent anywhere."""
    a = marks.by_rules(m["lines"][n], layout, m["page"]["map"])
    data = {"header": [], "articles": [{"headline": a["title"], "paras": a["paras"], "kind": "article", "with": ""}]}
    return json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(data, ensure_ascii=False)}]}}]}, ensure_ascii=False)


def marked_answer(job, n, status, text, model, spent="[]"):
    """What came back for article n (status 0 and "" when nothing was asked). Returns JSON: {"doc"} with that article,
    {"error"} when there was no print, or {"again": true, "not": model} when another model should try once."""
    m = _marking[job]
    for x in json.loads(spent or "[]"):
        _day_spent(x)
    if not any(m["lines"][n]):
        return json.dumps({"error": "There is no print inside the boundary of article %d." % (n + 1)})
    found, kept = None, m["kept"].get(n)
    if TEST_VOICE:
        status, text, model = 200, _stand_in_marked(m, n), "test"
    if not status and kept and os.path.exists(kept):
        with open(kept, encoding="utf-8") as f:
            k = json.load(f)
        status, text, model = 200, k["text"], k["model"]
    why = m["tried"].get("why%d" % n, "")
    if status == 200:
        try:
            found = marks.check(arrange.parse_reading(json.loads(text)), m["lines"][n])
        except (arrange.ArrangeError, ValueError) as e:
            why = str(e)
            m["tried"][n], m["tried"]["why%d" % n] = m["tried"].get(n, 0) + 1, why
            if m["tried"][n] < 2 and not TEST_VOICE:
                return json.dumps({"again": True, "not": model})
    elif gemini_key():
        try:
            msg = json.loads(text)["error"]["message"]
        except Exception:
            msg = ""
        why = why or (explain_gemini(status, msg) if status else "it could not be reached, or took too long")
    if found is not None and kept and not TEST_VOICE and not os.path.exists(kept):
        os.makedirs(REPLIES, exist_ok=True)
        with open(kept, "w", encoding="utf-8") as f:
            json.dump({"text": text, "model": model}, f, ensure_ascii=False)
    return json.dumps({"doc": _marked_document(m, n, found, model, why)}, ensure_ascii=False)


def _marked_document(m, n, found, model, why):
    notes, reasons = [], []
    if n == 0 and m["page"]["what"]:
        notes.append("This photo was %s, so Orator turned it upright." % m["page"]["what"])
    if found is None:
        a = marks.by_rules(m["lines"][n], layout, m["page"]["map"])
        arts = [a]
        reasons.append("read by Google only, not double-checked")
    else:
        arts = found["articles"]
    name = (arts[0]["title"] or (arts[0]["paras"] or ["Article"])[0][:60]).strip()
    called = "\u201c%s\u201d" % (name if len(name) < 70 else name[:67] + "\u2026")
    if found is None:
        if why:
            notes.append("%s: Gemini could not read it (%s), so Google's reading is shown." % (called, why.rstrip(".")))
    else:
        note = "%s: Gemini (%s) read it inside your boundary; Google's reading checked it." % (called, _MODEL_NAMES.get(model, model))
        if found["confirmed"] + found["held"]:
            note += " Amounts: %d confirmed" % found["confirmed"]
            note += (", %d held back as unclear because Google read different digits." % found["held"]) if found["held"] else "."
        if found["cut"]:
            note += " %d paragraph%s run%s off the edge of the photo." % (found["cut"], "" if found["cut"] == 1 else "s", "s" if found["cut"] == 1 else "")
        if found["doubts"]:
            note += " Google did not see: %s%s. Check %s against the photo." % (
                "; ".join("\u201c%s\u201d (%s)" % (w, c) for w, c in found["doubts"][:6]),
                "; and %d more" % (len(found["doubts"]) - 6) if len(found["doubts"]) > 6 else "", "it" if len(found["doubts"]) == 1 else "them")
            reasons.append("%d word%s Google's reading did not see" % (len(found["doubts"]), "" if len(found["doubts"]) == 1 else "s"))
        notes.append(note)
        if found["missing"]:
            k = sum(x["lines"] for x in found["missing"])
            notes.append("%s: %d line%s inside your boundary %s not in the reading: %s%s. Open See photo to check." % (
                called, k, "" if k == 1 else "s", "is" if k == 1 else "are",
                "; ".join("\u201c%s\u201d" % (x["text"] if len(x["text"]) < 90 else x["text"][:87] + "\u2026") for x in found["missing"][:3]),
                "; and %d more places" % (len(found["missing"]) - 3) if len(found["missing"]) > 3 else ""))
            reasons.append("%d printed line%s may be missing" % (k, "" if k == 1 else "s"))
        unread = len(_UNREAD.findall(" ".join(p for a in arts for p in a["paras"])))
        if unread:
            reasons.append("%d place%s that could not be read" % (unread, "" if unread == 1 else "s"))
    side = m["articles"][n]["side"] and n > 0
    shaped = []
    for k, a in enumerate(arts):
        kind = "box" if k == 0 and side else a["kind"]
        title = a["title"] or ("" if kind != "article" else (a["paras"] or ["Article"])[0][:60] + "\u2026")
        shaped.append({"title": title if kind == "article" else arrange.BOX_MARK + kind + arrange.BOX_MARK + title, "paras": a["paras"],
                       "columns": [marks.by_columns(p) for p in m["lines"][n] if p] if k == 0 else [], "front": 0})
    page = {"page": 1, "text": "", "ocr": True, "lines": [], "map": None}
    doc = server.with_sensitivity(extract.article_document(m["page"]["title"], "file", [page], [{"header": [], "articles": shaped}], notes))
    doc.pop("layout", None)
    for a in doc["articles"]:
        a["why"], a["verified"] = list(reasons), not reasons
    doc["title"] = doc["articles"][0]["title"]
    doc["photo"], doc["marked"] = m["photo"], True
    if m["page"].get("page"):
        doc["printedPage"] = m["page"]["page"]
    return doc


def _web_routes(method, path, headers, data):
    """The few calls that work differently in a browser. None: pass the call to the Mac's server."""
    try:
        if path == "/api/load":
            name = urllib.parse.unquote(headers.get("X-Filename") or "document")
            if os.path.splitext(name)[1].lower() in server.IMAGE_EXT:
                if not (server.read_key() or TEST_VOICE):
                    return _reply(400, {"error": "Add your Google key first (Settings). Google reads the photo.", "code": "no_key"})
                del _turned[:]
                del _arranged[:]
                _in_set[0] = headers.get("X-Photo-Set") == "1"
                return None                            # the Mac's own loader, which keeps the photo for "See the photo"
            return _reply(200, server.with_sensitivity(load_file(name, data)))
        if path == "/api/outline":
            return outline(urllib.parse.unquote(headers.get("X-Filename") or "photo.jpg"), data)
        if path == "/api/marked":
            return start_marked(json.loads(data.decode("utf-8")))
        if path == "/api/mark-stop":
            stop_marked((json.loads(data.decode("utf-8") or "{}")).get("job"))
            return _reply(200, {"ok": True})
        if path == "/api/load-pages":
            body = json.loads(data.decode("utf-8"))
            if body.get("scanned"):
                doc = books.book_document(body["title"], body.get("geo") or [], body.get("outline"), ocr=True, first=int(body.get("from") or 1),
                                          need=1 if body.get("scanBook") else 2)
                if body.get("scanBook"):                  # chapters chosen before Google read the pages (webchap.js)
                    doc["scanBook"] = body["scanBook"]
                return _reply(200, server.with_sensitivity(doc))
            return _reply(200, server.with_sensitivity(load_pages(body["title"], body["pages"], body.get("geo"), body.get("outline"))))
        if path == "/api/scan-page":
            return _reply(200, scan_page(data, int(headers.get("X-Width") or 0), int(headers.get("X-Height") or 0)))
    except extract.LoadError as e:
        return _reply(400, {"error": str(e)})
    except Exception as e:  # noqa: BLE001
        return _reply(500, {"error": "Could not read this file: %s" % e})
    if path == "/api/test-log":                    # test mode only: what would have been sent, for the test page
        return _reply(200, LOG) if TEST_VOICE else _reply(404, {"error": "Not here."})
    if path == "/api/voice-news":                  # 1 Jan 2027: has Google a newer voice than the ones this app knows?
        new = voice_news(json.loads(data.decode("utf-8") or "{}").get("pretend")) if gemini_key() or TEST_VOICE else None
        return _reply(200, {"asked": new is not None, "new": new or []})
    if path == "/api/voice-try":
        want = json.loads(data.decode("utf-8") or "{}")
        if not re.fullmatch(r"gemini-[a-z0-9.\-]{3,60}|", want.get("model") or ""):
            return _reply(400, {"error": "Unknown voice."})
        s = server.load_settings()
        try:
            return 200, {"Content-Type": "audio/wav"}, server.try_voice(want.get("model") or server.GEMINI_KNOWN[0][0], want.get("lang"), s["male"] if s["gender"] == "male" else s["female"])
        except server.SpeakError as e:
            return _reply(400, {"error": str(e)})
    if path == "/api/key-any":                     # 1 Jan 2027: any key in any box; Google says what it is for
        key = (json.loads(data.decode("utf-8") or "{}").get("key") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{20,200}", key):
            return _reply(400, {"error": "That does not look like a key. Copy it again on Google's page, with nothing before or after it."})
        wrong = "x" if "." in key else check_google_key(key)            # Google's newer keys (with dots) serve Gemini only
        if not wrong:
            server.save_key(key)
            return _reply(200, {"saved": "google", "note": "The Google voice is ready."})
        takes, why = gemini_takes(key)
        if takes:
            with open(GEMINI_FILE, "w", encoding="utf-8") as f:
                f.write(key)
            server._gemini["rest"].clear()
            _forget_spent()
            if why == server.CREDIT_OUT:
                server._rest_no_credit(1)
            return _reply(200, {"saved": "gemini", "note": "The credit on it has run out, so pay by UPI above before it can read." if why else "The Gemini voice is ready."})
        return _reply(400, {"error": "Not saved. " + (why if "." in key else wrong) + (" Orator goes on with the key kept on this Mac." if mac_has_key() else "")})
    if path == "/api/gemini-key":
        key = (json.loads(data.decode("utf-8") or "{}").get("key") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{20,200}", key):       # Google's newer Gemini keys contain dots
            return _reply(400, {"error": "That does not look like a Gemini API key."})
        if server.is_google_key(key):
            return _reply(400, {"error": "Not saved: this " + server.WRONG_BOX})
        with open(GEMINI_FILE, "w", encoding="utf-8") as f:
            f.write(key)
        server._gemini["rest"].clear()             # a new key: every voice model may try again
        _forget_spent()
        return _reply(200, {"ok": True})
    if path == "/api/gemini-forget":
        try:
            os.remove(GEMINI_FILE)
        except OSError:
            pass
        server._gemini["rest"].clear()
        return _reply(200, {"ok": True})
    if path == "/api/gemini-key2":
        key = (json.loads(data.decode("utf-8") or "{}").get("key") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{20,200}", key):
            return _reply(400, {"error": "That does not look like a Gemini API key."})
        if server.is_google_key(key):
            return _reply(400, {"error": "Not saved: this " + server.WRONG_BOX})
        if key == gemini_key():
            return _reply(400, {"error": "This is the same key as the first one. The second key must come from a project with billing switched on."})
        with open(GEMINI_FILE2, "w", encoding="utf-8") as f:
            f.write(key)
        server._gemini["rest"].clear()
        server._gemini["docs"].clear()             # a document that had stepped down may read with the best voice again
        return _reply(200, {"ok": True})
    if path == "/api/gemini-forget2":
        try:
            os.remove(GEMINI_FILE2)
        except OSError:
            pass
        server._gemini["rest"].clear()
        return _reply(200, {"ok": True})
    if path == "/api/gemini-check":
        _forget_spent()                            # the models for photos and translations may be asked again too
        return _reply(200, {"lines": ["This is the test voice: nothing was asked."] if TEST_VOICE else server.check_keys()})
    if path == "/api/key":                         # 31 Dec 2026: a key Google refuses is not saved (offline: saved, unchecked)
        key = (json.loads(data.decode("utf-8") or "{}").get("key") or "").strip()
        if len(key) >= 20 and " " not in key and "." not in key:
            wrong = check_google_key(key)
            if wrong:
                return _reply(400, {"error": "Not saved. " + wrong + (" Orator goes on with the key kept on this Mac." if mac_has_key() else "")})
        return None
    if path == "/api/key-forget":
        try:
            os.remove(server.KEY_FILE)
        except OSError:
            pass
        return _reply(200, {"ok": True})
    if path == "/api/forget":
        clear_cache()
        forget_photos()
        return _reply(200, {"ok": True})
    if path in ("/api/quit", "/api/warm"):
        return _reply(200, {"ok": True})
    if path in ("/api/read", "/api/sample"):
        body = json.loads(data.decode("utf-8") or "{}")
        if path == "/api/read" and body.get("privacy") != "cloud":
            return _reply(400, {"error": "The web app reads in Cloud mode only."})
        if not server.read_key():
            return _reply(400, {"error": "Add your Google key first. It is in Settings.", "code": "no_key"})
    elif path in ("/api/load-url", "/api/load-text", "/api/settings", "/api/key", "/api/photo", "/api/stitch", "/api/score"):
        return None
    elif path in ("/api/translate", "/api/translate-status", "/api/translate-cancel", "/api/proofread", "/api/proofread-status",
                  "/api/sense"):
        if path in ("/api/translate", "/api/proofread", "/api/sense") and not (gemini_key() or TEST_VOICE):
            what = {"/api/translate": "translate", "/api/proofread": "proofread from the photo"}.get(path, "check that it makes sense")
            return _reply(400, {"error": "Add your Gemini key in Settings to %s." % what, "code": "no_gemini"})
        return None
    elif path == "/api/gap-crop":
        recall_lines(json.loads(data.decode("utf-8") or "{}").get("photos") or [])
        return None
    elif path != "/api/state":
        return _reply(404, {"error": "That is not in this version of the web app yet."})
    return None


def _sorted_by_rules(d):
    """A photo's document as the Mac's rules sort it, from the lines Google already gave (nothing is sent again)."""
    name = d.get("photo")
    path = server.photo_path(name)
    recall_lines([name])
    lines = server._OCR_LINES.get(name)
    if not path or not lines:
        return d
    from PIL import Image
    img = Image.open(path)
    W, H = img.size
    pages = [{"page": 1, "text": vision.page_text(lines), "ocr": True, "lines": [dict(l) for l in lines],
              "aspect": W / float(H), "px": H, "map": vision.colour_map(img)}]
    mac_ocr, extract._ocr = extract._ocr, lambda p: pages
    _rules_only[0] = True
    try:
        new = extract.load_file(path, (d.get("title") or "photo") + ".jpg")
    except Exception:
        return d
    finally:
        extract._ocr = mac_ocr
        _rules_only[0] = False
    return dict(d, **{k: new[k] for k in ("articles", "paras", "layout") if k in new})


def _plan_with_rules(data):
    """A whole page with close-ups (pageplan.py): the whole page is the map of columns, so it must be sorted the way the
    Mac sorts it, column by column. Gemini's sorting (made when each photo was opened, for reading a photo on its own)
    groups lines into articles, not columns, and gave the Tips page sixty "columns" and paragraphs for headlines
    (6 Dec 2026). The photos of such a page are sorted again by the rules, from Google's lines already kept."""
    try:
        body = json.loads(data.decode("utf-8") or "{}")
        docs = [d for d in (body.get("docs") or []) if isinstance(d, dict)]
        if body.get("noplan") or len(docs) < 2 or not any(d.get("photo") for d in docs):
            return data
        import pageplan
        if not pageplan.roles(docs):
            return data
        body["docs"] = [_sorted_by_rules(d) if d.get("photo") else d for d in docs]
        return json.dumps(body, ensure_ascii=False).encode("utf-8")
    except Exception:
        return data


def handle(method, full_path, headers_json, body):
    data = bytes(body.to_py()) if hasattr(body, "to_py") else bytes(body or b"")
    headers = json.loads(headers_json or "{}")
    path = full_path.split("?")[0]
    if path == "/api/stitch" and (gemini_key() or TEST_VOICE):
        data = _plan_with_rules(data)
    _defer_reads[1] = _defer_reads[0] and headers.get("X-Read-Here") != "1"
    call = headers.get("X-Voice-Call") if path == "/api/read" and _defer_reads[1] else None
    _call[0], _call[1] = call, {}
    server._tl.req = call
    if call:
        if len(_calls) > 40:
            _calls.pop(next(iter(_calls)))
        _calls.setdefault(call, {"got": {}, "used": set()})
    try:
        return _handle(method, full_path, path, headers, data)
    except VoicePending as e:                      # the worker asks for the voice, then calls again
        return 202, json.dumps({"Content-Type": "application/json", "X-Gemini-Voice": "1"}), json.dumps(e.want, ensure_ascii=False).encode("utf-8")
    except ReadPending as e:                       # the worker asks Gemini for this page's reading, then calls again
        return 202, json.dumps({"Content-Type": "application/json", "X-Gemini-Read": "1"}), e.request.encode("utf-8")
    finally:
        _defer_reads[1] = False
        _call[0] = None


def _handle(method, full_path, path, headers, data):
    done = _web_routes(method, path, headers, data)
    if done is None:
        h = server.Handler.__new__(server.Handler)
        h.path = full_path
        message = email.message.Message()
        for k, v in headers.items():
            if k.lower() not in ("content-length", "origin"):
                message[k] = v
        message["Content-Length"] = str(len(data))
        h.headers = message
        h.rfile, h.wfile = io.BytesIO(data), io.BytesIO()
        out = {"status": 200, "headers": {}}
        h.send_response = lambda code, msg=None: out.__setitem__("status", code)
        h.send_header = lambda k, v: out["headers"].__setitem__(k, str(v))
        h.end_headers = lambda: None
        (h.do_POST if method == "POST" else h.do_GET)()
        done = out["status"], out["headers"], h.wfile.getvalue()
        if path == "/api/state" and done[0] == 200:
            state = json.loads(done[2])
            state["testMode"] = TEST_VOICE
            state["hasKey"] = bool(server.read_key())
            state["macKey"] = mac_has_key()
            state["hasGemini"] = bool(gemini_key())
            state["photosThisMonth"], state["photoLimit"] = photo_use()["count"], PHOTO_LIMIT
            done = _reply(200, state)
    if path.startswith(("/api/translate", "/api/proofread")) and "json" in str(done[1].get("Content-Type", "")):
        try:
            done = done[0], done[1], json.dumps(_ai_words(json.loads(done[2])), ensure_ascii=False).encode("utf-8")
        except ValueError:
            pass
    if path == "/api/score" and done[0] == 200:      # the cue sheet's "why" was written for the Mac
        done = done[0], done[1], done[2].replace(b" on this Mac", b"")
    if path == "/api/read":
        prune_cache()
    return done[0], json.dumps(done[1]), done[2]
