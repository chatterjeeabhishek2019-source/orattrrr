/* Orattrrr web: the background worker that holds the reading engine (the Mac app's Python, in Pyodide).
   Being a worker, it may wait for Google's reply, so the Mac code runs unchanged and the page never freezes. */
"use strict";
importScripts("vendor/pyodide/pyodide.js");

let py = null, core = null, lastState = "", syncTimer = null, kit = null;
let started;
const ready = new Promise((resolve, reject) => { started = { resolve, reject }; });
ready.catch(() => {});

const sync = (fromDisk) => new Promise((resolve) => py.FS.syncfs(fromDisk, () => resolve()));

async function boot(msg) {
  py = await loadPyodide({ indexURL: new URL("vendor/pyodide/", self.location.href).href });
  py.FS.mkdirTree("/app/cache"); py.FS.mkdirTree("/usr/share/dict");
  const files = await (await fetch("py/files.json")).json();
  await Promise.all(files.map(async (f) => {
    const r = await fetch("py/" + f);
    if (!r.ok) throw new Error("A part of the app is missing: " + f);
    py.FS.writeFile(f === "words" ? "/usr/share/dict/words" : "/app/" + f, new Uint8Array(await r.arrayBuffer()));
  }));
  // saved voice clips stay in this browser, so hearing a page again asks Google for nothing (the test voice's are never kept)
  if (!msg.testVoice) try {
    py.FS.mkdirTree("/app/photos");
    py.FS.mount(py.FS.filesystems.IDBFS, {}, "/app/cache"); py.FS.mount(py.FS.filesystems.IDBFS, {}, "/app/photos"); await sync(true);
  } catch (e) {}
  py.runPython("import sys\nsys.path.insert(0, '/app')");
  core = py.pyimport("webcore");
  if (msg.testVoice) core.TEST_VOICE = true;
  core.restore(msg.state || "{}");
  core.set_progress((text) => self.postMessage(text));          // a job's progress, while the worker is busy with it
  lastState = core.snapshot();
}

// The image libraries (15 MB) are fetched only when a photo is first opened or looked at, then kept for next time.
const PHOTO_NAME = /\.(jpe?g|png|tiff?|webp|heic)$/i;
function needsKit(msg) {
  if (msg.path.startsWith("/api/photo") || msg.path === "/api/gap-crop" || msg.path === "/api/proofread" || msg.path === "/api/stitch") return true;
  return msg.path === "/api/load" && PHOTO_NAME.test(decodeURIComponent((msg.headers || {})["X-Filename"] || ""));
}
function photoKit() {
  if (!kit) kit = py.loadPackage(["numpy", "pillow"]).then(() => {
    const loaded = Object.keys(py.loadedPackages).map((n) => n.toLowerCase());     // Pyodide lists "Pillow"
    if (!loaded.includes("numpy") || !loaded.includes("pillow")) throw new Error("not loaded: " + loaded.join(", "));
    core.photo_kit();
  }).catch((e) => { kit = null; console.error("photo reader:", String((e && e.message) || e)); throw new Error("The photo reader could not be loaded. Check your connection and try again."); });
  return kit;
}

function answer(msg) {
  const result = core.handle(msg.method, msg.path, JSON.stringify(msg.headers || {}), new Uint8Array(msg.body || new ArrayBuffer(0)));
  const status = result.get(0), headers = JSON.parse(result.get(1)), bytes = result.get(2);
  const body = bytes.toJs().slice().buffer;
  bytes.destroy(); result.destroy();
  const state = core.snapshot();
  const changed = state !== lastState; lastState = state;
  self.postMessage({ id: msg.id, status, headers, body, state: changed ? state : null }, [body]);
  if (msg.path === "/api/read" || msg.path === "/api/forget" || msg.path === "/api/load") {
    clearTimeout(syncTimer); syncTimer = setTimeout(() => sync(false), msg.path === "/api/forget" ? 0 : 2500);
  }
}

// ------------------------------------------------------------------ jobs, and asking Gemini side by side (13 Dec 2026)
// The engine works out the requests a translation, proofreading or sense-check job will make (core.deferred_requests); they are sent here, at most
// four at a time, while the worker stays free to answer the page (a voice clip can be made meanwhile). The job then runs
// and finds every answer already there. A model that is busy or out of its free allowance passes to the next.
const GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent";
async function askOne(r, key) {
  if (core.TEST_VOICE) {                          // test mode: a made-up answer after about 3 seconds, nothing sent
    await new Promise((res) => setTimeout(res, 3000));
    return { key: r.key, status: 200, text: core.stand_in_answer(r.body), model: "test", spent: [] };
  }
  const spent = [];
  let status = 0, text = "", model = "";
  for (model of r.models) {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), 90000);
    try {
      const reply = await fetch(GEMINI.replace("%s", model), { method: "POST", signal: stop.signal,
        headers: { "Content-Type": "application/json; charset=utf-8", "x-goog-api-key": key }, body: r.body });
      status = reply.status; text = await reply.text();
    } catch (e) { status = 0; }
    clearTimeout(timer);
    if (status === 429) spent.push(model);
    if (status === 200 || ![0, 404, 429, 500, 503].includes(status)) break;
  }
  return { key: r.key, status, text, model, spent };
}
async function askAll(list) {
  const key = core.gemini_key(), out = [];
  let next = 0;
  const lane = async () => { while (next < list.length) { const r = list[next++]; out.push(await askOne(r, key)); } };
  await Promise.all([lane(), lane(), lane(), lane()]);
  return out;
}
let draining = false;
async function runJobs() {
  if (draining) return;                           // already running: it picks up any job added meanwhile
  draining = true;
  try {
    while (core.has_deferred()) {
      // a translation needs 2 rounds; proofreading up to 4 (columns, edit pass, gap pass, closer looks) and the sense
      // check 3 (read-through, looks, decisions): each round is asked side by side
      for (let round = 0; round < 6; round++) {
        let list = [];
        try { list = JSON.parse(core.deferred_requests()); } catch (e) {}
        if (!list.length) break;
        core.supply(JSON.stringify(await askAll(list)));
      }
      core.run_one_deferred();
    }
    lastState = core.snapshot(); self.postMessage({ type: "jobs-done", state: lastState }); sync(false);
  } finally { draining = false; }
}

self.onmessage = async (e) => {
  const msg = e.data;
  if (msg.type === "init") {
    try { await boot(msg); started.resolve(); self.postMessage({ type: "ready" }); }
    catch (err) { started.reject(err); self.postMessage({ type: "failed", error: String((err && err.message) || err) }); }
    return;
  }
  try {
    await ready; if (needsKit(msg)) await photoKit(); answer(msg);
    // a translation or proofreading started by that call runs now; the page is told how it goes meanwhile
    if (core.has_deferred()) await runJobs();
  }
  catch (err) {
    const body = new TextEncoder().encode(JSON.stringify({ error: "The reading engine had a problem: " + String((err && err.message) || err).slice(-300) })).buffer;
    self.postMessage({ id: msg.id, status: 500, headers: { "Content-Type": "application/json" }, body }, [body]);
  }
};
