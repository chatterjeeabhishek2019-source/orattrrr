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
  const pages = [];
  for (let n = 1; n <= pdf.numPages; n++) {
    const tc = await (await pdf.getPage(n)).getTextContent(), lines = [];
    for (const it of tc.items) {
      if (it.str === undefined || !it.transform) continue;
      const y = it.transform[5], h = it.height || Math.abs(it.transform[3]) || 10;
      let line = lines.find((l) => Math.abs(l.y - y) < Math.max(2, h * 0.35));
      if (!line) { line = { y, h, parts: [] }; lines.push(line); }
      line.parts.push({ x: it.transform[4], s: it.str, w: it.width || 0 });
    }
    lines.sort((a, b) => b.y - a.y);
    const out = []; let prev = null;
    for (const l of lines) {
      l.parts.sort((a, b) => a.x - b.x);
      let s = "", end = null;
      for (const p of l.parts) { if (end !== null && p.x - end > l.h * 0.25 && !s.endsWith(" ") && !p.s.startsWith(" ")) s += " "; s += p.s; end = p.x + p.w; }
      s = s.trim(); if (!s) continue;
      if (prev && prev.y - l.y > prev.h * 1.9) out.push("");
      out.push(s); prev = l;
    }
    pages.push(out.join("\n"));
  }
  return pages;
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
      const pages = await pdfPages(body);
      url = "/api/load-pages"; body = JSON.stringify({ title: body.name.replace(/\.pdf$/i, ""), pages });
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
