/* Orattrrr web: the background worker that holds the reading engine (the Mac app's Python, in Pyodide).
   Being a worker, it may wait for Google's reply, so the Mac code runs unchanged and the page never freezes. */
"use strict";
importScripts("vendor/pyodide/pyodide.js");

let py = null, core = null, lastState = "", syncTimer = null;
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
  if (!msg.testVoice) try { py.FS.mount(py.FS.filesystems.IDBFS, {}, "/app/cache"); await sync(true); } catch (e) {}
  py.runPython("import sys\nsys.path.insert(0, '/app')");
  core = py.pyimport("webcore");
  if (msg.testVoice) core.TEST_VOICE = true;
  core.restore(msg.state || "{}");
  lastState = core.snapshot();
}

function answer(msg) {
  const result = core.handle(msg.method, msg.path, JSON.stringify(msg.headers || {}), new Uint8Array(msg.body || new ArrayBuffer(0)));
  const status = result.get(0), headers = JSON.parse(result.get(1)), bytes = result.get(2);
  const body = bytes.toJs().slice().buffer;
  bytes.destroy(); result.destroy();
  const state = core.snapshot();
  const changed = state !== lastState; lastState = state;
  self.postMessage({ id: msg.id, status, headers, body, state: changed ? state : null }, [body]);
  if (msg.path === "/api/read" || msg.path === "/api/forget") {
    clearTimeout(syncTimer); syncTimer = setTimeout(() => sync(false), msg.path === "/api/forget" ? 0 : 2500);
  }
}

self.onmessage = async (e) => {
  const msg = e.data;
  if (msg.type === "init") {
    try { await boot(msg); started.resolve(); self.postMessage({ type: "ready" }); }
    catch (err) { started.reject(err); self.postMessage({ type: "failed", error: String((err && err.message) || err) }); }
    return;
  }
  try { await ready; answer(msg); }
  catch (err) {
    const body = new TextEncoder().encode(JSON.stringify({ error: "The reading engine had a problem: " + String((err && err.message) || err).slice(-300) })).buffer;
    self.postMessage({ id: msg.id, status: 500, headers: { "Content-Type": "application/json" }, body }, [body]);
  }
};
