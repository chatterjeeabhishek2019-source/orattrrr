# -*- coding: utf-8 -*-
"""Orattrrr web: the Mac app's own server, running inside the browser (Pyodide, in a background worker).

The page calls fetch("/api/...") exactly as on the Mac. webapi.js passes each call to handle() here, which hands it to
the Mac's server.Handler. So the reading rules, pauses, long-sentence cutting, silent-clip checks, the clip cache and
the monthly character guard are the Mac's own code. Only what a browser cannot do is replaced, below.
"""
import array
import base64
import io
import json
import math
import os
import re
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

# Photographed pages are not in this stage, so the image libraries are not loaded: stand-ins keep the imports working.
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
import extract   # noqa: E402
import brain     # noqa: E402
import server    # noqa: E402

HERE = server.HERE
STATE_FILES = {"key": server.KEY_FILE, "settings": server.SETTINGS_FILE, "usage": server.USAGE_FILE,
               "pronunciations": director.PRON_FILE}
CACHE_LIMIT = 160 * 1024 * 1024          # saved voice clips kept in this browser; the oldest go first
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
    doc = _mac_sensitivity(doc)
    notes = []
    for note in doc["notes"]:
        if "typed in English letters" in note:
            note = note.split(" With the AI brain on,")[0] + " They are read as English for now, so they will sound wrong."
        note = re.sub(r" They are read only in Cloud mode, because .*$", "", note)
        notes.append(note)
    doc["notes"] = notes
    return doc


server.with_sensitivity = with_sensitivity

# ------------------------------------------------------------------ Google's voice, asked straight from the browser

TEST_VOICE = False                                 # only ever switched on for a page served from this computer
LOG = []                                           # test mode: what would have been sent


def _tone(text):
    """The stand-in voice for testing: a soft hum, about as long as the words would take. Nothing is sent anywhere."""
    n = int(server.RATE * min(12.0, max(0.5, 0.062 * len(re.sub(r"<[^>]+>", "", text)))))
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


def explain(code, msg):
    """Google's refusals, with what to do about the common ones."""
    low = msg.lower()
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
    from js import XMLHttpRequest
    for attempt in range(len(server.GOOGLE_WAITS) + 1):
        status, text = 0, ""
        try:
            x = XMLHttpRequest.new()
            x.open("POST", server.ENDPOINT, False)
            x.timeout = 60000
            x.setRequestHeader("Content-Type", "application/json; charset=utf-8")
            x.setRequestHeader("X-Goog-Api-Key", key)
            x.send(body.decode("utf-8"))
            status, text = x.status, x.responseText
        except Exception:                          # offline, blocked or timed out
            status = 0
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
                raise server.SpeakError(explain(status, msg))
        elif attempt == len(server.GOOGLE_WAITS):
            raise server.SpeakError("Could not reach Google. Check your internet connection.")
        server.time.sleep(server.GOOGLE_WAITS[attempt])


server._ask_google = _ask_google
_mac_read_key = server.read_key
server.read_key = lambda: _mac_read_key() or ("test-voice-needs-no-key" if TEST_VOICE else "")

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
    if ext in (".docx", ".odt"):
        try:
            text = office_text(name, data)
        except Exception:
            raise extract.LoadError("This Word file could not be opened. Save it as .docx and try again.")
        return extract.load_text(text, title, "file")
    if ext in (".txt", ".md", ".text"):
        return extract.load_text(decode(data), title, "file")
    if ext in (".html", ".htm"):
        return html_document(data, title)
    if ext in server.IMAGE_EXT:
        raise extract.LoadError("Photographed pages are not in this version of the web app yet.")
    raise extract.LoadError("This kind of file cannot be opened here. Use PDF, Word (.docx), text or a web page.")


def load_pages(title, pages):
    """The text of each page of a PDF, one printed line per line (taken out by the page with PDF.js)."""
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


def snapshot():
    return json.dumps({name: server.read_text(path) for name, path in STATE_FILES.items()})


def prune_cache():
    try:
        files = [os.path.join(server.CACHE_DIR, f) for f in os.listdir(server.CACHE_DIR)]
        stats = sorted(((os.path.getmtime(f), os.path.getsize(f), f) for f in files), reverse=True)
    except OSError:
        return
    total = 0
    for _, size, path in stats:
        total += size
        if total > CACHE_LIMIT:
            os.remove(path)


def clear_cache():
    try:
        for f in os.listdir(server.CACHE_DIR):
            os.remove(os.path.join(server.CACHE_DIR, f))
    except OSError:
        pass


# ------------------------------------------------------------------ the bridge

def _reply(code, obj):
    return code, {"Content-Type": "application/json"}, json.dumps(obj, ensure_ascii=False).encode("utf-8")


def _web_routes(method, path, headers, data):
    """The few calls that work differently in a browser. None: pass the call to the Mac's server."""
    try:
        if path == "/api/load":
            name = urllib.parse.unquote(headers.get("X-Filename") or "document")
            return _reply(200, server.with_sensitivity(load_file(name, data)))
        if path == "/api/load-pages":
            body = json.loads(data.decode("utf-8"))
            return _reply(200, server.with_sensitivity(load_pages(body["title"], body["pages"])))
    except extract.LoadError as e:
        return _reply(400, {"error": str(e)})
    except Exception as e:  # noqa: BLE001
        return _reply(500, {"error": "Could not read this file: %s" % e})
    if path == "/api/key-forget":
        try:
            os.remove(server.KEY_FILE)
        except OSError:
            pass
        return _reply(200, {"ok": True})
    if path == "/api/forget":
        clear_cache()
        return _reply(200, {"ok": True})
    if path in ("/api/quit", "/api/warm"):
        return _reply(200, {"ok": True})
    if path in ("/api/read", "/api/sample"):
        body = json.loads(data.decode("utf-8") or "{}")
        if path == "/api/read" and body.get("privacy") != "cloud":
            return _reply(400, {"error": "The web app reads in Cloud mode only."})
        if not server.read_key():
            return _reply(400, {"error": "Add your Google key first. It is in Settings.", "code": "no_key"})
    elif path in ("/api/load-url", "/api/load-text", "/api/settings", "/api/key"):
        return None
    elif path != "/api/state":
        return _reply(404, {"error": "That is not in this version of the web app yet."})
    return None


def handle(method, full_path, headers_json, body):
    data = bytes(body.to_py()) if hasattr(body, "to_py") else bytes(body or b"")
    headers = json.loads(headers_json or "{}")
    path = full_path.split("?")[0]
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
            done = _reply(200, state)
    if path == "/api/read":
        prune_cache()
    return done[0], json.dumps(done[1]), done[2]
