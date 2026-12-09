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
    const tc = await pg.getTextContent(), lines = [];
    for (const it of tc.items) {
      if (it.str === undefined || !it.transform) continue;
      const y = it.transform[5], h = it.height || Math.abs(it.transform[3]) || 10;
      let line = lines.find((l) => Math.abs(l.y - y) < Math.max(2, h * 0.35));
      if (!line) { line = { y, h, parts: [] }; lines.push(line); }
      line.h = Math.max(line.h, h);
      line.parts.push({ x: it.transform[4], s: it.str, w: it.width || 0 });
    }
    lines.sort((a, b) => b.y - a.y);
    const out = [], placed = []; let prev = null;
    for (const l of lines) {
      l.parts.sort((a, b) => a.x - b.x);
      let s = "", end = null;
      for (const p of l.parts) { if (end !== null && p.x - end > l.h * 0.25 && !s.endsWith(" ") && !p.s.startsWith(" ")) s += " "; s += p.s; end = p.x + p.w; }
      s = s.trim(); if (!s) continue;
      if (prev && prev.y - l.y > prev.h * 1.9) out.push("");
      out.push(s); prev = l;
      // its place on the page, from the top, in points: books.py leaves out running heads and finds chapter headings
      const x0 = l.parts[0].x, x1 = Math.max(...l.parts.map((p) => p.x + p.w));
      placed.push({ t: s, x: Math.round(x0 - vp.viewBox[0]), y: Math.round(vp.viewBox[3] - l.y - l.h), w: Math.round(x1 - x0), h: +l.h.toFixed(1) });
    }
    pages.push(out.join("\n"));
    geo.push({ w: Math.round(vp.width), h: Math.round(vp.height), lines: placed });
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
