/* Orator web, 26 Dec 2026 (d): a story that goes on from one photo to another (the user's request: "Turn to page 13" on
   one page, "From page 16" on the other). Loaded before webmark.js, which asks it about the articles outlined on several
   photos and shows what it found. Nothing is sent anywhere: it works on the print already read.

   What tells two halves of a story apart from two stories, on real pages: the notes "Turn to page" and "From page" (often
   too small to be read, so never needed), the headline (the same, reworded, or quite another), and the names and subjects
   both halves speak of. A doubtful pair is left apart: a wrong join is worse than a missing one. */
(() => {
"use strict";
const N = "([0-9०-९IlOo]{1,3})", P = "(?:page|pg|p)\\.?\\s*";
const TO = [new RegExp("\\b(?:turns?\\s+to|jumps?\\s+to|continue[sd]?\\s+(?:on|to)|cont(?:in)?d?\\.?\\s+(?:on|to))\\s+" + P + N + "\\b", "i"),
  new RegExp("(?:शेष|जारी|बाकी)\\s*(?:पेज|पृष्ठ)\\s*" + N + "\\s*पर")];
const FROM = [new RegExp("\\b(?:continue[sd]?\\s+|cont(?:in)?d?\\.?\\s+)?from\\s+" + P + N + "\\b", "i"),
  new RegExp("(?:पेज|पृष्ठ)\\s*" + N + "\\s*(?:का\\s*शेष|से\\s*(?:जारी|आगे))")];
const digits = (t) => +t.replace(/[०-९]/g, (c) => "०१२३४५६७८९".indexOf(c)).replace(/[Il]/g, "1").replace(/[Oo]/g, "0") || 0;
const letters = (t) => String(t || "").replace(/[^\p{L}\p{M}\p{N}]+/gu, "");
function note(text, kinds) {                       // the page such a line names, when the line says little else; 0: it is no such line
  for (const r of kinds) { const m = r.exec(text); if (m && letters(m[0]).length >= 0.7 * letters(text).length) return digits(m[1]) || 0; }
  return 0;
}
const COMMON = new Set(("about above after again against almost along already also although among another around because been before being below between both " +
  "business but came cannot could days does doing down during each early even every executive first five four from full further good government half have having " +
  "here high however india indian into just know last late later least less like likely long made make making many market mint more most much must near need never " +
  "news next number often only other over part people percent person place same said says second seen several shall share should show since some still such take " +
  "than that their them then there these they thing think this those three through time today told took turn under until upon used using very week well were what " +
  "when where which while will with within without would year years your crore lakh million billion rupees page company companies work working world delhi mumbai " +
  "livemint feedback").split(" "));
const words = (t) => (String(t || "").toLowerCase().normalize("NFC").match(/[\p{L}\p{M}]{4,}/gu) || []).filter((w) => !COMMON.has(w)).map((w) => w.slice(0, 6));
const headWords = (t) => (String(t || "").toLowerCase().normalize("NFC").match(/[\p{L}\p{M}\p{N}]{2,}/gu) || [])
  .filter((w) => !/^(the|and|for|its|in|to|of|on|by|at|as|is|an|are|may|can|how|why|what|who|be|or|it|up|off|out|get|gets|has|have|with|from|into|over|after|than|new|says|will|not)$/.test(w)).map((w) => w.slice(0, 6));

// what is known of an article. lines: its print, [x, y, w, h, text]
function signs(title, lines) {
  const s = { to: 0, from: 0, name: letters(title).toLowerCase(), head: new Set(headWords(title)), words: new Map(), prints: new Set() };
  const y0 = Math.min(...lines.map((l) => l[1]), 1), y1 = Math.max(...lines.map((l) => l[1] + l[3]), 0), H = Math.max(0.0001, y1 - y0);
  lines.forEach((l) => {
    const to = note(l[4], TO), from = note(l[4], FROM);
    if (to) { s.to = to; return; }
    if (from) { if (l[1] - y0 < 0.5 * H) s.from = from; return; }
    const t = letters(l[4]).toLowerCase(); if (t.length >= 14) s.prints.add(t);
    words(l[4]).forEach((w) => s.words.set(w, (s.words.get(w) || 0) + 1));
  });
  return s;
}
function heads(a, b) {                             // how much of the shorter headline is in the other: 0 to 1
  const [p, q] = a.head.size <= b.head.size ? [a.head, b.head] : [b.head, a.head];
  if (p.size < 2) return 0;
  return [...p].filter((w) => q.has(w)).length / p.size;
}
const FEW = 8;                                      // as if so many other articles were there: two photos with one article each can still be judged
// how alike what they speak of is: rare words count for more than words found in many articles
function alike(a, b, df, n) {
  const idf = (w) => Math.log((n + FEW) / (df.get(w) || 1)), size = (s) => Math.sqrt([...s.words].reduce((t, [w, c]) => t + ((1 + Math.log(c)) * idf(w)) ** 2, 0));
  let dot = 0; a.words.forEach((c, w) => { if (b.words.has(w)) dot += (1 + Math.log(c)) * (1 + Math.log(b.words.get(w))) * idf(w) ** 2; });
  return dot / ((size(a) * size(b)) || 1);
}
// list: [{ k: photo, id, s: signs }]. -> every pair on two photos, with its measures
function pairs(list) {
  const df = new Map(), out = []; list.forEach((x) => x.s.words.forEach((c, w) => df.set(w, (df.get(w) || 0) + 1)));
  list.forEach((a) => list.forEach((b) => {        // a goes on in b
    if (a.k === b.k) return;
    out.push({ a, b, head: heads(a.s, b.s), text: alike(a.s, b.s, df, list.length) });
  }));
  return out;
}
// a goes on in b? 0: no, or it cannot be told; more: the surer
function sure(p) {
  const { a, b, head, text } = p, A = a.s, B = b.s;
  if ([...B.prints].filter((t) => A.prints.has(t) && !A.name.includes(t) && !B.name.includes(t)).length > 1) return 0;        // the same print twice: overlapping photos, not a continuation
  const sameHead = head >= 0.75 && Math.min(A.head.size, B.head.size) >= 3;
  if (A.from && B.from && A.from === B.from) return 0;                   // both go on from the same page: two stories
  if (A.to && A.to === B.to && !B.from && !A.from) return 0;             // both go on to the same page: two beginnings
  const notes = (A.to ? 1 : 0) + (B.from ? 1 : 0);
  const yes = sameHead ? text >= 0.08 : notes ? (head >= 0.3 ? text >= 0.14 : text >= 0.2) : head >= 0.45 ? text >= 0.2 : !B.head.size ? text >= 0.17 : false;
  return yes ? text + 0.2 * head + 0.1 * notes : 0;
}
// which of the two comes first, when the pair could go either way: more than 0 speaks for a before b
const way = ({ a, b }) => (a.s.to ? 2 : 0) + (b.s.from ? 2 : 0) - (b.s.to && !b.s.from ? 2 : 0) - (a.s.from && !a.s.to ? 2 : 0) + (b.s.head.size ? 0 : 1) - (a.s.head.size ? 0 : 1) + (a.k < b.k ? 0.5 : -0.5);
// The stories that go on: [{ from: id, to: id }]. Each goes on in one place at most, and only where nothing else comes near.
function links(list) {
  const all = pairs(list).map((p) => Object.assign(p, { sure: way(p) > 0 ? sure(p) : 0 })), good = all.filter((p) => p.sure).sort((p, q) => q.sure - p.sure), out = [];
  const root = (id) => { for (let i = 0; i < 50; i++) { const l = out.find((x) => x.to === id); if (!l) return id; id = l.from; } return id; };
  good.forEach((p) => {
    if (out.some((l) => l.from === p.a.id || l.to === p.b.id) || root(p.a.id) === p.b.id) return;
    const rival = good.some((q) => q !== p && (q.a === p.a) !== (q.b === p.b) && q.sure > 0.75 * p.sure);
    if (!rival) out.push({ from: p.a.id, to: p.b.id, p });
  });
  return out;
}
// ------------------------------------------------------------------ the two halves as one text
// The sentence broken off at the foot of one page ends at the head of the other. Its beginning is held back (tail, kept
// with the paragraph before it) until the rest is here, so half a sentence is never read aloud.
const ENDS = /[.!?।…:;](?:["'”’»)\]]|\s)*$/;
const CUT = /\s*(?:\[cut off\]|\(the rest is cut off in the photo\))\s*$/;
const all = (p) => p.sentences.join(" ").trim();
const without = (p, text) => Object.assign({}, p, { sentences: text });
const lastOf = (paras, to) => paras.reduce((n, p, i) => (p.article === to ? i : n), -1);
function offEnd(t) {                               // "… the envy of TURN TO PAGE 13": the note at the very end of a sentence
  for (const r of TO) { const m = new RegExp("(?:" + r.source + ")[\\s.→►▶»>]*$", r.flags).exec(t); if (m) return t.slice(0, m.index).trim(); }
  return t;
}
function offStart(t) {
  for (const r of FROM) { const m = new RegExp("^[\\s◄◀«<]*(?:" + r.source + ")[\\s.:]*", r.flags).exec(t); if (m) return t.slice(m[0].length).trim(); }
  return t;
}
// paras of an article (number `to`) that is known to go on elsewhere, ready for the rest: no "Turn to page", the tail held back
function open(paras, to) {
  const out = paras.slice();
  let at = lastOf(out, to);
  for (let k = at, n = 0; k > 0 && n < 3; k--) {   // the note, as a paragraph of its own near the end
    if (out[k].article !== to || out[k].headline) continue;
    n++; if (note(all(out[k]), TO)) out.splice(k, 1);
  }
  at = lastOf(out, to); if (at < 0 || out[at].headline || out[at].tail) return out;
  const s = out[at].sentences.slice();
  while (s.length > 1 && note(s[s.length - 1], TO)) s.pop();
  s[s.length - 1] = offEnd(s[s.length - 1]).replace(CUT, ""); if (!s[s.length - 1]) s.pop();
  if (!s.length) { out.splice(at, 1); return out; }
  const end = s[s.length - 1];
  if (ENDS.test(end) || end.length < 25) { out[at] = without(out[at], s); return out; }        // a whole sentence, or a name or a credit
  if (s.length > 1) { out[at] = without(out[at], s.slice(0, -1)); out[at].tail = { text: end }; return out; }
  const p = at - 1;                                // the paragraph is nothing but the broken sentence
  if (p < 0 || out[p].article !== to || out[p].headline) { out[at] = without(out[at], s); return out; }
  out[p] = Object.assign({}, out[p], { tail: { text: end, own: Object.assign({}, out[at], { sentences: [] }) } }); out.splice(at, 1);
  return out;
}
// the paragraphs of the rest, as they are joined: no headline (it says the same again) and no "From page"
function rest(paras, title, own) {
  const flatText = (t) => letters(t).toLowerCase(), names = [flatText(title), flatText(own)].filter((t) => t.length > 5);
  const out = paras.filter((p) => !p.headline).map((p) => { const q = Object.assign({}, p); delete q.headline; return q; });
  for (let n = 0; n < 3 && out.length > 1 && (note(all(out[0]), FROM) || names.includes(flatText(all(out[0])))); n++) out.shift();
  for (let k = 1; k < 3 && k < out.length - 1; k++) if (note(all(out[k]), FROM)) { out.splice(k, 1); break; }
  if (out.length) { const s = out[0].sentences.slice(); if (s.length > 1 && note(s[0], FROM)) s.shift(); else s[0] = offStart(s[0]) || s[0]; out[0] = without(out[0], s); }
  return out;
}
const glue = (a, b) => (/[\p{L}]-$/u.test(a) && /^\p{Ll}/u.test(b) ? a.slice(0, -1) + b : a + " " + b);
// paras, with `more` after the last paragraph of article `to`. apart: that paragraph is being read aloud, so it stays as it
// is and the broken sentence begins the next one. -> { paras, at, count, grown }: count new paragraphs, from number at on
function join(paras, to, more, apart) {
  const out = paras.slice(), last = lastOf(out, to), p = out[last], tail = p && p.tail;
  let grown = false; more = more.slice();
  if (tail) {
    const q = out[last] = Object.assign({}, p); delete q.tail;
    const first = more[0], on = first && first.tail, text = first ? [glue(tail.text, first.sentences[0])].concat(first.sentences.slice(1)) : [tail.text];
    // the article's number may have changed since the tail was put aside
    if (tail.own || apart) { const begins = Object.assign({}, tail.own || q, { sentences: text, article: p.article, page: p.page }); if (on) begins.tail = on; if (first) more[0] = begins; else more = [begins]; }
    else { q.sentences = q.sentences.concat(text); if (on) q.tail = on; more.shift(); grown = true; }
  }
  out.splice(last + 1, 0, ...more);
  return { paras: out, at: last + 1, count: more.length, grown };
}
// what was held back for a part that never came is put back
function mend(paras) {
  let out = paras;
  for (let k = 0; k < out.length; k++) if (out[k].tail) {
    const p = Object.assign({}, out[k]), t = p.tail; delete p.tail;
    out = out.slice(); if (t.own) out.splice(k, 1, p, Object.assign({}, t.own, { sentences: [t.text], article: p.article, page: p.page })); else { p.sentences = p.sentences.concat([t.text]); out[k] = p; }
  }
  return out;
}
window.webJoin = { links, signs, open, rest, join, mend, lastOf };
})();
