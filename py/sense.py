# -*- coding: utf-8 -*-
"""Does the article make sense to someone who only hears it? Run after proofreading from the photo (Cloud mode).

Why (5 Dec 2026): even after the column-by-column proofread, a passage could still be garbled or cut off, and the
listener, who cannot see the page, is left with nonsense. The user asked that the AI read the finished article again
for sense and proofread again wherever it does not make sense; and, where a passage still makes no sense, that the AI
repair it, marked on screen as a guess (never a name, a figure or a quotation).

How, article by article:
  1. Read through: the AI reads the article as the listener will hear it and lists passages that do not make sense,
     each with the smallest repair it would make (or none, if it cannot be sure).
  2. Look again: each such passage is found among the lines first recognised on the photo, that stretch is cut out,
     zoomed, and read again on its own.
  3. Decide: the AI compares the passage, the fresh reading from the photo and the repair, and picks the printed
     reading if it now makes sense, else the repair, else leaves it.
  4. Code checks every change: no figure, amount marker or unclear-word marker may change; a repair may bring in no new
     name and may not touch words inside quotation marks; the passage must be found exactly once. A repair (not a
     fresh reading of the print) marks its sentences "repaired", which the page shows as a chip, and the article is
     no longer called double-checked.
"""
import copy
import json
import os
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor

import brain
import extract
import review

MAX_PROBLEMS = 8                      # per article: beyond that, the reading itself is the problem
GAP = re.compile(r"\((?:word|amount) unclear\)")
QUOTES = "\"“”‘’"

READ_SYSTEM = """You check an article before it is read aloud to a listener in India with poor eyesight, who cannot see the page. The text was recognised from photographs of a printed newspaper and has already been proofread once. Read the whole article the way the listener will hear it, and find every passage that does not make sense.

Look for:
- garbled or nonsense words, or a misread word that makes the sentence absurd;
- a sentence that stops mid-way, runs into another, or has its words in a jumbled order;
- a stretch that plainly belongs to a caption, a pull quote or another article, spliced into this one;
- a passage that repeats one before it.
These are NOT problems: unusual but real names, words from other languages, the writer's style, the grammar of a quotation, a figure you merely find surprising, and the markers "(word unclear)" and "(amount unclear)", which are handled elsewhere.

For each problem give:
"para": the paragraph number, as in [P3];
"find": the problem passage copied exactly from that paragraph: the shortest stretch that covers the problem, at most about 40 words, found only once in the paragraph;
"why": under 12 words;
"repair": the same stretch rewritten so that it makes sense, changing as little as possible, or "" if you cannot be sure. A repair never changes, adds or removes a name, a figure, an amount, a date, a "(word unclear)" or "(amount unclear)" marker, or any word inside quotation marks.

Reply with ONLY a JSON object: {"problems": [{"para": 3, "find": "...", "why": "...", "repair": "..."}]}
If the whole article makes sense, reply {"problems": []}."""

LOOK_SYSTEM = """The picture is a crop of a column of a printed newspaper. You are given a passage as a text-recognition tool read it from this column; it does not make sense, probably because words were misread, run together or dropped. Find that passage in the picture and transcribe exactly what is printed for the same stretch, starting and ending at the same places. Copy the print as it is: do not correct, complete or explain it. Ignore captions and text from other columns.

Reply with ONLY a JSON object: {"printed": "..."}. If the passage is not in the picture, reply {"printed": ""}."""

DECIDE_SYSTEM = """You settle passages of a newspaper article that did not make sense, before it is read aloud to a listener who cannot see the page. For each numbered item you get the article's paragraph around it, the passage as it stands ("now"), a fresh reading of the same stretch from the photo ("printed", empty if the photo could not be read again) and a proposed repair ("repair", empty if none).

For each item choose:
"printed" if the fresh reading from the photo makes sense in its paragraph (prefer it: it is what the paper says);
"repair" if the printed reading still does not make sense but the repair does; you may improve the repair, changing as little as possible;
"keep" if neither makes sense, or the passage made sense after all.
A repair never changes, adds or removes a name, a figure, an amount, a date, a "(word unclear)" or "(amount unclear)" marker, or any word inside quotation marks.

Reply with ONLY a JSON object: {"items": [{"id": 1, "use": "printed" or "repair" or "keep", "text": "the chosen wording for the passage (for keep, empty)"}]}"""


def _json(reply):
    m = re.search(r"\{.*\}", reply or "", re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}


def _letters(text):
    return re.sub(r"[^a-z]", "", text.lower())


def _digits(text):
    return re.findall(r"\d+", text)


def _names(text):
    """Capitalised words that are not the first word of a sentence: names, roughly."""
    out = set()
    for m in re.finditer(r"(?<=[^.!?\"“‘(\s])\s+([A-Z][\w'’\-]+)|(?<=[,;:])\s+([A-Z][\w'’\-]+)", text):
        out.add((m.group(1) or m.group(2)).strip("'’"))
    return out


def _quoted(para_text, find):
    """Is the passage (or part of it) inside quotation marks in its paragraph?"""
    if any(q in find for q in QUOTES):
        return True
    before = para_text[:max(0, para_text.find(find))]
    return before.count("“") > before.count("”") or before.count("\"") % 2 == 1


def allowed(find, new, para_text, kind):
    """The code's own checks on a change, whatever the AI said. Returns a reason it is refused, or ""."""
    if not new.strip() or new.strip() == find.strip():
        return "no change"
    if _digits(new) != _digits(find):
        return "a figure would change"
    if GAP.findall(new) != GAP.findall(find):
        return "an unclear-spot marker would change"
    if "₹?" in find and "₹?" not in new:
        return "an unclear amount would change"
    n_old, n_new = len(find.split()), len(new.split())
    if n_new > 1.6 * n_old + 3 or n_new < 0.5 * n_old - 2:
        return "too large a change"
    if kind == "repair":
        if _quoted(para_text, find):
            return "inside a quotation"
        if _names(" " + new) - _names(" " + find):
            return "a name would be added"
    return ""


# ---------------------------------------------------------------- finding the passage on the photo

def _locate(passage, layout):
    """The lines first recognised on the photo that carry this passage: (page, [lines]), or None.
    A line belongs when a stretch of its letters is found in the passage's letters."""
    body = _letters(passage)
    if len(body) < 12:
        return None
    best = None
    for lay in layout or []:
        hits = []
        for l in lay.get("lines") or []:
            key = _letters(l.get("text", ""))
            if len(key) >= 8 and (key[1:9] in body or key[-8:] in body):
                hits.append(l)
            elif 4 <= len(key) < 8 and key in body and hits and abs(l["y"] - hits[-1]["y"]) < 0.04:
                hits.append(l)
        if not hits:
            continue
        # the biggest run of lines that sit together in one column
        hits.sort(key=lambda l: (round(l["x"], 1), l["y"]))
        runs, run = [], [hits[0]]
        for l in hits[1:]:
            p = run[-1]
            if abs(l["x"] - p["x"]) < 0.06 and 0 <= l["y"] - p["y"] < 4 * max(p["h"], 0.01):
                run.append(l)
            else:
                runs.append(run)
                run = [l]
        runs.append(run)
        top = max(runs, key=lambda r: sum(len(x.get("text", "")) for x in r))
        score = sum(len(_letters(x.get("text", ""))) for x in top)
        if best is None or score > best[0]:
            best = (score, lay.get("page", 1), top)
    if not best or best[0] < 0.3 * len(body):
        return None
    _, page, lines = best
    # a line above and below as well, in case the passage starts or ends there
    lay = next((x for x in layout if x.get("page", 1) == page), {})
    x0 = min(l["x"] for l in lines)
    x1 = max(l["x"] + l["w"] for l in lines)
    y0 = min(l["y"] for l in lines)
    y1 = max(l["y"] + l["h"] for l in lines)
    h = max(l["h"] for l in lines)
    near = [l for l in lay.get("lines") or [] if l not in lines and min(x1, l["x"] + l["w"]) - max(x0, l["x"]) > 0.5 * min(l["w"], x1 - x0)
            and (0 < y0 - (l["y"] + l["h"]) < 2.5 * h or 0 < l["y"] - y1 < 2.5 * h)]
    return page, lines + near


def _look_again(item, photos, layout, folder):
    """The passage read again from its stretch of the photo; "" when it could not be."""
    from PIL import Image, ImageOps
    found = _locate(item["find"], layout)
    if not found:
        return ""
    page, lines = found
    path = photos.get(page)
    if not path or not os.path.exists(path):
        return ""
    img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    crop = review.crop_column(img, lines, folder, "sense%d" % item["id"])
    try:
        reply = brain.ask_vision("The passage as it was read:\n\n" + item["find"], crop, LOOK_SYSTEM)
    except brain.BrainError as e:
        if str(e) == "not_signed_in":
            raise
        return ""
    return str(_json(reply).get("printed") or "").strip()


# ---------------------------------------------------------------- the whole check

def _article_paras(doc, n):
    return [i for i, p in enumerate(doc["paras"]) if p.get("article") == n and not p.get("headline")]


def _mark(para, new_text, start):
    """After a repair: the sentences of the paragraph, and which of them hold the repaired words."""
    text = " ".join(para["sentences"])
    sentences = extract.sentences(text)
    marks, pos = set(), 0                # (marks from earlier repairs are found again by their text, by the caller)
    end = start + len(new_text)
    for k, s in enumerate(sentences):
        at = text.find(s, pos)
        if at < 0:
            continue
        if at < end and start < at + len(s):
            marks.add(k)
        pos = at + len(s)
    return sentences, sorted(marks)


def check(doc, photos, progress=lambda message: None):
    """doc: a proofread document (one photo, or several joined). photos: {page number: photo path}.
    Returns (new document, notes)."""
    new = copy.deepcopy(doc)
    articles = new.get("articles") or [{"title": new.get("title", "")}]
    layout = new.get("layout") or []
    notes, verified_lost = [], {}
    folder = tempfile.mkdtemp(prefix="voice_reader_sense_")
    try:
        for n, a in enumerate(articles):
            idx = _article_paras(new, n) if new.get("articles") else [i for i, p in enumerate(new["paras"]) if not p.get("headline")]
            if not idx:
                continue
            title = a.get("title") or "the article"
            progress("Reading “%s” through for sense." % title[:60])
            text = "\n\n".join("[P%d] %s" % (k + 1, " ".join(new["paras"][i]["sentences"])) for k, i in enumerate(idx))
            try:
                problems = _json(brain.ask_claude("Article: %s\n\n%s" % (title, text), system=READ_SYSTEM, model="sonnet")).get("problems") or []
            except brain.BrainError as e:
                if str(e) == "not_signed_in":
                    raise
                notes.append("Sense check – %s: could not be done (%s)." % (title, e))
                continue
            items = []
            for pr in problems[:MAX_PROBLEMS]:
                if not isinstance(pr, dict):
                    continue
                try:
                    k = int(pr.get("para")) - 1
                except (TypeError, ValueError):
                    continue
                find = str(pr.get("find") or "").strip()
                if not (0 <= k < len(idx)) or len(find) < 6:
                    continue
                ptext = " ".join(new["paras"][idx[k]]["sentences"])
                if ptext.count(find) != 1:
                    continue
                items.append({"id": len(items) + 1, "pi": idx[k], "find": find, "why": str(pr.get("why") or "")[:100],
                              "repair": str(pr.get("repair") or "").strip(), "para": ptext})
            if not items:
                continue
            progress("Looking at the photo again for %d passage%s of “%s” that did not make sense."
                     % (len(items), "" if len(items) == 1 else "s", title[:60]))
            with ThreadPoolExecutor(4) as pool:
                printed = list(pool.map(lambda it: _look_again(it, photos, layout, folder), items))
            for it, pr in zip(items, printed):
                it["printed"] = pr
            ask = "\n\n".join("Item %d\nParagraph: %s\nnow: %s\nprinted: %s\nrepair: %s" % (
                it["id"], it["para"], it["find"], it["printed"], it["repair"]) for it in items)
            try:
                decided = _json(brain.ask_claude(ask, system=DECIDE_SYSTEM, model="sonnet")).get("items") or []
            except brain.BrainError as e:
                if str(e) == "not_signed_in":
                    raise
                decided = [{"id": it["id"], "use": "repair", "text": it["repair"]} for it in items if it["repair"]]
            by_id = {it["id"]: it for it in items}
            reread = repaired = 0
            done_log, left = [], []
            for d in decided:
                if not isinstance(d, dict) or d.get("id") not in by_id:
                    continue
                it = by_id.pop(d["id"])
                use, new_words = d.get("use"), str(d.get("text") or "").strip()
                if use not in ("printed", "repair"):
                    left.append("“%s” (%s)" % (it["find"][:70], it["why"] or "does not read right"))
                    continue
                para = new["paras"][it["pi"]]
                ptext = " ".join(para["sentences"])
                refused = allowed(it["find"], new_words, ptext, use) if ptext.count(it["find"]) == 1 else "no longer found"
                if refused:
                    left.append("“%s” (%s; not changed: %s)" % (it["find"][:70], it["why"] or "does not read right", refused))
                    continue
                start = ptext.find(it["find"])
                old_marks = [para["sentences"][k] for k in (para.get("repaired") or []) if k < len(para["sentences"])]
                para["sentences"] = extract.sentences(ptext[:start] + new_words + ptext[start + len(it["find"]):])
                if use == "repair":
                    sentences, marks = _mark(para, new_words, start)
                    para["sentences"] = sentences
                    marks = set(marks) | {k for k, s in enumerate(sentences) if s in old_marks}
                    para["repaired"] = sorted(marks)
                    repaired += 1
                    done_log.append("“%s” → “%s” (AI repair: %s)" % (it["find"], new_words, it["why"] or "did not make sense"))
                else:
                    if old_marks:
                        para["repaired"] = [k for k, s in enumerate(para["sentences"]) if s in old_marks]
                    reread += 1
                    done_log.append("“%s” → “%s” (read again from the photo)" % (it["find"], new_words))
            for it in by_id.values():
                left.append("“%s” (%s)" % (it["find"][:70], it["why"] or "does not read right"))
            said = []
            if reread:
                said.append("%d passage%s read again from the photo" % (reread, "" if reread == 1 else "s"))
            if repaired:
                said.append("%d repaired by the AI (marked “AI repair” in the text: please check against the page)"
                            % repaired)
                verified_lost[n] = repaired
            if said:
                notes.append("Sense check – %s: %s. Changes: %s" % (title, "; ".join(said), "; ".join(done_log)))
            if left:
                notes.append("Sense check – %s: still may not read right, please check against the page: %s"
                             % (title, " | ".join(left)))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    for n, count in verified_lost.items():
        if new.get("articles") and n < len(new["articles"]):
            a = new["articles"][n]
            a["verified"] = False
            why = [w for w in (a.get("why") or []) if "repaired by the AI" not in w]
            a["why"] = why + ["%d passage%s repaired by the AI" % (count, "" if count == 1 else "s")]
    if not notes:
        notes.append("Sense check: every article was read through again and makes sense.")
    new["notes"] = [x for x in new.get("notes", []) if not x.startswith("Sense check")] + notes
    new["senseChecked"] = True
    return new, notes
