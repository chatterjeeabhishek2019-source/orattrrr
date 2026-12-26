/* Orator web, 9 Dec 2026: ticking a whole chapter, bookmarks (resume, marks, the bookshelf), saving the audio, and the
   rest of what keeps a locked phone reading. Loaded after webui.js, so it can use the page's own names. */
(() => {
"use strict";
const WEB = window.ORATTRRR_WEB;

// ------------------------------------------------------------------ a locked phone: the signature is ready in memory
// The signature plays in the main player (build.py). Kept here as in-memory copies, so a locked phone never has to
// fetch it at the moment it is needed.
window.WEBSIG = {};
["open", "close", "turn"].forEach((k) => {
  fetch(sigUrl(k)).then((r) => (r.ok ? r.blob() : null)).then((b) => { if (b) WEBSIG[k] = URL.createObjectURL(b); }).catch(() => {});
});
// iPhone (Safari 16.4+): this page plays like a music app, through the silent switch and in the background
try { if (navigator.audioSession) navigator.audioSession.type = "playback"; } catch (e) {}
if ("mediaSession" in navigator) {
  const on = (a, fn) => { try { navigator.mediaSession.setActionHandler(a, fn); } catch (e) {} };
  on("seekbackward", () => step(-1));
  on("seekforward", () => step(1));
  on("stop", () => stop());
}

// ------------------------------------------------------------------ small helpers
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) : d; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} },
};
function docKey(d) {                                // the same document opened again gets the same key
  if (d.baseKey) return d.baseKey;                   // something was added to it: still the same document (webadd.js)
  if (d.fullKey) return d.fullKey;                   // chapters chosen from a book: the book's own key (webchap.js)
  const text = d.title + "|" + d.paras.length + "|" + d.paras.slice(0, 12).map((p) => p.sentences.join(" ")).join(" ").slice(0, 600);
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) { h ^= text.charCodeAt(i); h = Math.imul(h, 16777619); }
  return (h >>> 0).toString(36) + d.paras.length.toString(36);
}
const partName = (n) => (doc && doc.articles && doc.articles[n] ? clean(doc.articles[n].title) : "");
function where(pi) {                                 // "Chapter 3 · page 41"
  const p = doc.paras[pi]; if (!p) return "";
  const bits = [];
  if (p.article != null) bits.push(partName(p.article));
  if (doc.pages && doc.pages.length > 1) bits.push("page " + p.page);
  return bits.join(" · ");
}
function snippet(pi, si) { const t = ((doc.paras[pi] || {}).sentences || [])[si] || ""; return t.length > 70 ? t.slice(0, 68) + "…" : t; }
function spanAt(pi, si) { return document.querySelector('#doc .s[data-pi="' + pi + '"][data-si="' + si + '"]'); }
function playFrom(pi, si) {                          // what a touch on that sentence does: read on from there
  const s = spanAt(pi, si) || spanAt(pi, 0);
  if (!s) return say("That place is no longer in this document.", true);
  if (editing) $("editMode").click();
  if (!privacy) webCloud();
  s.scrollIntoView({ block: "center", behavior: "smooth" });
  s.click();
}
function nowAt() {                                   // the sentence being read, or null
  if (qpos < 0 || !queue.length) return null;
  const f = flat[queue[qpos]], span = f && f.els[Math.min(f.els.length - 1, sentNow())];
  return span ? { pi: +span.dataset.pi, si: +span.dataset.si } : null;
}
const sheetBox = (id, kick) => {
  const sc = document.createElement("div"); sc.className = "scrim"; sc.id = id;
  sc.innerHTML = '<div class="bsheet" role="dialog" aria-modal="true"><div class="grab"></div><div class="kick cap"></div><div class="menu"></div><button class="ghostcta" type="button" data-close-sheet>Close</button></div>';
  sc.querySelector(".kick").textContent = kick; sc.querySelector(".bsheet").setAttribute("aria-label", kick);
  sc.addEventListener("click", (e) => { if (e.target === sc || e.target.hasAttribute("data-close-sheet")) sheetClose(id); });
  body.appendChild(sc);
  return sc;
};

// ------------------------------------------------------------------ ticking a title ticks everything under it
// A chapter's (or article's) title box ticks all its paragraphs; a heading in a document without chapters ticks the
// paragraphs up to the next heading. The title box shows a dash when only some are ticked.
function groupOf(pi) {
  const p = doc.paras[pi];
  if (p.article != null && (p.headline || doc.articles)) {
    if (!p.headline && !isHeading(p)) return null;
    if (p.headline) return doc.paras.map((q, i) => (q.article === p.article ? i : -1)).filter((i) => i >= 0);
  }
  if (!(p.headline || isHeading(p))) return null;
  const out = [pi];
  for (let i = pi + 1; i < doc.paras.length; i++) {
    const q = doc.paras[i];
    if (q.headline || isHeading(q) || (p.article != null && q.article !== p.article)) break;
    out.push(i);
  }
  return out;
}
const boxFor = (pi) => document.querySelector('.para .box[data-para="' + pi + '"]');
function paintHeads() {
  if (!doc) return;
  doc.paras.forEach((p, pi) => {
    if (!(p.headline || isHeading(p))) return;
    const g = groupOf(pi), b = boxFor(pi); if (!g || !b || g.length < 2) return;
    const on = g.filter((i) => { const x = boxFor(i); return x && x.checked; }).length;
    b.checked = on === g.length; b.indeterminate = on > 0 && on < g.length;
  });
  paintContents();
}
document.addEventListener("change", (e) => {
  const b = e.target;
  if (!doc || !b.classList || !b.classList.contains("box") || b.dataset.para == null) return;
  const g = groupOf(+b.dataset.para);
  if (g && g.length > 1) g.forEach((i) => { const x = boxFor(i); if (x) x.checked = b.checked; });
  paintHeads(); tickChanged();
});
$("selectAll").addEventListener("change", () => setTimeout(paintHeads, 0));
// the contents list gets a box per chapter too: the quickest way to choose chapters on a phone
function paintContents() {
  if (!doc || !doc.articles) return;
  document.querySelectorAll("#contentsList .cbox").forEach((c) => {
    const n = +c.dataset.art, mine = [...document.querySelectorAll(".para .box")].filter((x) => doc.paras[+x.dataset.para].article === n);
    const on = mine.filter((x) => x.checked).length;
    c.checked = mine.length > 0 && on === mine.length; c.indeterminate = on > 0 && on < mine.length;
  });
}
function decorateContents() {
  if (!doc || !doc.articles) return;
  [...$("contentsList").children].forEach((li, n) => {
    if (li.querySelector(".cbox")) return;
    const c = document.createElement("input"); c.type = "checkbox"; c.className = "box cbox"; c.dataset.art = n;
    c.setAttribute("aria-label", "Tick " + (doc.book ? "chapter" : "article") + " " + (n + 1));
    c.onchange = () => {
      document.querySelectorAll(".para .box").forEach((x) => { if (doc.paras[+x.dataset.para].article === n) x.checked = c.checked; });
      paintHeads(); tickChanged();
    };
    li.classList.add("ticks"); li.prepend(c);
  });
  paintContents();
}
new MutationObserver(decorateContents).observe($("contentsList"), { childList: true });
$("readTicked").addEventListener("click", () => { if (doc && doc.book) npOpen(); });

// ------------------------------------------------------------------ bookmarks: where you stopped, and marks by hand
// Places are kept by the paragraph's number in the whole book (13 Dec 2026 c), so opening more of its chapters, which
// numbers the open paragraphs afresh, moves no bookmark. G: open paragraph -> the book's; L: the book's -> open (-1: shut).
const G = (pi) => (doc && doc.gpi ? doc.gpi[pi] : pi);
const L = (g) => (doc && doc.gpi ? doc.gpi.indexOf(g) : g);
const PLACES = "orattrrr.places", MARKS = "orattrrr.marks";
let key = null, lastSaved = 0;
function savePlace(force) {
  if (!doc || !key) return;
  const at = nowAt(); if (!at) return;
  if (!force && Date.now() - lastSaved < 4000) return;
  lastSaved = Date.now();
  const all = store.get(PLACES, {});
  all[key] = { pi: G(at.pi), si: at.si, when: Date.now(), title: doc.title, where: where(at.pi) };
  const keys = Object.keys(all).sort((a, b) => all[b].when - all[a].when);
  keys.slice(200).forEach((k) => delete all[k]);           // the 200 most recent documents
  store.set(PLACES, all);
  shelfTouch(at);
}
player.addEventListener("timeupdate", () => { if (playing && !interlude) savePlace(false); });
player.addEventListener("pause", () => savePlace(true));
document.addEventListener("visibilitychange", () => { if (document.hidden) savePlace(true); });

function resumeCard() {
  const old = $("resumeBox"); if (old) old.remove();
  if (!doc || !key) return;
  const p = store.get(PLACES, {})[key];
  if (!p || (p.pi === 0 && p.si === 0)) return;
  const pi = L(p.pi);
  if (pi < 0 && !window.webChapOpen) return;
  if (pi >= 0 && !doc.paras[pi]) return;
  const box = el("div", "note resume"); box.id = "resumeBox";
  const txt = el("span", "", pi >= 0 ? "You stopped at " + (p.where ? p.where + ": " : "") + "“" + snippet(pi, p.si) + "”, " + ago(p.when) + "."
    : "You stopped in " + (p.where || "a chapter") + ", " + ago(p.when) + ". That chapter is not open now.");
  const go = el("button", "btn primary", pi >= 0 ? "Continue listening" : "Open that chapter too"); go.type = "button";
  go.onclick = () => { box.remove(); if (pi >= 0) { playFrom(pi, p.si); npOpen(); } else window.webChapOpen(p.pi, p.si); };
  const x = el("button", "btn", "Start from the beginning"); x.type = "button"; x.onclick = () => box.remove();
  box.append(txt, el("span", "row")); box.lastChild.append(go, x);
  $("notes").before(box);
}

function marksHere() { return (store.get(MARKS, {})[key] || []); }
function setMarks(list) { const all = store.get(MARKS, {}); if (list.length) all[key] = list; else delete all[key]; store.set(MARKS, all); paintMarkBtn(); }
function addMark() {
  if (!doc) return;
  const at = nowAt() || (() => {                          // not reading: the sentence at the middle of the screen
    const spans = [...document.querySelectorAll("#doc .s")], mid = innerHeight / 2;
    const s = spans.find((x) => { const r = x.getBoundingClientRect(); return r.bottom >= mid; });
    return s ? { pi: +s.dataset.pi, si: +s.dataset.si } : null;
  })();
  if (!at) return say("Open a document first.", true);
  const name = prompt("Name this bookmark (optional):", "");
  if (name === null) return;
  const list = marksHere().filter((m) => !(m.pi === G(at.pi) && m.si === at.si));
  list.push({ pi: G(at.pi), si: at.si, name: name.trim().slice(0, 80), when: Date.now(), where: where(at.pi) });
  list.sort((a, b) => a.pi - b.pi || a.si - b.si);
  setMarks(list);
  say("Bookmarked: " + (name.trim() || "“" + snippet(at.pi, at.si) + "”") + ".");
}
const markSheet = sheetBox("markSheet", "Bookmarks");
function openMarks() {
  const list = markSheet.querySelector(".menu"); list.innerHTML = "";
  const add = (label, note, fn) => { const b = el("button"); b.type = "button"; b.append(label); if (note) b.appendChild(el("small", "", note)); b.onclick = fn; list.appendChild(b); return b; };
  add("Bookmark this spot", "the sentence being read", () => { sheetClose("markSheet"); addMark(); });
  marksHere().forEach((m, i) => {
    const row = el("div", "markrow");
    const pi = L(m.pi);
    const b = el("button", "", m.name || (pi >= 0 ? "“" + snippet(pi, m.si) + "”" : m.where || "A bookmark")); b.type = "button";
    b.appendChild(el("small", "", [m.where, pi < 0 ? "chapter not open" : "", ago(m.when)].filter(Boolean).join(" · ")));
    b.onclick = () => { sheetClose("markSheet"); if (pi >= 0) { playFrom(pi, m.si); npOpen(); } else if (window.webChapOpen) window.webChapOpen(m.pi, m.si); };
    const x = el("button", "markdel", "×"); x.type = "button"; x.title = "Remove this bookmark"; x.setAttribute("aria-label", "Remove bookmark");
    x.onclick = () => { const l = marksHere(); l.splice(i, 1); setMarks(l); openMarks(); };
    row.append(b, x); list.appendChild(row);
  });
  if (!marksHere().length) list.appendChild(el("p", "soft markempty", "No bookmarks in this document yet."));
  sheetOpen("markSheet");
}
// a Bookmark button in Now playing's transport row (webplayer.js lays the row out); a small figure counts the marks
const markBtn = el("button", "round"); markBtn.type = "button"; markBtn.id = "npMark";
markBtn.innerHTML = '<svg class="i" viewBox="0 0 24 24"><path d="M7 4.5h10v15l-5-3.6-5 3.6z"/></svg><span class="badge" hidden></span>';
markBtn.onclick = openMarks;
$("npNext").after(markBtn);
function paintMarkBtn() {
  const n = key ? marksHere().length : 0, b = markBtn.querySelector(".badge");
  b.hidden = !n; b.textContent = n;
  markBtn.title = n ? "Bookmarks (" + n + ")" : "Bookmark this spot";
  markBtn.setAttribute("aria-label", markBtn.title);
}

// ------------------------------------------------------------------ the bookshelf: books kept on this phone
// Whole documents are kept in the browser's own database (IndexedDB: room for whole books, unlike the small store the
// recent list uses), with where you stopped. Nothing leaves the phone.
const DB = { db: null };
function shelfDb() {
  if (DB.db) return Promise.resolve(DB.db);
  return new Promise((res, rej) => {
    const r = indexedDB.open("orattrrr-shelf", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("books", { keyPath: "key" });
    r.onsuccess = () => { DB.db = r.result; res(DB.db); };
    r.onerror = () => rej(r.error);
  });
}
async function shelfOp(mode, fn) {
  const db = await shelfDb();
  return new Promise((res, rej) => {
    const tx = db.transaction("books", mode), st = tx.objectStore("books"), out = fn(st);
    tx.oncomplete = () => res(out && out.result); tx.onerror = () => rej(tx.error);
  });
}
const shelfAll = () => shelfOp("readonly", (st) => st.getAll()).catch(() => []);
const shelfGet = (k) => shelfOp("readonly", (st) => st.get(k)).catch(() => null);
// A kept copy is read and written back in one step, so nothing saved in between is lost. -> whether it is on the shelf
async function shelfEdit(k, fn) {
  let there = false;
  await shelfOp("readwrite", (st) => { const r = st.get(k); r.onsuccess = () => { if (r.result) { there = true; fn(r.result); st.put(r.result); } }; });
  return there;
}
function shelfCopy(d, k) {                         // what is kept of a document
  const c = slim(d); if (!c.fullKey) c.baseKey = k;                 // opened again it is the same document, whatever was changed
  return { title: d.title, doc: c, chapters: (d.articles || []).filter((a) => a.title !== "Opening pages" && !a.extra).length, book: !!d.book };
}
// The open page was changed (articles deleted, a photo added, proofread, other chapters): the copy on the shelf follows.
function shelfSave() {
  const d = doc, k = key; if (!d || !onShelf) return;
  shelfEdit(k, (it) => Object.assign(it, shelfCopy(d, k), { opened: Date.now() })).then(renderShelf)
    .catch((e) => say("The copy on your bookshelf could not be brought up to date: " + (e && e.message ? e.message : e), true));
}
let onShelf = false;
async function shelfAdd() {
  if (!doc) return;
  const kind = pendingKind || "file", now = Date.now(), copy = Object.assign({ key, kind, added: now, opened: now }, shelfCopy(doc, key));
  try {
    await shelfOp("readwrite", (st) => st.put(copy));
    onShelf = true; paintShelfBtn(); renderShelf(); say("Kept on your bookshelf, on this phone.");
  } catch (e) { say("The bookshelf is full or not allowed in this browser: " + (e && e.message ? e.message : e), true); }
}
async function shelfRemove(k) { await shelfOp("readwrite", (st) => st.delete(k)).catch(() => {}); if (k === key) { onShelf = false; paintShelfBtn(); } renderShelf(); }
let shelfAt = 0;
async function shelfTouch(at) {
  if (!onShelf || Date.now() - shelfAt < 30000) return;
  shelfAt = Date.now();
  const place = where(at.pi);
  shelfEdit(key, (it) => { it.opened = Date.now(); it.where = place; }).catch(() => {});
}
const shelfBtn = el("button", "btn"); shelfBtn.type = "button"; shelfBtn.id = "shelfBtn";
shelfBtn.onclick = () => (onShelf ? shelfRemove(key) : shelfAdd());
$("moreBtn").before(shelfBtn);
function paintShelfBtn() { shelfBtn.textContent = onShelf ? "On your bookshelf ✓" : "Keep on bookshelf"; shelfBtn.title = onShelf ? "Press to take it off the bookshelf" : "Keep it on this phone, with your place and bookmarks, to open again any time"; }
// on the front page, under "Continue listening"
const shelf = document.createElement("section");
shelf.className = "recent shelf hidden"; shelf.id = "shelf"; shelf.setAttribute("aria-label", "Your bookshelf");
shelf.innerHTML = '<div class="rh"><span>Your bookshelf</span></div><div class="rl" id="shelfList"></div>';
$("recent").after(shelf);
async function renderShelf() {
  const items = (await shelfAll()).sort((a, b) => b.opened - a.opened), box = $("shelfList");
  box.innerHTML = ""; shelf.classList.toggle("hidden", !items.length);
  for (const it of items) {
    const wrap = el("div", "shelfitem");
    const b = el("button"); b.type = "button"; b.title = it.title;
    const place = store.get(PLACES, {})[it.key];
    const sm = el("small", "", it.book ? it.chapters + " chapters" : KINDS[it.kind] || "File");
    sm.appendChild(el("span", "when", " · " + (place ? (place.where || "started") + ", " + ago(place.when) : "not started")));
    b.append(sm, el("b", "", it.title));
    b.onclick = () => shelfOpen(it.key);
    const x = el("button", "markdel", "×"); x.type = "button"; x.title = "Take it off the bookshelf"; x.setAttribute("aria-label", "Remove " + it.title + " from the bookshelf");
    x.onclick = () => { if (confirm("Take “" + it.title + "” off the bookshelf? Its bookmarks stay, in case you open it again.")) shelfRemove(it.key); };
    wrap.append(b, x); box.appendChild(wrap);
  }
  fitHero();                                       // the front page scrolls when the shelf does not fit on it
}
async function shelfOpen(k) {
  const it = await shelfGet(k); if (!it) return renderShelf();
  stop(); pendingKind = it.kind; currentId = null;
  heroBusy("Opening it again…");
  show(it.doc, { restore: true });
}

// ------------------------------------------------------------------ hooked into opening a document
const pageShow = show;
show = function (d, how) {                          // eslint-disable-line no-global-assign
  const same = !!(how && how.keep && doc && onShelf);               // the kept page itself, changed
  if (same && !d.baseKey && !d.fullKey) d.baseKey = key;
  const was = key, out = pageShow.apply(this, arguments);
  try {
    const k = key = docKey(d); onShelf = same && k === was; paintShelfBtn(); paintMarkBtn(); resumeCard(); decorateContents();
    if (onShelf) shelfSave();
    else shelfEdit(k, (it) => { it.opened = Date.now(); }).then((there) => { if (k === key) { onShelf = there; paintShelfBtn(); } }).catch(() => {});
  } catch (e) {}
  return out;
};
const moreOpen = openMore;
openMore = function () {                             // eslint-disable-line no-global-assign
  moreOpen.apply(this, arguments);
  if (!doc) return;
  const list = $("moreList"), first = list.children[1] || null;
  const add = (label, note, fn) => { const b = el("button"); b.type = "button"; b.append(label); if (note) b.appendChild(el("small", "", note)); b.onclick = () => { sheetClose("moreSheet"); fn(); }; list.insertBefore(b, first); };
  add("Save the audio", "a file to keep", openSave);
  add("Bookmarks", marksHere().length ? marksHere().length + " here" : "", openMarks);
  add(onShelf ? "Take off the bookshelf" : "Keep on the bookshelf", "on this phone", () => (onShelf ? shelfRemove(key) : shelfAdd()));
};
$("moreBtn").onclick = openMore;                     // it was bound to the page's own version
renderShelf();
paintShelfBtn();

// ------------------------------------------------------------------ saving the audio
// The file is made here, in the browser: each paragraph's voice (the same clips the player uses, so nothing is made
// twice), the pauses between them, the signature around each chapter or article (always, as decided), and the music
// when it is switched on. It is encoded as .m4a (AAC) where the browser can, else as .wav.
const saveSheet = sheetBox("saveSheet", "Save the audio");
let saving = null;
function chosenUnits() {
  const ticked = new Set(boxes().filter((b) => b.checked).map((b) => +b.dataset.para));
  let idx = flat.map((f, i) => (!ticked.size || ticked.has(f.para) ? i : -1)).filter((i) => i >= 0);
  if (ticked.size && window.webPickOrder) idx = window.webPickOrder(idx);      // in the order they were picked (webpick.js)
  return { idx: idx.filter((i) => !isHeld(flat[i])), held: idx.some((i) => isHeld(flat[i])), ticked: ticked.size > 0 };
}
function openSave() {
  if (!doc || !flat.length) return say("Open a document first.", true);
  if (!privacy) webCloud();
  const menu = saveSheet.querySelector(".menu"); menu.innerHTML = "";
  if (saving) return paintSaving();
  const ch = chosenUnits();
  if (!ch.idx.length) { menu.appendChild(el("p", "soft", "Nothing here can be saved: what is ticked is held back until it is mended.")); return sheetOpen("saveSheet"); }
  const parts = [...new Set(ch.idx.map((i) => flat[i].article))];
  const chars = ch.idx.reduce((n, i) => n + flat[i].text.length, 0);
  const what = (ch.ticked ? "What you ticked" : "Everything") + " · " + minutes(chars, true) + (music.on ? " · with music" : "") + (ch.held ? " · held-back parts left out" : "");
  menu.appendChild(el("p", "soft savewhat", what));
  const add = (label, note, fn) => { const b = el("button"); b.type = "button"; b.append(label); if (note) b.appendChild(el("small", "", note)); b.onclick = fn; menu.appendChild(b); };
  const word = doc.book ? "chapter" : "article";
  add("One file", parts.length > 1 ? "all " + parts.length + " " + word + "s, one after another" : "", () => makeFiles([ch.idx]));
  if (parts.length > 1 && parts.every((p) => p != null)) {
    add("One file per " + word, parts.length + " files", () => makeFiles(parts.map((p) => ch.idx.filter((i) => flat[i].article === p))));
  }
  menu.appendChild(el("p", "soft savenote", "The voice is made from your Google key as it would be for listening (parts already heard are not made again). Keep Orator open while the file is made."));
  sheetOpen("saveSheet");
}
function paintSaving() {
  const menu = saveSheet.querySelector(".menu"); menu.innerHTML = "";
  const s = saving;
  menu.appendChild(el("p", "savestate" + (s.failed ? " bad" : ""), s.message));
  if (s.files.length) {
    for (const f of s.files) {
      const row = el("div", "saverow");
      const a = el("a", "btn primary", "Save " + f.name); a.href = f.url; a.download = f.name;
      row.appendChild(a);
      if (navigator.canShare && navigator.canShare({ files: [f.file] })) {
        const sh = el("button", "btn", "Share…"); sh.type = "button";
        sh.onclick = () => navigator.share({ files: [f.file], title: f.name }).catch(() => {});
        row.appendChild(sh);
      }
      row.appendChild(el("small", "soft", (f.file.size / 1048576).toFixed(1) + " MB"));
      menu.appendChild(row);
    }
  }
  const c = el("button", "btn", s.running ? "Cancel" : "Done"); c.type = "button";
  c.onclick = () => { if (s.running) s.cancel = true; else { s.files.forEach((f) => URL.revokeObjectURL(f.url)); saving = null; sheetClose("saveSheet"); } };
  menu.appendChild(c);
}
const npSave = $("npSave"); if (npSave) npSave.onclick = openSave;

function wavPcm(buf) {                               // a WAV clip -> Float32 samples and their rate (the data chunk only)
  const v = new DataView(buf); let pos = 12, rate = 24000, bits = 16, ch = 1, data = null;
  while (pos + 8 <= v.byteLength) {
    const id = String.fromCharCode(v.getUint8(pos), v.getUint8(pos + 1), v.getUint8(pos + 2), v.getUint8(pos + 3)), size = v.getUint32(pos + 4, true);
    if (id === "fmt ") { ch = v.getUint16(pos + 10, true); rate = v.getUint32(pos + 12, true); bits = v.getUint16(pos + 22, true); }
    else if (id === "data") { data = [pos + 8, Math.min(size, v.byteLength - pos - 8)]; break; }
    pos += 8 + size + (size & 1);
  }
  if (!data || bits !== 16) return null;
  const n = Math.floor(data[1] / 2 / ch), out = new Float32Array(n);
  for (let i = 0; i < n; i++) out[i] = v.getInt16(data[0] + i * 2 * ch, true) / 32768;
  return { pcm: out, rate };
}
const decodeCtx = () => new (window.OfflineAudioContext || window.webkitOfflineAudioContext)(1, 1, OUT_RATE);
let OUT_RATE = 24000;
async function decodeTo(buf) {                       // any audio the browser can decode, at OUT_RATE, one channel
  const ab = await decodeCtx().decodeAudioData(buf.slice(0));
  if (ab.numberOfChannels === 1) return ab.getChannelData(0);
  const a = ab.getChannelData(0), b = ab.getChannelData(1), out = new Float32Array(a.length);
  for (let i = 0; i < a.length; i++) out[i] = (a[i] + b[i]) / 2;
  return out;
}
function resample(pcm, from, to) {
  if (from === to) return pcm;
  const n = Math.round(pcm.length * to / from), out = new Float32Array(n), r = from / to;
  for (let i = 0; i < n; i++) { const x = i * r, j = Math.floor(x), f = x - j; out[i] = (pcm[j] || 0) * (1 - f) + (pcm[j + 1] || pcm[j] || 0) * f; }
  return out;
}
async function clipPcm(i) {
  const url = await fetchAudio(i), buf = await (await fetch(url)).arrayBuffer();
  const w = wavPcm(buf);
  return w ? resample(w.pcm, w.rate, OUT_RATE) : decodeTo(buf);
}
const sigPcm = {};
async function signaturePcm(kind) {
  if (!sigPcm[kind]) sigPcm[kind] = fetch(WEBSIG[kind] || sigUrl(kind)).then((r) => r.arrayBuffer()).then(decodeTo);
  return sigPcm[kind];
}
const trackPcm = {};
function musicPcm(id) {
  if (!trackPcm[id]) trackPcm[id] = fetch("music/" + id + ".mp3").then((r) => { if (!r.ok) throw new Error("music"); return r.arrayBuffer(); }).then(decodeTo);
  return trackPcm[id];
}

// ---- the encoder: AAC in an .m4a file where the browser has one (WebCodecs), else a .wav file
async function makeSink() {
  if (window.AudioEncoder) {
    for (const [rate, bitrate] of [[24000, 64000], [48000, 96000], [44100, 96000]]) {
      const config = { codec: "mp4a.40.2", sampleRate: rate, numberOfChannels: 1, bitrate };
      try { if ((await AudioEncoder.isConfigSupported(config)).supported) return aacSink(config); } catch (e) {}
    }
  }
  return wavSink();
}
function aacSink(config) {
  const chunks = [], err = { e: null }; let desc = null, ts = 0, carry = new Float32Array(0);
  const enc = new AudioEncoder({
    output: (chunk, meta) => { const b = new Uint8Array(chunk.byteLength); chunk.copyTo(b); chunks.push(b); if (meta && meta.decoderConfig && meta.decoderConfig.description) desc = new Uint8Array(meta.decoderConfig.description.buffer || meta.decoderConfig.description); },
    error: (e) => { err.e = e; },
  });
  enc.configure(config);
  return {
    rate: config.sampleRate, ext: "m4a", type: "audio/mp4",
    async write(pcm) {
      if (err.e) throw err.e;
      const all = new Float32Array(carry.length + pcm.length); all.set(carry); all.set(pcm, carry.length);
      const step = config.sampleRate;                  // one second at a time
      let at = 0;
      for (; at + step <= all.length; at += step) {
        enc.encode(new AudioData({ format: "f32", sampleRate: config.sampleRate, numberOfFrames: step, numberOfChannels: 1, timestamp: Math.round(ts * 1e6 / config.sampleRate), data: all.slice(at, at + step) }));
        ts += step;
        while (enc.encodeQueueSize > 8) await new Promise((r) => setTimeout(r, 15));
      }
      carry = all.slice(at);
    },
    async finish() {
      if (carry.length) enc.encode(new AudioData({ format: "f32", sampleRate: config.sampleRate, numberOfFrames: carry.length, numberOfChannels: 1, timestamp: Math.round(ts * 1e6 / config.sampleRate), data: carry }));
      await enc.flush(); enc.close();
      if (err.e) throw err.e;
      return mp4(chunks, desc || ascFor(config.sampleRate), config.sampleRate, config.bitrate);
    },
    close() { try { enc.close(); } catch (e) {} },
  };
}
function ascFor(rate) {                              // AAC-LC, one channel
  const idx = [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000].indexOf(rate);
  return new Uint8Array([(2 << 3) | (idx >> 1), ((idx & 1) << 7) | (1 << 3)]);
}
function wavSink() {
  const parts = []; let frames = 0;
  return {
    rate: OUT_RATE, ext: "wav", type: "audio/wav",
    async write(pcm) {
      const b = new Int16Array(pcm.length);
      for (let i = 0; i < pcm.length; i++) b[i] = Math.max(-1, Math.min(1, pcm[i])) * 32767;
      parts.push(b); frames += pcm.length;
    },
    async finish() {
      const h = new DataView(new ArrayBuffer(44)), w = (o, t) => { for (let i = 0; i < 4; i++) h.setUint8(o + i, t.charCodeAt(i)); };
      w(0, "RIFF"); h.setUint32(4, 36 + frames * 2, true); w(8, "WAVE"); w(12, "fmt "); h.setUint32(16, 16, true); h.setUint16(20, 1, true); h.setUint16(22, 1, true);
      h.setUint32(24, OUT_RATE, true); h.setUint32(28, OUT_RATE * 2, true); h.setUint16(32, 2, true); h.setUint16(34, 16, true); w(36, "data"); h.setUint32(40, frames * 2, true);
      return new Blob([h.buffer, ...parts], { type: "audio/wav" });
    },
    close() {},
  };
}
// a minimal .m4a: one AAC track (ftyp, moov with the sample tables, then mdat)
function mp4(chunks, asc, rate, bitrate) {
  const u32 = (n) => [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255], u16 = (n) => [(n >> 8) & 255, n & 255];
  const str = (s) => [...s].map((c) => c.charCodeAt(0));
  const box = (type, ...parts) => { const body = [].concat(...parts); return [...u32(body.length + 8), ...str(type), ...body]; };
  const full = (type, v, f, ...parts) => box(type, [v, (f >> 16) & 255, (f >> 8) & 255, f & 255], ...parts);
  const n = chunks.length, dur = n * 1024, size = chunks.reduce((s, c) => s + c.length, 0);
  const matrix = [0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 64, 0, 0, 0].map((b, i) => b);
  const mtx = [...u32(0x00010000), ...u32(0), ...u32(0), ...u32(0), ...u32(0x00010000), ...u32(0), ...u32(0), ...u32(0), ...u32(0x40000000)];
  const descr = (tag, body) => [tag, 0x80, 0x80, 0x80, body.length, ...body];
  const esds = full("esds", 0, 0, descr(3, [...u16(1), 0, ...descr(4, [0x40, 0x15, 0, 0, 0, ...u32(bitrate), ...u32(bitrate), ...descr(5, [...asc])]), ...descr(6, [2])]));
  const mp4a = box("mp4a", [0, 0, 0, 0, 0, 0, ...u16(1), ...u32(0), ...u32(0), ...u16(1), ...u16(16), ...u16(0), ...u16(0), ...u32(rate << 16 >>> 0)], esds);
  const stsz = full("stsz", 0, 0, u32(0), u32(n), ...chunks.map((c) => u32(c.length)));
  const build = (mdatAt) => {
    const stbl = box("stbl", full("stsd", 0, 0, u32(1), mp4a), full("stts", 0, 0, u32(1), u32(n), u32(1024)),
      full("stsc", 0, 0, u32(1), u32(1), u32(n), u32(1)), stsz, full("stco", 0, 0, u32(1), u32(mdatAt + 8)));
    const minf = box("minf", full("smhd", 0, 0, u32(0)), box("dinf", full("dref", 0, 0, u32(1), full("url ", 0, 1))), stbl);
    const mdia = box("mdia", full("mdhd", 0, 0, u32(0), u32(0), u32(rate), u32(dur), u16(0x55c4), u16(0)),
      full("hdlr", 0, 0, u32(0), str("soun"), u32(0), u32(0), u32(0), str("Orator"), [0]), minf);
    const tkhd = full("tkhd", 0, 3, u32(0), u32(0), u32(1), u32(0), u32(Math.round(dur * 1000 / rate)), u32(0), u32(0), u16(0), u16(0), u16(0x0100), u16(0), mtx, u32(0), u32(0));
    const mvhd = full("mvhd", 0, 0, u32(0), u32(0), u32(1000), u32(Math.round(dur * 1000 / rate)), u32(0x00010000), u16(0x0100), u16(0), u32(0), u32(0), mtx, u32(0), u32(0), u32(0), u32(0), u32(0), u32(0), u32(2));
    return box("moov", mvhd, box("trak", tkhd, mdia));
  };
  const ftyp = box("ftyp", str("M4A "), u32(0), str("M4A "), str("mp42"), str("isom"));
  let moov = build(0);
  moov = build(ftyp.length + moov.length);
  const head = new Uint8Array([...ftyp, ...moov, ...u32(size + 8), ...str("mdat")]);
  void matrix;
  return new Blob([head, ...chunks], { type: "audio/mp4" });
}

// ---- making the files
async function makeFiles(groups) {
  const mine = saving = { running: true, cancel: false, files: [], message: "Starting…", failed: false };
  paintSaving();
  const withMusic = music.on;
  try {
    if (withMusic) await loadCues(true);
    const total = groups.reduce((n, g) => n + g.length, 0); let done = 0;
    for (let gi = 0; gi < groups.length; gi++) {
      const g = groups[gi], sink = await makeSink();
      OUT_RATE = sink.rate;
      const bed = { track: null, pos: 0, gain: 0 };
      const put = async (pcm, level) => {                 // voice (or signature, or silence) with the music under it
        if (withMusic && bed.track && (level || bed.gain)) {
          const t = await musicPcm(bed.track), rms = (music.tracks[bed.track] || {}).rms || 0.2;
          const want = Math.min(1, underVoice(level) * VOICE_RMS / rms), out = new Float32Array(pcm.length), ramp = OUT_RATE * 1.5;
          for (let i = 0; i < pcm.length; i++) {
            bed.gain += (want - bed.gain) / ramp * 4;
            out[i] = pcm[i] + t[bed.pos] * bed.gain; bed.pos = (bed.pos + 1) % t.length;
          }
          pcm = out;
        }
        await sink.write(pcm);
      };
      const quiet = (ms) => new Float32Array(Math.round(OUT_RATE * ms / 1000));
      try {
        for (let k = 0; k < g.length; k++) {
          if (mine.cancel) throw new Error("cancelled");
          const i = g[k], f = flat[i], prev = k ? flat[g[k - 1]] : null, next = k + 1 < g.length ? flat[g[k + 1]] : null;
          mine.message = "Making " + (groups.length > 1 ? "file " + (gi + 1) + " of " + groups.length + ": " : "") + "paragraph " + (++done) + " of " + total + "…";
          paintSaving();
          const cue = withMusic ? cueFor(f) : null;
          let level = 0;
          if (cue && cue.music) {
            if (bed.track !== cue.track) { bed.track = cue.track; bed.pos = 0; bed.gain = 0; }
            level = LEVEL.bed * BED_GAIN[bedOf(f)];
            if (level && cue.hush && cue.hush.includes(f.para)) level = Math.min(level, LEVEL.hush);
          } else bed.track = null;
          if (!prev || prev.article !== f.article) {
            if (prev) { await put(quiet(600), level); await put(await signaturePcm("turn"), 0); }
            await put(await signaturePcm("open"), 0);
            if (cue && cue.music && f.headline && cue.intro) await put(quiet(INTRO_MS), LEVEL.up);
          }
          await put(await clipPcm(i), level);
          if (next) {
            const gap = (next.article !== f.article ? 0 : f.head || next.head ? 1000 : next.para !== f.para ? 850 : 340) * gapX();
            if (gap) await put(quiet(gap), level);
          }
        }
        await put(quiet(600), 0); bed.track = null;
        await sink.write(await signaturePcm("close"));
        const blob = await sink.finish();
        const arts = [...new Set(g.map((i) => flat[i].article))];
        const part = groups.length > 1 && arts.length === 1 && arts[0] != null ? " - " + String(arts[0] + 1).padStart(2, "0") + " " + partName(arts[0]) : "";
        const name = ((doc.title || "Orator").trim().slice(0, 60) + part.slice(0, 64)).replace(/[\\/:*?"<>|]+/g, " ").replace(/\s+/g, " ").trim() + (narrate() ? " (" + langName() + ")" : "") + "." + sink.ext;
        const file = new File([blob], name, { type: sink.type });
        mine.files.push({ name, file, url: URL.createObjectURL(file) });
      } catch (e) { sink.close(); throw e; }
    }
    mine.running = false;
    mine.message = mine.files.length === 1 ? "Ready. Press Save to keep it" + (navigator.canShare ? ", or Share to send it to another app" : "") + "." : "Ready: " + mine.files.length + " files. Press Save on each.";
    if (mine.files.some((f) => f.name.endsWith(".wav"))) mine.message += " (This browser cannot make .m4a files, so these are .wav: larger, but they play everywhere.)";
  } catch (e) {
    mine.running = false; mine.failed = e.message !== "cancelled";
    mine.message = e.message === "cancelled" ? "Stopped." + (mine.files.length ? " The files already made are below." : "") : "The audio file was not made. " + (e.message || e) + " Press Save the audio to try again; what was already made is not made twice.";
  }
  if (saving === mine) { paintSaving(); if (!saveSheet.classList.contains("open")) say(mine.message, mine.failed); }
}
// for webmore.js (13 Dec 2026 b): listening with no signal uses the document's key, the ticks and the bookshelf
// paragraphs were put in (webadd.js): `first` at the very start, then `count` before paragraph `at`; bookmarks move along
function shiftPlaces(first, at, count) {
  const to = (pi) => { const n = pi + first; return n >= at ? n + count : n; };
  const all = store.get(PLACES, {}); if (all[key]) { all[key].pi = to(all[key].pi); store.set(PLACES, all); }
  const list = marksHere(); if (list.length) setMarks(list.map((m) => Object.assign({}, m, { pi: to(m.pi) })));
}
// Articles deleted or brought back (webcut.js): the place and the bookmarks go where their paragraph went, or go with it.
function remapPlaces(to) {
  const all = store.get(PLACES, {}), at = all[key];
  if (at) { const n = to(at.pi); if (n >= 0) at.pi = n; else delete all[key]; store.set(PLACES, all); }
  const list = marksHere(); if (list.length) setMarks(list.map((m) => Object.assign({}, m, { pi: to(m.pi) })).filter((m) => m.pi >= 0));
}
window.WEBBOOKS = { remap: remapPlaces, marks: () => marksHere(), addMarks: (list) => setMarks(marksHere().concat(list)), shift: shiftPlaces, key: () => key, chosenUnits, sheetBox, onShelf: () => onShelf, shelfAdd: () => shelfAdd(), shelfSave, docKey, slim };
})();
