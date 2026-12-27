/* Orattrrr web: keeps a copy of the app on the phone, so it opens quickly and without a connection.
   Only the app's own files are kept. Calls to Google and to the link reader are never touched. */
"use strict";
const CACHE = "orattrrr-d1c062a082d0";
const PHOTO_KIT = "orattrrr-photo-kit-1";     // the image libraries: fetched when first needed, kept across updates
const MUSIC = "orattrrr-music-1";             // the background music: each track kept once it has been played
const FILES = ["./", "NOTICES.txt", "SCOWL-copyright.txt", "logo.svg", "manifest.webmanifest", "webadd.js", "webapi.js", "webawake.js", "webbooks.js", "webchap.js", "webcut.js", "webease.js", "webflow.js", "webjoin.js", "webmark.js", "webmore.js", "webpick.js", "webplayer.js", "webproof.js", "webtone.js", "webtune.js", "webui.js", "worker.js", "fonts/BodoniModa-Italic.ttf", "fonts/BodoniModa.ttf", "fonts/Jost.ttf", "fonts/Newsreader-Italic.ttf", "fonts/Newsreader.ttf", "fonts/OFL-bodonimoda.txt", "fonts/OFL-jost.txt", "fonts/OFL-newsreader.txt", "icons/apple-touch-icon.png", "icons/icon-192.png", "icons/icon-512.png", "icons/maskable-512.png", "py/arrange.py", "py/books.py", "py/brain.py", "py/decoys.py", "py/director.py", "py/extract.py", "py/files.json", "py/layout.py", "py/listen.py", "py/marks.py", "py/music_manifest.json", "py/pageplan.py", "py/regions.py", "py/repair.py", "py/review.py", "py/rules.py", "py/score.py", "py/sense.py", "py/server.py", "py/stitch.py", "py/trust.py", "py/vision.py", "py/webcore.py", "py/words", "signature/close.m4a", "signature/open.m4a", "signature/signature.json", "signature/turn.m4a", "vendor/pdfjs/pdf.min.js", "vendor/pdfjs/pdf.worker.min.js", "vendor/pyodide/pyodide-lock.json", "vendor/pyodide/pyodide.asm.js", "vendor/pyodide/pyodide.asm.wasm", "vendor/pyodide/pyodide.js", "vendor/pyodide/python_stdlib.zip"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES.map((f) => new Request(f, { cache: "reload" })))).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k.startsWith("orattrrr-") && k !== CACHE && k !== PHOTO_KIT && k !== MUSIC).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// A phone asks for sound a piece at a time ("Range"). A kept file must be answered the same way, or an iPhone stays silent.
async function slice(request, response) {
  const m = /bytes=(\d*)-(\d*)/.exec(request.headers.get("range") || "");
  if (!m || response.status !== 200) return response;
  const all = await response.arrayBuffer();
  const from = m[1] ? Number(m[1]) : Math.max(0, all.byteLength - Number(m[2]));
  const to = m[1] && m[2] ? Math.min(Number(m[2]), all.byteLength - 1) : all.byteLength - 1;
  if (from > to) return new Response(null, { status: 416, headers: { "Content-Range": "bytes */" + all.byteLength } });
  const headers = new Headers(response.headers);
  headers.set("Content-Range", "bytes " + from + "-" + to + "/" + all.byteLength);
  headers.set("Content-Length", String(to - from + 1));
  return new Response(all.slice(from, to + 1), { status: 206, headers });
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.endsWith(".whl")) {
    e.respondWith((async () => {
      const kit = await caches.open(PHOTO_KIT), kept = await kit.match(e.request);
      if (kept) return kept;
      const fresh = await fetch(e.request);
      if (fresh.ok) await kit.put(e.request, fresh.clone());
      return fresh;
    })());
    return;
  }
  if (url.pathname.endsWith(".mp3") && url.pathname.includes("/music/")) {
    // The player asks for a piece at a time; the whole track is fetched once, kept, and the piece cut from it.
    e.respondWith((async () => {
      const kept = await caches.open(MUSIC);
      let whole = await kept.match(url.href);
      if (!whole) {
        whole = await fetch(url.href);
        if (!whole.ok) return whole;
        await kept.put(url.href, whole.clone());
      }
      return slice(e.request, whole);
    })().catch(() => fetch(e.request)));
    return;
  }
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const page = e.request.mode === "navigate";
    const kept = await cache.match(page ? "./" : e.request, { ignoreSearch: true });
    if (kept) return slice(e.request, kept);
    return fetch(e.request);
  })());
});
