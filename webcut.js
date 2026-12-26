/* Orator web, 26 Dec 2026 (b): deleting articles from the list "On this page" (the user's request). Loaded last but two.

   Each title has a Delete; the bar of what is picked has one for several at once. Nothing is asked first: an Undo shows
   above the player, and a line under the list brings any of them back, as long as the document is kept.

   What was deleted waits in doc.bin, so it goes with the document into Recent and the bookshelf. The articles after it
   are numbered afresh; the reading, the bookmarks, the translations and marked articles still on their way are moved
   along with them. A check against the photo that began before the deletion hands back the whole page: what was deleted
   is taken out of that again (strip). A book's chapters are chosen elsewhere (webchap.js) and have no Delete. */
(() => {
"use strict";
const B = window.WEBBOOKS, TR = window.webTr, PICK = window.webPick;
const unit = (n) => (n === 1 ? "article" : "articles");
const plain = (t) => clean(String(t || "")).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
const quoted = (t) => "“" + (clean(t).length > 46 ? clean(t).slice(0, 44) + "…" : clean(t)) + "”";
const allowed = () => !!doc && !doc.book && (doc.articles || []).length > 0;
const start0 = (paras, n) => { const p = paras.find((x) => x.article === n && !x.headline); return plain(p ? p.sentences.join(" ") : "").slice(0, 70); };

// ------------------------------------------------------------------ the document without them, and with them again
// out: article numbers. -> { doc, map: old paragraph -> new (-1: gone), art: old article -> new (-1: gone) }
function without(d, out, marks) {
  const gone = new Set(out), arts = d.articles, ids = idsOf(d), art = [], left = [];
  arts.forEach((a, n) => { art.push(gone.has(n) ? -1 : left.length); if (!gone.has(n)) left.push(a); });
  const next = Object.assign({}, d, { articles: left, paras: [] }), at = [];
  d.paras.forEach((p) => {
    if (p.article != null && gone.has(p.article)) return at.push(-1);
    at.push(next.paras.length); next.paras.push(p.article == null ? p : Object.assign({}, p, { article: art[p.article] }));
  });
  const titles = new Set(left.map((a) => plain(a.title)));
  next.bin = (d.bin || []).concat([...gone].sort((a, b) => a - b).map((n) => {
    const a = arts[n], mine = [], first = [];
    d.paras.forEach((p, i) => { if (p.article === n) { first.push(i); mine.push(Object.assign({}, p, { article: 0 })); } });
    const notes = titles.has(plain(a.title)) ? [] : (next.notes || []).filter((x) => x.includes("“" + clean(a.title) + "”"));
    next.notes = (next.notes || []).filter((x) => !notes.includes(x));       // what the page said about it goes with it
    return { a, paras: mine, notes, after: before(d, ids, n), link: d.links ? d.links[n] || "" : null, docTitle: d.title, mid: window.webMark.idAt(n),
      marks: (marks || []).filter((m) => first.includes(m.pi)).map((m) => Object.assign({}, m, { pi: first.indexOf(m.pi) })) };
  }));
  if (d.links) next.links = d.links.filter((x, n) => !gone.has(n));
  next.title = titled(d, left, arts);
  return { doc: next, map: (i) => (at[i] == null ? -1 : at[i]), art: (n) => (art[n] == null ? -1 : art[n]) };
}
function titled(d, left, before) {                 // a page is often named after its first article, or counts them
  if (/^\d+ web pages$/.test(d.title)) return left.length === 1 ? left[0].title : left.length + " web pages";
  if (/^\d+ articles$/.test(d.title)) return left.length === 1 ? left[0].title : left.length + " articles";
  const is = (a) => plain(a.title) === plain(d.title);
  return before.some(is) && !left.some(is) ? (left.find((a) => !a.box) || left[0]).title : d.title;
}
function idsOf(d) { return d.articles.map((a, n) => plain(a.title) + "|" + start0(d.paras, n)); }
const idOf = (e) => plain(e.a.title) + "|" + start0(e.paras, 0);
// where a deleted article goes: after the nearest one that stood before it (one whose first words were mended since is
// known by its title)
function placeOf(ids, e) {
  const names = ids.map((id) => id.split("|")[0]), place = (id) => (ids.includes(id) ? ids.lastIndexOf(id) : names.lastIndexOf(id.split("|")[0]));
  const near = e.after.slice().reverse().find((id) => place(id) >= 0);
  return near == null ? 0 : place(near) + 1;
}
function before(d, ids, n) {                       // all that stood before article n, those deleted earlier too, in order
  const bin = (d.bin || []).map((e) => [placeOf(ids, e), e]).sort((x, y) => x[0] - y[0] || x[1].after.length - y[1].after.length), out = [];
  for (let i = 0; i <= n; i++) { bin.forEach(([at, e]) => { if (at === i) out.push(idOf(e)); }); if (i < n) out.push(ids[i]); }
  return out;
}
function withAgain(d, e) {                         // one deleted article back in its place
  const n = placeOf(idsOf(d), e);
  const art = (k) => (k >= n ? k + 1 : k), firstAfter = d.paras.findIndex((p) => p.article != null && p.article >= n), at = firstAfter < 0 ? d.paras.length : firstAfter;
  const move = (p) => (p.article == null ? p : Object.assign({}, p, { article: art(p.article) }));
  const next = Object.assign({}, d, { bin: d.bin.filter((x) => x !== e), articles: d.articles.slice() });
  next.articles.splice(n, 0, e.a);
  next.paras = d.paras.slice(0, at).map(move).concat(e.paras.map((p) => Object.assign({}, p, { article: n })), d.paras.slice(at).map(move));
  next.notes = (d.notes || []).concat((e.notes || []).filter((x) => !(d.notes || []).includes(x)));
  if (d.links) { next.links = d.links.slice(); next.links.splice(n, 0, e.link || ""); }
  if (/^\d+ (web pages|articles)$/.test(e.docTitle)) next.title = next.articles.length + e.docTitle.replace(/^\d+/, "");
  else if (n === 0 && plain(e.docTitle) === plain(e.a.title)) next.title = e.docTitle;
  return { doc: next, map: (i) => (i >= at ? i + e.paras.length : i), art, n, at };
}

// ------------------------------------------------------------------ drawing it
let mine = false;                                  // the page is being drawn by this file
function draw(r) {
  r.doc.baseKey = B.key();              // still the same document: its bookmarks and copies
  if (body.classList.contains("sv-side") || body.classList.contains("sv-open")) closeSrc();
  B.remap(r.map); window.webMark.renumber(r.art); TR.renumber(r.art);
  try { clipLen.clear(); } catch (e) {}            // the length of each part's sound is kept by its number
  mine = true; try { window.webSwap(r); } finally { mine = false; }
}
function family(n) {                               // a story and the side boxes tucked under it
  const list = [n], a = doc.articles;
  if (!a[n].box) for (let k = n + 1; k < a.length && a[k].box; k++) list.push(k);
  return list;
}
function cut(list) {
  if (!allowed()) return;
  const out = [...new Set(list.flatMap(family))];
  if (out.length >= doc.articles.length) return say(doc.articles.length === 1 ? "This is the only article left on the page, so it stays." : "That is every article on the page. Leave at least one, or open another document.", true);
  const names = list.map((n) => doc.articles[n].title), boxes = out.length - new Set(list).size;
  const now = qpos >= 0 && queue.length && flat[queue[qpos]] ? flat[queue[qpos]].article : null, wasPlaying = playing;
  const r = without(doc, out, B.marks()), fresh = r.doc.bin.slice(-out.length);
  draw(r);
  const on = now != null && out.includes(now) && qpos >= 0 && queue.length ? doc.articles[flat[queue[qpos]].article] : null;
  const text = "Deleted " + (list.length === 1 ? quoted(names[0]) + (boxes ? " and its " + (boxes === 1 ? "side box" : "side boxes") : "") : out.length + " " + unit(out.length)) + ".";
  undo(text, () => back(fresh));
  say(text + (on && wasPlaying ? " The reading goes on with " + quoted(on.title) + "." : ""));
}
function back(entries) {
  let n = 0;
  if (!doc) return;
  entries.filter((e) => (doc.bin || []).includes(e)).forEach((e) => {
    const r = withAgain(doc, e); draw(r); n++;
    if (proofreading) returned.push(e); else returned = [];
    if (e.marks && e.marks.length) B.addMarks(e.marks.map((m) => Object.assign({}, m, { pi: m.pi + r.at })));
    if (e.mid) window.webMark.back(e.mid, r.n);
  });
  undo("");
  if (n) say(n === 1 ? quoted(entries[0].a.title) + " is back in its place." : n + " articles are back in their places.");
}
// The rest of a deleted article, read from another photo, arrives after it was deleted: it waits with it.
function late(id, add, page) {
  const e = doc && (doc.bin || []).find((x) => x.mid === id); if (!e) return;
  const J = window.webJoin, first = (add.articles || [])[0] || {};
  e.paras = J.join(e.paras.map((p) => Object.assign({}, p, { article: 0 })), 0, J.rest(add.paras, e.a.title, first.title).map((p) => Object.assign({}, p, { article: 0, page }))).paras;
  recentUpdate(doc); B.shelfSave();                // nothing is drawn, so it is kept from here
}

// ------------------------------------------------------------------ a page handed back whole by a check begun earlier
// It holds the articles there were when the check began: those deleted since are taken out of it, and those brought back
// since are put in, as they are here.
let returned = [];                                 // brought back while a check was under way
function find(d, e, taken, kept) {                 // which article of d is e: -1 when it is not there
  const t = plain(e.a.title), s = start0(e.paras, 0), titles = d.articles.map((a) => plain(a.title)), starts = d.articles.map((a, n) => start0(d.paras, n));
  const free = (k) => !taken.includes(k);
  let n = titles.findIndex((x, k) => free(k) && x === t && starts[k].slice(0, 40) === s.slice(0, 40));
  if (n < 0 && s.length > 30) n = starts.findIndex((x, k) => free(k) && x === s && !kept.has(titles[k]));        // its headline was mended
  if (n < 0 && t && !kept.has(t)) n = titles.findIndex((x, k) => free(k) && x === t);                            // its first words were
  return n;
}
function strip(d, bin) {
  const kept = new Set(doc.articles.map((a) => plain(a.title))), out = [], pairs = [];
  bin.forEach((e) => { const n = find(d, e, out, kept); if (n >= 0) { out.push(n); pairs.push([n, e]); } });
  if (!out.length || out.length >= d.articles.length) return Object.assign(d, { bin });
  const r = without(Object.assign({}, d, { bin: [] }), out).doc, fresh = new Map();
  out.slice().sort((x, y) => x - y).forEach((n, k) => { const was = pairs.find((p) => p[0] === n)[1]; fresh.set(was, Object.assign(r.bin[k], { after: was.after, marks: was.marks, mid: was.mid, docTitle: was.docTitle })); });
  r.bin = bin.map((e) => fresh.get(e) || e);
  return Object.assign(d, r);
}
function reconcile(d) {
  if (!d.articles || !d.articles.length) return d;
  const now = doc.bin || [], back1 = returned.filter((e) => !now.includes(e)); returned = [];
  d = strip(d, now);
  back1.forEach((e) => { if (find(d, e, [], new Set()) < 0) { const r = withAgain(Object.assign({}, d, { bin: [e] }), e).doc; r.bin = d.bin; d = Object.assign(d, r); } });
  return d;
}
const pageShow = show;
show = function (d, how) {                         // eslint-disable-line no-global-assign
  const keep = !!(how && how.keep);
  if (!keep) { undo(""); returned = []; }
  if (keep && !mine && doc && d !== doc && d.bin !== doc.bin) d = reconcile(d);
  const out = pageShow.call(this, d, how);
  dress();
  return out;
};
const pageReset = resetToStart;
resetToStart = function () { undo(""); return pageReset.apply(this, arguments); };      // eslint-disable-line no-global-assign
$("home").onclick = resetToStart;
playlistRemove = (n) => cut([n]);                  // eslint-disable-line no-global-assign -- web pages: the same, with Undo, and the reading goes on

const pageMove = playlistMove;
playlistMove = function (n, by) {                  // eslint-disable-line no-global-assign -- the bookmarks move with their page
  const m = n + by, k = (doc && doc.articles || []).length;
  if (k && m >= 0 && m < k && doc.paras.every((p) => p.article != null)) {
    const order = doc.articles.map((a, i) => i); [order[n], order[m]] = [order[m], order[n]];
    const to = []; let at = 0;
    order.forEach((a) => doc.paras.forEach((p, i) => { if (p.article === a) to[i] = at++; }));
    doc.baseKey = B.key(); B.remap((i) => (to[i] == null ? -1 : to[i]));
  }
  return pageMove.apply(this, arguments);
};

// ------------------------------------------------------------------ what is seen
const snack = el("div", "cutsnack hidden"); snack.id = "cutSnack"; snack.setAttribute("role", "status");
const snackText = el("span"), snackBtn = el("button", "", "Undo"); snackBtn.type = "button"; snack.append(snackText, snackBtn); body.appendChild(snack);
let hide = 0;
function undo(text, fn) {
  clearTimeout(hide); snack.classList.toggle("hidden", !text); snackText.textContent = text; snackBtn.onclick = fn || null;
  if (text) hide = setTimeout(() => undo(""), 10000);
}
const line = el("button", "cutline hidden"); line.type = "button"; line.id = "cutLine"; line.onclick = openBin;
(document.querySelector(".pickmore") || $("contentsList")).after(line);
const sheet = B.sheetBox("binSheet", "Deleted articles");
function openBin() {
  const menu = sheet.querySelector(".menu"), bin = (doc && doc.bin) || []; menu.innerHTML = "";
  const add = (label, note, fn) => { const b = el("button"); b.type = "button"; b.append(label); b.appendChild(el("small", "", note)); b.onclick = () => { sheetClose("binSheet"); fn(); }; menu.appendChild(b); };
  bin.forEach((e) => add(clean(e.a.title), "bring back", () => back([e])));
  if (bin.length > 1) add("All " + bin.length, "bring back", () => back(bin.slice()));
  sheetOpen("binSheet");
}
function dress() {
  const bin = (doc && doc.bin) || [], many = allowed() && doc.articles.length > 1;
  line.classList.toggle("hidden", !bin.length);
  line.textContent = bin.length + " " + unit(bin.length) + " deleted · Bring back";
  document.body.classList.toggle("cancut", many);
  if (!many) return;
  [...$("contentsList").children].forEach((li, n) => {
    const foot = li.querySelector(".pickfoot"); if (!foot || foot.querySelector(".plctl, .cutone")) return;
    const b = el("button", "cutone", "Delete"); b.type = "button"; b.setAttribute("aria-label", "Delete " + clean(doc.articles[n].title));
    b.onclick = (e) => { e.stopPropagation(); cut([n]); };
    foot.appendChild(b);
  });
}
const px = el("button", "px", "Delete"); px.type = "button"; px.onclick = () => cut(PICK.whole());
document.querySelector("#pickBar .pt").before(px);
window.webCut = { cut, back, late, bin: () => (doc && doc.bin) || [] };
})();
