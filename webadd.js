/* Orator web, 16 Dec 2026: adding a photograph or a scan to what is already open, as links could be added to a list of
   web pages. Loaded after webpick.js.

   The photo is read in the background (the reading goes on); then the listener is asked, each time, whether it is a new
   article or continues one that is here (their choice, 16 Dec 2026). With a Gemini key it is then checked against the
   photo, like any photographed page, and only then joined to the text, in one step. What was open keeps everything: its
   corrections, what is held back, bookmarks and place, translations, what is picked, and the sentence being read.

   An open document remembers the photos it is made of in doc.parts, one after another, each with its count of pages;
   paragraph pages run on through them. Added scans go at the end of that list, so "See photo" and corrections find them.
   doc.added marks a document joined here: it can no longer be rebuilt from its first reading (Tidy split, Proofread). */
(() => {
"use strict";
const B = window.WEBBOOKS, TR = window.webTr;
const unit = (n) => (n === 1 ? "article" : "articles");
const arts = (d) => d.articles || [];
const same = (a, b) => { const n = (t) => String(t || "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ""); return n(a) === n(b); };
const hasOcr = (paras) => paras.some((p) => p.ocr);

// ------------------------------------------------------------------ the photos a document is made of
const lastOf = (d) => (d.pages || [1])[(d.pages || [1]).length - 1] || 1;
const light = (d) => { const c = Object.assign({}, d); delete c.layout; delete c.parts; delete c.paras; c.proofread = true; return c; };
function partsOf(d) {
  if (d.parts && d.parts.length) return d.parts.map(light);
  if (d.photos && d.photos.length > 1) return d.photos.map((ph, n) => ({ photo: ph, pages: [1], title: d.title, proofread: true, articles: arts(d).filter((a) => a.page === n + 1) }));
  return [{ photo: d.photo, pages: [lastOf(d)], title: d.title, proofread: true, articles: d.photo ? arts(d) : [] }];
}
const span = (parts) => parts.reduce((n, p) => n + lastOf(p), 0);

// ------------------------------------------------------------------ joining
// how far the words of one article (or of a text without articles) can be trusted: print that never was a photo is sound
function trust(d, n) {
  const a = n == null ? d : arts(d)[n], mine = d.paras.filter((p) => n == null || p.article === n);
  return hasOcr(mine) ? { verified: a.verified === true, issues: (a.issues || []).slice(), why: (a.why || []).slice() } : { verified: true, issues: [], why: [] };
}
function inArticles(d) {                           // a text without articles becomes one article, with its title as the headline
  if (arts(d).length) return { articles: arts(d).map((a) => Object.assign({}, a)), paras: d.paras.map((p) => Object.assign({}, p)), shift: 0 };
  const title = clean(d.title), t = trust(d, null), paras = d.paras.map((p) => Object.assign({}, p, { article: 0 }));
  const art = Object.assign({ title, page: (d.paras[0] || { page: 1 }).page, sensitive: d.sensitive || { names: 0, numbers: 0 }, notes: d.notes || [] }, t);
  if (paras.length && paras[0].sentences.length === 1 && same(paras[0].sentences[0], title)) { paras[0].headline = true; return { articles: [art], paras, shift: 0 }; }
  return { articles: [art], paras: [{ page: art.page, ocr: false, sentences: [title], headline: true, article: 0 }].concat(paras), shift: 1 };
}
// to: null (new articles), "all" (continues a text without articles), or the number of the article it continues.
// piece: which of the articles found on the scan continues it (null: all of it); the others become new articles.
// to may also be a list, [[piece, article], …]: several stories of the page go on in the scan. apart(n): the last paragraph
// of article n is being read aloud.
function combine(d, add, to, piece, apart) {
  const parts = partsOf(d), off = span(parts), got = partsOf(add);
  const paged = (p) => { const q = Object.assign({}, p, { page: (p.page || 1) + off }); delete q.pdfPage; return q; };
  const out = Object.assign({}, d, { parts: parts.concat(got), added: (d.added || 0) + 1, baseKey: B.key(), proofread: true, proofTried: true });
  ["layout", "photos", "planned", "closeups", "failed_proof"].forEach((k) => delete out[k]);
  out.notes = (d.notes || []).concat((add.notes || []).filter((n) => !(d.notes || []).includes(n)));
  out.sensitive = { names: ((d.sensitive || {}).names || 0) + ((add.sensitive || {}).names || 0), numbers: ((d.sensitive || {}).numbers || 0) + ((add.sensitive || {}).numbers || 0) };
  // web pages and typed text have no pages to speak of: no "Page 2" is shown in them
  out.pages = d.photo || (d.parts || []).length || (d.pages || []).length > 1 ? d.pages.concat((add.pages || [1]).map((p) => p + off)) : d.pages;
  const weaker = (a, b) => ({ verified: a.verified && b.verified, issues: a.issues.concat(b.issues), why: [...new Set(a.why.concat(b.why))] });
  if (to === "all") {
    out.paras = d.paras.concat(add.paras.map((p) => { const q = paged(p); delete q.article; delete q.headline; return q; }));
    const t = arts(add).length ? arts(add).map((a, n) => trust(add, n)).reduce(weaker) : trust(add, null);
    Object.assign(out, weaker(trust(d, null), t));
    return { doc: out, at: d.paras.length, count: 0, first: 0 };
  }
  const base = inArticles(d), more = inArticles(add), first = base.shift;
  const several = Array.isArray(to) ? to : null, J = window.webJoin;
  const moves = several ? several.map((x) => x[0]) : to == null ? [] : more.articles.map((a, n) => n).filter((n) => piece == null || n === piece);
  out.articles = base.articles; out.paras = base.paras;
  if (out.links) while (out.links.length < out.articles.length) out.links.push("");
  let at = base.paras.length, count = 0;
  const places = {};                               // several: where each paragraph went, and the new ones of each article
  if (several) {
    out.paras = base.paras.map((p, i) => Object.assign({}, p, { was: i }));
    several.forEach(([m, n]) => {
      const t = out.articles[n], own = more.articles[m], stay = !!(apart && apart(n));
      Object.assign(t, weaker(trust({ articles: out.articles, paras: base.paras, verified: t.verified }, n), trust({ articles: more.articles, paras: more.paras }, m)));
      const rest = J.rest(more.paras.filter((p) => p.article === m), t.title, own.title).map((p) => Object.assign(paged(p), { article: n }));
      out.paras = J.join(stay ? out.paras : J.open(out.paras, n), n, rest, stay).paras;
    });
    out.paras = J.mend(out.paras);
  } else if (moves.length) {
    const t = out.articles[to], mine = more.paras.filter((p) => moves.includes(p.article) || (p.article == null && piece == null))
      .filter((p) => !(p.headline && (p.ocr === false || same(p.sentences.join(" "), t.title))))         // its headline, once
      .map((p) => { const q = Object.assign(paged(p), { article: to }); delete q.headline; return q; });
    Object.assign(t, [trust({ articles: out.articles, paras: base.paras, verified: t.verified }, to)].concat(moves.map((n) => trust({ articles: more.articles, paras: more.paras }, n))).reduce(weaker));
    at = base.paras.reduce((n, p, i) => (p.article === to ? i + 1 : n), 0); count = mine.length;
    out.paras = base.paras.slice(0, at).concat(mine, base.paras.slice(at));
  }
  const num = new Map();
  more.articles.forEach((a, n) => {
    if (moves.includes(n)) return;
    num.set(n, out.articles.length);
    out.articles.push(Object.assign({}, a, trust({ articles: more.articles, paras: more.paras }, n), { page: (a.page || 1) + off, continued: false, notes: a.notes || add.notes || [], sensitive: a.sensitive || { names: 0, numbers: 0 } }));
    if (out.links) out.links.push("");
  });
  let cur = null;
  more.paras.forEach((p) => {                      // loose lines go with the new article before them
    if (p.article != null) cur = num.has(p.article) ? num.get(p.article) : null;
    if (p.article == null ? cur == null : cur == null) return;
    out.paras.push(Object.assign(paged(p), { article: cur }));
  });
  if (/^\d+ web pages$/.test(out.title) || d.added && /^\d+ articles$/.test(out.title)) out.title = out.articles.length + " articles";
  if (several) {
    const to1 = new Map(), fresh = new Map();      // old number -> new; article -> its new paragraphs
    out.paras = out.paras.map((p, i) => {
      const q = Object.assign({}, p), old = p.was; delete q.was;
      if (old != null && !to1.has(old)) to1.set(old, i);
      else if (several.some((x) => x[1] === p.article)) fresh.set(p.article, (fresh.get(p.article) || []).concat(i));
      return q;
    });
    places.map = (i) => (to1.has(i + first) ? to1.get(i + first) : -1); places.fresh = fresh;
    at = Math.min(...[...fresh.values()].flat(), out.paras.length);
  }
  return Object.assign({ doc: out, at, count, first }, places);
}

// ------------------------------------------------------------------ drawing it without losing the place or the reading
function swap(r) {                                 // r: { doc, at, count, first } from combine
  // an article taken out or put back (webcut.js) says itself where each paragraph and article goes; -1: nowhere
  const mapPi = r.map || ((pi) => pi + r.first + (pi + r.first >= r.at ? r.count : 0)), mapArt = (k) => (k === "all" ? (arts(r.doc).length ? 0 : k) : r.art ? r.art(k) : k);
  const start1 = new Map(); flat.forEach((f, i) => { if (!start1.has(f.para)) start1.set(f.para, i); });
  const rd = qpos >= 0 && queue.length ? { units: queue.map((i) => [flat[i].para, i - start1.get(flat[i].para)]), pos: qpos, playing, heads: headlinesMode,
    clean: !interlude && playerUnit === queue[qpos] && !window.webOnHum(), heard: TR.holdHeard() } : null;
  const was = privacy, top = [...document.querySelectorAll("#doc .para")].find((x) => x.getBoundingClientRect().bottom > 80 && mapPi(+x.querySelector(".box").dataset.para) >= 0);
  const seen = top ? { pi: mapPi(+top.querySelector(".box").dataset.para), y: top.getBoundingClientRect().top } : null, y = scrollY;
  const card = !!$("resumeBox");                   // "You stopped at…" belongs to opening a document, not to this
  if (!r.map) B.shift(r.first, r.at, r.count);
  else if (r.fresh) { B.remap(r.map); try { clipLen.clear(); } catch (e) {} }
  show(r.doc, { keep: true });
  if (was) { const c = document.querySelector("input[name=privacy][value=" + was + "]"); if (c) { c.checked = true; c.dispatchEvent(new Event("change")); } }
  if (!card && $("resumeBox")) $("resumeBox").remove();
  scrollTo(0, y);
  const now = seen && document.querySelector('#doc .para .box[data-para="' + seen.pi + '"]');
  if (now && y > 0) scrollBy(0, now.closest(".para").getBoundingClientRect().top - seen.y);
  if (!rd) return;
  const start2 = new Map(); flat.forEach((f, i) => { if (!start2.has(f.para)) start2.set(f.para, i); });
  if (r.map) {                                     // what was deleted is no longer read; from the middle of it, on to what comes next
    const stay = rd.units.map(([pi]) => mapPi(pi) >= 0), next = stay.indexOf(true, rd.pos);
    if (next < 0) { rd.heard(mapArt); queue = []; stop(); return; }
    if (next !== rd.pos) rd.clean = false;
    rd.pos = stay.slice(0, next).filter(Boolean).length; rd.units = rd.units.filter((u, n) => stay[n]);
  }
  queue = rd.units.map(([pi, k]) => start2.get(mapPi(pi)) + k).filter((i) => flat[i]);
  if (queue.length !== rd.units.length) { queue = []; return; }
  if (r.fresh && !rd.heads) r.fresh.forEach((paras, n) => {                    // stories being read that go on now
    const k = queue.reduce((m, i, at) => (flat[i].article === n ? at : m), -1);
    if (k >= rd.pos) queue.splice(k + 1, 0, ...flat.map((f, i) => (paras.includes(f.para) && !isHeld(f) ? i : -1)).filter((i) => i >= 0));
  });
  if (r.count && !rd.heads) {                      // the article it continues is still to be read to its end: go on into the new part
    const k = queue.reduce((n, i, at) => (flat[i].para === r.at - 1 ? at : n), -1);
    if (k >= rd.pos) queue.splice(k + 1, 0, ...flat.map((f, i) => (f.para >= r.at && f.para < r.at + r.count && !isHeld(f) ? i : -1)).filter((i) => i >= 0));
  }
  qpos = rd.pos; headlinesMode = rd.heads; sigAllowed = false; rd.heard(mapArt);
  if (rd.clean) {                                  // the same sound goes on where it was
    playerUnit = queue[qpos]; mark(); litSentence(sentNow());
    if (rd.playing) { playing = true; setIcon("pause"); applyRate(); player.play().catch(() => playCurrent()); musicAfter(flat[queue[qpos]]); }
  } else if (rd.playing) playCurrent();
  else { player.removeAttribute("src"); player.load(); playerUnit = -1; mark(); }
}

// ------------------------------------------------------------------ the status line, with what can be pressed
const pick = document.createElement("input");
pick.type = "file"; pick.multiple = true; pick.accept = "image/*,.heic,.heif,application/pdf,.pdf,.epub,.docx,.odt,.txt,.md,.html,.htm"; pick.className = "hidden"; pick.id = "addScanFile";
document.body.appendChild(pick);
const mkBtn = (id) => { const b = el("button", "btn addscan", "Add a photo, scan or file"); b.type = "button"; b.id = id; b.onclick = begin; return b; };
const topBtn = mkBtn("addScan"), endBtn = mkBtn("addScanEnd");
const box = el("div", "proofbanner addbox hidden"); box.id = "addBox"; box.setAttribute("role", "status");
$("addLinkForm").after(topBtn); topBtn.after(box); $("doc").after(endBtn);
function tell(text, kind, buttons) {
  box.className = "proofbanner addbox " + (kind || "") + (text ? "" : " hidden"); box.textContent = "";
  if (!text) return;
  const row = el("span", "addrow"); row.appendChild(el("span", "", text));
  (buttons || []).forEach(([label, fn, main]) => { const b = el("button", "btn" + (main ? " primary" : ""), label); b.type = "button"; b.onclick = fn; row.appendChild(b); });
  box.append(el("span", "spin"), row);
}
let epoch = 0, job = null;                         // job: the scan being read, asked about or checked
const alive = (j) => job === j && j.epoch === epoch;
function drop(text, kind) { job = null; tell(text || "", kind || "done"); topBtn.disabled = endBtn.disabled = false; if (text) say(text, kind === "fail"); }
function begin() {
  if (!doc) return;
  if (job) return say("One is being added already. It can be followed under the title.", true);
  pick.value = ""; pick.click();
}
pick.onchange = () => { const files = [...pick.files]; pick.value = ""; if (files.length) addFiles(files); };

async function addFiles(files) {
  if (!doc || job) return;
  const j = job = { epoch };
  topBtn.disabled = endBtn.disabled = true;
  files = files.slice().sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  const many = files.length > 1, stop1 = ["Don’t add it", () => drop("Not added.")];
  const line = () => "Reading " + (many ? (j.n || 0) + 1 + " of " + files.length + " scans" : "the scan") + "… You can go on listening.";
  tell(line(), "", [stop1]); say(line());
  try {
    let docs = [], marked = null;
    if (window.webMark && files.every(window.webMark.isPhoto)) {       // photos: their articles are marked first, as on the front page (webmark.js)
      marked = await window.webMark.whole(files, { tell: (t) => { if (alive(j)) tell(t, "", [stop1]); }, alive: () => alive(j) });
      if (!alive(j)) return;
      if (!marked) return drop("Not added.");
      if (marked === "whole") files = window.webMark.readable(files);
      else { if (marked.error) throw new Error(marked.error); docs = [marked]; }
    }
    if (!docs.length) for (const [n, f] of files.entries()) {
      j.n = n; tell(line(), "", [stop1]);
      const d = await (await sendFile(f, many)).json();
      if (!alive(j)) return;
      if (d.error) throw new Error(d.error);
      if (d.book && many) throw new Error("“" + f.name + "” is a whole book. Add it by itself.");
      if (!IMG.test(f.name)) j.kind = "file";
      docs.push(d);
    }
    j.add = docs.length > 1 ? await joinDocs(docs, { partial: true }) : docs[0];
    if (!alive(j)) return;
    if (!(j.add.paras || []).some((p) => p.sentences.join("").trim())) throw new Error("No words could be read in it. Try a closer, sharper photo.");
    j.name = many ? files.length + " scans" : files[0].name.replace(/\.[a-z0-9]+$/i, "");
    tell("“" + clean(j.add.title || j.name) + "” is read. What should happen to it?", "done", [["Choose", () => askWhere(j), true], stop1]);
    say("It is read. Choose what happens to it.");
    askWhere(j);
  } catch (e) { if (job === j) drop("The scan could not be added: " + (/cannot identify image|Could not read this file/i.test(e.message) ? "this file is not a photo or PDF that can be opened." : e.message), "fail"); }
}

// ------------------------------------------------------------------ where it goes
const sheet = B.sheetBox("addSheet", "Add to this page");
function menuOf(intro) {
  const m = sheet.querySelector(".menu"); m.innerHTML = ""; m.appendChild(el("p", "soft savewhat", intro));
  return (label, note, fn) => { const b = el("button"); b.type = "button"; b.append(label); if (note) b.appendChild(el("small", "", note)); b.onclick = fn; m.appendChild(b); };
}
const reading = () => qpos >= 0 && queue.length > 0;
// the articles of the scan that go on from one on this page: [[its number in the scan, its number here], …] (webjoin.js)
function goesOn(add) {
  if (!arts(doc).length || !arts(add).length || doc.source === "web") return [];
  const of = (d, k) => arts(d).map((a, n) => {
    if (a.box) return null;
    const mine = d.paras.filter((p) => p.article === n), head = mine.find((p) => p.headline), named = !(head && head.ocr === false && /…$/.test(a.title || ""));
    const lines = mine.filter((p) => !p.headline).flatMap((p) => p.sentences.concat(p.tail ? [p.tail.text] : []));
    return { k, id: k + ":" + n, n, s: window.webJoin.signs(named ? clean(a.title) : "", lines.map((t, i) => [0, i, 1, 1, t])) };
  }).filter(Boolean);
  return window.webJoin.links(of(doc, 0).concat(of(add, 1))).filter((l) => l.from[0] === "0").map((l) => [+l.to.slice(2), +l.from.slice(2)]);
}
function askWhere(j) {
  if (!alive(j)) return;
  const found = arts(j.add), go = (to, piece) => { sheetClose("addSheet"); settle(j, to, piece); };
  const words = j.add.paras.filter((p) => !p.headline).map((p) => p.sentences.join(" ")).join(" ").slice(0, 110);
  // a whole book, or anything while a book is open, can only be opened on its own (a book's chapters stay its own)
  const own = !!(j.add.book || doc.book);
  sheet.querySelector(".kick").textContent = own ? "Open it on its own" : "Add to this page, or open it on its own";
  const add = menuOf(j.add.book ? "“" + clean(j.add.title) + "” is a whole book: it opens on its own, and its chapters are chosen then." :
    found.length > 1 ? found.length + " articles were found on it: " + found.map((a) => "“" + clean(a.title) + "”").join(", ") + "." : "It begins: “" + (found.length && !found[0].continued ? clean(found[0].title) + ". " : "") + words + "…”");
  const links = own ? [] : goesOn(j.add), told = (n) => "“" + clean(arts(doc)[n].title) + "”";
  if (links.length) {
    const left = found.length - links.length;
    sheet.querySelector(".savewhat").prepend("It goes on with " + links.map((x) => told(x[1])).join(", ").replace(/, (?=“[^“]*$)/, " and ") + " from this page. ");
    add(links.length === 1 ? (left ? "Join that article to its beginning here" : "Join it to its beginning here") : "Join those " + links.length + " to their beginnings here",
      left > 1 ? "the other " + left + " are added as new articles" : left ? "the other is added as a new article" : "", () => go(links));
  }
  if (reading()) add("Open it on its own when this reading ends", "the reading goes on till then", () => { sheetClose("addSheet"); later(j); });
  add("Open it on its own now", reading() ? "this reading stops" : "", () => { sheetClose("addSheet"); job = null; tell(""); topBtn.disabled = endBtn.disabled = false; openOwn(j.add, j.kind, false); });
  if (own) { add("Don’t open it", "", () => { sheetClose("addSheet"); drop("Not opened."); }); sheetOpen("addSheet"); return; }
  add(found.length > 1 ? "Add them here as " + found.length + " new articles" : "Add it here as a new article", "at the end of this page", () => go(null));
  if (!arts(doc).length) add("It continues this text", "at the end", () => go("all"));
  arts(doc).forEach((a, n) => add("Continues “" + clean(a.title) + "”", unit(1) + " " + (n + 1), () => {
    if (found.length < 2) return go(n, null);
    const which = menuOf("Which part of the scan continues “" + clean(a.title) + "”? The rest become new articles.");
    found.forEach((f, k) => which("“" + clean(f.title) + "”", "", () => go(n, k)));
    which("All of it", "", () => go(n, null));
  }));
  add("Don’t add it", "", () => { sheetClose("addSheet"); drop("Not added."); });
  sheetOpen("addSheet");
}
// ------------------------------------------------------------------ opened on its own: now, or when the reading ends
let nextUp = null;                                 // { doc, kind, title }: opens by itself once this reading ends
function openOwn(d, kind, play) {
  const before = doc;
  loaded(Promise.resolve(new Response(JSON.stringify(d), { headers: { "Content-Type": "application/json" } })), kind || "photo").then(() => {
    if (!play || !doc || doc === before) return;   // a whole book waits for its chapters to be chosen: no reading yet
    setTimeout(() => {
      if (!privacy || $("readAll").disabled) return;
      sheetClose("disc"); npOpen(); $("readAll").click();
    }, 600);
    [1700, 2800].forEach((ms) => setTimeout(() => { if (qpos >= 0 && $("disc").classList.contains("open")) sheetClose("disc"); }, ms));   // "Begin listening" is not needed: it has begun
  });
}
function later(j) {
  nextUp = { doc: j.add, kind: j.kind, title: clean(j.add.title || j.name) };
  job = null; topBtn.disabled = endBtn.disabled = false;
  tellNext(); say("“" + nextUp.title + "” opens on its own when this reading ends.");
}
function tellNext() {
  if (!nextUp) return;
  tell("“" + nextUp.title + "” opens on its own when this reading ends.", "done", [
    ["Open it now", () => { const n = nextUp; nextUp = null; tell(""); openOwn(n.doc, n.kind, false); }],
    ["Cancel", () => { nextUp = null; tell(""); say("It will not be opened."); }]]);
}
const pageFinish = finish;
finish = function () {                             // eslint-disable-line no-global-assign
  const out = pageFinish.apply(this, arguments);
  if (nextUp) {
    const n = nextUp; nextUp = null;
    say("This reading has ended. Opening “" + n.title + "”…");
    setTimeout(() => openOwn(n.doc, n.kind, true), 1200);
  }
  return out;
};

// ------------------------------------------------------------------ checked against the photo, then joined
async function ask(path, body, j, label) {
  const s0 = await (await post(path, body)).json();
  if (s0.error) throw new Error(s0.error);
  for (;;) {
    await new Promise((r) => setTimeout(r, 1500));
    if (!alive(j)) return null;
    const s = await (await fetch("/api/proofread-status?id=" + s0.job)).json();
    if (s.error) throw new Error(s.error);
    if (s.state === "done") return s.doc;
    tell(label + (s.message ? " " + s.message.replace(/[.…]*$/, "…") : ""), "", [["Add it now, unchecked", () => { j.hurry = true; place(j); }], ["Don’t add it", () => drop("Not added.")]]);
  }
}
async function check(j) {                          // as runProofread does for a page that is opened
  let d = j.add;
  const proof = (x) => ask("/api/proofread", { privacy: "cloud", doc: x, figures: $("figuresRead").checked }, j, "Checking the scan against the photo.");
  let photos;
  if (d.planned) { photos = (d.photos || [d.photo]).slice(); if (d.closeups) d = await proof(d); }
  else if (d.parts) {
    const parts = d.parts.slice();
    for (const i of parts.keys()) if (parts[i].photo && !parts[i].proofread) { try { parts[i] = await proof(parts[i]); } catch (e) {} if (!alive(j) || !parts[i]) return null; }
    d = await joinDocs(parts, { partial: true }); photos = parts.map((x) => x.photo || "");
  } else { photos = (d.photos && d.photos.length ? d.photos : [d.photo]).slice(); d = await proof(d); }
  if (!alive(j) || !d) return null;
  j.checked = d;                                   // better than the first reading, whatever happens next
  const kept = { parts: d.parts, photo: d.photo, photos: d.photos, proofread: d.proofread };
  try { const s = await ask("/api/sense", { privacy: "cloud", doc: Object.assign({}, d, { parts: undefined }), photos }, j, "Reading the scan through for sense."); if (s) d = Object.assign(s, kept); } catch (e) {}
  return d;
}
async function settle(j, to, piece) {
  if (!alive(j)) return;
  // kept by its words, not its number: the list may be changed while the scan is checked
  if (Array.isArray(to)) { j.joins = to.map(([m, n]) => ({ m, own: clean(arts(j.add)[m].title), id: TR.ids()[n], title: clean(arts(doc)[n].title) })); to = null; }
  j.to = to == null || to === "all" ? to : TR.ids()[to]; j.title = typeof to === "number" ? clean(arts(doc)[to].title) : ""; j.piece = piece == null ? null : piece;
  const photo = j.add.photo || (j.add.parts || []).some((p) => p.photo);
  if (photo && window.webGem && $("proofreadAuto").checked) {
    tell("Checking the scan against the photo. You can go on listening.", "", [["Don’t add it", () => drop("Not added.")]]);
    say("Checking the scan against the photo. It joins the page when it is done.");
    while (proofreading && alive(j)) await new Promise((r) => setTimeout(r, 1000));          // the page itself goes first
    let d = null;
    try { if (alive(j)) d = await check(j); } catch (e) { j.note = " It could not be checked against the photo (" + e.message.replace(/[.\s]+$/, "") + ")."; }
    if (!alive(j) || j.hurry) return;
    if (d || j.checked) j.add = d || j.checked;
  }
  while (proofreading && alive(j)) await new Promise((r) => setTimeout(r, 1000));
  place(j);
}
async function place(j) {
  if (!alive(j)) return;
  let to = j.to;
  if (to === "all" && arts(doc).length) to = 0;    // other things were added meanwhile
  if (to != null && typeof to === "string" && to !== "all") { const n = TR.ids().indexOf(to); to = n >= 0 ? n : arts(doc).findIndex((a) => same(a.title, j.title)); if (to < 0) to = null; }
  // the corrections may have changed how many articles were found
  const n0 = arts(doc).length || 1, piece = j.piece != null && j.piece < arts(j.add).length ? j.piece : null;
  const joins = (j.joins || []).map((x) => {       // found again by their names: the lists may have changed while the scan was checked
    const m = arts(j.add).findIndex((a) => same(a.title, x.own)), n = TR.ids().indexOf(x.id);
    return [m >= 0 ? m : x.m < arts(j.add).length ? x.m : -1, n >= 0 ? n : arts(doc).findIndex((a) => same(a.title, x.title))];
  }).filter((x, i, l) => x[0] >= 0 && x[1] >= 0 && l.findIndex((y) => y[0] === x[0] || y[1] === x[1]) === i);
  if (joins.length) to = joins;
  const r = combine(doc, j.add, to, piece, (n) => reading() && queue.some((i) => flat[i].para === window.webJoin.lastOf(doc.paras, n)));
  swap(r);
  const now = arts(doc), fresh = now.length - n0, heldNew = Object.keys(held).some((k) => k === "all" ? to === "all" : +k >= n0 || +k === to || joins.some((x) => x[1] === +k));
  const done = (to == null ? (fresh > 1 ? "Added as " + fresh + " new articles" : "Added as article " + now.length + (now.length ? ": “" + clean(now[now.length - 1].title) + "”" : "")) :
    joins.length ? (joins.length === 1 ? "Joined to “" + clean(now[joins[0][1]].title) + "”" : joins.length + " articles joined to their beginnings") + (fresh > 0 ? ", and " + fresh + " new " + unit(fresh) + " added" : "") :
    to === "all" ? "Added to the end of this text" : "Added to the end of “" + clean(now[to].title) + "”" + (fresh > 0 ? ", and " + fresh + " new " + unit(fresh) : "")) + "." + (j.note || "")
    + (heldNew ? " Part of it is held back until it is mended: see the notice." : "");
  drop(done);
  tell(done, "done", [["Show it", () => { const b = document.querySelector('#doc .para .box[data-para="' + (to == null ? doc.paras.findIndex((p) => p.article === n0) : r.at) + '"]'); if (b) b.closest(".para").scrollIntoView({ block: "center", behavior: "smooth" }); tell(""); }, true], ["OK", () => tell("")]]);
}

// ------------------------------------------------------------------ hooked into the page
const pageShow = show;
show = function (d, how) {                         // eslint-disable-line no-global-assign
  if (!(how && how.keep)) { epoch++; if (job) { job = null; say("The scan was not added: another document was opened.", true); } tell(""); topBtn.disabled = endBtn.disabled = false; if (sheet.classList.contains("open")) sheetClose("addSheet"); }
  const out = pageShow.apply(this, arguments);
  const off = !doc; topBtn.classList.toggle("hidden", off); endBtn.classList.toggle("hidden", off);
  if (nextUp && !job && !(how && how.keep)) tellNext();                       // still waiting for the reading to end
  if (doc && doc.added) {                          // "See photo" only where there is one
    const pages = srcPages(), shot = new Set(doc.paras.filter((p) => pages.some((s) => p.page >= s.from && p.page <= s.to)).map((p) => p.article));
    document.querySelectorAll("#doc .arthead").forEach((h) => { const t = h.querySelector(".trbtn"), ph = h.querySelector(".seeph"); if (t && ph && !shot.has(+t.dataset.art)) ph.remove(); });
  }
  return out;
};
const pageReset = resetToStart;
resetToStart = function () { if (body.classList.contains("loaded") && !revealing) { epoch++; job = null; tell(""); topBtn.disabled = endBtn.disabled = false; } return pageReset.apply(this, arguments); };      // eslint-disable-line no-global-assign
$("home").onclick = resetToStart;
// a document joined here is not rebuilt from its first reading: that would drop what was added
const pageTidy = canTidy, pageProof = runProofread;
canTidy = () => !(doc && doc.added) && pageTidy();                                  // eslint-disable-line no-global-assign
runProofread = function () { if (doc && doc.added) return say("This page has a scan added to it, so it is no longer proofread as a whole. Use Edit text to mend a word.", true); return pageProof.apply(this, arguments); };      // eslint-disable-line no-global-assign
$("proofread").onclick = $("proofreadNow").onclick = () => runProofread();
const moreOpen = openMore;
openMore = function () {                           // eslint-disable-line no-global-assign
  moreOpen.apply(this, arguments);
  if (!doc) return;
  const b = el("button"); b.type = "button"; b.append("Add a photo, scan or file"); b.appendChild(el("small", "", doc.book ? "opens on its own" : "to this page, or on its own")); b.onclick = () => { sheetClose("moreSheet"); begin(); };
  $("moreList").insertBefore(b, $("moreList").children[1] || null);
};
$("moreBtn").onclick = openMore;
window.webSwap = swap;                             // webmark.js: an article joins the open page without losing the place
window.webAddFiles = addFiles;                     // for tests
})();
