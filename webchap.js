/* Orator web, 13 Dec 2026 (c): choosing which chapters of a book to open.
   A book (PDF, EPUB or Word, two or more chapters) no longer opens whole. Its chapters are listed first; only the ones
   ticked are opened, shown, read and kept (in Recent and on the bookshelf). The whole book waits on this phone, unopened,
   so "Add chapters" brings more in without uploading it again. A scanned book with its own contents is asked about
   before Google reads anything (webapi.js), and only those pages are read.
   Loaded last of all, so its "show" runs before the others' (it decides what is shown). */
(() => {
"use strict";
const B = window.WEBBOOKS;
const OPENING = "Opening pages";

// ------------------------------------------------------------------ whole books, kept aside on this phone
let dbp = null;
function db() {
  if (!dbp) dbp = new Promise((res, rej) => {
    const r = indexedDB.open("orattrrr-books", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("full", { keyPath: "key" });
    r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
  });
  return dbp;
}
async function op(mode, fn) {
  const d = await db();
  return new Promise((res, rej) => {
    const tx = d.transaction("full", mode), out = fn(tx.objectStore("full"));
    tx.oncomplete = () => res(out && out.result); tx.onerror = () => rej(tx.error); tx.onabort = () => rej(tx.error);
  });
}
const getFull = (k) => op("readonly", (s) => s.get(k)).catch(() => null);
function shelfKeys() {                             // books on the bookshelf keep their whole copy, however old
  return new Promise((res) => {
    const r = indexedDB.open("orattrrr-shelf", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("books", { keyPath: "key" });
    r.onerror = () => res(new Set());
    r.onsuccess = () => {
      try {
        const q = r.result.transaction("books", "readonly").objectStore("books").getAll();
        q.onsuccess = () => res(new Set((q.result || []).map((x) => x.doc && x.doc.fullKey).filter(Boolean)));
        q.onerror = () => res(new Set());
      } catch (e) { res(new Set()); }
    };
  });
}
async function putFull(rec) {                      // the 15 books used most recently are kept, and those on the bookshelf
  await op("readwrite", (s) => s.put(rec));
  const all = (await op("readonly", (s) => s.getAll()).catch(() => [])) || [], kept = await shelfKeys();
  const old = all.sort((a, b) => b.used - a.used).slice(15).filter((r) => !kept.has(r.key));
  if (old.length) await op("readwrite", (s) => old.forEach((r) => s.delete(r.key))).catch(() => {});
}

// ------------------------------------------------------------------ the chapters chosen, as a document of their own
// 20 Dec 2026: a part that is not a chapter (copyright and reprints, contents, a note of thanks, an index...) carries
// "extra" (books.py). It is listed apart, at the foot, unticked, and never read unless ticked.
const isExtra = (a) => !!(a && a.extra);
const chapterCount = (d) => (d.articles || []).filter((a) => a.title !== OPENING && !isExtra(a)).length;
const extraCount = (d) => (d.articles || []).filter(isExtra).length;
const isWholeBook = (d) => !!(d && d.book && !d.fullKey && !d.scanBook && (chapterCount(d) >= 2 || (chapterCount(d) >= 1 && extraCount(d) >= 1)));
function lengthOf(d, a) {                          // characters in chapter a
  return d.paras.reduce((n, p) => n + (p.article === a ? p.sentences.join(" ").length : 0), 0);
}
function subset(full, chosen, fullKey) {
  const keep = [...new Set(chosen)].sort((a, b) => a - b), at = new Map(keep.map((a, n) => [a, n]));
  const d = Object.assign({}, full);
  d.paras = []; d.gpi = [];
  full.paras.forEach((p, i) => {
    if (p.article != null && !at.has(p.article)) return;
    const q = Object.assign({}, p);
    if (p.article != null) q.article = at.get(p.article);
    d.paras.push(q); d.gpi.push(i);
  });
  d.articles = keep.map((a) => full.articles[a]);
  d.pages = [...new Set(d.paras.map((p) => p.page))].sort((a, b) => a - b);
  d.fullKey = fullKey; d.chosen = keep; d.allChapters = full.articles.length;
  const open = keep.filter((a) => full.articles[a].title !== OPENING && !isExtra(full.articles[a])).length, total = chapterCount(full);
  d.notes = (full.notes || []).filter((n) => !/^Split into \d+ chapter/.test(n));
  if (open < total) d.notes = d.notes.concat(open + " of the book's " + total + " chapters " + (open === 1 ? "is" : "are") + " open. The others are kept on this phone, unopened: press Add chapters to open more.");
  const shut = full.articles.filter((a, k) => isExtra(a) && !at.has(k)).length;
  if (shut) d.notes = d.notes.concat(shut + " part" + (shut === 1 ? "" : "s") + " that " + (shut === 1 ? "is" : "are") + " not a chapter (copyright and printing details, contents, thanks, index and the like) " + (shut === 1 ? "is" : "are") + " left out. Add chapters lists " + (shut === 1 ? "it" : "them") + ".");
  return d;
}
// A scanned book chosen before it was read: its places are kept by page and line on the page, so they last.
function markScanned(d) {
  const per = {};
  d.gpi = d.paras.map((p) => { per[p.page] = (per[p.page] || 0) + 1; return p.page * 1000 + per[p.page] - 1; });
  const b = d.scanBook;
  d.fullKey = "scan-" + B.docKey({ title: b.name + "|" + b.size + "|" + b.pages, paras: [] });
  d.chosen = b.chosen.slice(); d.allChapters = b.chapters.length;
  d.notes = (d.notes || []).filter((n) => !/^Split into \d+ chapter/.test(n));
  const open = b.chosen.length;
  if (open < b.chapters.length) d.notes = (d.notes || []).concat(open + " of the book's " + b.chapters.length + " parts " + (open === 1 ? "is" : "are") + " read and open. Press Add chapters to have Google read more (pages read before are not read again).");
}

// ------------------------------------------------------------------ the list to choose from
const sheet = B.sheetBox("chapSheet", "Choose chapters");
sheet.classList.add("chapsheet");
let waiting = null, then = null;                 // then: { listen, lang } chosen with the last pick
function settle(v) { const w = waiting; waiting = null; if (w) w(v); }
sheet.addEventListener("click", (e) => { if (e.target === sheet || e.target.hasAttribute("data-close-sheet")) settle(null); });
// items: [{ title, note }]; opts: { intro, ticked: Set of indices, adding }. Resolves with the indices ticked, or null.
function pick(items, opts) {
  settle(null);
  const menu = sheet.querySelector(".menu"); menu.innerHTML = "";
  const ticked = new Set(opts.ticked || []);
  if (opts.intro) menu.appendChild(el("p", "soft chapintro", opts.intro));
  const quick = el("div", "chapquick");
  const all = el("button", "btn", "Tick all"), none = el("button", "btn", "Clear");
  all.type = none.type = "button";
  quick.append(all, none); menu.appendChild(quick);
  const list = el("div", "chaplist"), boxes = [];
  items.forEach((it, k) => {
    if (it.extra && !(k && items[k - 1].extra)) {     // the parts that are not chapters, under a heading of their own
      const h = el("div", "chapgroup"); h.append(el("b", "", "Not chapters"), el("small", "", "Copyright, contents, thanks, index and the like. Not read unless ticked."));
      list.appendChild(h);
    }
    const row = el("label", "chaprow" + (it.extra ? " chapextra" : ""));
    const c = document.createElement("input"); c.type = "checkbox"; c.checked = ticked.has(k); boxes.push(c);
    const t = el("span", "chapt"); t.append(el("b", "", it.title)); if (it.note) t.append(el("small", "", it.note));
    row.append(c, t); list.appendChild(row);
    c.onchange = paint;
  });
  menu.appendChild(list);
  // 21 Dec 2026: what to do with the ticked chapters, always in sight at the foot of the sheet (the old "Open" button
  // sat below the whole list, out of sight): listen, in the language chosen here (translated as it is read), or only open.
  const bar = el("div", "chapbar"), go = el("button", "cta"); go.type = "button";
  const row = el("div", "chapbarrow"), langBox = el("label", "chaplang"), lang = document.createElement("select");
  langBox.append(el("span", "", "Show and read in"), lang);
  [...$("narrate").options].forEach((o) => { const x = new Option(o.textContent.replace(" (as written)", ""), o.value); x.disabled = o.disabled; lang.appendChild(x); });
  lang.value = opts.adding && doc ? narrate() : "";
  if (lang.selectedIndex < 0) lang.value = "";
  const only = el("button", "chaponly", "Only open"); only.type = "button";
  row.append(langBox, only); bar.append(go, row); menu.appendChild(bar);
  lang.onchange = paint;
  function paint() {
    const n = boxes.filter((b) => b.checked).length, word = n === 1 ? " chapter" : " chapters";
    go.disabled = only.disabled = !n;
    const tongue = lang.value ? " in " + lang.options[lang.selectedIndex].textContent : "";
    go.textContent = !n ? "Tick the chapters you want" : "Listen to " + (n === items.length && n > 1 ? "all " : "") + n + word + tongue;
  }
  all.textContent = items.some((it) => it.extra) ? "Tick all chapters" : "Tick all";
  all.onclick = () => { boxes.forEach((b, k) => { b.checked = !items[k].extra || b.checked; }); paint(); };
  none.onclick = () => { boxes.forEach((b) => { b.checked = false; }); paint(); };
  paint();
  return new Promise((resolve) => {
    waiting = resolve;
    const done = (listen) => { const got = boxes.map((b, k) => (b.checked ? k : -1)).filter((k) => k >= 0); then = { listen, lang: lang.value }; sheetClose("chapSheet"); settle(got); };
    go.onclick = () => done(true);
    only.onclick = () => done(false);
    sheetOpen("chapSheet");
    sheet.querySelector(".bsheet").scrollTop = 0;
  });
}
window.webPickChapters = (items, opts) => pick(items, opts || {});
window.__chapThen = () => { const t = then; then = null; return t; };
// The chapters first, numbered as the book counts them; then the parts that are not chapters. Returned with "at": the
// article each row stands for, so a choice is told in the book's own numbers whatever the order shown.
function itemsOf(full) {
  let num = 0;
  const rows = full.articles.map((a, k) => {
    const chars = lengthOf(full, k), bits = [];
    if (a.page && full.pages && full.pages.length > 1) bits.push("page " + a.page);
    bits.push(minutes(chars, true));
    if (isExtra(a)) return { at: k, extra: a.extra, title: clean(a.title), note: bits.join(" · ") };
    return { at: k, title: a.title === OPENING ? "Opening pages" : ++num + ". " + clean(a.title), note: bits.join(" · ") };
  });
  return rows.filter((r) => !r.extra).concat(rows.filter((r) => r.extra));
}
const asArticles = (rows, got) => (got ? got.map((i) => rows[i].at) : got);
// Listen was pressed: the chapters just opened are read at once, in the language chosen, with no "Begin listening" sheet.
let holdDisc = 0;
const pageDisc = openDisc;
openDisc = function () { if (Date.now() < holdDisc) return undefined; return pageDisc.apply(this, arguments); };   // eslint-disable-line no-global-assign
function listen(how, art) {
  if (!how || !how.listen) return;
  holdDisc = Date.now() + 4000;
  setTimeout(() => {
    if (!doc) return;
    if (!privacy) webCloud();
    if (how.lang !== narrate()) { $("narrate").value = how.lang; if ($("narrate").onchange) $("narrate").onchange(); }
    sheetClose("disc");
    if (!trReady()) { say(whyNotReady()); holdDisc = 0; pageDisc(); return; }
    npOpen();
    if (art > 0) readArticle(art); else $("readAll").click();
  }, 400);
}
const asRows = (rows, arts) => new Set(rows.map((r, i) => (arts.has(r.at) ? i : -1)).filter((i) => i >= 0));

// ------------------------------------------------------------------ a book arrives: choose first
const pageShow = show;
show = function (d, how) {                         // eslint-disable-line no-global-assign
  how = how || {};
  const scanned = !!(d && d.scanBook && !d.fullKey);
  if (scanned) markScanned(d);
  if (how.keep || how.restore || !isWholeBook(d)) {
    const out = pageShow.call(this, d, how); paintAdd();
    if (scanned && !how.keep && !how.restore && then) { const after = then; then = null; listen(after, 0); }   // chosen before Google read it
    return out;
  }
  chooseFirst(d, how);
  return undefined;
};
async function chooseFirst(full, how) {
  const fullKey = B.docKey(full), kind = pendingKind;
  heroBusy("Choose the chapters to open…");
  putFull({ key: fullKey, title: full.title, doc: B.slim(full), used: Date.now() }).catch(() => {});
  const rows = itemsOf(full), x = extraCount(full);
  const got = asArticles(rows, await pick(rows, {
    intro: "“" + clean(full.title) + "” has " + chapterCount(full) + " chapter" + (chapterCount(full) === 1 ? "" : "s") + (x ? ", and " + x + " other part" + (x === 1 ? "" : "s") + " listed at the foot (copyright, contents, thanks, index and the like), which " + (x === 1 ? "is" : "are") + " not read unless you tick " + (x === 1 ? "it" : "them") : "") + ". Tick the chapters to open now: only they are shown, read and kept. The rest wait on this phone, unopened; press Add chapters to open more later.",
  }));
  if (!got) { resetZone(); say("Nothing was opened. Choose the book again to pick its chapters."); return; }
  pendingKind = kind;
  const after = then; then = null;
  show(subset(full, got, fullKey), how);
  listen(after, 0);
}

// ------------------------------------------------------------------ opening more (or fewer) chapters later
const addBtn = el("button", "btn chapadd"); addBtn.type = "button"; addBtn.id = "chapAdd";
addBtn.onclick = () => addChapters();
const contentsHead = $("contents").querySelector("h2");
contentsHead.after(addBtn);
function paintAdd() {
  const d = doc, shut = d && d.allChapters ? d.allChapters - (d.chosen || []).length : 0;
  addBtn.classList.toggle("hidden", !(d && (d.fullKey || d.scanBook) && d.allChapters));
  addBtn.textContent = shut > 0 ? "Add chapters (" + shut + " more)" : "Change chapters";
}
async function addChapters(extra, then) {
  if (!doc || !doc.allChapters) return;
  if (doc.scanBook) return addScanned(extra, then);
  const rec = await getFull(doc.fullKey);
  if (!rec) return say("The whole book is no longer kept on this phone (the 15 used most recently are). Open the book file again to choose its chapters.", true);
  const full = rec.doc;
  const rows = itemsOf(full);
  const got = extra ? [...new Set(doc.chosen.concat(extra))] : asArticles(rows, await pick(rows, {
    intro: "Tick the chapters to have open. Those already open are ticked; untick one to close it (it stays on this phone).", ticked: asRows(rows, new Set(doc.chosen)), adding: true }));
  if (!got || !got.length) return;
  rec.used = Date.now(); putFull(rec).catch(() => {});
  const after = extra ? null : window.__chapThen(), before = new Set(doc.chosen);   // (`then` here is the callback)
  stop();
  show(subset(full, got, doc.fullKey), { keep: true });
  const sorted = [...new Set(got)].sort((a, b) => a - b), fresh = sorted.findIndex((a) => !before.has(a));
  listen(after, Math.max(0, fresh));
  if (B.onShelf()) B.shelfAdd();                   // the bookshelf keeps the chapters now open
  const n = got.filter((a) => full.articles[a].title !== OPENING && !isExtra(full.articles[a])).length;
  say(n + " of the book's " + chapterCount(full) + " chapters " + (n === 1 ? "is" : "are") + " open now.");
  if (then) then();
}
// A scanned book: its file is not kept (it can be large), so it is chosen again; pages Google read before are not read
// again (the reading engine keeps what it was told).
const again = document.createElement("input"); again.type = "file"; again.accept = ".pdf,application/pdf"; again.hidden = true;
document.body.appendChild(again);
let againWant = null;
async function addScanned(extra, then) {
  const b = doc.scanBook;
  const got = extra ? [...new Set(b.chosen.concat(extra))] : await pick(b.chapters.map((c) => ({ title: c.title, note: c.to > c.page ? "pages " + c.page + "–" + c.to : "page " + c.page })), {
    intro: "Tick the parts to have open. Google reads only pages it has not read before (each new page is one of your free 1,000 a month). Then choose the same PDF again: the scan itself is not kept on this phone.",
    ticked: new Set(b.chosen), adding: true });
  if (!got || !got.length) return;
  againWant = { chosen: got.sort((x, y) => x - y), name: b.name, size: b.size, then, after: extra ? null : window.__chapThen(), before: new Set(b.chosen) };
  say("Now choose “" + b.name + "” again.");
  again.click();
}
again.onchange = async () => {
  const f = again.files[0]; again.value = "";
  const want = againWant; againWant = null;
  if (!f || !want) return;
  if (f.size !== want.size) return say("That is a different file from “" + want.name + "”. Choose the same PDF.", true);
  stop(); f.chosenChapters = want.chosen;
  heroBusy("Reading the chosen pages…");
  try {
    const d = await (await sendFile(f)).json();
    if (d.error) throw new Error(d.error);
    markScanned(d);
    show(d, { keep: true });
    if (B.onShelf()) B.shelfAdd();
    resetZone();
    listen(want.after, Math.max(0, want.chosen.findIndex((k) => !want.before.has(k))));
    if (want.then) want.then();
  } catch (e) { heroFail(e.message); say(e.message, true); }
};
// from a bookmark or "where you stopped" in a chapter that is not open: open it too, and read on from there
window.webChapOpen = async (g, si) => {
  if (!doc || !doc.allChapters) return;
  const there = () => { const pi = doc.gpi ? doc.gpi.indexOf(g) : -1; if (pi >= 0) { playFrom(pi, si || 0); npOpen(); } };
  if (doc.scanBook) {
    const page = Math.floor(g / 1000), k = doc.scanBook.chapters.findIndex((c) => page >= c.page && page <= c.to);
    if (k >= 0) return addScanned([k], there);
    return;
  }
  const rec = await getFull(doc.fullKey); if (!rec) return addChapters();
  const p = rec.doc.paras[g];
  if (p && p.article != null) return addChapters([p.article], there);
};

const moreOpen = openMore;
openMore = function () {                           // eslint-disable-line no-global-assign
  moreOpen.apply(this, arguments);
  if (!doc || !doc.allChapters) return;
  const list = $("moreList"), first = list.children[1] || null;
  const b = el("button"); b.type = "button"; b.append("Add chapters");
  const shut = doc.allChapters - (doc.chosen || []).length;
  b.appendChild(el("small", "", shut > 0 ? shut + " more" : "all open"));
  b.onclick = () => { sheetClose("moreSheet"); addChapters(); };
  list.insertBefore(b, first);
};
$("moreBtn").onclick = openMore;
paintAdd();
})();
