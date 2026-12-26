/* Orator web, 13 Dec 2026: listening with the phone locked or another app in front, and translating only what the
   listener chooses, article by article. Loaded last, so it can use (and replace) the page's own names. */
(() => {
"use strict";

// ------------------------------------------------------------------ the phone must not put the page to sleep
// A phone stops a web page (and its reading engine) soon after it is locked or left, unless the page is playing sound.
// Orator often waits with nothing playing: for a translation, or for the next part of the reading to be made. While it
// waits, the player now plays a sound too low to hear (a 40 Hz hum at about -56 dB: below what a phone's speaker can
// make, and far below hearing at that pitch), so the phone keeps the page running. The pauses between paragraphs carry
// the same hum, so a browser never sees the page fall silent.
function humWav(ms) {
  const rate = 8000, frames = Math.max(80, Math.round(rate * ms / 1000)), buf = new ArrayBuffer(44 + frames * 2), v = new DataView(buf);
  const w = (o, t) => { for (let i = 0; i < t.length; i++) v.setUint8(o + i, t.charCodeAt(i)); };
  w(0, "RIFF"); v.setUint32(4, 36 + frames * 2, true); w(8, "WAVE"); w(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true);
  v.setUint16(22, 1, true); v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  w(36, "data"); v.setUint32(40, frames * 2, true);
  for (let i = 0; i < frames; i++) v.setInt16(44 + i * 2, Math.round(52 * Math.sin(2 * Math.PI * 40 * i / rate)), true);
  return URL.createObjectURL(new Blob([buf], { type: "audio/wav" }));
}
const KEEP = humWav(2000);                         // 2 s, looped: exactly 80 cycles, so the loop has no click
const hums = new Map();
quietUrl = function (ms) {                         // eslint-disable-line no-global-assign
  const n = Math.max(1, Math.round(ms / 10)) * 10;
  if (!hums.has(n)) hums.set(n, humWav(n));
  return hums.get(n);
};
const waits = new Set();                           // why the page is waiting: "clip", "translate"
const onKeep = () => player.src === KEEP;
function keepAwake(why) {
  waits.add(why);
  // 16 Dec 2026: with a reading open (even paused), work in the background must not take over its player: that lost the
  // place, and pressing play then played the hum. The separate long sound (webawake.js) keeps the phone awake instead.
  if (why !== "clip" && qpos >= 0) return;
  if (!playing && window.webYielded && window.webYielded()) return;      // another app is playing: stay silent
  if (onKeep() && !player.paused) return;
  if (interlude || (!player.paused && !player.ended && player.src)) return;      // something real is playing
  playerUnit = -1;                                 // the hum is no part of the reading: highlights and seeking ignore it
  player.loop = true; player.src = KEEP; player.playbackRate = 1;
  player.play().catch(() => {});
}
function letSleep(why) {
  waits.delete(why);
  if (!waits.size && onKeep()) { player.pause(); player.loop = false; }
}
window.webOnHum = onKeep;
window.webWait = () => keepAwake("clip");
window.webWaits = () => waits.size;               // webawake.js: the long quiet sound plays while anything waits
window.webWoke = () => { waits.delete("clip"); player.loop = false; if (onKeep() && !waits.size) player.pause(); };
setInterval(() => {                                // never left humming once nothing waits
  if (waits.has("clip") && !playing) waits.delete("clip");
  if (onKeep() && !waits.size && !player.paused) { player.pause(); player.loop = false; }
}, 5000);

// ------------------------------------------------------------------ the whole reading made ahead
// The page used to make the next four parts ahead. A locked phone gives a page little time, so now every part still to
// come (up to about 40 minutes of it) is made, nearest first, two at a time, as soon as the reading starts.
const AHEAD = 40;
let inFlight = 0;
const failedKeys = new Set();
window.webAhead = function () {
  if (qpos < 0 || !doc || !flat[queue[qpos]]) return;           // the page was left while a part was being made
  while (inFlight < 2) {
    let next = -1;
    for (let k = qpos + 1; k < Math.min(queue.length, qpos + 1 + AHEAD); k++) {
      const key = audioKey(queue[k]);
      if (!audioCache.has(key) && !failedKeys.has(key)) { next = queue[k]; break; }
    }
    if (next < 0) return;
    const key = audioKey(next);
    inFlight++;
    (window.webRaw || fetchAudio)(next).catch(() => failedKeys.add(key)).finally(() => { inFlight--; window.webAhead(); });
  }
};

// ------------------------------------------------------------------ a part that fails while the phone is locked
// (the connection dropped, or the phone held the page back): tried again by itself, a few times, while the hum keeps
// the page awake; and again at once when the listener comes back to the app.
const RETRIES = [3000, 10000, 30000, 60000];
let retry = null;
window.webLater = function (e, mine) {
  if (!document.hidden || e.code === "needs_translation" || /key|Settings/.test(e.message || "")) return false;
  const n = retry && retry.at === qpos ? retry.n + 1 : 0;
  if (n >= RETRIES.length) { retry = null; return false; }
  failedKeys.clear();
  keepAwake("clip");
  retry = { at: qpos, n, timer: setTimeout(() => { if (mine === token) playCurrent(); }, RETRIES[n]) };
  say("Waiting for the connection; the reading goes on by itself.", true);
  return true;
};
window.webNoRetry = () => { if (retry) clearTimeout(retry.timer); retry = null; };     // paused: nothing starts again by itself
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  if (retry && qpos >= 0 && playing) { clearTimeout(retry.timer); retry = null; failedKeys.clear(); playCurrent(); }
  else if (qpos >= 0 && playing) { failedKeys.clear(); window.webAhead(); }
  if (trWork.stalled) { trWork.stalled = false; pumpTranslation(); }
});

// ------------------------------------------------------------------ translating only what you choose
// Before, choosing a language translated the whole document before anything could be read. Now a document of one
// article is still translated whole, but in a page of several articles (or a book of chapters) each is translated
// when it is wanted: when it is played, or when it is ticked and "Translate ticked" is pressed. Reading begins as soon
// as the first article to be read is ready; the next ones are translated while it is being read.
//
// 13 Dec 2026 (b): what is shown and what is heard can differ. A reading keeps the language it started in (through
// pause and play) while another language is chosen and shown; the new one is heard from the next press of play. So
// each language has its own list of what is to be translated, and what the reading needs goes first.
const artKey = (f) => (f.article == null ? "all" : f.article);
const keysOf = (units) => [...new Set(units.map((i) => artKey(flat[i])))];
const word = (n) => (doc && doc.book ? (n === 1 ? "chapter" : "chapters") : n === 1 ? "article" : "articles");
const several = () => !!(doc && doc.articles && doc.articles.length > 1);
const nameOf = (lang) => (LANGS[lang] || ["English"])[0];
function keyName(k) {
  if (k === "all") return "the text";
  const a = (doc.articles || [])[k];
  return (doc.book ? "chapter " : "article ") + (k + 1) + (a && a.title ? " (" + clean(a.title).slice(0, 50) + ")" : "");
}
function sentencesOf(k) {                          // what must be in the new language for article k to be read and shown
  const out = new Set();
  flat.forEach((f) => {
    if (artKey(f) !== k) return;
    if (!isHeld(f)) unitSentences(f).forEach((s) => { if (s.trim()) out.add(s); });
    else f.raw.map(clean).forEach((s) => { if (s.trim() && heldShown(f, s)) out.add(s); });
  });
  if (k !== "all" && doc.articles && doc.articles[k] && clean(doc.articles[k].title).trim()) out.add(clean(doc.articles[k].title));
  return [...out];
}
function readySentences(k) {                       // what is read aloud of article k
  const out = new Set();
  flat.forEach((f) => { if (artKey(f) === k && !isHeld(f)) unitSentences(f).forEach((s) => { if (s.trim()) out.add(s); }); });
  return [...out];
}
const allKeys = () => [...new Set(flat.map(artKey))];
const tickedKeys = () => keysOf(flat.map((f, i) => i).filter((i) => boxes().some((b) => b.checked && +b.dataset.para === flat[i].para)));

// one record per language (and privacy choice): its translations (the page's own store), and what it still needs
const books = new Map();
function T(lang) {
  if (!lang || !privacy || privacy === "private") return null;
  const key = lang + "|" + privacy;
  if (!trStores.has(key)) trStores.set(key, new Map());
  let t = books.get(key);
  if (!t || t.store !== trStores.get(key)) {
    t = { lang, privacy, store: trStores.get(key), state: "done", failed: 0, job: null, tried: new Set(), error: "", titlesDone: false, queue: [], halt: false };
    books.set(key, t);
  }
  return t;
}
const isReady = (k, t = tr) => !!t && readySentences(k).every((s) => (t.store.get(s) || {}).ok);
const failedOf = (k, t = tr) => !!t && t.tried.has(k) && !isReady(k, t);

// 16 Dec 2026: an article can have a language of its own (its Translate button); the others stay as they are. `own`
// holds those, by the article's words rather than its number, so moving or adding articles does not mix them up.
// Choosing a language for the whole page ("Show and read in") puts them all back under that one choice.
const own = new Map();                             // article's words -> language ("" = as printed)
let idDoc = null, ids = [];
function idOf(k) {
  if (k === "all" || !doc || !doc.articles) return "all";
  if (idDoc !== doc) { ids = idsIn(doc); idDoc = doc; }
  return ids[k];
}
function idsIn(d) {
  const out = (d.articles || []).map((a) => a.title + "|"), seen = new Set();
  d.paras.forEach((p) => { if (p.article == null || p.headline || seen.has(p.article)) return; seen.add(p.article); out[p.article] += String(p.sentences[0] || "").slice(0, 80); });
  return out;
}
const isOwn = (k) => own.size > 0 && own.has(idOf(k));
const langOf = (k) => (isOwn(k) ? own.get(idOf(k)) : narrate());             // the language article k is shown in
const shownT = (k) => (isOwn(k) ? T(own.get(idOf(k))) : tr);
const followers = () => allKeys().filter((k) => !isOwn(k));                    // the articles under the page's own choice

// the language being heard: the one the reading under way started in, else the one shown
let heard = null;                                  // { lang, queue, map: article -> language, where it is not `lang` }
window.webHeard = () => { heard = { lang: narrate(), queue, map: new Map(own.size ? allKeys().filter(isOwn).map((k) => [k, langOf(k)]) : []) }; };
const hearing = () => !!heard && heard.queue === queue && qpos >= 0 && queue.length > 0;
const hearOf = (k) => (!hearing() ? langOf(k) : heard.map.has(k) ? heard.map.get(k) : heard.lang);
const keyNow = () => (hearing() && flat[queue[qpos]] ? artKey(flat[queue[qpos]]) : null);
readLang = function (i) {                          // eslint-disable-line no-global-assign
  const f = i != null ? flat[i] : hearing() ? flat[queue[qpos]] : null;
  return f ? hearOf(artKey(f)) : narrate();
};
const heardT = () => (hearing() && flat[queue[qpos]] ? T(hearOf(keyNow())) : null);
function askOwn() { allKeys().forEach((k) => { if (isOwn(k) && own.get(idOf(k))) wanted([k], false, shownT(k)); }); }
function setOwn(k, lang) {                         // one article into a language ("" = as printed); the rest stay
  if (lang === narrate()) own.delete(idOf(k)); else own.set(idOf(k), lang);      // the page's own choice again
  // a reading under way keeps its language in the article being read; those still to come are read as they are now shown
  if (hearing() && k !== keyNow()) heard.map.set(k, lang);
  const t = T(lang);
  if (t) { t.tried.delete(k); wanted([k], true, t); }
  paint(); statusBox(); scrubPaint(true);
}
const told = () => { if (window.webArtPaint) window.webArtPaint(); };
window.webTr = {
  // the page is drawn again while something is read (a scan was added): the reading keeps its languages
  holdHeard() { const h = hearing() ? { lang: heard.lang, map: new Map(heard.map) } : null; return (to) => { heard = h ? { lang: h.lang, queue, map: new Map([...h.map].map(([k, l]) => [to(k), l])) } : null; }; },
  // articles are numbered afresh (webcut.js): work under way is asked for again by the redraw, under the new numbers
  renumber() { waiters.splice(0).forEach((w) => w.reject(new Error("The list of articles changed."))); setTimeout(() => failedKeys.clear(), 50); },
  langOf, setOwn, hearOf, keyNow, ids: () => { idOf(0); return ids.slice(); }, name: (l) => nameOf(l),
  state(k) {                                       // for an article's Translate button
    const lang = langOf(k), t = shownT(k);
    if (!lang) return { lang, state: "" };
    if (isReady(k, t)) return { lang, state: "ready" };
    if (trWork.current && trWork.current.t === t && trWork.current.ks.includes(k)) return { lang, state: "working" };
    if (t && t.queue.includes(k)) return { lang, state: "working" };
    if (failedOf(k, t)) return { lang, state: "failed", why: t.error || "some sentences could not be translated" };
    return { lang, state: "later" };               // translated when it is played
  },
};
const pageShow = show;
show = function (d, how) {                         // eslint-disable-line no-global-assign
  const before = ids; idDoc = null;
  if (!(how && how.keep)) own.clear();             // another document
  else if (own.size) {                             // its words were corrected: an article in the same place is the same one
    const now = idsIn(d);
    if (now.length === before.length) before.forEach((id, n) => { if (own.has(id) && !now.includes(id) && !before.includes(now[n])) { own.set(now[n], own.get(id)); own.delete(id); } });
  }
  return pageShow.apply(this, arguments);
};

trReady = function () {                            // eslint-disable-line no-global-assign
  return !narrate() || !!(tr && tr.lang === narrate() && tr.privacy === privacy && tr.state !== "waiting");
};
whyNotReady = function () {                        // eslint-disable-line no-global-assign
  return tr && tr.state === "waiting" ? "Translating starts when the proofreading is done." : "Choose the language again, or switch back to English.";
};

const trWork = { busy: false, current: null, stalled: false, message: "" };      // current: { t, ks }
function wanted(keys, first, t = tr) {             // add to what is to be translated; `first` goes to the front
  if (!t) return;
  (first ? keys.slice().reverse() : keys).forEach((k) => {
    if (isReady(k, t) || (trWork.current && trWork.current.t === t && trWork.current.ks.includes(k))) return;
    t.tried.delete(k);
    const at = t.queue.indexOf(k);
    if (at >= 0) t.queue.splice(at, 1);
    if (first) t.queue.unshift(k); else t.queue.push(k);
  });
  told();
  pumpTranslation();
}
function halt(t) {                                 // stop translating into this language (nothing the reading needs)
  if (!t || t === heardT()) return;
  t.queue = [];
  if (trWork.current && trWork.current.t === t) {
    t.halt = true;
    if (t.job) post("/api/translate-cancel", { job: t.job }).catch(() => {});
  }
}
const waiters = [];                                // { k, lang, resolve, reject }
function settleWaiters() {
  for (let i = waiters.length - 1; i >= 0; i--) {
    const w = waiters[i], t = T(w.lang);
    if (!t) { waiters.splice(i, 1); w.reject(new Error("The text can no longer be read in " + nameOf(w.lang) + ".")); continue; }
    if (isReady(w.k, t)) { waiters.splice(i, 1); w.resolve(); }
    else if (t.tried.has(w.k) && !t.queue.includes(w.k) && !(trWork.current && trWork.current.t === t && trWork.current.ks.includes(w.k))) {
      waiters.splice(i, 1);
      w.reject(new Error("Part of " + keyName(w.k) + " could not be translated into " + nameOf(w.lang) + (t.error ? ": " + t.error : ".") + " Press Try again above the text."));
    }
  }
}
function whenReady(k, lang) {
  const t = T(lang);
  if (!t || isReady(k, t)) return Promise.resolve();
  return new Promise((resolve, reject) => { waiters.push({ k, lang, resolve, reject }); wanted([k], true, t); });
}
function nextWork() {                              // what the reading needs first, then what is shown, then the rest
  const h = heardT();
  if (h && h.queue.length) return h;
  if (tr && tr.queue.length) return tr;
  for (const t of books.values()) if (t.queue.length) return t;
  return null;
}

const TOGETHER = 450;                             // sentences translated in one go
let afterProof = null;
async function pumpTranslation() {
  if (proofreading) { clearTimeout(afterProof); afterProof = setTimeout(pumpTranslation, 1500); return; }     // the words may still change
  if (trWork.busy || (tr && tr.state === "waiting")) return;
  const mine = trToken;
  trWork.busy = true;
  try {
    for (let t = nextWork(); t && mine === trToken; t = nextWork()) {
      const k = t.queue.shift();
      if (isReady(k, t)) { t.tried.add(k); continue; }
      // 15 Dec 2026: the articles waiting next go along in the same go (up to about TOGETHER sentences), so "Translate
      // all" sends many requests at once instead of finishing one article before beginning the next
      const ks = [k], left = (key) => sentencesOf(key).filter((s) => !(t.store.get(s) || {}).ok);
      let ask = left(k);
      while (t.queue.length) {
        const more = left(t.queue[0]);
        if (ask.length + more.length > TOGETHER) break;
        ks.push(t.queue.shift()); ask = ask.concat(more);
      }
      trWork.current = { t, ks }; t.halt = false;
      ask = [...new Set(ask.concat(t.titlesDone || t !== tr ? [] : titleSentences().filter((s) => !(t.store.get(s) || {}).ok)))];
      const what = () => "Translating " + (ks.length > 1 ? ks.length + " " + word(ks.length) : keyName(k)) + " into " + nameOf(t.lang) + (t !== tr && t === heardT() ? ", for the reading under way" : "");
      keepAwake("translate"); told();
      statusBox(trWork.message = what() + "…");
      let error = "";
      try {
        const got = await translateList(ask, t.lang, t.privacy, (job, message, ready) => {
          if (mine !== trToken || t.halt) return false;
          t.job = job;
          if (ready && ready.length) {               // 22 Dec 2026: an article whose sentences are all in is shown and read at once
            const was = ks.filter((x) => isReady(x, t)).length;
            ready.forEach(([i, r]) => { if (ask[i] != null && !(t.store.get(ask[i]) || {}).ok) t.store.set(ask[i], r); });
            if (ks.filter((x) => isReady(x, t)).length > was) { paint(); settleWaiters(); told(); }
          }
          if (message) statusBox(trWork.message = what() + ": " + message.replace(/^Translating: /, ""));
          return true;
        });
        if (mine !== trToken) return;
        if (!got) { t.job = null; trWork.current = null; continue; }            // given up: the language was put aside
        got.forEach((r, i) => t.store.set(ask[i], r));
        if (t === tr) t.titlesDone = true;
      } catch (e) {
        error = e.message;
        if (document.hidden && /answer|reached|connection|time/i.test(error)) {     // held back by a locked phone: again later
          t.queue.unshift(...ks); trWork.stalled = true; trWork.current = null; t.job = null;
          return;
        }
      }
      if (mine !== trToken) return;
      t.job = null; t.error = error; ks.forEach((x) => t.tried.add(x)); trWork.current = null;
      paint();
      settleWaiters();
    }
  } finally {
    if (mine === trToken) { trWork.busy = false; trWork.current = null; trWork.message = ""; letSleep("translate"); statusBox(); settleWaiters(); told(); }
  }
}

function statusBox(working) {                      // the box above the text: what is in the new language, and what to do
  if (!doc) return;
  if (!working && trWork.busy && trWork.message) working = trWork.message;      // still at work: say so
  const h = heardT(), apart = hearing() && heard.lang !== narrate();
  const along = apart ? " The reading under way goes on in " + nameOf(heard.lang) + "; " + (narrate() ? nameOf(narrate()) : "English") + " is heard from the next time you press play." : "";
  const lost = allKeys().filter((k) => isOwn(k) && failedOf(k, shownT(k)));          // an article's own Translate that failed
  if (!tr) {
    if (working) return langBox(working, "", []);
    if (lost.length) {
      const t = shownT(lost[0]);
      return langBox((lost.length === 1 ? keyName(lost[0]).replace(/^./, (c) => c.toUpperCase()) : lost.length + " " + word(lost.length)) + " could not be translated into " + nameOf(t.lang)
        + (t.error ? ": " + t.error.replace(/\.?\s*$/, ".") : ". The sentences are marked below with the reason."), "fail", [["Try again", () => lost.forEach((k) => wanted([k], true, shownT(k))), true]]);
    }
    return langBox(along.trim(), along ? "done" : "", []);
  }
  const keys = followers(), done = keys.filter((k) => isReady(k)), failed = keys.filter((k) => failedOf(k));
  const buttons = [];
  if (failed.length) buttons.push(["Try again", () => wanted(failed, true), true]);
  if (several() && done.length < keys.length) {
    const t = tickedKeys().filter((k) => !isOwn(k) && !isReady(k));
    if (t.length) buttons.push(["Translate ticked (" + t.length + ")", () => wanted(t, false), !failed.length]);
    buttons.push(["Translate all", () => wanted(keys.filter((k) => !isReady(k)), false)]);
  }
  buttons.push(["Show English", toEnglish]);
  if (working) return langBox(working, "", (h && h !== tr ? [] : [["Cancel", toEnglish]]).concat(buttons.slice(0, -1)));
  let text, kind = "done";
  if (failed.length) {
    kind = "fail";
    text = (failed.length === 1 ? keyName(failed[0]).replace(/^./, (c) => c.toUpperCase()) : failed.length + " " + word(failed.length))
      + " could not be translated into " + langName() + (tr.error ? ": " + tr.error.replace(/\.?\s*$/, ".") : ". The sentences are marked below with the reason.");
  } else if (!several() || done.length === keys.length) {
    text = "Showing " + langName() + (apart ? "." : ", and it will be read in " + langName() + ". " + langNote());
  } else {
    text = (done.length ? done.length + " of " + keys.length + " " + word(keys.length) + " in " + langName() + ". " : langName() + " is chosen. ")
      + "Each " + word(1) + " is translated into " + langName() + " when you play it. To choose several now, tick them and press Translate ticked.";
  }
  langBox(text + along, kind, buttons);
}

// The document, its privacy choice or its text changed: everything starts again (translations already made are kept).
showLanguage = async function () {                 // eslint-disable-line no-global-assign
  for (const t of books.values()) if (t.job) post("/api/translate-cancel", { job: t.job }).catch(() => {});
  const mine = ++trToken, lang = narrate();
  audioCache.clear(); failedKeys.clear();
  books.clear(); trWork.busy = false; trWork.current = null; trWork.stalled = false; trWork.message = "";
  letSleep("translate");
  if (!doc || !lang || !privacy || privacy === "private") {
    tr = null; langBox(""); paint(); gate();
    if (doc && privacy && privacy !== "private") askOwn();
    waiters.splice(0).forEach((w) => w.reject(new Error("The text can no longer be read in " + nameOf(w.lang) + ".")));
    return;
  }
  tr = T(lang);
  if (proofreading) {
    tr.state = "waiting"; paint(); gate();
    return langBox("Waiting for the proofreading to finish, then translating into " + langName() + ".", "", [["Show English", toEnglish]]);
  }
  paint(); gate();
  if (mine !== trToken) return;
  askOwn();
  waiters.forEach((w) => { const t = T(w.lang); if (t) wanted([w.k], true, t); });       // the reading under way goes on
  if (!several()) wanted(allKeys(), false);       // one article: translated whole, as before
  else {
    const t = tickedKeys();
    if (t.length && t.length < allKeys().length) wanted(t, false);
    statusBox();
    say(langName() + " is chosen. Play an " + word(1) + " to translate it, or tick some and press Translate ticked.");
  }
};

// Choosing another language while something is being read no longer stops it: the reading goes on in its language
// (through pause and play), the screen shows the new one (the article being read is translated at once), and the new
// language is heard from the next time play is pressed on something.
$("narrate").onchange = () => {
  const going = hearing();
  own.clear();                                     // one choice for the whole page
  if (!going) stop();
  sampler.pause(); $("overview").classList.add("hidden"); overviewText = [];
  const lang = narrate();
  for (const t of books.values()) if (t.lang !== lang) halt(t);
  if (!doc || !lang || !privacy || privacy === "private") {
    tr = null; paint(); gate(); statusBox();
    if (!going) say("Showing the text as written. Pick what to read.");
    else if (heard.lang) say("Showing the text as written. The reading goes on in " + nameOf(heard.lang) + ".");
    return;
  }
  tr = T(lang);
  if (proofreading) {
    tr.state = "waiting"; paint(); gate();
    return langBox("Waiting for the proofreading to finish, then translating into " + langName() + ".", "", [["Show English", toEnglish]]);
  }
  tr.state = "done"; paint(); gate();
  if (!several()) wanted(allKeys(), false);
  else {
    const now = going ? artKey(flat[queue[qpos]]) : null;
    if (now != null && hearOf(now) !== lang) wanted([now], true);        // the article being read, on screen at once
    const t = tickedKeys();
    if (t.length && t.length < allKeys().length) wanted(t, false);
    statusBox();
  }
  if (going && heard.lang !== lang) say("Showing " + langName() + ". The reading goes on in " + nameOf(heard.lang) + "; press play on something to hear " + langName() + ".");
  else if (going) say("Showing and reading " + langName() + " again.");
  else if (several()) say(langName() + " is chosen. Play an " + word(1) + " to translate it, or tick some and press Translate ticked.");
};

// What is played is translated first (the first article to be read before anything else); the reading waits for it.
const pageStart = start;
start = function (list, at, headlines) {           // eslint-disable-line no-global-assign
  failedKeys.clear();
  if (list && list.length) {
    const from = at != null && list.indexOf(at) >= 0 ? list.indexOf(at) : 0;
    const k = artKey(flat[list[from]]), t = langOf(k) ? shownT(k) : null;
    if (t && t.state === "done" && !isReady(k, t)) wanted([k], true, t);      // the ones after it are asked for as the reading nears them
  }
  const out = pageStart(list, at, headlines);
  setTimeout(() => statusBox(), 0);
  return out;
};
const pageFetch = fetchAudio;
const redone = new Set();                          // parts whose translation was asked for a second time
function flowFetch(i) {
  const f = flat[i], lang = readLang(i), t = T(lang);
  if (!lang || !t || !f) return pageFetch(i);
  if (isReady(artKey(f), t)) {
    if (t === tr) return pageFetch(i);
    return pageFetch(i).catch((e) => {             // the engine no longer has an article's own translation: once more
      const once = idOf(artKey(f)) + lang;
      if (e.code !== "needs_translation" || redone.has(once)) throw e;
      redone.add(once); sentencesOf(artKey(f)).forEach((s) => t.store.delete(s));
      return flowFetch(i);
    });
  }
  const k = artKey(f);
  if (qpos >= 0 && queue[qpos] === i) { keepAwake("clip"); say("Translating " + keyName(k) + " into " + nameOf(lang) + " first…"); }
  return whenReady(k, lang).then(() => flowFetch(i));
}
fetchAudio = flowFetch;                            // eslint-disable-line no-global-assign
const pageFinish = finish;
finish = function () {                             // eslint-disable-line no-global-assign
  const was = hearing() && heard.lang !== narrate();
  const out = pageFinish.apply(this, arguments);
  if (was) statusBox();
  return out;
};
// Ticking while a language is chosen offers "Translate ticked".
document.addEventListener("change", (e) => {
  if (tr && narrate() && e.target && e.target.matches && e.target.matches(".para .box, #contentsList .cbox, #selectAll") && !trWork.busy) setTimeout(() => statusBox(), 0);
});
// The Now playing tray shows the words being heard: those of the reading's own language, which may not be the one shown.
const pageShown = shown;
shown = function (f) {                             // eslint-disable-line no-global-assign
  if (!hearing() || !f || hearOf(artKey(f)) === langOf(artKey(f))) return pageShown(f);
  const t = T(hearOf(artKey(f)));
  return f.raw.map((s) => { const c = clean(s), r = t ? t.store.get(c) : null; return r && r.ok ? r.text : c; }).join(" ").replace(/\s+/g, " ").trim();
};
// Every sentence as it should be seen now: each article in its own language, or the page's.
paint = function () {                              // eslint-disable-line no-global-assign
  if (!doc) return;
  const of = new Map();
  const recOf = (k) => { if (!of.has(k)) of.set(k, langOf(k) ? shownT(k) : null); return of.get(k); };
  flat.forEach((f) => {
    const t = recOf(artKey(f)), code = t ? LANGS[t.lang][1] : "", heldF = isHeld(f);
    f.els.forEach((e, k) => {
      e.classList.remove("untr"); e.removeAttribute("title"); e.removeAttribute("lang");
      e.parentElement.dir = code === "ur" && !heldF ? "rtl" : "ltr";
      const said = clean(f.raw[k]), r = t && (!heldF || heldShown(f, said)) ? t.store.get(said) : null;
      if (r && r.ok) { e.textContent = r.text; e.lang = code; repairChip(e, +e.dataset.pi, +e.dataset.si); return; }
      renderSentence(e, f.raw[k], +e.dataset.pi, +e.dataset.si);
      if (r && t.state === "done") { e.classList.add("untr"); e.appendChild(el("span", "untrchip", "Not translated: " + r.why)); }
      else if (t && t.state === "done" && heldF && GAP.test(f.raw[k])) {
        e.classList.add("untr"); e.appendChild(el("span", "untrchip", "Shown as printed: fill in the unclear spot first"));
      }
    });
  });
  const inLang = (t, s) => { const r = t ? t.store.get(clean(s)) : null; return r && r.ok ? r.text : s; };
  $("title").textContent = inLang(tr, doc.title); $("title").dir = "auto";
  [...$("contentsList").children].forEach((li, n) => {
    const a = (doc.articles || [])[n], b = li.querySelector("button.artgo") || li.querySelector("button");
    if (a && b && b.lastChild) { b.lastChild.textContent = " " + inLang(recOf(n), a.title); b.dir = "auto"; }
  });
  told();
};
// Changing a word is done in the printed wording.
const pageEdit = openEdit;
openEdit = function (pi, si) {                     // eslint-disable-line no-global-assign
  const p = doc.paras[pi], k = p && p.article != null ? p.article : "all";
  if (!narrate() && langOf(k)) return say("To change words, first set this article back to “As printed” (its Translate button). After saving, translate it again: only what you changed is sent.", true);
  return pageEdit(pi, si);
};
window.webHearing = () => (hearing() ? heard.lang : null);
})();
