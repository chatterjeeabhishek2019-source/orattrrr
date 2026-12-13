/* Orattrrr web: stands in for the Mac server. fetch("/api/...") is answered by the worker; nothing else changes. */
(() => {
"use strict";
const STORE = "orattrrr.web.state";
const PDFJS = "vendor/pdfjs/pdf.min.js", PDFWORKER = "vendor/pdfjs/pdf.worker.min.js";
const realFetch = window.fetch.bind(window);
const local = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
const testVoice = local && new URLSearchParams(location.search).has("testvoice");      // never on a published page

const read = () => { try { return localStorage.getItem(STORE) || "{}"; } catch (e) { return "{}"; } };
const keep = (s) => { try { localStorage.setItem(STORE, s); } catch (e) {} };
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
      try { const p = JSON.parse(m); if (p.message) BUSY[p.kind] = p; else delete BUSY[p.kind]; } catch (err) {}
      return;
    }
    if (m.type === "jobs-done") { for (const k in BUSY) delete BUSY[k]; if (m.state) keep(m.state); return; }
    if (m.type) { WEB.engine = m.type; WEB.engineError = m.error || ""; WEB.onEngine(); if (m.type === "failed") failAll(m.error); return; }
    if (m.state) keep(m.state);
    const w = waiting.get(m.id); if (!w) return;
    waiting.delete(m.id);
    w.resolve(new Response(m.body, { status: m.status, headers: m.headers }));
  };
  worker.onerror = () => { WEB.engine = "failed"; WEB.onEngine(); failAll("it could not start"); };
  worker.postMessage({ type: "init", state: read(), testVoice });
  return worker;
}
function failAll(why) {
  const msg = "The reading engine could not start (" + why + "). Check your connection and reload the page.";
  for (const w of waiting.values()) w.resolve(new Response(JSON.stringify({ error: msg }), { status: 500, headers: { "Content-Type": "application/json" } }));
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
    const { out, placed, cols } = readingOrder(tc.items, vp);
    pages.push(out.join("\n"));
    geo.push({ w: Math.round(vp.width), h: Math.round(vp.height), lines: placed, cols });
    pg.cleanup();
  }
  // A scanned PDF has pictures of pages, not text: each chosen page is drawn here and read by Google Vision.
  const blank = pages.filter((t) => t.replace(/\s/g, "").length < 15).length;
  let scanned = null;
  if (blank >= Math.max(1, pdf.numPages * 0.5)) scanned = await scanPages(pdf);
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
  pdf.destroy();
  if (scanned) return { scanned: true, geo: scanned.geo, outline: outline.filter((o) => o.page >= scanned.from && o.page <= scanned.to), from: scanned.from };
  return { pages, geo, outline };
}
// ------------------------------------------------------------------ a PDF page in reading order (13 Dec 2026)
// The lines used to be made straight across the page, so on a newspaper or magazine page the first line of every
// column was joined into one line, then the second, and so on. Now the page is first cut at its white gutters and gaps
// (columns side by side, and bands one above another, such as a headline across several columns), and each column is
// read from top to bottom before the next. Lines printed in the top or foot margin (running heads, page numbers) come
// first and last, as books.py expects.
function readingOrder(items, vp) {
  const W = vp.width, H = vp.height, segs = [];
  for (const it of items) {
    if (!it.str || !it.str.trim() || !it.transform) continue;
    const [a, b] = it.transform;
    if (Math.abs(b) > Math.abs(a) * 0.5) continue;                  // turned text in a margin
    const h = it.height || Math.abs(it.transform[3]) || 10;
    const x0 = it.transform[4] - vp.viewBox[0], y0 = vp.viewBox[3] - it.transform[5] - h;
    segs.push({ x0, x1: x0 + (it.width || 0), y0, y1: y0 + h, h, parts: [{ x: x0, w: it.width || 0, s: it.str }] });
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
  const margin = (p) => (p.y1 < H * 0.07 || p.y0 > H * 0.93) && p.x1 - p.x0 < W * 0.5;
  const top = pieces.filter((p) => margin(p) && p.y1 < H * 0.07), foot = pieces.filter((p) => margin(p) && p.y0 > H * 0.93);
  const leaves = [];
  const cut = (list, depth) => {
    if (list.length < 2 || depth > 60) { if (list.length) leaves.push(list); return; }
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
    if (groups.length < 2) { leaves.push(list); return; }
    groups.forEach((g) => cut(g, depth + 1));
  };
  if (top.length) leaves.push(top);
  cut(pieces.filter((p) => !margin(p)), 0);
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
      if (l) { l.parts.push(...p.parts); l.x0 = Math.min(l.x0, p.x0); l.x1 = Math.max(l.x1, p.x1); l.h = Math.max(l.h, p.h); }
      else lines.push({ y0: p.y0, h: p.h, x0: p.x0, x1: p.x1, parts: p.parts.slice() });
    }
    let prev = null;
    if (out.length && out[out.length - 1] !== "") out.push("");
    for (const l of lines) {
      l.parts.sort((a, b) => a.x - b.x);
      let s = "", end = null;
      for (const q of l.parts) { if (end !== null && q.x - end > l.h * 0.25 && !s.endsWith(" ") && !q.s.startsWith(" ")) s += " "; s += q.s; end = q.x + q.w; }
      s = s.trim(); if (!s) continue;
      if (prev && l.y0 - (prev.y0 + prev.h) > prev.h * 0.9) out.push("");
      out.push(s); prev = l;
      // its place on the page, from the top, in points, and its column (r): books.py leaves out running heads,
      // finds chapter headings and, on a page of several articles, the headlines
      placed.push({ t: s, x: Math.round(l.x0), y: Math.round(l.y0), w: Math.round(l.x1 - l.x0), h: +l.h.toFixed(1), r });
    }
  });
  return { out, placed, cols };
}
async function scanPages(pdf) {
  const n = pdf.numPages;
  const want = prompt("This PDF is scanned: its " + n + " page" + (n === 1 ? " is a picture" : "s are pictures") + ", not text. Google Vision reads each page "
    + "(one of your free 1,000 a month each; about 3 seconds a page).\n\nWhich pages? For example 1-" + Math.min(n, 30) + ", or all.", n <= 30 ? "all" : "1-30");
  if (want === null) throw new Error("Nothing was read. Open the PDF again to choose pages.");
  let from = 1, to = n;
  const m = /^\s*(\d+)\s*(?:-|to|–)\s*(\d+)\s*$/i.exec(want), one = /^\s*(\d+)\s*$/.exec(want);
  if (m) { from = +m[1]; to = +m[2]; } else if (one) { from = to = +one[1]; } else if (!/^\s*all\s*$/i.test(want)) throw new Error("Write the pages as 1-30, or all.");
  from = Math.max(1, Math.min(n, from)); to = Math.max(from, Math.min(n, to));
  const geo = [];
  for (let k = from; k <= to; k++) {
    if (typeof heroBusy === "function") heroBusy("Reading scanned page " + (k - from + 1) + " of " + (to - from + 1) + "…");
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
    geo.push(j);
  }
  return { geo, from, to };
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
  let body = init && init.body != null ? init.body : null;
  if (url === "/api/load" && body && /\.pdf$/i.test(body.name || "")) {
    if (body.size > 60000000) return json({ error: "The file is larger than 60 MB." }, 400);
    try {
      const got = await pdfPages(body);
      url = "/api/load-pages";
      body = JSON.stringify(got.scanned ? { title: body.name.replace(/\.pdf$/i, ""), scanned: true, from: got.from, geo: got.geo, outline: got.outline }
        : { title: body.name.replace(/\.pdf$/i, ""), pages: got.pages, geo: got.geo, outline: got.outline });
    } catch (e) { return json({ error: e.message }, 400); }
  }
  if (url === "/api/load" && body instanceof Blob && PHOTO.test(body.name || "")) {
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
  if (busy) return json({ state: "running", message: busy.message, done: busy.done || 0, total: busy.total || 0 });
  const reply = await ask(method, url, headers, body);
  if (reply.status === 400 && (url === "/api/read" || url === "/api/sample" || url === "/api/load"))
    reply.clone().json().then((j) => { if (j.code === "no_key" && WEB.onNeedKey) WEB.onNeedKey(); }).catch(() => {});
  return reply;
}
window.fetch = (input, init) => (typeof input === "string" && input.startsWith("/api/") ? route(input, init) : realFetch(input, init));

WEB.hasKey = () => { try { return !!JSON.parse(read()).key; } catch (e) { return false; } };
WEB.savedSettings = () => { try { return JSON.parse(JSON.parse(read()).settings || "{}"); } catch (e) { return {}; } };
start();
})();
