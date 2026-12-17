/* Orattrrr web, 13 Dec 2026 (b): a sleep timer, Share to Orattrrr, and listening with no signal.
   Loaded last of all, after webflow.js, so it can use (and wrap) what the others made. */
(() => {
"use strict";
const B = window.WEBBOOKS;

// ------------------------------------------------------------------ the sleep timer
// Stops at a natural place: at the end of the paragraph once the time is up, or at the end of this article (or
// chapter). Play goes on from the next paragraph. It works with the phone locked: it is checked each time a paragraph
// ends, and the phone delivers that even when it holds the page's timers back.
const sleep = { mode: null, until: 0 };            // mode: null, "article" or "time"
const CHOICES = [["Off", null], ["At the end of this article", "article"], ["15 minutes", 15], ["30 minutes", 30], ["45 minutes", 45], ["1 hour", 60]];
const opt = el("button", "opt"); opt.type = "button"; opt.id = "npSleep";
opt.innerHTML = '<span class="v" id="npSleepV">Off</span><span class="cap">Sleep</span>';
opt.title = "Sleep timer: stop after this article, or after some minutes";
$("npMusic").after(opt);
const sheet = B.sheetBox("sleepSheet", "Sleep timer");
function left() { return Math.max(0, Math.ceil((sleep.until - Date.now()) / 60000)); }
function paintSleep() {
  $("npSleepV").textContent = !sleep.mode ? "Off" : sleep.mode === "article" ? (doc && doc.book ? "Chapter" : "Article") : left() + " min";
  opt.classList.toggle("on", !!sleep.mode);
}
function openSleep() {
  const menu = sheet.querySelector(".menu"); menu.innerHTML = "";
  const unit = doc && doc.book ? "chapter" : "article";
  CHOICES.forEach(([label, v]) => {
    const b = el("button"); b.type = "button"; b.append(v === "article" ? "At the end of this " + unit : label);
    const on = v === null ? !sleep.mode : v === "article" ? sleep.mode === "article" : sleep.mode === "time" && sleep.mins === v;
    if (on) b.appendChild(el("small", "", v === null ? "" : v === "article" ? "On" : left() + " min left"));
    b.onclick = () => { setSleep(v); sheetClose("sleepSheet"); };
    menu.appendChild(b);
  });
  menu.appendChild(el("p", "soft savenote", "The reading stops at the end of a paragraph, never mid-sentence. Press play to go on from the next one."));
  sheetOpen("sleepSheet");
}
function setSleep(v) {
  if (v === null) { sleep.mode = null; say("Sleep timer off."); }
  else if (v === "article") { sleep.mode = "article"; say("The reading stops at the end of this " + (doc && doc.book ? "chapter" : "article") + "."); }
  else { sleep.mode = "time"; sleep.mins = v; sleep.until = Date.now() + v * 60000; say("The reading stops in " + v + " minutes, at the end of a paragraph."); }
  paintSleep();
}
opt.onclick = openSleep;
setInterval(paintSleep, 20000);
// Before the page moves on from a paragraph that has just ended (a listener that runs before the page's own).
player.addEventListener("ended", (e) => {
  if (!sleep.mode || interlude || playerUnit < 0 || !playing || qpos < 0) return;
  const here = flat[queue[qpos]], there = flat[queue[qpos + 1]];
  if (!there) return;                              // the end of the reading: it finishes as usual
  const due = sleep.mode === "time" ? Date.now() >= sleep.until : there.article !== here.article;
  if (!due) return;
  e.stopImmediatePropagation();
  qpos += 1;                                       // play goes on from the next paragraph
  sleep.mode = null; paintSleep();
  pausePlayback("Sleep timer: stopped. Press play to go on.");
}, true);

// ------------------------------------------------------------------ Share to Orattrrr
// Installed on Android, Orattrrr is in the Share menu (manifest share_target): a shared link or text opens here as
// ?url=…&text=…&title=…, and is read as if it had been pasted.
(() => {
  const q = new URLSearchParams(location.search);
  if (!q.has("url") && !q.has("text") && !q.has("title")) return;
  const raw = [q.get("url"), q.get("text")].filter(Boolean).join(" ");
  const link = (raw.match(/https?:\/\/[^\s<>"]+/) || [""])[0];
  const what = link || (q.get("text") || "").trim();
  ["url", "text", "title"].forEach((k) => q.delete(k));
  history.replaceState(null, "", location.pathname + (q.toString() ? "?" + q : "") + location.hash);
  if (!what) return;
  const go = () => { $("pasteIn").value = what; submitPaste(); };
  if (document.readyState === "complete") setTimeout(go, 300); else addEventListener("load", () => setTimeout(go, 300));
})();

// ------------------------------------------------------------------ listening with no signal
// "Ready with no signal" makes every part of what is ticked (or everything) in the language and voice chosen, and keeps
// the sound in this browser's own storage, with the document on the bookshelf. Opened again with no connection, it
// plays from that copy. Translations are kept too (webcore.py), so it can still be shown in its language.
const DBN = "orattrrr-offline";
let dbp = null;
function db() {
  if (!dbp) dbp = new Promise((res, rej) => {
    const r = indexedDB.open(DBN, 1);
    r.onupgradeneeded = () => { r.result.createObjectStore("clips"); r.result.createObjectStore("packs", { keyPath: "key" }); };
    r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
  });
  return dbp;
}
async function op(name, mode, fn) {
  const d = await db();
  return new Promise((res, rej) => {
    const tx = d.transaction(name, mode), out = fn(tx.objectStore(name));
    tx.oncomplete = () => res(out && out.result); tx.onerror = () => rej(tx.error); tx.onabort = () => rej(tx.error || new Error("The phone's storage refused it."));
  });
}
const getPack = (k) => op("packs", "readonly", (s) => s.get(k)).catch(() => null);
let pack = null, have = new Set();                 // this document's offline copy, and the clips it holds
// Each clip is kept under the words it speaks (and the settings), not its place: opening more chapters of a book
// numbers its paragraphs afresh, and must not give one paragraph another's sound.
function wordsHash(i) {
  const t = flat[i] ? flat[i].raw.join("\u0001") + "|" + (flat[i].text || "") : String(i);
  let h = 2166136261;
  for (let k = 0; k < t.length; k++) { h ^= t.charCodeAt(k); h = Math.imul(h, 16777619); }
  return (h >>> 0).toString(36) + t.length.toString(36);
}
const clipKey = (i) => B.key() + "#" + wordsHash(i) + "|" + audioKey(i).split("|").slice(1).join("|");

const flowFetch = fetchAudio;
fetchAudio = function (i) {                        // eslint-disable-line no-global-assign
  const k = audioKey(i);
  const ck = have.size ? clipKey(i) : "";
  if (audioCache.has(k) || !have.size || !have.has(ck)) return flowFetch(i);
  const p = op("clips", "readonly", (s) => s.get(ck))
    .then((blob) => (blob ? URL.createObjectURL(blob) : Promise.reject(new Error("missing"))));
  const q = p.catch(() => { audioCache.delete(k); have.delete(ck); return flowFetch(i); });
  audioCache.set(k, q);
  q.then((url) => { if (typeof noteClip === "function") noteClip(k, i, url); }).catch(() => {});
  return q;
};

const MB = (n) => (n / 1048576 < 10 ? (n / 1048576).toFixed(1) : Math.round(n / 1048576)) + " MB";
const sizeOf = (chars) => Math.round(chars / 12.5 * 48000 * 1.08);       // 24 kHz, 16-bit sound, with the pauses
const offSheet = B.sheetBox("offSheet", "Ready with no signal");
let job = null;
const offBtn = el("button", "btn"); offBtn.type = "button"; offBtn.id = "offBtn";
offBtn.onclick = () => openOff();
$("moreBtn").before(offBtn);
function paintOff() {
  offBtn.textContent = job && job.running ? "Getting ready… " + Math.round(100 * job.done / Math.max(1, job.total)) + "%" : pack ? "Ready with no signal ✓" : "Ready with no signal";
  offBtn.title = "Make it ready to play on a flight or in the metro, with no connection";
}
async function openOff() {
  if (!doc || !flat.length) return say("Open a document first.", true);
  if (!privacy) webCloud();
  const menu = offSheet.querySelector(".menu"); menu.innerHTML = "";
  const add = (label, note, fn, cls) => { const b = el("button", cls || ""); b.type = "button"; b.append(label); if (note) b.appendChild(el("small", "", note)); b.onclick = fn; menu.appendChild(b); return b; };
  if (job && job.running) {
    menu.appendChild(el("p", "savestate", job.message));
    add("Stop", "what is made is kept", () => { job.cancel = true; });
    return sheetOpen("offSheet");
  }
  if (job && job.message) menu.appendChild(el("p", "savestate" + (job.failed ? " bad" : ""), job.message));
  const ch = B.chosenUnits(), lang = readLang(), name = lang ? (LANGS[lang] || [lang])[0] : "English";
  const todo = ch.idx.filter((i) => !have.has(clipKey(i)));
  const chars = todo.reduce((n, i) => n + flat[i].text.length, 0);
  if (pack) menu.appendChild(el("p", "soft savewhat", "Kept on this phone: " + pack.count + " parts, " + MB(pack.bytes) + "."));
  if (todo.length) {
    const what = (ch.ticked ? "What you ticked" : "Everything") + " · " + minutes(chars, true) + " · about " + MB(sizeOf(chars)) + " · " + name + ", " + speaker() + " voice";
    menu.appendChild(el("p", "soft savewhat", what));
    add(pack ? "Make the rest ready" : "Make it ready", todo.length + " parts", () => makeReady(todo));
  } else if (ch.idx.length) menu.appendChild(el("p", "soft savewhat", (ch.ticked ? "What you ticked" : "All of it") + " is ready to play with no signal, in " + name + " with the " + speaker() + " voice."));
  if (pack) add("Remove the copy kept for no signal", MB(pack.bytes), removePack);
  menu.appendChild(el("p", "soft savenote", "Do this on Wi-Fi. The voice is made from your keys as it would be for listening, and kept in this browser. "
    + "It plays with no signal in the language, voice and pace chosen now; change one of them and those parts need a connection again."));
  sheetOpen("offSheet");
}
async function makeReady(todo) {
  const mine = job = { running: true, cancel: false, done: 0, total: todo.length, bytes: 0, failed: false, message: "" };
  const docKey = B.key(), title = doc.title;
  try { if (navigator.storage && navigator.storage.persist) await navigator.storage.persist(); } catch (e) {}
  try {
    const est = navigator.storage && navigator.storage.estimate ? await navigator.storage.estimate() : null;
    const need = sizeOf(todo.reduce((n, i) => n + flat[i].text.length, 0));
    if (est && est.quota && est.quota - est.usage < need * 1.2) throw new Error("This phone has room for about " + MB(est.quota - est.usage) + " here, and this needs about " + MB(need) + ". Tick fewer " + (doc.book ? "chapters" : "articles") + ".");
    if (!B.onShelf()) await B.shelfAdd();
    const keys = (pack && pack.keys) || [];
    let next = 0, errors = 0;
    const tick = () => { mine.message = "Getting it ready: " + mine.done + " of " + mine.total + " parts (" + MB(mine.bytes) + "). Keep Orattrrr open."; paintOff(); if (offSheet.classList.contains("open")) openOff(); };
    tick();
    const lane = async () => {
      while (next < todo.length && !mine.cancel && B.key() === docKey) {
        const i = todo[next++], ck = clipKey(i);
        for (let tries = 0; ; tries++) {
          try {
            const url = await (window.webRaw || fetchAudio)(i), blob = await (await fetch(url)).blob();
            await op("clips", "readwrite", (s) => s.put(blob, ck));
            keys.push(ck); have.add(ck); mine.bytes += blob.size; break;
          } catch (e) {
            if (tries < 1 && !mine.cancel) continue;
            errors++; mine.lastError = e.message || String(e); break;
          }
        }
        mine.done++; tick();
      }
    };
    await Promise.all([lane(), lane()]);
    const bytes = ((pack && pack.bytes) || 0) + mine.bytes;
    pack = { key: docKey, title, keys: [...new Set(keys)], count: new Set(keys).size, bytes, made: Date.now() };
    await op("packs", "readwrite", (s) => s.put(pack));
    if (B.key() !== docKey) throw new Error("Another document was opened, so it stopped. What was made is kept.");
    if (mine.cancel) mine.message = "Stopped. What was made (" + MB(mine.bytes) + ") is kept; press Ready with no signal to finish.";
    else if (errors) { mine.failed = true; mine.message = errors + " of " + todo.length + " parts could not be made (" + mine.lastError + "). Press Ready with no signal to try them again."; }
    else mine.message = "Ready to play with no signal. It is kept on your bookshelf, on this phone.";
  } catch (e) { mine.failed = true; mine.message = "Not made ready: " + (e.message || e); }
  mine.running = false; paintOff();
  if (offSheet.classList.contains("open")) openOff(); else say(mine.message, mine.failed);
}
async function removePack() {
  if (!pack) return;
  const p = pack;
  await op("clips", "readwrite", (s) => { p.keys.forEach((k) => s.delete(k)); }).catch(() => {});
  await op("packs", "readwrite", (s) => s.delete(p.key)).catch(() => {});
  if (pack === p) { pack = null; have = new Set(); job = null; }
  paintOff(); sheetClose("offSheet"); say("The copy kept for no signal was removed. It plays with a connection as before.");
}
// each document opened: is there a copy for it?
const pageShow = show;
show = function () {                               // eslint-disable-line no-global-assign
  const out = pageShow.apply(this, arguments);
  pack = null; have = new Set(); if (!(job && job.running)) job = null; paintOff();
  const k = B.key();
  getPack(k).then((p) => { if (B.key() !== k || !p) return; pack = p; have = new Set(p.keys); paintOff(); });
  return out;
};
const moreOpen = openMore;
openMore = function () {                           // eslint-disable-line no-global-assign
  moreOpen.apply(this, arguments);
  const list = $("moreList"), first = list.children[1] || null;
  const add = (label, note, fn) => { const b = el("button"); b.type = "button"; b.append(label); if (note) b.appendChild(el("small", "", note)); b.onclick = () => { sheetClose("moreSheet"); fn(); }; list.insertBefore(b, first); };
  if (doc) add("Ready with no signal", pack ? "kept ✓" : "for a flight", openOff);
  add("Sleep timer", sleep.mode ? $("npSleepV").textContent : "off", openSleep);
};
$("moreBtn").onclick = openMore;

// ------------------------------------------------------------------ the language sheet (phone) during a reading
// Choosing a language there no longer stops the reading (webflow.js); its main button now goes back to that reading,
// which goes on in its own language, instead of starting everything again from the top in the new one.
const discGoPage = $("discGo").onclick, goText = $("discGo").firstChild;
const pageDiscSync = discSync;
discSync = function () {                           // eslint-disable-line no-global-assign
  const out = pageDiscSync.apply(this, arguments);
  goText.textContent = window.webHearing() !== null ? "Back to the reading " : "Begin listening ";
  return out;
};
$("discGo").onclick = function () {
  if (window.webHearing() === null) return discGoPage.apply(this, arguments);
  sheetClose("disc"); npOpen();
  if (!playing) resumePlayback();
};
paintOff(); paintSleep();

// ------------------------------------------------------------------ boxes listed under their story (13 Dec 2026 d)
// A newspaper's data box, highlights or side piece is its own entry right after the story it goes with: shown tucked
// under it, with an arrow for a number, and the stories numbered on their own.
function markBoxes() {
  if (!doc || !doc.articles) return;
  let k = 0;
  [...$("contentsList").children].forEach((li, n) => {
    const a = doc.articles[n], num = li.querySelector("button > b");
    if (!a) return;
    li.classList.toggle("boxitem", !!a.box);
    if (a.box) { if (num && num.textContent !== "\u21b3") num.textContent = "\u21b3"; return; }
    k++;
    if (num && num.textContent !== k + ".") num.textContent = k + ".";
  });
}
new MutationObserver(markBoxes).observe($("contentsList"), { childList: true });
})();
