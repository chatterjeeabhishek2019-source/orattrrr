# -*- coding: utf-8 -*-
"""A sound design for what is being read, in the manner of a documentary or a podcast.

Music is not a blanket laid under everything. For each article a "cue sheet" decides:
  - whether there should be music at all (grave reporting, crime, accidents and dense data are better bare),
  - which track from the library suits the subject,
  - whether the music opens the piece, rising for a few seconds under the headline before it ducks under the voice,
  - which paragraphs begin a new section or turn the story (the music lifts a little in the pause before them),
  - which paragraphs are quotations (the music drops lower under them),
  - how the piece closes (a swell after the last word, or a plain fade).

The cue sheet comes from Claude when the AI brain may see the text (Cloud mode); otherwise from plain rules on this Mac.
The player (reader.html) carries it out: it controls the levels, the cross-fades and the looping.
The tracks live in music/ with a manifest.json that says what each one is for.
"""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.join(HERE, "music")

SERIOUS = ("killed dead death died dies attack attacks war crisis court police arrest arrested accident injured fire flood "
           "tragedy probe scam fraud violence terror deadly collapse murder rape riot blast custody verdict").split()


def library():
    try:
        with open(os.path.join(FOLDER, "manifest.json"), encoding="utf-8") as f:
            return json.load(f)["tracks"]
    except (OSError, ValueError, KeyError):
        return []


def track_path(track_id):
    for t in library():
        if t["id"] == track_id:
            path = os.path.join(FOLDER, t["file"])
            return path if os.path.exists(path) else None
    return None


EPIC = ("mahabharata ramayana purana puranas krishna arjuna rama shiva vishnu hanuman bhishma karna dharma gita pandavas "
        "kauravas yudhishthira yudhisthira keshava duryodhana draupadi sita ravana lakshmana brahma indra devi vedas upanishad "
        "scripture epic sage rishi").split()


# Music is designed for the whole piece, not sentence by sentence: the article is divided into a few "scenes", each with
# a bed level that holds for several paragraphs, and moves to the next with a long, gentle fade.
#   rest = the music is silent (the narrator stands alone), low / mid / high = how full the bed is.
BEDS = ("rest", "low", "mid", "high")
BED_GAIN = {"rest": 0.0, "low": 0.8, "mid": 1.0, "high": 1.4}
BED_PACE = {"rest": 1.0, "low": 0.98, "mid": 1.0, "high": 1.04}
MIN_SCENE = 3           # paragraphs: a scene shorter than this is joined to its neighbour, so the music never flickers


def scenes_from(raw, count):
    """A list of {"from","to","bed"} covering paragraphs 0..count-1 exactly, with no scene shorter than MIN_SCENE."""
    marks = []
    for sc in raw if isinstance(raw, list) else []:
        try:
            marks.append((int(sc["from"]), sc.get("bed")))
        except (KeyError, TypeError, ValueError):
            continue
    marks = sorted((m for m in marks if 0 <= m[0] < count and m[1] in BEDS))
    if not marks or marks[0][0] != 0:
        marks.insert(0, (0, "mid" if not marks else marks[0][1]))
    beds = []                                                   # [start, bed], one per distinct start
    for st, bed in marks:
        if beds and beds[-1][0] == st:
            continue
        if beds and beds[-1][1] == bed:
            continue                                            # same bed carries on: not a new scene
        beds.append([st, bed])
    changed = True
    while changed and len(beds) > 1:                            # join scenes that are too short to be a scene
        changed = False
        ends = [b[0] for b in beds[1:]] + [count]
        for i, b in enumerate(beds):
            if ends[i] - b[0] < MIN_SCENE and b[1] != "rest" and count >= MIN_SCENE * 2:      # a short silence is allowed: it is the point
                if i == 0:
                    beds[1][0] = 0
                    del beds[0]
                else:
                    del beds[i]
                changed = True
                break
        merged = []
        for b in beds:
            if merged and merged[-1][1] == b[1]:
                continue
            merged.append(b)
        beds = merged
    ends = [b[0] for b in beds[1:]] + [count]
    return [{"from": b[0], "to": e - 1, "bed": b[1]} for b, e in zip(beds, ends) if e > b[0]]


def _public(track):
    return {k: track[k] for k in ("id", "rms", "seconds")}


def clean(raw, count, tracks):
    """Make any cue sheet safe: known track, paragraph numbers inside the article."""
    ids = {t["id"] for t in tracks}
    track = raw.get("track") if raw.get("track") in ids else (tracks[0]["id"] if tracks else None)
    music = bool(raw.get("music")) and track is not None
    ints = lambda key: sorted({int(n) for n in (raw.get(key) or []) if isinstance(n, (int, float)) and 0 <= int(n) < count})
    scenes = scenes_from(raw.get("scenes"), count)
    return {"music": music, "track": track,
            "intro": bool(raw.get("intro", True)),
            "outro": raw.get("outro") if raw.get("outro") in ("swell", "fade") else "fade",
            "lifts": ints("lifts"), "hush": ints("hush"), "scenes": scenes,
            "why": str(raw.get("why") or "")[:200]}


def local_cue(texts, tracks):
    """Rules that need no cloud: grave subjects get no music; a subhead starts a new section; quotations are hushed."""
    if not tracks:
        return clean({"music": False}, len(texts), tracks)
    body = " ".join(texts).lower()
    words = re.findall(r"[a-z']+", body)
    grave = sum(words.count(w) for w in SERIOUS)
    epic = sum(words.count(w) for w in EPIC) >= 3             # the Mahabharata's war is drama, not hard news
    if grave >= 3 and not epic:
        return dict(clean({"music": False}, len(texts), tracks), why="Grave subject: no music.")
    scores = {t["id"]: sum(words.count(w) for w in t.get("tags", [])) for t in tracks}
    best = max(scores, key=scores.get) if any(scores.values()) else next((t["id"] for t in tracks if t.get("default")), tracks[0]["id"])
    heads = [i for i, t in enumerate(texts) if i > 1 and len(t) < 60 and len(t.split()) <= 7
             and not re.search(r"[,;:\"\u201c\u201d]", t)]                 # a short line with no comma or quote: a subhead
    quotes = [i for i, t in enumerate(texts) if t[:1] in "\"“‘"]
    return clean({"music": scores[best] >= 3 or any(t.get("default") for t in tracks), "track": best, "intro": True,
                  "outro": "swell", "lifts": heads, "hush": quotes, "scenes": local_scenes(texts),
                  "why": "Chosen by simple word rules on this Mac."}, len(texts), tracks)


TURNS = re.compile(r"^(but|however|yet|still|until|then|suddenly|today|now|instead|and yet|that changed|so far)\b", re.I)
STRONG = ("record surge soar soared plunge plunged crash shock first-ever biggest worst never first unprecedented breakthrough "
          "crisis fight battle race threat risk bold radical").split()


def local_scenes(texts):
    """A plain-rules arc for a piece with no cloud help: settle low after the opening, fill as the piece quickens,
    and, if it builds to a clear peak, leave a short silence just before it so the peak lands."""
    n = len(texts)
    if n < 6:
        return [{"from": 0, "bed": "mid"}]
    raw = []
    for i, t in enumerate(texts):
        words = re.findall(r"[a-z'-]+", t.lower())
        strong = sum(words.count(w) for w in STRONG)
        raw.append(3 if strong >= 2 else 2 if (TURNS.match(t.strip()) or strong == 1) else 1)
    smooth = [sum(raw[max(0, i - 2):i + 3]) / len(raw[max(0, i - 2):i + 3]) for i in range(n)]
    beds = []
    for i, v in enumerate(smooth):
        beds.append("high" if v >= 1.6 else "mid" if v >= 1.2 else "low")
    beds[0] = beds[1] = "mid"                                      # the opening is established, then settles
    marks, last = [], None
    for i, b in enumerate(beds):
        if b != last:
            marks.append({"from": i, "bed": b}); last = b
    if "high" in beds:
        k = beds.index("high")
        if k >= 6:
            marks.append({"from": k - 2, "bed": "rest"})           # two paragraphs of the narrator alone before the peak
            marks = [m for m in marks if m["from"] < k - 2 or m["from"] > k]
            marks += [{"from": k - 2, "bed": "rest"}, {"from": k, "bed": "high"}]
    return sorted(marks, key=lambda m: m["from"])


def make_cues(paras, ai=None):
    """paras: [{"text", "article" (or None), "headline"}] for the whole document.
    ai: function(title, texts, tracks) -> raw cue dict, or None.
    Returns {"cues": {article_key: cue with global paragraph numbers}, "source": "ai"|"local"}."""
    tracks = library()
    groups = {}
    for i, p in enumerate(paras):
        key = str(p["article"]) if p.get("article") is not None else "all"
        groups.setdefault(key, []).append(i)
    cues, sources = {}, set()

    def one(item):
        key, idx = item
        texts = [paras[i]["text"] for i in idx][:80]
        idx = idx[:80]
        title = next((paras[i]["text"] for i in idx if paras[i].get("headline")), "")
        raw, source = None, "local"
        if ai and tracks:
            try:
                raw, source = ai(title, texts, tracks), "ai"
            except Exception:
                raw = None
        cue = clean(raw, len(texts), tracks) if raw else local_cue(texts, tracks)
        # paragraph numbers inside the article -> numbers in the whole document
        cue["lifts"] = [idx[n] for n in cue["lifts"]]
        cue["hush"] = [idx[n] for n in cue["hush"]]
        scene = {}
        for sc in cue["scenes"]:
            for n in range(sc["from"], sc["to"] + 1):
                scene[str(idx[n])] = sc["bed"]                     # every paragraph of the piece -> the bed under it
        cue["scene"] = scene
        del cue["scenes"]
        return key, cue, source

    with ThreadPoolExecutor(4) as pool:
        for key, cue, source in pool.map(one, groups.items()):
            cues[key] = cue
            sources.add(source)
    return {"cues": cues, "tracks": [_public(t) for t in tracks], "source": "ai" if sources == {"ai"} else "local"}
