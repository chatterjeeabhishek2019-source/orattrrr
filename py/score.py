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

# Grave subjects get no music. Two kinds of word (27 Dec 2026): HARM is people hurt or killed; TROUBLE is a word that is
# grave in some pieces and ordinary in others (a trade war, a bank crisis, a bowling attack, a chef's fire). Counting both
# alike silenced finance, foreign policy, cricket and food. Set phrases are taken out first (FIGURATIVE).
HARM = ("killed kills killing dead death deaths died dies dying murder murdered murders rape raped riot riots tragedy massacre terror "
        "terrorist terrorists terrorism casualties wounded victims suicide bombing bomb bombs shelling airstrike airstrikes missile "
        "missiles stampede hostage hostages corpse bodies funeral stabbed molested assaulted deadly").split()
TROUBLE = ("attack attacks war crisis court police arrest arrested accident injured fire flood floods probe scam fraud violence "
           "collapse collapsed blast custody verdict convicted jail prison accused fir chargesheet").split()
FIGURATIVE = re.compile(r"""\b(?:
    (?:trade|tariff|price|bidding|culture|talent|chip|streaming|currency|turf|cola|star|cold|world)[ -]wars?
  | wars?\ (?:chest|room|of\ words)
  | (?:financial|banking|bank|debt|credit|currency|liquidity|cash|economic|euro|subprime|housing|identity|midlife|mid-life|2008|1991|1997)[ -]cris[ei]s
  | cris[ei]s\ of\ (?:confidence|identity)
  | (?:pace|bowling|spin|seam|new-ball|counter|heart|panic)[ -]attacks?
  | death\ (?:overs?|bowl(?:ing|er|ers)|rattle) | at\ the\ death(?!\ of) | sudden\ death | death\ of\ (?:the|an?)\ (?:brand|idea|cinema|print|office|email|novel)
  | dead\ (?:rubbers?|balls?|heat|end|money|weight|stock|cat\ bounce|sea) | deadly\ (?:yorker|spell|combination)
  | (?:open|wood|slow|charcoal|hang)[ -]fire | (?:fire)[ -](?:sale|power|place|side|wood|roasted|works?)
  | (?:tennis|basketball|badminton|squash|food|centre|center|clay|hard)[ -]courts?
  | (?:price|market|stock|share)[ -]collapse
  )\b""", re.X)


def is_grave(texts):
    """True when the piece itself is about death, violence, crime or disaster, not merely touching on such words."""
    body = FIGURATIVE.sub(" ", " ".join(texts).lower())
    words = re.findall(r"[a-z']+", body)
    if sum(words.count(w) for w in EPIC) >= 3:                  # the Mahabharata's war is drama, not hard news
        return False
    head = FIGURATIVE.sub(" ", (texts[0] if texts else "").lower())
    headline = re.findall(r"[a-z']+", head) if len(head) < 160 else []
    harm = sum(words.count(w) for w in HARM)
    kinds = [w for w in TROUBLE if w in words]                  # different words: one word said often is a theme, not a report
    total = harm + sum(words.count(w) for w in kinds)
    if total < 3:
        return False
    if any(w in HARM for w in headline):
        return True
    siege = max(sum(words.count(w) for w in kind) for kind in (("war",), ("flood", "floods"), ("violence",)))
    if siege >= 4 and siege * 80 >= len(words):                 # about a real war or flood, though nobody is said to have died
        return True
    dense = total * 150 >= len(words)                           # at least one such word in every 150
    return dense and (harm >= 2 or (harm and len(kinds) >= 2) or len(kinds) >= 3)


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
    return {k: track[k] for k in ("id", "rms", "seconds", "name", "genre") if k in track}


def genre_of(track):
    return track.get("genre") or track["id"]                    # the Mac's own tracks have no genre: each stands alone


def pool_of(track_id, texts, tracks):
    """The tunes that may take turns under this piece: those of the same genre, unless the piece leans clearly to one
    of them (an Italian restaurant gets the bistro tune, a dosa stall the tabla one)."""
    mine = next((t for t in tracks if t["id"] == track_id), None)
    if not mine:
        return []
    mates = [t for t in tracks if genre_of(t) == genre_of(mine)]
    words = re.findall(r"[a-z']+", " ".join(texts).lower())
    lean = sorted(((sum(words.count(w) for w in t.get("lean", [])), t["id"]) for t in mates), reverse=True)
    if len(lean) > 1 and lean[0][0] >= 2 and lean[0][0] >= 2 * lean[1][0]:
        return [lean[0][1]]
    return [t["id"] for t in mates]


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
    if is_grave(texts):
        return dict(clean({"music": False}, len(texts), tracks), why="Grave subject: no music.")
    words = re.findall(r"[a-z']+", " ".join(list(texts) + [texts[0]] * 2).lower())     # the headline counts three times
    count = {w: words.count(w) for w in set(words)}
    tags = {}
    for t in tracks:
        tags.setdefault(genre_of(t), set()).update(t.get("tags", []))
    scores = {g: sum(count.get(w, 0) for w in ws) for g, ws in tags.items()}
    top = max(scores, key=scores.get)
    if scores[top] >= 2:
        best = max((t for t in tracks if genre_of(t) == top), key=lambda t: sum(count.get(w, 0) for w in t.get("tags", [])))["id"]
    else:                                                       # one stray word is not a subject
        best = next((t["id"] for t in tracks if t.get("default")), tracks[0]["id"])
    heads = [i for i, t in enumerate(texts) if i > 1 and len(t) < 60 and len(t.split()) <= 7
             and not re.search(r"[,;:\"\u201c\u201d]", t)]                 # a short line with no comma or quote: a subhead
    quotes = [i for i, t in enumerate(texts) if t[:1] in "\"“‘"]
    return clean({"music": scores[top] >= 3 or any(t.get("default") for t in tracks), "track": best, "intro": True,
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
        cue["pool"] = pool_of(cue["track"], texts, tracks)          # the page lets these take turns (webtune.js)
        if cue["pool"] and cue["track"] not in cue["pool"]:
            cue["track"] = cue["pool"][0]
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
