# -*- coding: utf-8 -*-
"""Is this text from a photo safe to read aloud as the printed article? (Data consistency comes first.)

Two things are decided here, article by article, for text that was recognised from a photo or a scan:
  - verified: has the article been checked against the print? A first reading on its own is never verified.
    The Cloud proofread marks an article verified only when its second reading agrees with the first and every
    figure was confirmed by both. In Private and Masked modes nothing can verify it: the listener confirms it by hand.
  - issues: signs that the article is not a clean article at all (table figures mixed into the text, text broken into
    fragments). Such an article is held back and cannot be confirmed by hand: only a proofread or a better photo can mend it.
"""
import re

DECIMAL = re.compile(r"^-?\d+\.\d{1,2}$")


def _text(p):
    return " ".join(p["sentences"]) if isinstance(p, dict) else str(p)


def article_issues(paragraphs):
    """paragraphs: the texts of an article's body paragraphs. Returns a list of plain-language problems."""
    paras = [t.strip() for t in paragraphs if t and t.strip()]
    if len(paras) < 3:
        return []
    issues = []
    numeric = 0
    table_runs = 0
    for t in paras:
        toks = t.replace(",", " ").split()
        nums = [w for w in toks if DECIMAL.match(w) or w in ("-", "–", "—")]
        if toks and len(nums) >= 0.6 * len(toks) and any(DECIMAL.match(w) for w in nums):
            numeric += 1
        if sum(1 for w in toks if DECIMAL.match(w)) >= 2 and len(toks) <= 12 or re.search(r"\b\d+\.\d{2}\s+\d+\.\d{2}\b", t):
            table_runs += 1
    if numeric >= 2 or table_runs >= 1:
        issues.append("figures from a table seem to be mixed into the text")
    fragments = sum(1 for t in paras if len(t) < 40 or t[-1] not in ".!?\"”’:;)")
    if len(paras) >= 5 and fragments >= 0.4 * len(paras):
        issues.append("the text is broken into fragments, so sentences may be out of order")
    return issues


def annotate(doc):
    """Add `verified` and `issues` to each article of a document recognised from a photo or scan (in place)."""
    ocr = any(p.get("ocr") for p in doc.get("paras") or [])
    if not ocr:
        return doc
    arts = doc.get("articles") or []
    if not arts:
        doc.setdefault("verified", False)
        return doc
    for n, a in enumerate(arts):
        body = [_text(p) for p in doc["paras"] if p.get("article") == n and not p.get("headline") and not p.get("figure")]
        a["issues"] = article_issues(body)
        a.setdefault("verified", False)
    return doc
