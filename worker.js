/* Orator web: the background worker that holds the reading engine (the Mac app's Python, in Pyodide).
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
  core.allow_defer(true);                          // a photo's reading is asked from here (readPage), not by the engine
  core.restore(msg.state || "{}");
  core.set_progress((text) => self.postMessage(text));          // a job's progress, while the worker is busy with it
  lastState = core.snapshot();
}

// The image libraries (15 MB) are fetched only when a photo is first opened or looked at, then kept for next time.
const PHOTO_NAME = /\.(jpe?g|png|tiff?|webp|heic)$/i;
function needsKit(msg) {
  if (msg.path.startsWith("/api/photo") || msg.path === "/api/gap-crop" || msg.path === "/api/proofread" || msg.path === "/api/stitch" || msg.path === "/api/outline" || msg.path === "/api/marked") return true;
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

function answer(msg, here) {
  const result = core.handle(msg.method, msg.path, JSON.stringify(Object.assign({}, msg.headers || {}, here ? { "X-Read-Here": "1" } : {}, msg.path === "/api/read" ? { "X-Voice-Call": "c" + msg.id } : {})), new Uint8Array(msg.body || new ArrayBuffer(0)));
  const status = result.get(0), headers = JSON.parse(result.get(1)), bytes = result.get(2);
  if (status === 202 && headers["X-Gemini-Read"]) {      // the page needs Gemini's reading first: nothing is sent yet
    const read = JSON.parse(new TextDecoder().decode(bytes.toJs()));
    bytes.destroy(); result.destroy();
    return { read };
  }
  if (status === 202 && headers["X-Gemini-Voice"]) {     // the voice must be asked first (29 Dec 2026)
    const voice = JSON.parse(new TextDecoder().decode(bytes.toJs()));
    bytes.destroy(); result.destroy();
    return { voice };
  }
  if (msg.path === "/api/read") core.voice_done("c" + msg.id);
  const body = bytes.toJs().slice().buffer;
  const marking = msg.path === "/api/marked" && status === 200 ? JSON.parse(new TextDecoder().decode(body)).job : null;
  bytes.destroy(); result.destroy();
  const state = core.snapshot();
  const changed = state !== lastState; lastState = state;
  self.postMessage({ id: msg.id, status, headers, body, state: changed ? state : null }, [body]);
  if (msg.path === "/api/read" || msg.path === "/api/forget" || msg.path === "/api/load" || msg.path === "/api/outline") {
    clearTimeout(syncTimer); syncTimer = setTimeout(() => sync(false), msg.path === "/api/forget" ? 0 : 2500);
  }
  return marking;
}

// ------------------------------------------------------------------ jobs, and asking Gemini side by side (13 and 15 Dec 2026)
// The engine works out the requests a translation, proofreading or sense-check job will make (core.deferred_requests);
// they are sent here side by side, while the worker stays free to answer the page (a voice clip can be made meanwhile).
// The job then runs and finds every answer already there.
// 15 Dec 2026: on a busy evening 390 sentences took over 10 minutes, because every request tried the same overloaded
// model first and waited up to a minute for it to say so. Now what one request learns, all of them use: a model that is
// busy rests for some seconds, one over its limit rests as long as Google says, and a request that gets no answer in
// `hedge` seconds is also put to another model; the first good answer wins. `limit` is the most one request may take.
const GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent";
const health = {};                                 // model -> { until: rests till then, streak: busy replies in a row, live: requests out }
const about = (m) => health[m] || (health[m] = { until: 0, streak: 0, live: 0 });
const PER_MODEL = 3;                               // requests out to one model at a time, while another model is free
function pickModel(models, not) {                  // { model } to ask now, or { wait } ms until one has rested
  const now = Date.now(), open = models.filter((m) => !not.has(m));
  if (!open.length) return { wait: Infinity };
  const awake = open.filter((m) => about(m).until <= now);
  if (!awake.length) return { wait: Math.min(...open.map((m) => about(m).until)) - now };
  return { model: awake.find((m) => about(m).live < PER_MODEL) || awake.reduce((a, b) => (about(b).live < about(a).live ? b : a)) };
}
function restModel(model, status, text) {          // what its answer says about when to ask it again
  const h = about(model), now = Date.now();
  let ms;
  if (status === 429) {
    const m = /"retryDelay":\s*"([\d.]+)s"/.exec(text || "");
    ms = /PerDay/.test(text || "") ? Math.max(900, m ? +m[1] : 0) * 1000 : (m ? +m[1] + 1 : 30) * 1000;
  } else if (status === 404) ms = 864e5;           // retired
  else ms = Math.min(12, 3 * 2 ** h.streak++) * 1000;      // busy, or it did not answer: such spells pass quickly
  h.until = Math.max(h.until, now + ms);
}
function bodyFor(r, model) {                       // plain translating needs no long thinking; the newest models have no "minimal"
  if (!r.quick || /gemini-(3\.[789]|[4-9])/.test(model)) return r.body;
  const b = JSON.parse(r.body);
  b.generationConfig.thinkingConfig = { thinkingLevel: "minimal" };
  return JSON.stringify(b);
}
function usable(text, wantsList) {                 // a whole answer: not cut off, and (a translation) well-formed
  try {
    const c = JSON.parse(text).candidates[0];
    if (c.finishReason && c.finishReason !== "STOP") return false;
    const words = c.content.parts.filter((p) => !p.thought).map((p) => p.text || "").join("");
    return wantsList ? Array.isArray(JSON.parse(words)) : !!words.trim();
  } catch (e) { return false; }
}
function askOne(r, key, stopped) {
  if (core.TEST_VOICE)                            // test mode: a made-up answer after about 3 seconds, nothing sent
    return new Promise((res) => setTimeout(res, 3000)).then(() => ({ key: r.key, status: 200, text: core.stand_in_answer(r.body), model: "test", spent: [] }));
  const ends = Date.now() + (r.limit || 180) * 1000, hedge = (r.hedge || 45) * 1000;
  return new Promise((resolve) => {
    const out = new Map(), spent = [], gave = new Map();      // model -> its AbortController; model -> poor answers it gave
    let last = { status: 0, text: "", model: "" }, over = false, timer = null;
    const finish = (status, text, model) => {
      if (over) return;
      over = true; clearTimeout(timer); clearTimeout(end);
      for (const c of out.values()) c.abort();
      resolve({ key: r.key, status, text, model, spent });
    };
    const end = setTimeout(() => finish(last.status === 200 ? 0 : last.status, last.text, last.model), Math.max(0, ends - Date.now()));
    const again = (ms) => { clearTimeout(timer); timer = setTimeout(next, ms); };
    async function send(model) {
      const c = new AbortController(), h = about(model);
      out.set(model, c); h.live++;
      const slow = setTimeout(() => { if (!over) restModel(model, 0); }, hedge);      // others should not wait for it either
      let status = 0, text = "";
      try {
        const reply = await fetch(GEMINI.replace("%s", model), { method: "POST", signal: c.signal,
          headers: { "Content-Type": "application/json; charset=utf-8", "x-goog-api-key": key }, body: bodyFor(r, model) });
        text = await reply.text(); status = reply.status;
      } catch (e) {}
      clearTimeout(slow); h.live--; out.delete(model);
      if (over) return;
      if (status === 200) {
        h.streak = 0; h.until = 0;
        if ((!r.quick && !r.json) || usable(text, r.list)) return finish(200, text, model);
        gave.set(model, (gave.get(model) || 0) + 1);          // cut off or garbled: another model
      } else {
        last = { status, text, model };
        if (status === 429 && /PerDay/.test(text)) spent.push(model);
        if ([0, 404, 429, 500, 502, 503, 504].includes(status)) restModel(model, status, text);
        else if (/think/i.test(text)) gave.set(model, 1);     // it does not take this kind of request
        else return finish(status, text, model);              // the key itself is refused: no model will answer
      }
      next();
    }
    function next() {
      if (over) return;
      if (stopped && stopped()) return finish(0, "", "");
      if (out.size >= 2) return again(1000);
      const got = pickModel(r.models, new Set([...out.keys(), ...gave.keys()]));
      if (got.model) { send(got.model); return again(hedge); }
      if (out.size) return again(1000);
      if (got.wait === Infinity || Date.now() + got.wait > ends) return finish(last.status === 200 ? 0 : last.status, last.text, last.model);
      again(Math.max(200, got.wait));
    }
    next();
  });
}
async function askAll(list) {                      // every answer is handed to the engine as it arrives
  const key = core.gemini_key(), stopped = () => core.job_stopped();
  let next = 0;
  const lane = async () => { while (next < list.length && !stopped()) core.supply(JSON.stringify([await askOne(list[next++], key, stopped)])); };
  await Promise.all(Array.from({ length: list[0].quick ? 10 : 6 }, lane));
}
// Articles the listener marked on a photo (17 Dec 2026): one request each, side by side, every answer checked by the
// engine and sent to the page as it comes, so the first can be heard while the others are still being read.
async function readMarked(job) {
  const count = core.marked_count(job), key = core.gemini_key(), stopped = () => core.marked_stopped(job);
  let next = 0;
  const one = async (n) => {
    const not = [], req = core.marked_request(job, n);
    let got = { status: 0, text: "", model: "", spent: [] };
    for (;;) {
      if (req) {
        const r = JSON.parse(req); r.models = r.models.filter((m) => !not.includes(m)); r.limit = 300; r.hedge = 20;
        if (core.TEST_VOICE) await new Promise((res) => setTimeout(res, 2500 + 1500 * n));       // nothing is sent
        else got = r.models.length ? await askOne(r, key, stopped) : { status: 0, text: "", model: "", spent: [] };
      }
      if (stopped()) return null;
      const out = JSON.parse(core.marked_answer(job, n, got.status, got.text || "", got.model || "", JSON.stringify(got.spent || [])));
      if (!out.again) return out;
      not.push(out.not);
    }
  };
  const lane = async () => {
    while (next < count && !stopped()) {
      const n = next++;
      let out;
      try { out = await one(n); } catch (e) { out = { error: "Article " + (n + 1) + " could not be read: " + String((e && e.message) || e).slice(-200) }; }
      if (out) self.postMessage({ type: "marked", job, n, out });
    }
  };
  await Promise.all(Array.from({ length: 4 }, lane));
  core.stop_marked(job);                           // finished: its place in memory may be reused
  lastState = core.snapshot(); self.postMessage({ type: "marked-done", job, state: lastState }); sync(false);
}
// A photographed page read by Gemini (20 Dec 2026, c). It used to be asked from inside the engine, one model at a
// time: three refusals on a busy evening and Google's reading was used instead. Now the engine hands the request
// here (status 202), it goes through the same asker as translation and the PDF checks (a busy model rests a few
// seconds and is asked again, a slow one gets company after `hedge` seconds), and the answer is kept for the call
// that is sent again.
async function readPage(r) {
  let got;
  if (core.TEST_VOICE) { await new Promise((res) => setTimeout(res, 2000)); got = { status: 200, text: "", model: "test", spent: [] }; }
  else if (!core.gemini_key() || !r.models.length) got = { status: 0, text: "", model: "", spent: [] };
  else got = await askOne(Object.assign({ json: true }, r), core.gemini_key());
  core.keep_reading(r.key, got.status, got.text || "", got.model || "", JSON.stringify(got.spent || []));
}
// The voice (29 Dec 2026): the engine says what to ask, or how long to wait; the answer is kept for its call.
async function askVoice(call, want) {
  if (want.wait != null) { await new Promise((res) => setTimeout(res, want.wait * 1000)); if (!want.idle) core.voice_answer(call, want.tag, 200, ""); return; }
  if (core.TEST_VOICE) { await new Promise((res) => setTimeout(res, 700)); const [st, tx] = JSON.parse(core.test_voice(want.url, want.body)); core.voice_answer(call, want.tag, st, tx); return; }
  const c = new AbortController(), timer = setTimeout(() => c.abort(), want.timeout * 1000);
  let status = 0, text = "";
  try {
    const r = await fetch(want.url, { method: "POST", signal: c.signal, headers: { "Content-Type": "application/json; charset=utf-8", "x-goog-api-key": want.key }, body: want.body });
    text = await r.text(); status = r.status;
  } catch (e) { status = 0; text = String((e && e.message) || e); }
  clearTimeout(timer);
  core.voice_answer(call, want.tag, status, text);
}
let draining = false;
async function runJobs() {
  if (draining) return;                           // already running: it picks up any job added meanwhile
  draining = true;
  try {
    while (core.has_deferred()) {
      // a translation needs 2 rounds, and up to 3 more for sentences whose answer was refused; proofreading up to 4
      // (columns, edit pass, gap pass, closer looks) and the sense check 3 (read-through, looks, decisions)
      for (let round = 0; round < 6; round++) {
        let list = [];
        try { list = JSON.parse(core.deferred_requests()); } catch (e) {}
        if (!list.length) break;
        await askAll(list);
      }
      core.run_one_deferred();
    }
    lastState = core.snapshot(); self.postMessage({ type: "jobs-done", state: lastState }); sync(false);
  } finally { draining = false; }
}

// 20 Dec 2026: the page asks Gemini to check a PDF's pages against their text (webproof.js), through the same
// model-switching asker: a model that is slow (no answer in `hedge` seconds) or busy hands the request to the next.
const dropped = new Set();
function standInCheck(body) {                      // test mode: a made-up answer, nothing sent
  const text = JSON.parse(body).contents[0].parts.map((p) => p.text || "").join("\n"), fixes = [];
  for (const m of text.matchAll(/^\[P(\d+)\] (.*)$/gm)) {
    if (m[2].includes("Right Wand Cho an Be")) fixes.push({ p: +m[1], was: "Right Wand Cho an Be", now: "Right and Who Can Be" });
    if (m[2].includes("ECIDE TO ECIDE")) fixes.push({ p: +m[1], was: "ECIDE TO ECIDE", now: "Decide to Decide" });
  }
  return JSON.stringify({ candidates: [{ finishReason: "STOP", content: { parts: [{ text: JSON.stringify({ fixes }) }] } }] });
}
async function geminiAsk(msg) {
  await ready;
  const r = Object.assign({ hedge: 25, limit: 170, json: true }, msg.req);
  r.models = JSON.parse(core.page_check_models());
  let got;
  if (core.TEST_VOICE) { await new Promise((res) => setTimeout(res, 2500)); got = { status: 200, text: standInCheck(r.body), model: "test", spent: [] }; }
  else if (!core.gemini_key()) got = { status: 0, text: "", model: "", spent: [] };
  else got = await askOne(r, core.gemini_key(), () => dropped.has(msg.id));
  try { core.note_spent(JSON.stringify(got.spent || [])); } catch (e) {}
  dropped.delete(msg.id);
  self.postMessage({ type: "gemini-reply", id: msg.id, status: got.status, text: got.text, model: got.model });
}

self.onmessage = async (e) => {
  const msg = e.data;
  if (msg.type === "gemini-ask") { geminiAsk(msg).catch((err) => self.postMessage({ type: "gemini-reply", id: msg.id, status: 0, text: String(err), model: "" })); return; }
  if (msg.type === "gemini-stop") { dropped.add(msg.id); return; }
  if (msg.type === "keys") {                       // a key was saved or forgotten in another open page (30 Dec 2026)
    try { await ready; core.take_keys(msg.state); lastState = core.snapshot(); self.postMessage({ type: "keys-taken", state: lastState }); } catch (err) { console.error(err); }
    return;
  }
  if (msg.type === "init") {
    try { await boot(msg); started.resolve(); self.postMessage({ type: "ready" }); }
    catch (err) { started.reject(err); self.postMessage({ type: "failed", error: String((err && err.message) || err) }); }
    return;
  }
  try {
    await ready; if (needsKit(msg)) await photoKit();
    let marking = answer(msg);
    for (let pass = 1; marking && (marking.read || marking.voice); pass++) {     // one reading per pass; the 6th pass reads in the engine
      if (marking.voice) { await askVoice("c" + msg.id, marking.voice); if (marking.voice.idle) pass--; marking = answer(msg, pass >= 60); continue; }
      await readPage(marking.read);
      marking = answer(msg, pass >= 5);
    }
    if (marking) readMarked(marking);              // not waited for: the engine goes on answering the page meanwhile
    // a translation or proofreading started by that call runs now; the page is told how it goes meanwhile
    if (core.has_deferred()) await runJobs();
  }
  catch (err) {
    const body = new TextEncoder().encode(JSON.stringify({ error: "The reading engine had a problem: " + String((err && err.message) || err).slice(-300) })).buffer;
    self.postMessage({ id: msg.id, status: 500, headers: { "Content-Type": "application/json" }, body }, [body]);
  }
};
