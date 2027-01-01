/* Orator web: stands in for the Mac server. fetch("/api/...") is answered by the worker; nothing else changes. */
(() => {
"use strict";
const STORE = "orattrrr.web.state";
const PDFJS = "vendor/pdfjs/pdf.min.js", PDFWORKER = "vendor/pdfjs/pdf.worker.min.js";
const realFetch = window.fetch.bind(window);
const local = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
const testVoice = local && new URLSearchParams(location.search).has("testvoice");      // never on a published page

const read = () => { try { return localStorage.getItem(STORE) || "{}"; } catch (e) { return "{}"; } };
// 30 Dec 2026: every open page has an engine with its own copy of the keys, settings and counts. A page used to save its whole
// copy, so one left open put an old key back over a key just saved in another. Now a page saves only what its own engine
// changed (`base` is what that engine last said), and takes over a key saved in another page (the "storage" event).
const KEYS = ["key", "gemini", "gemini2"];
let base = {};
const parsed = (s) => { try { return JSON.parse(s) || {}; } catch (e) { return {}; } };
const same = (a, b, name) => (a[name] || "") === (b[name] || "");
const keep = (s, taken) => {                         // taken: the keys in it came from another page, so they are saved already
  const now = parsed(s), all = parsed(read());
  for (const name in now) if (!same(now, base, name) && !(taken && KEYS.includes(name))) all[name] = now[name];
  try { localStorage.setItem(STORE, JSON.stringify(all)); base = now; }
  catch (e) { if (taken) for (const name of KEYS) base[name] = now[name]; }      // the rest is tried again with the next answer
};
window.addEventListener("storage", (e) => {
  if (!worker || (e.key !== STORE && e.key !== null)) return;
  const all = parsed(read());
  if (KEYS.some((name) => !same(all, base, name))) worker.postMessage({ type: "keys", state: JSON.stringify(all) });
});
const WEB = window.ORATTRRR_WEB = { testVoice, onEngine() {}, engine: "starting", engineError: "" };

let worker = null, seq = 0;
const BUSY = {};                                    // kind ("translate", "proofread") -> its latest progress
const waiting = new Map();
function start() {
  if (worker) return worker;
  worker = new Worker("worker.js");
  worker.onmessage = (e) => {
    const m = e.data;
    if (typeof m === "string") {                    // progress of a translation or proofreading the worker is busy with
      try { const p = JSON.parse(m); if (p.message) { if (p.job) { const b = BUSY[p.kind]; p.ready = (b && b.job === p.job && b.ready || []).concat(p.ready || []); } else if (BUSY[p.kind]) { p.job = BUSY[p.kind].job; p.ready = BUSY[p.kind].ready; } BUSY[p.kind] = p; } else delete BUSY[p.kind]; } catch (err) {}
      try { WEB.onBusy && WEB.onBusy(); } catch (err) {}
      return;
    }
    if (m.type === "marked" || m.type === "marked-done") {      // articles marked on a photo, as they are read (webmark.js)
      if (m.state) keep(m.state);
      try { WEB.onMarked && WEB.onMarked(m); } catch (err) { console.error(err); }
      return;
    }
    if (m.type === "keys-taken") { keep(m.state, true); try { WEB.onKeys && WEB.onKeys(); } catch (err) { console.error(err); } return; }
    if (m.type === "gemini-reply") { const w = geminiWaiting.get(m.id); geminiWaiting.delete(m.id); if (w) w(m); return; }
    if (m.type === "jobs-done") { for (const k in BUSY) delete BUSY[k]; if (m.state) keep(m.state); return; }
    if (m.type) { WEB.engine = m.type; WEB.engineError = m.error || ""; WEB.onEngine(); if (m.type === "failed") failAll(m.error); return; }
    if (m.state) keep(m.state);
    const w = waiting.get(m.id); if (!w) return;
    waiting.delete(m.id);
    w.resolve(new Response(m.body, { status: m.status, headers: m.headers }));
  };
  worker.onerror = () => { WEB.engine = "failed"; WEB.onEngine(); failAll("it could not start"); };
  const state = read(); base = parsed(state);
  worker.postMessage({ type: "init", state, testVoice });
  return worker;
}
function failAll(why) {
  const msg = "The reading engine could not start (" + why + "). Check your connection and reload the page.";
  for (const w of waiting.values()) w.resolve(new Response(JSON.stringify({ error: msg }), { status: 500, headers: { "Content-Type": "application/json" } }));
  try { WEB.onMarked && WEB.onMarked({ type: "marked-failed", error: msg }); } catch (e) {}
  waiting.clear(); worker.terminate(); worker = null;                       // the next call tries again
}
function ask(method, path, headers, body) {
  const w = start(), id = ++seq;
  return new Promise((resolve) => {
    waiting.set(id, { resolve });
    w.postMessage({ id, method, path, headers, body }, body ? [body] : []);
  });
}
const json = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json" } });

// ------------------------------------------------------------------ PDF: the text is taken out here, then the Mac's rules shape it
function loadScript(src) {
  return new Promise((res, rej) => { const s = document.createElement("script"); s.src = src; s.onload = res; s.onerror = () => rej(new Error("Could not load a part of the page. Check your connection.")); document.head.appendChild(s); });
}
async function pdfPages(file) {
  if (typeof pdfjsLib === "undefined") await loadScript(PDFJS);
  pdfjsLib.GlobalWorkerOptions.workerSrc = PDFWORKER;
  let pdf;
  try { pdf = await pdfjsLib.getDocument({ data: new Uint8Array(await file.arrayBuffer()), isEvalSupported: false }).promise; }
  catch (e) { throw new Error("This PDF could not be opened" + (/password/i.test(String(e && e.message)) ? " (it is password protected)." : ".")); }
  const pages = [], geo = [];
  for (let n = 1; n <= pdf.numPages; n++) {
    const pg = await pdf.getPage(n), vp = pg.getViewport({ scale: 1 });
    const tc = await pg.getTextContent();
    let { out, placed, cols } = readingOrder(tc.items, vp);
    if (cols >= 2) {                                  // a page of columns: its photo captions are left out (13 Dec 2026 b)
      const pics = await pictureBoxes(pg, vp).catch(() => []);
      const look = await pageLook(pg, vp).catch(() => null);   // and its boxes found by their colours (13 Dec 2026 d)
      if (pics.length || look) ({ out, placed, cols } = readingOrder(tc.items, vp, pics, look));
    }
    pages.push(out.join("\n"));
    geo.push({ w: Math.round(vp.width), h: Math.round(vp.height), lines: placed, cols });
    pg.cleanup();
  }
  // the book's own contents (its outline), as page numbers
  const outline = [];
  try {
    const walk = async (items, level) => {
      for (const it of items || []) {
        if (outline.length > 600) return;
        let page = null;
        try {
          const dest = typeof it.dest === "string" ? await pdf.getDestination(it.dest) : it.dest;
          if (dest && dest[0] != null) page = (typeof dest[0] === "number" ? dest[0] : await pdf.getPageIndex(dest[0])) + 1;
        } catch (e) {}
        if (page && (it.title || "").trim()) outline.push({ title: it.title.trim().replace(/\s+/g, " "), page, level });
        if (level < 1) await walk(it.items, level + 1);
      }
    };
    await walk(await pdf.getOutline(), 0);
  } catch (e) {}
  // A scanned PDF has pictures of pages, not text: each chosen page is drawn here and read by Google Vision. When the
  // book has its own contents, its chapters are offered first and only their pages are read (13 Dec 2026 c).
  const blank = pages.filter((t) => t.replace(/\s/g, "").length < 15).length;
  let scanned = null, scanBook = null, wanted = null;
  if (blank >= Math.max(1, pdf.numPages * 0.5)) {
    const top = outline.filter((o) => o.level === 0).sort((a, b) => a.page - b.page)
      .filter((o, k, all) => !k || o.page !== all[k - 1].page);
    if (top.length >= 2 && window.webPickChapters) {
      const chaps = (top[0].page > 1 ? [{ title: "Opening pages", page: 1 }] : []).concat(top.map((o) => ({ title: o.title, page: o.page })));
      chaps.forEach((c, k) => { c.to = k + 1 < chaps.length ? chaps[k + 1].page - 1 : pdf.numPages; });
      const chosen = file.chosenChapters || await window.webPickChapters(chaps.map((c) => ({ title: c.title,
        note: c.to > c.page ? "pages " + c.page + "–" + c.to : "page " + c.page })), {
        intro: "The pages of this book are pictures. Google reads only the pages of the chapters you choose (each page is one of your free 1,000 a month). The rest stay unread on this phone until you add them.",
        ticked: new Set(), what: "scanned" });
      if (!chosen) throw new Error("Nothing was read. Open the PDF again to choose its chapters.");
      wanted = [];
      chosen.slice().sort((a, b) => a - b).forEach((k) => { for (let n = chaps[k].page; n <= chaps[k].to; n++) wanted.push(n); });
      scanBook = { name: file.name, size: file.size, pages: pdf.numPages, chapters: chaps.map((c) => ({ title: c.title, page: c.page, to: c.to })), chosen: chosen.slice().sort((a, b) => a - b) };
    }
    scanned = await scanPages(pdf, wanted, file.name + "|" + file.size + "|" + pdf.numPages);
  }
  pdf.destroy();
  if (scanned && scanBook) {
    return { scanned: true, geo: scanned.geo, from: scanned.from, scanBook,
      outline: scanBook.chapters.filter((c, k) => scanBook.chosen.includes(k) && !(k === 0 && c.title === "Opening pages")).map((c) => ({ title: c.title, page: c.page, level: 0 })) };
  }
  if (scanned) return { scanned: true, geo: scanned.geo, outline: outline.filter((o) => o.page >= scanned.from && o.page <= scanned.to), from: scanned.from };
  return { pages, geo, outline };
}
// ------------------------------------------------------------------ a PDF page in reading order (13 Dec 2026)
// The lines used to be made straight across the page, so on a newspaper or magazine page the first line of every
// column was joined into one line, then the second, and so on. Now the page is first cut at its white gutters and gaps
// (columns side by side, and bands one above another, such as a headline across several columns), and each column is
// read from top to bottom before the next. Lines printed in the top or foot margin (running heads, page numbers) come
// first and last, as books.py expects.
function readingOrder(items, vp, pics, look) {
  const W = vp.width, H = vp.height, segs = [];
  let lastSeg = null;
  for (const it of items) {
    // 29 Dec 2026: a space between two typefaces ("isbelowthe 200-day", with "below" in italics) comes as a piece of its
    // own; it is kept on the word before it instead of being thrown away.
    if (it.str && !it.str.trim() && it.transform && lastSeg && (it.width || 0) > lastSeg.h * 0.08
      && Math.abs(vp.viewBox[3] - it.transform[5] - lastSeg.y1) < lastSeg.h * 0.4 && Math.abs(it.transform[4] - vp.viewBox[0] - lastSeg.x1) < lastSeg.h * 0.4) {
      const q = lastSeg.parts[0]; if (!q.s.endsWith(" ")) q.s += " ";
      continue;
    }
    if (!it.str || !it.str.trim() || !it.transform) continue;
    const [a, b] = it.transform;
    if (Math.abs(b) > Math.abs(a) * 0.5) continue;                  // turned text in a margin
    const h = it.height || Math.abs(it.transform[3]) || 10;
    const x0 = it.transform[4] - vp.viewBox[0], y0 = vp.viewBox[3] - it.transform[5] - h;
    lastSeg = { x0, x1: x0 + (it.width || 0), y0, y1: y0 + h, h, font: it.fontName || "", parts: [{ x: x0, w: it.width || 0, s: it.str, f: it.fontName || "" }] };
    segs.push(lastSeg);
  }
  // the words of one line of one column become one piece; a gutter keeps two columns apart
  segs.sort((p, q) => p.y0 - q.y0 || p.x0 - q.x0);
  const rows = [];
  for (const g of segs) {
    let row = rows.find((r) => Math.abs(r.y0 - g.y0) < Math.max(2, Math.min(r.h, g.h) * 0.35) && Math.abs(r.h - g.h) < Math.max(r.h, g.h) * 0.4);
    if (!row) { row = { y0: g.y0, h: g.h, list: [] }; rows.push(row); }
    row.list.push(g);
  }
  const pieces = [];
  for (const r of rows) {
    r.list.sort((p, q) => p.x0 - q.x0);
    let cur = null;
    for (const g of r.list) {
      if (cur && g.x0 - cur.x1 < Math.max(cur.h, g.h) * 0.45) {
        cur.x1 = Math.max(cur.x1, g.x1); cur.y0 = Math.min(cur.y0, g.y0); cur.y1 = Math.max(cur.y1, g.y1); cur.h = Math.max(cur.h, g.h); cur.parts.push(...g.parts);
      } else { cur = Object.assign({}, g, { parts: g.parts.slice() }); pieces.push(cur); }
    }
  }
  if (pics && pics.length) { const kept = dropCaptions(pieces, pics); pieces.length = 0; pieces.push(...kept); }
  const margin = (p) => (p.y1 < H * 0.07 || p.y0 > H * 0.93) && p.x1 - p.x0 < W * 0.5;
  const top = pieces.filter((p) => margin(p) && p.y1 < H * 0.07), foot = pieces.filter((p) => margin(p) && p.y0 > H * 0.93);
  let leaves = [];
  const cut = (list, depth, into) => {
    into = into || leaves;
    if (list.length < 2 || depth > 60) { if (list.length) into.push(list); return; }
    const hs = list.map((p) => p.h).sort((x, y) => x - y), med = hs[hs.length >> 1];
    const split = (lo, hi, gap, widestOnly) => {
      const sorted = list.slice().sort((p, q) => lo(p) - lo(q)), groups = [];
      let cur = [sorted[0]], end = hi(sorted[0]), best = 0, at = -1;
      sorted.slice(1).forEach((p, k) => {
        const g = lo(p) - end;
        if (g > gap) { if (widestOnly) { if (g > best) { best = g; at = k + 1; } } else { groups.push(cur); cur = []; } }
        cur.push(p);
        end = Math.max(end, hi(p));
      });
      if (widestOnly) return at > 0 ? [sorted.slice(0, at), sorted.slice(at)] : [list];
      groups.push(cur);
      return groups;
    };
    // First a clear gap right across (a headline above its columns, one story above another), then the gutters
    // between columns, then the widest narrower gap right across (a headline set close above its columns).
    let groups = split((p) => p.y0, (p) => p.y1, med * 1.0);
    if (groups.length < 2) groups = split((p) => p.x0, (p) => p.x1, med * 0.7);
    if (groups.length < 2) groups = split((p) => p.y0, (p) => p.y1, med * 0.35, true);
    if (groups.length < 2) { into.push(list); return; }
    groups.forEach((g) => cut(g, depth + 1, into));
  };
  if (top.length) leaves.push(top);
  // A box (a run of lines on one tint: a data box, highlights, a side piece) is cut as one piece, so it stays where it
  // stands in its article's column, and its own lines are put in order inside it (13 Dec 2026 d).
  const body = pieces.filter((p) => !margin(p));
  const panels = look ? findPanels(body, look, W, H) : [];
  let atoms = body;
  if (panels.length) {
    const inPanel = new Set(panels.flatMap((P) => P.members));
    atoms = body.filter((p) => !inPanel.has(p)).concat(panels.map((P) => ({ x0: P.x0, x1: P.x1, y0: P.y0, y1: P.y1, h: P.h, panel: P, parts: [] })));
  }
  cut(atoms, 0);
  if (panels.length) {                              // each box, where it fell, becomes its own run of columns
    const out2 = [];
    for (const leaf of leaves) {
      const boxes = leaf.filter((p) => p.panel);
      if (!boxes.length) { out2.push(leaf); continue; }
      let run = [];
      leaf.slice().sort((p, q) => p.y0 - q.y0 || p.x0 - q.x0).forEach((p) => {
        if (!p.panel) { run.push(p); return; }
        if (run.length) { out2.push(run); run = []; }
        const inner = [];
        cut(p.panel.members, 0, inner);
        inner.forEach((l) => { l.box = p.panel.id; out2.push(l); });
      });
      if (run.length) out2.push(run);
    }
    leaves = out2;
  }
  if (foot.length) leaves.push(foot);
  // how many columns stand side by side somewhere on the page (books.py: a page of several articles)
  let cols = 1;
  for (let k = 1; k < 20; k++) {
    const y = H * k / 20;
    cols = Math.max(cols, leaves.filter((l) => l.length > 2 && l.some((p) => p.y0 <= y) && l.some((p) => p.y1 >= y)).length);
  }
  const out = [], placed = [];
  leaves.forEach((leaf, r) => {
    leaf.sort((p, q) => p.y0 - q.y0 || p.x0 - q.x0);
    const lines = [];
    for (const p of leaf) {
      const l = lines.find((x) => Math.abs(x.y0 - p.y0) < Math.max(2, Math.min(x.h, p.h) * 0.35) && p.x0 - x.x1 < Math.max(x.h, p.h) * 2);
      if (l) { l.parts.push(...p.parts); l.x0 = Math.min(l.x0, p.x0); l.x1 = Math.max(l.x1, p.x1); l.h = Math.max(l.h, p.h); if (!l.ink && p.ink) l.ink = p.ink; }
      else lines.push({ y0: p.y0, h: p.h, x0: p.x0, x1: p.x1, parts: p.parts.slice(), ink: p.ink, tint: p.tint });
    }
    let prev = null;
    if (out.length && out[out.length - 1] !== "") out.push("");
    for (const l of lines) {
      l.parts.sort((a, b) => a.x - b.x);
      let s = "", end = null, face = "";
      for (const q of l.parts) {
        // (a narrower gap is a space too where the typeface changes between two words)
        const word = face !== q.f && /[A-Za-z,;:.!?”’)]$/.test(s) && /^[A-Za-z“‘(]/.test(q.s) ? 0.13 : 0.25;
        if (end !== null && q.x - end > l.h * word && !s.endsWith(" ") && !q.s.startsWith(" ")) s += " ";
        s += q.s; end = q.x + q.w; face = q.f;
      }
      s = s.trim(); if (!s) continue;
      if (prev && l.y0 - (prev.y0 + prev.h) > prev.h * 0.9) out.push("");
      out.push(s); prev = l;
      // its place on the page, from the top, in points, and its column (r): books.py leaves out running heads,
      // finds chapter headings and, on a page of several articles, the headlines
      const line = { t: s, x: Math.round(l.x0), y: Math.round(l.y0), w: Math.round(l.x1 - l.x0), h: +l.h.toFixed(1), r };
      const fonts = {};                               // its typeface (the one most of its letters are in) and colour
      l.parts.forEach((q) => { fonts[q.f || ""] = (fonts[q.f || ""] || 0) + q.s.length; });
      line.f = Object.keys(fonts).sort((a, b) => fonts[b] - fonts[a])[0] || "";
      if (l.ink) line.k = l.ink;
      if (l.tint) line.g = l.tint;
      if (leaf.box) line.b = leaf.box;
      placed.push(line);
    }
  });
  return { out, placed, cols };
}
// ------------------------------------------------------------------ boxes by their colours (13 Dec 2026 d)
// A newspaper sets its asides apart: a data box or highlights on a tint, a side piece in another typeface or colour.
// The page is drawn once, small, and each piece of text is looked at: the colour behind it and the colour of its ink.
async function pageLook(pg, vp) {
  const scale = Math.min(1.5, 1700 / Math.max(vp.width, vp.height)), v = pg.getViewport({ scale });
  const canvas = document.createElement("canvas"); canvas.width = Math.round(v.width); canvas.height = Math.round(v.height);
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, canvas.width, canvas.height);
  await pg.render({ canvasContext: ctx, viewport: v }).promise;
  const img = ctx.getImageData(0, 0, canvas.width, canvas.height), px = img.data, CW = img.width, CH = img.height;
  canvas.width = canvas.height = 0;
  return (x0, y0, x1, y1) => {                        // in the page's points -> { bg: [r,g,b], ink: [r,g,b] or null }
    const a = Math.max(0, Math.floor(x0 * scale)), b = Math.max(0, Math.floor(y0 * scale));
    const c = Math.min(CW - 1, Math.ceil(x1 * scale)), d = Math.min(CH - 1, Math.ceil(y1 * scale));
    if (c <= a || d <= b) return null;
    const step = Math.max(1, Math.floor(Math.sqrt(((c - a) * (d - b)) / 900))), bins = new Map(), all = [];
    for (let y = b; y <= d; y += step) for (let x = a; x <= c; x += step) {
      const i = (y * CW + x) * 4, r = px[i], g = px[i + 1], bl = px[i + 2];
      all.push([r, g, bl]);
      const k = (r >> 4) << 8 | (g >> 4) << 4 | (bl >> 4);
      bins.set(k, (bins.get(k) || 0) + 1);
    }
    let best = 0, key = 0;
    bins.forEach((n, k) => { if (n > best) { best = n; key = k; } });
    const bg = [((key >> 8) & 15) * 16 + 8, ((key >> 4) & 15) * 16 + 8, (key & 15) * 16 + 8];
    const far = all.map((p) => [Math.abs(p[0] - bg[0]) + Math.abs(p[1] - bg[1]) + Math.abs(p[2] - bg[2]), p]).filter((q) => q[0] > 90)
      .sort((p, q) => q[0] - p[0]);
    const top = far.slice(0, Math.max(1, Math.ceil(far.length * 0.4)));
    const ink = far.length ? [0, 1, 2].map((j) => Math.round(top.reduce((n, q) => n + q[1][j], 0) / top.length)) : null;
    return { bg, ink };
  };
}
const hex = (c) => "#" + c.map((v) => Math.max(0, Math.min(255, v)).toString(16).padStart(2, "0")).join("");
const plain = (c) => { const hi = Math.max(...c), lo = Math.min(...c); return hi - lo < 22 && hi > 228; };   // white or near it
// an ink colour in a few words of its kind: black or grey ink is all one; a coloured ink is its hue
function inkClass(c) {
  if (!c) return "";
  const hi = Math.max(...c), lo = Math.min(...c);
  if (hi - lo < 40) return hi > 200 ? "#fff" : "#000";
  const [r, g, b] = c; let h;
  if (hi === r) h = ((g - b) / (hi - lo)) % 6; else if (hi === g) h = (b - r) / (hi - lo) + 2; else h = (r - g) / (hi - lo) + 4;
  return "h" + (Math.round(((h * 60 + 360) % 360) / 30) % 12);
}
// Lines on the same tint, touching one another, make one box. A tint behind most of the page is the paper's colour.
function findPanels(list, look, W, H) {
  const seen = [];
  list.forEach((p) => {
    const got = look(p.x0, p.y0 - p.h * 0.1, p.x1, p.y1 + p.h * 0.1);
    if (!got) return;
    p.ink = inkClass(got.ink);
    seen.push([p, got.bg]);
  });
  const count = new Map();                          // the paper's own colour: what most of the text stands on
  seen.forEach(([p, c]) => { const k = hex(c); count.set(k, (count.get(k) || 0) + p.parts.reduce((n, q) => n + q.s.length, 0)); });
  const paperHex = [...count.entries()].sort((a, b) => b[1] - a[1])[0];
  const paper = paperHex ? [1, 3, 5].map((i) => parseInt(paperHex[0].substr(i, 2), 16)) : [255, 255, 255];
  const apart = (c, d) => Math.abs(c[0] - d[0]) + Math.abs(c[1] - d[1]) + Math.abs(c[2] - d[2]);
  seen.forEach(([p, c]) => { if (apart(c, paper) > 30 && !(plain(c) && plain(paper))) p.tint = hex(c); });
  const tinted = list.filter((p) => p.tint);
  if (tinted.length < 2 || tinted.length > list.length * 0.6) return [];
  const near = (a, b) => {
    const ca = a.tint, cb = b.tint, d = [1, 3, 5].reduce((n, i) => n + Math.abs(parseInt(ca.substr(i, 2), 16) - parseInt(cb.substr(i, 2), 16)), 0);
    if (d > 40) return false;
    const h = Math.max(a.h, b.h);
    const across = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0), down = Math.max(a.y0, b.y0) - Math.min(a.y1, b.y1);
    return (across > -h * 1.5 && down < h * 2.2);
  };
  const group = tinted.map((_, i) => i), root = (i) => (group[i] === i ? i : (group[i] = root(group[i])));
  for (let i = 0; i < tinted.length; i++) for (let j = i + 1; j < tinted.length; j++) if (near(tinted[i], tinted[j])) group[root(i)] = root(j);
  const sets = new Map();
  tinted.forEach((p, i) => { const r = root(i); if (!sets.has(r)) sets.set(r, []); sets.get(r).push(p); });
  const out = [];
  sets.forEach((members) => {
    const words = members.reduce((n, p) => n + p.parts.reduce((m, q) => m + q.s.split(/\s+/).filter(Boolean).length, 0), 0);
    if (members.length < 2 || words < 10) return;
    const x0 = Math.min(...members.map((p) => p.x0)), x1 = Math.max(...members.map((p) => p.x1));
    const y0 = Math.min(...members.map((p) => p.y0)), y1 = Math.max(...members.map((p) => p.y1));
    if ((x1 - x0) * (y1 - y0) > W * H * 0.45) return;
    const hs = members.map((p) => p.h).sort((a, b) => a - b);
    out.push({ id: out.length + 1, members, x0, x1, y0, y1, h: hs[hs.length >> 1] });
  });
  // a piece of text inside a box that is not on its tint (white type on a coloured head) belongs to the box too
  list.forEach((p) => {
    if (p.tint) return;
    const P = out.find((b) => p.x0 >= b.x0 - 2 && p.x1 <= b.x1 + 2 && p.y0 >= b.y0 - p.h && p.y1 <= b.y1 + p.h);
    if (P && !P.members.includes(p)) P.members.push(p);
  });
  out.forEach((P) => {                              // no piece is in two boxes
    P.members = P.members.filter((p) => out.find((b) => b.members.includes(p)) === P);
  });
  return out;
}
// ------------------------------------------------------------------ photos and their captions (13 Dec 2026 b)
// Where each picture sits on the page, from the page's drawing instructions (no picture is decoded or looked at).
async function pictureBoxes(pg, vp) {
  const ops = await pg.getOperatorList(), O = pdfjsLib.OPS, W = vp.width, H = vp.height;
  const mul = (a, b) => [a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1], a[0] * b[2] + a[2] * b[3], a[1] * b[2] + a[3] * b[3],
    a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5]];
  const paint = new Set([O.paintImageXObject, O.paintInlineImageXObject, O.paintImageMaskXObject, O.paintJpegXObject, O.paintImageXObjectRepeat].filter((x) => x != null));
  const stack = [], boxes = [];
  let m = [1, 0, 0, 1, 0, 0];
  for (let k = 0; k < ops.fnArray.length; k++) {
    const fn = ops.fnArray[k], args = ops.argsArray[k];
    if (fn === O.save) stack.push(m);
    else if (fn === O.restore) m = stack.pop() || [1, 0, 0, 1, 0, 0];
    else if (fn === O.transform) m = mul(m, args);
    else if (fn === O.paintFormXObjectBegin) { stack.push(m); if (args && args[0]) m = mul(m, args[0]); }
    else if (fn === O.paintFormXObjectEnd) m = stack.pop() || [1, 0, 0, 1, 0, 0];
    else if (paint.has(fn)) {
      const xs = [], ys = [];
      [[0, 0], [1, 0], [0, 1], [1, 1]].forEach(([u, v]) => { xs.push(m[0] * u + m[2] * v + m[4]); ys.push(m[1] * u + m[3] * v + m[5]); });
      const b = { x0: Math.min(...xs) - vp.viewBox[0], x1: Math.max(...xs) - vp.viewBox[0], y0: vp.viewBox[3] - Math.max(...ys), y1: vp.viewBox[3] - Math.min(...ys) };
      const w = b.x1 - b.x0, h = b.y1 - b.y0;
      if (w > 40 && h > 30 && w * h < W * H * 0.8) boxes.push(b);           // not an icon, nor the whole page's background
    }
  }
  return boxes;
}
// A caption is a short run of lines right under a picture (or a line or two right over it) in a smaller type, or another
// typeface, than the page's text. A run of five or more such lines is taken for text, and kept. Text printed on a
// picture (a credit) is left out too. Ordinary text running on under a picture is always kept.
function dropCaptions(pieces, pics) {
  const chars = {};
  pieces.forEach((p) => { chars[p.font] = (chars[p.font] || 0) + p.parts.reduce((n, q) => n + q.s.length, 0); });
  const body = Object.keys(chars).sort((a, b) => chars[b] - chars[a])[0];
  const hs = pieces.map((p) => p.h).sort((a, b) => a - b), med = hs[hs.length >> 1] || 10;
  const over = (p, P) => Math.max(0, Math.min(p.x1, P.x1) - Math.max(p.x0, P.x0)) / Math.max(1, p.x1 - p.x0);
  const drop = new Set();
  for (const P of pics) {
    pieces.forEach((p) => { if (over(p, P) > 0.9 && p.y0 >= P.y0 - 1 && p.y1 <= P.y1 + 1 && p.h < med * 1.15) drop.add(p); });
    for (const dir of [1, -1]) {
      const near = pieces.filter((p) => !drop.has(p) && over(p, P) >= 0.6
        && (dir > 0 ? p.y0 >= P.y1 - 3 && p.y0 - P.y1 < p.h * 2.2 : p.y1 <= P.y0 + 3 && P.y0 - p.y1 < p.h * 2.2));
      if (!near.length) continue;
      near.sort((a, b) => (dir > 0 ? a.y0 - b.y0 : b.y0 - a.y0));
      const first = near[0];
      const small = first.h < med * 0.92, other = first.font !== body && first.h <= med * 1.15;
      if (dir > 0 ? !(small || other) : !small) continue;
      const block = [first];
      for (let last = first, k = 0; k < 5; k++) {
        const nx = pieces.find((p) => !block.includes(p) && over(p, P) >= 0.6 && p.font === first.font && Math.abs(p.h - first.h) < first.h * 0.15
          && (dir > 0 ? p.y0 > last.y0 && p.y0 - last.y1 < last.h * 0.8 : p.y1 < last.y1 && last.y0 - p.y1 < last.h * 0.8));
        if (!nx) break;
        block.push(nx); last = nx;
      }
      if (block.length > (dir > 0 ? 4 : 2)) continue;
      block.forEach((p) => drop.add(p));
    }
  }
  return pieces.filter((p) => !drop.has(p));
}
async function scanPages(pdf, list, id) {
  const n = pdf.numPages;
  if (list && list.length) return scanList(pdf, list, id);
  const want = prompt("This PDF is scanned: its " + n + " page" + (n === 1 ? " is a picture" : "s are pictures") + ", not text. Google Vision reads each page "
    + "(one of your free 1,000 a month each; about 3 seconds a page).\n\nWhich pages? For example 1-" + Math.min(n, 30) + ", or all.", n <= 30 ? "all" : "1-30");
  if (want === null) throw new Error("Nothing was read. Open the PDF again to choose pages.");
  let from = 1, to = n;
  const m = /^\s*(\d+)\s*(?:-|to|–)\s*(\d+)\s*$/i.exec(want), one = /^\s*(\d+)\s*$/.exec(want);
  if (m) { from = +m[1]; to = +m[2]; } else if (one) { from = to = +one[1]; } else if (!/^\s*all\s*$/i.test(want)) throw new Error("Write the pages as 1-30, or all.");
  from = Math.max(1, Math.min(n, from)); to = Math.max(from, Math.min(n, to));
  const range = [];
  for (let k = from; k <= to; k++) range.push(k);
  return scanList(pdf, range, id);
}
// Pages Google has read are kept on this phone (13 Dec 2026 c), so opening the book again, or more of its chapters,
// never reads, or counts, the same page twice. The 3,000 read most recently are kept.
let scanDbp = null;
function scanDb() {
  if (!scanDbp) scanDbp = new Promise((res, rej) => {
    const r = indexedDB.open("orattrrr-scans", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("pages");
    r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
  });
  return scanDbp;
}
async function scanStore(mode, fn) {
  const d = await scanDb();
  return new Promise((res, rej) => { const tx = d.transaction("pages", mode), q = fn(tx.objectStore("pages")); tx.oncomplete = () => res(q && q.result); tx.onerror = () => rej(tx.error); });
}
async function scanList(pdf, list, id) {
  const geo = [], kept = {};
  for (const k of list) {
    const got = id ? await scanStore("readonly", (st) => st.get(id + "|" + k)).catch(() => null) : null;
    if (got && got.geo) kept[k] = got.geo;
  }
  const todo = list.filter((k) => !kept[k]).length;
  let fresh = 0;
  for (const k of list) {
    if (kept[k]) { geo.push(Object.assign({}, kept[k], { n: k })); continue; }
    fresh++;
    if (typeof heroBusy === "function") heroBusy("Reading scanned page " + fresh + " of " + todo + (todo < list.length ? " (the others were read before)" : "") + "…");
    const pg = await pdf.getPage(k), vp1 = pg.getViewport({ scale: 1 });
    const scale = Math.min(4, 2400 / Math.max(vp1.width, vp1.height)), vp = pg.getViewport({ scale });
    const canvas = document.createElement("canvas"); canvas.width = Math.round(vp.width); canvas.height = Math.round(vp.height);
    const ctx = canvas.getContext("2d"); ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, canvas.width, canvas.height);
    await pg.render({ canvasContext: ctx, viewport: vp }).promise;
    const blob = await new Promise((res) => canvas.toBlob(res, "image/jpeg", 0.9));
    canvas.width = canvas.height = 0; pg.cleanup();
    const reply = await ask("POST", "/api/scan-page", { "X-Width": String(Math.round(vp.width)), "X-Height": String(Math.round(vp.height)) }, await blob.arrayBuffer());
    const j = await reply.json();
    if (!reply.ok) throw new Error(j.error || "Google could not read page " + k + ".");
    j.n = k;                                          // its page number in the book
    geo.push(j);
    if (id) scanStore("readwrite", (st) => st.put({ geo: j, when: Date.now() }, id + "|" + k)).catch(() => {});
  }
  if (id && fresh) scanStore("readwrite", (st) => st.count()).then((c) => {
    if (c <= 3000) return;
    return scanStore("readwrite", (st) => { const q = st.openCursor(); let drop = c - 2800; q.onsuccess = () => { const cur = q.result; if (cur && drop-- > 0) { cur.delete(); cur.continue(); } }; });
  }).catch(() => {});
  return { geo, from: list[0], to: list[list.length - 1] };
}

// ------------------------------------------------------------------ photos: very large ones, and iPhone's HEIC, are made into a JPEG first
const PHOTO = /\.(jpe?g|png|tiff?|webp|heic|heif)$/i;
const MAX_SIDE = 4096;
async function fitPhoto(file) {
  const heic = /\.hei[cf]$/i.test(file.name || "");
  let picture;
  try { picture = await createImageBitmap(file, { imageOrientation: "from-image" }); }
  catch (e) {
    if (heic) throw new Error("This browser cannot open HEIC photos. Send the photo as a JPEG instead.");
    return file;                                       // let the photo reader try it
  }
  const scale = Math.min(1, MAX_SIDE / Math.max(picture.width, picture.height));
  if (scale === 1 && !heic && file.size < 8000000) { picture.close(); return file; }
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(picture.width * scale); canvas.height = Math.round(picture.height * scale);
  canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
  picture.close();
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.93));
  if (!blob) throw new Error("This photo is too large for the phone to prepare. Take it again at a smaller size.");
  return new File([blob], (file.name || "photo").replace(/\.[a-z]+$/i, "") + ".jpg", { type: "image/jpeg" });
}

// ------------------------------------------------------------------ the stand-in for the server
async function route(url, init) {
  const method = ((init && init.method) || "GET").toUpperCase();
  const headers = Object.assign({}, (init && init.headers) || {});
  let body = init && init.body != null ? init.body : null, pdfFile = null;
  if (url === "/api/load" && body && /\.pdf$/i.test(body.name || "")) {
    pdfFile = body;
    if (body.size > 60000000) return json({ error: "The file is larger than 60 MB." }, 400);
    try {
      const got = await pdfPages(body);
      url = "/api/load-pages";
      body = JSON.stringify(got.scanned ? { title: body.name.replace(/\.pdf$/i, ""), scanned: true, from: got.from, geo: got.geo, outline: got.outline, scanBook: got.scanBook || null }
        : { title: body.name.replace(/\.pdf$/i, ""), pages: got.pages, geo: got.geo, outline: got.outline });
    } catch (e) { return json({ error: e.message }, 400); }
  }
  if ((url === "/api/load" || url === "/api/outline") && body instanceof Blob && PHOTO.test(body.name || "")) {
    try {
      const ready = await fitPhoto(body);
      if (ready !== body) { headers["X-Filename"] = encodeURIComponent(ready.name); body = ready; }
    } catch (e) { return json({ error: e.message }, 400); }
  }
  if (body instanceof Blob) {
    if (body.size > 60000000) return json({ error: "The file is larger than 60 MB." }, 400);
    body = await body.arrayBuffer();
  } else if (typeof body === "string") body = new TextEncoder().encode(body).buffer;
  // While the worker is busy with a job, the page's questions about its progress are answered here.
  const busy = url.startsWith("/api/translate-status") ? BUSY.translate : url.startsWith("/api/proofread-status") ? BUSY.proofread : null;
  if (busy) return json({ state: "running", message: busy.message, done: busy.done || 0, total: busy.total || 0, ready: busy.job && url.endsWith("=" + busy.job) ? busy.ready : [] });
  const reply = await ask(method, url, headers, body);
  if (pdfFile && reply.ok) {                        // 20 Dec 2026: the PDF is remembered, so its pages can be checked (webproof.js)
    const j = await reply.json();
    if (!j.error) {
      j.pdf = { name: pdfFile.name, size: pdfFile.size, key: pdfFile.name + "|" + pdfFile.size };
      (j.paras || []).forEach((p) => { if (p.page > 0) p.pdfPage = p.page; });   // a page of this PDF (not of a part added later)
      WEB.pdfFiles.set(j.pdf.key, pdfFile);
      while (WEB.pdfFiles.size > 3) WEB.pdfFiles.delete(WEB.pdfFiles.keys().next().value);
    }
    return json(j, reply.status);
  }
  if (reply.status === 400 && (url === "/api/read" || url === "/api/sample" || url === "/api/load" || url === "/api/outline"))
    reply.clone().json().then((j) => { if (j.code === "no_key" && WEB.onNeedKey) WEB.onNeedKey(); }).catch(() => {});
  return reply;
}
// 14 Dec 2026: how much work is under way (opening a document, translating, proofreading), so webawake.js keeps a
// long quiet sound playing meanwhile: an Android phone freezes a silent app soon after it is locked or left.
const LONG = /^\/api\/(load|load-pages|load-url|scan-page|outline|marked|photo|stitch|gap-crop|proofread|sense|translate)(\?|$)/;
let longCalls = 0;
WEB.marking = 0;                                   // photos whose marked articles are still being read (webmark.js)
WEB.busy = () => longCalls + Object.keys(BUSY).length + WEB.marking;
const told = () => { try { WEB.onBusy && WEB.onBusy(); } catch (e) {} };
async function counted(input, init) {
  const long = LONG.test(input);
  if (long) { longCalls++; told(); }
  try { return await route(input, init); } finally { if (long) { longCalls--; told(); } }
}
window.fetch = (input, init) => (typeof input === "string" && input.startsWith("/api/") ? counted(input, init) : realFetch(input, init));

WEB.pdfLines = (file) => pdfPages(file);          // for checking how a PDF is read (tests)
WEB.pdfFiles = new Map();                          // the PDFs opened most recently: key -> File (webproof.js)
WEB.pdfjs = async () => { if (typeof pdfjsLib === "undefined") await loadScript(PDFJS); pdfjsLib.GlobalWorkerOptions.workerSrc = PDFWORKER; return pdfjsLib; };
// a question for Gemini, asked by the worker with its model switching (webproof.js): resolves { status, text, model }
const geminiWaiting = new Map();
let geminiSeq = 0;
WEB.askGemini = (req) => { const id = "g" + (++geminiSeq); const p = new Promise((res) => geminiWaiting.set(id, res)); start().postMessage({ type: "gemini-ask", id, req }); p.id = id; return p; };
WEB.dropGemini = (id) => { if (worker) worker.postMessage({ type: "gemini-stop", id }); };
WEB.hasKey = () => { if (WEB.macKey) return true; try { return !!JSON.parse(read()).key; } catch (e) { return false; } };
WEB.savedSettings = () => { try { return JSON.parse(JSON.parse(read()).settings || "{}"); } catch (e) { return {}; } };
start();
})();
