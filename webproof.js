/* Orattrrr web, 20 Dec 2026: a PDF's text checked against pictures of its own pages.
   The text taken out of a PDF can differ from what is printed (small capitals read as broken letters, words run
   together, an old font's letters mixed up). When a Gemini key is saved and "Proofread photos and PDFs automatically"
   is on, each page of what is open (a book's chosen chapters only) is drawn here and sent, a few pages at a time, with
   its text; Gemini answers with the places that differ, and they are mended in the open document while it is being
   read: the voice is never stopped. The pages nearest the place being read go first. A model that is slow or busy
   hands the pages to the next (worker.js). What was found is kept per page, so a page is never asked about twice,
   and the PDF itself is kept (the 4 opened most recently) for chapters added later. */
(() => {
"use strict";
const B = window.WEBBOOKS, api = () => window.ORATTRRR_WEB;

// ------------------------------------------------------------------ kept on this phone: the PDFs, and pages checked
let dbp = null;
function db() {
  if (!dbp) dbp = new Promise((res, rej) => {
    const r = indexedDB.open("orattrrr-pdfs", 1);
    r.onupgradeneeded = () => { r.result.createObjectStore("files", { keyPath: "key" }); r.result.createObjectStore("pages", { keyPath: "key" }); };
    r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
  });
  return dbp;
}
async function op(store, mode, fn) {
  const d = await db();
  return new Promise((res, rej) => {
    const tx = d.transaction(store, mode), out = fn(tx.objectStore(store));
    tx.oncomplete = () => res(out && out.result); tx.onerror = () => rej(tx.error); tx.onabort = () => rej(tx.error);
  });
}
async function keepFile(key, file) {
  try {
    await op("files", "readwrite", (s) => s.put({ key, file, used: Date.now() }));
    const all = (await op("files", "readonly", (s) => s.getAll())) || [];
    const old = all.sort((a, b) => b.used - a.used).slice(4);
    if (old.length) await op("files", "readwrite", (s) => old.forEach((r) => s.delete(r.key)));
  } catch (e) {}
}
async function fileFor(pdf) {
  const mem = api().pdfFiles && api().pdfFiles.get(pdf.key);
  if (mem) return mem;
  try { const r = await op("files", "readonly", (s) => s.get(pdf.key)); return r ? r.file : null; } catch (e) { return null; }
}
const pageKey = (pdf, n) => pdf.key + "|" + n;
async function pagesKnown(pdf, list) {             // page -> its fixes, for the pages checked before
  const out = new Map();
  try {
    const got = await op("pages", "readonly", (s) => { const q = { result: [] }; list.forEach((n) => { const g = s.get(pageKey(pdf, n)); g.onsuccess = () => { if (g.result) q.result.push(g.result); }; }); return q; });
    (got || []).forEach((r) => out.set(r.page, r.fixes || []));
  } catch (e) {}
  return out;
}
const keepPage = (pdf, n, fixes) => op("pages", "readwrite", (s) => s.put({ key: pageKey(pdf, n), page: n, fixes, at: Date.now() })).catch(() => {});

// ------------------------------------------------------------------ the status line under the title
const box = el("div", "proofbanner pagecheck hidden"); box.id = "pageCheck"; box.setAttribute("role", "status");
$("doc").before(box);
function tell(text, kind, buttons) {
  box.className = "proofbanner pagecheck " + (kind || "") + (text ? "" : " hidden"); box.textContent = "";
  if (!text) return;
  const row = el("span", "addrow"); row.appendChild(el("span", "", text));
  (buttons || []).forEach(([label, fn, main]) => { const b = el("button", "btn" + (main ? " primary" : ""), label); b.type = "button"; b.onclick = fn; row.appendChild(b); });
  box.append(el("span", "spin"), row);
}

// ------------------------------------------------------------------ what is asked
const SYSTEM = `You proofread text that a program took out of a PDF, against pictures of the same pages. The pictures are attached, each after its page number. The text follows, one paragraph per line, each line starting with its number in square brackets, e.g. [P3].

Compare every paragraph with what is printed on the page and report each place where the words or letters differ: words misread, broken up or run together, letters missing, extra or in the wrong order, wrong numbers or amounts, headings that came out as broken letters (for example small capitals read as "G B Y C" or "ECIDE TO ECIDE"), letters of an old Hindi font mixed up, a space missing between two words.

Leave alone: punctuation and quote or dash styles, capital letters that match the page, where the lines break, text printed in the picture that is not in the paragraphs (running heads, page numbers, captions, charts). Do not reword, shorten or explain anything, and never add a sentence that is not already in the paragraph. Do not report a place that is already correct.

Return one JSON object: {"fixes": [{"p": the paragraph's number, "was": the wrong text copied exactly from that paragraph, a few words long and found only once in it, "now": what the page actually says there}]}. If everything matches, return {"fixes": []}.`;
const SCHEMA = { type: "OBJECT", properties: { fixes: { type: "ARRAY", items: { type: "OBJECT", properties: { p: { type: "INTEGER" }, was: { type: "STRING" }, now: { type: "STRING" } }, required: ["p", "was", "now"] } } }, required: ["fixes"] };
const PAGE_CHARS = 9000, PAGE_MAX = 4, LANES = 2;

let pdfjsDoc = null, pdfjsKey = "";
async function drawPage(file, key, n) {             // page n as a JPEG about 1400 pixels wide, in base64
  if (pdfjsKey !== key) {
    if (pdfjsDoc) try { pdfjsDoc.destroy(); } catch (e) {}
    const lib = await api().pdfjs();
    pdfjsDoc = await lib.getDocument({ data: new Uint8Array(await file.arrayBuffer()), isEvalSupported: false }).promise; pdfjsKey = key;
  }
  const pg = await pdfjsDoc.getPage(n), vp1 = pg.getViewport({ scale: 1 });
  const scale = Math.min(1400 / vp1.width, 2000 / vp1.height, 3), vp = pg.getViewport({ scale });
  const c = document.createElement("canvas"); c.width = Math.round(vp.width); c.height = Math.round(vp.height);
  const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height);
  await pg.render({ canvasContext: g, viewport: vp }).promise;
  pg.cleanup();
  const url = c.toDataURL("image/jpeg", 0.82); c.width = c.height = 0;
  return url.slice(url.indexOf(",") + 1);
}
const paraText = (p) => p.sentences.map((s) => s.replace(/^\u00a4/, "")).join(" ");
function parseFixes(text) {
  const c = JSON.parse(text).candidates[0];
  const words = c.content.parts.filter((p) => !p.thought).map((p) => p.text || "").join("");
  const data = JSON.parse(words.slice(words.indexOf("{"), words.lastIndexOf("}") + 1));
  return Array.isArray(data.fixes) ? data.fixes : [];
}

// ------------------------------------------------------------------ mending the open document
const sane = (was, now) => typeof was === "string" && typeof now === "string" && was.trim() && was !== now && was.length <= 400
  && now.length <= Math.max(60, was.length * 3) && !/[\[\]{}]/.test(now) && !/^\s*\[P\d+\]/.test(now);
function mend(p, was, now) {                       // in one sentence of paragraph p: true when mended
  for (let si = 0; si < p.sentences.length; si++) {
    const s = p.sentences[si], mark = s.startsWith("\u00a4") ? "\u00a4" : "", t = mark ? s.slice(1) : s;
    const at = t.indexOf(was);
    if (at < 0 || t.indexOf(was, at + 1) >= 0) continue;
    const out = (t.slice(0, at) + now + t.slice(at + was.length)).replace(/ {2,}/g, " ").trim();
    if (!out) return false;                        // a sentence is never emptied
    p.sentences[si] = mark + out;
    return true;
  }
  return false;
}
// fixes: [{ page, was, now, para? }] -> how many were made. Hand-made changes win: a text no longer there is left.
function apply(d, fixes) {
  if (!d.baseKey && B && B.docKey) d.baseKey = B.docKey(d);      // the document keeps its key (Recent, bookmarks)
  let made = 0;
  for (const f of fixes) {
    if (!sane(f.was, f.now)) continue;
    const order = [];
    if (f.para && d.paras.includes(f.para)) order.push(f.para);
    d.paras.forEach((p) => { if (pg(p) === f.page && p !== f.para) order.push(p); });
    for (const p of order) {
      const before = paraText(p);
      if (!mend(p, f.was, f.now)) continue;
      made++;
      (d.pageFixes = d.pageFixes || []).push({ page: f.page, was: f.was, now: f.now });
      if (p.headline && p.article != null && d.articles && d.articles[p.article]) {     // the contents list shows it too
        const a = d.articles[p.article];
        if (a.title === before || a.title.replace(/\s+/g, " ") === before) { a.title = paraText(p); if (d.title === before) d.title = a.title; }
      }
      break;
    }
  }
  return made;
}
let held = [];                                     // fixes found while the text is shown in another language
function land(fixes) {
  if (!doc || !fixes.length) return 0;
  if (narrate()) { held = held.concat(fixes); return 0; }
  const made = apply(doc, fixes);
  if (made) {
    noteFixes(doc);
    window.webSwap({ doc, at: 0, count: 0, first: 0 });
    if (B.onShelf()) B.shelfAdd().catch(() => {});
  }
  return made;
}
function noteFixes(d) {
  const n = (d.pageFixes || []).length;
  d.notes = (d.notes || []).filter((x) => !/^Checked against the PDF's pages/.test(x));
  if (n) d.notes = d.notes.concat("Checked against the PDF's pages: " + n + " place" + (n === 1 ? "" : "s") + " mended where the text taken out of the file differed from the page (Gemini).");
}

// ------------------------------------------------------------------ the check, page by page
let epoch = 0, run = null;
const autoOn = () => !!(window.webGem && $("proofreadAuto").checked);
const pg = (p) => p.pdfPage || 0;                  // its page in the PDF (a part added from elsewhere has none)
function pagesOf(d) { return [...new Set(d.paras.filter((p) => pg(p) > 0).map(pg))].sort((a, b) => a - b); }
function hereNow() {                               // the page being read (or looked at): checking starts there
  const pi = queue.length && qpos >= 0 && flat[queue[qpos]] ? flat[queue[qpos]].para : 0;
  return pg(doc.paras[pi] || {}) || pagesOf(doc)[0] || 1;
}
function nextGroup(r) {                            // the next pages to send: from where the listener is, onwards
  const here = hereNow(), left = r.todo.filter((n) => !r.busy.has(n));
  if (!left.length) return null;
  const ahead = left.filter((n) => n >= here), start = ahead.length ? ahead[0] : left[0];
  const group = []; let chars = 0;
  for (const n of left.filter((m) => m >= start)) {
    if (group.length && (n !== group[group.length - 1] + 1 || group.length >= PAGE_MAX)) break;
    const c = doc.paras.filter((p) => pg(p) === n).reduce((k, p) => k + paraText(p).length, 0);
    if (group.length && chars + c > PAGE_CHARS) break;
    group.push(n); chars += c;
  }
  return group;
}
async function ask(r, group) {
  const file = r.file, parts = [], sent = [];
  for (const n of group) {
    const data = await drawPage(file, r.pdf.key, n);
    if (!alive(r)) return null;
    parts.push({ text: "Page " + n + ":" }, { inlineData: { mimeType: "image/jpeg", data } });
  }
  const lines = [];
  doc.paras.forEach((p) => { if (group.includes(pg(p))) { sent.push(p); lines.push("[P" + sent.length + "] " + paraText(p)); } });
  if (!lines.length) return [];
  parts.push({ text: "The text taken out of " + (group.length === 1 ? "this page" : "these pages") + ", paragraph by paragraph:\n" + lines.join("\n") });
  const body = JSON.stringify({ systemInstruction: { parts: [{ text: SYSTEM }] }, contents: [{ role: "user", parts }],
    generationConfig: { temperature: 0, responseMimeType: "application/json", responseSchema: SCHEMA, mediaResolution: "MEDIA_RESOLUTION_HIGH", thinkingConfig: { thinkingLevel: "low" } } });
  const q = api().askGemini({ body });
  r.asking.add(q.id);
  const got = await q;
  r.asking.delete(q.id);
  if (got.status !== 200) { const e = new Error("refused"); e.status = got.status; e.text = got.text; throw e; }
  return parseFixes(got.text).map((f) => {
    const p = sent[(+f.p || 0) - 1];
    return p ? { page: pg(p), para: p, was: String(f.was || ""), now: String(f.now == null ? "" : f.now) } : null;
  }).filter(Boolean);
}
const alive = (r) => run === r && r.epoch === epoch && !r.stopped;
function progress(r) {
  if (!alive(r)) return;
  const total = r.total, done = total - r.todo.length;
  tell("Checking the text against the PDF's pages: " + done + " of " + total + " page" + (total === 1 ? "" : "s") + (r.made ? ", " + r.made + " place" + (r.made === 1 ? "" : "s") + " mended" : "") + ". Reading goes on meanwhile.", "",
    [["Stop", () => stopCheck(true)]]);
}
async function lane(r) {
  while (alive(r)) {
    const group = nextGroup(r);
    if (!group || !group.length) return;
    group.forEach((n) => r.busy.add(n));
    let fixes = null;
    try { fixes = await ask(r, group); }
    catch (e) {
      if (e.status && [400, 401, 403].includes(e.status) && !/think/i.test(e.text || "")) { r.refused = true; r.stopped = true; return; }
      r.tries = (r.tries || 0) + 1;
      if (r.tries > 6) { r.stopped = true; r.gaveUp = true; return; }
      group.forEach((n) => r.busy.delete(n));
      if (group.length > 1) r.small = true;
      await new Promise((res) => setTimeout(res, 4000));
      continue;
    }
    if (!fixes || !alive(r)) return;
    for (const n of group) {
      keepPage(r.pdf, n, fixes.filter((f) => f.page === n).map((f) => ({ was: f.was, now: f.now })));
      r.todo = r.todo.filter((m) => m !== n); r.busy.delete(n);
    }
    doc.checkedPages = [...new Set((doc.checkedPages || []).concat(group))];
    r.made += land(fixes);
    progress(r);
  }
}
let starting = false;
async function startCheck(force) {
  if (starting || (run && alive(run))) return;
  starting = true;
  try { await begin(force); } finally { starting = false; }
  if (run) await finish(run);
}
async function begin(force) {
  const d = doc;
  if (!d || !d.pdf || !d.paras || !d.paras.length) return;
  const pdf = d.pdf, all = pagesOf(d), done = new Set(d.checkedPages || []);
  let todo = all.filter((n) => !done.has(n));
  if (!todo.length) { if (force) say("Every open page has been checked against the PDF already."); return; }
  // pages checked before (this PDF opened again, or chapters added): their fixes, without asking again
  const known = await pagesKnown(pdf, todo);
  if (doc !== d) return;
  if (known.size) {
    const fixes = []; known.forEach((list, n) => list.forEach((f) => fixes.push({ page: n, was: f.was, now: f.now })));
    d.checkedPages = [...new Set((d.checkedPages || []).concat([...known.keys()]))];
    land(fixes);
    todo = todo.filter((n) => !known.has(n));
  }
  if (!todo.length) return;
  if (!force && !autoOn()) return;
  if (!window.webGem) return say("Checking a PDF against its pages needs a Gemini key: add one in Settings.", true);
  const file = await fileFor(pdf);
  if (doc !== d) return;
  if (!file) {
    if (force) return choosePdf(pdf);
    return;                                        // opened from Recent with its PDF no longer kept: More offers to check it
  }
  run = { epoch, pdf, file, todo, total: todo.length, busy: new Set(), asking: new Set(), made: 0 };
  progress(run);
}
async function finish(r) {
  await Promise.all(Array.from({ length: LANES }, () => lane(r)));
  if (run !== r || r.epoch !== epoch) return;
  run = null;
  const checked = r.total - r.todo.length;
  if (r.refused) return tell("Gemini refused the key, so the pages were not checked. Check the key in Settings.", "fail", [["OK", () => tell("")]]);
  if (r.stopped && !r.gaveUp) return tell("");
  const text = (r.gaveUp ? "Gemini is busy: " + checked + " of " + r.total + " pages were checked; More → Check against the PDF's pages tries the rest later. " : "Checked " + checked + " page" + (checked === 1 ? "" : "s") + " against the PDF. ")
    + (r.made ? r.made + " place" + (r.made === 1 ? " was" : "s were") + " mended." : "Nothing needed mending.");
  tell(text, r.gaveUp ? "fail" : "done", (doc.pageFixes || []).length ? [["Show them", showFixes, true], ["OK", () => tell("")]] : [["OK", () => tell("")]]);
}
function stopCheck(byHand) {
  if (!run) return;
  run.stopped = true; run.asking.forEach((id) => api().dropGemini(id));
  if (byHand) { const r = run; run = null; tell("Stopped. " + (r.total - r.todo.length) + " of " + r.total + " pages were checked; More → Check against the PDF's pages goes on later.", "done", [["OK", () => tell("")]]); }
}

// ------------------------------------------------------------------ the same PDF chosen again (its copy was not kept)
const again = document.createElement("input"); again.type = "file"; again.accept = ".pdf,application/pdf"; again.hidden = true;
document.body.appendChild(again);
let againWant = null;
function choosePdf(pdf) { againWant = pdf; say("Choose “" + pdf.name + "” again: it is needed to see its pages."); again.click(); }
again.onchange = () => {
  const f = again.files[0], want = againWant; again.value = ""; againWant = null;
  if (!f || !want || !doc || !doc.pdf || doc.pdf.key !== want.key) return;
  if (f.size !== want.size) return say("That is a different file from “" + want.name + "”. Choose the same PDF.", true);
  api().pdfFiles.set(want.key, f); keepFile(want.key, f);
  startCheck(true);
};

// ------------------------------------------------------------------ what was mended, to look at
const sheet = B.sheetBox("pageFixSheet", "Mended against the PDF's pages");
function showFixes() {
  const list = sheet.querySelector(".menu"); list.textContent = "";
  for (const f of (doc && doc.pageFixes) || []) {
    const b = el("button"); b.type = "button";
    b.append("“" + f.now + "”"); b.appendChild(el("small", "", "page " + f.page + " · was “" + f.was + "”"));
    b.onclick = () => {
      sheetClose("pageFixSheet");
      const pi = doc.paras.findIndex((p) => pg(p) === f.page && paraText(p).includes(f.now));
      const box = pi >= 0 && document.querySelector('#doc .para .box[data-para="' + pi + '"]');
      if (box) { const para = box.closest(".para"); npClose(); para.scrollIntoView({ block: "center", behavior: "smooth" }); para.classList.add("flash"); setTimeout(() => para.classList.remove("flash"), 2500); }
    };
    list.appendChild(b);
  }
  sheetOpen("pageFixSheet");
}

// ------------------------------------------------------------------ hooked into the page
const pageShow = show;
show = function (d, how) {                         // eslint-disable-line no-global-assign
  const fresh = !(how && how.keep);
  if (fresh) { epoch++; if (run) stopCheck(false); run = null; held = []; tell(""); }
  const out = pageShow.apply(this, arguments);
  if (doc && doc === d && doc.pdf) {
    const f = api().pdfFiles && api().pdfFiles.get(doc.pdf.key);
    if (f && fresh) keepFile(doc.pdf.key, f);
    if (fresh || !run) setTimeout(() => { if (doc === d) startCheck(false); }, fresh ? 1500 : 300);
  }
  return out;
};
const pageReset = resetToStart;
resetToStart = function () { epoch++; if (run) stopCheck(false); run = null; tell(""); return pageReset.apply(this, arguments); };      // eslint-disable-line no-global-assign
$("home").onclick = resetToStart;
// fixes found while the text was shown in another language land once it is back in its own
setInterval(() => { if (held.length && doc && !narrate()) { const f = held; held = []; if (run) run.made += land(f); else land(f); } }, 3000);
// the switch says what it does now
try { MORE_SW.forEach((x) => { if (x[0] === "proofreadAuto") x[1] = "Proofread photos and PDFs automatically"; }); } catch (e) {}
const swText = $("autoProofWrap").querySelector("span:last-child"); if (swText) swText.textContent = "Proofread photos and PDFs automatically";
$("autoProofWrap").title = "Cloud only: photographed pages are read again from the photo, and a PDF's text is checked against its pages (Gemini)";
$("proofreadAuto").addEventListener("change", () => { if ($("proofreadAuto").checked && doc && doc.pdf) startCheck(false); else if (!$("proofreadAuto").checked && run) stopCheck(true); });
const moreOpen = openMore;
openMore = function () {                           // eslint-disable-line no-global-assign
  moreOpen.apply(this, arguments);
  if (!doc || !doc.pdf) return;
  const all = pagesOf(doc), done = new Set(doc.checkedPages || []), left = all.filter((n) => !done.has(n)).length;
  const b = el("button"); b.type = "button";
  b.append(run ? "Checking against the PDF's pages" : "Check against the PDF's pages");
  b.appendChild(el("small", "", run ? "under way" : left ? left + " page" + (left === 1 ? "" : "s") + " to check" : "all checked" + ((doc.pageFixes || []).length ? ": " + doc.pageFixes.length + " mended" : "")));
  b.onclick = () => { sheetClose("moreSheet"); if (!left && (doc.pageFixes || []).length) showFixes(); else startCheck(true); };
  if (run || left || (doc.pageFixes || []).length) $("moreList").insertBefore(b, $("moreList").children[1] || null);
};
$("moreBtn").onclick = openMore;
window.webPageCheck = { start: () => startCheck(true), stop: () => stopCheck(true), apply, state: () => run };   // tests
})();
