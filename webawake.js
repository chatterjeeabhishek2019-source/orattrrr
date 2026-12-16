/* Orattrrr web, 14 Dec 2026: keeping the app working with an Android phone locked or another app in front.
   Loaded last. The user (Android, the installed app) found the reading went silent a little while after locking the
   phone, and that opening, translating and proofreading did not move on until they came back.

   Why the earlier fixes (9 and 13 Dec) were not enough: Chrome on Android treats a page as playing only while it plays
   a sound of at least 5 seconds (shorter sounds count as clicks and beeps: no media notification, no hold on the
   phone). The reading's one player keeps changing what it plays: a paragraph, a pause of a fraction of a second, the
   2-second keep-awake hum, a short heading. Each time it plays something short, Android may stop counting the app as
   playing and freeze it, and then nothing more is made. While a document opens, or is translated or proofread, nothing
   plays at all, so it was frozen at once.

   Now a second, separate player plays a 20-second sound too low to hear (the same 40 Hz hum, about -56 dB), looped,
   the whole time a reading is under way or the engine is working. To the phone, the app is playing all along. It stops
   as soon as nothing is read and nothing is being made.

   It also keeps a short record of what happened while the app was out of sight (More, "Background report"), so if a
   phone still stops it, the record says where. */
(() => {
"use strict";
const WEB = window.ORATTRRR_WEB || {};

// ------------------------------------------------------------------ the background report
const LOGKEY = "orattrrr.bglog";
let lines = [];
try { lines = JSON.parse(localStorage.getItem(LOGKEY) || "[]"); } catch (e) { lines = []; }
let saveTimer = null;
function note(what) {
  const d = new Date();
  lines.push(d.toTimeString().slice(0, 8) + (document.hidden ? " [away] " : " ") + what);
  if (lines.length > 400) lines = lines.slice(-400);
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => { try { localStorage.setItem(LOGKEY, JSON.stringify(lines)); } catch (e) {} }, 300);
}
note("app opened" + (document.wasDiscarded ? " (Android had closed it while it was away)" : "") +
     " · " + (matchMedia("(display-mode: standalone)").matches ? "installed" : "browser tab") + " · " + [(navigator.userAgent.match(/Android [\d.]+/) || ["not Android"])[0], (navigator.userAgent.match(/Chrome\/\d+/) || [""])[0]].join(" "));
document.addEventListener("visibilitychange", () => { note(document.hidden ? "left the app or locked the phone" : "came back"); sync(); });
document.addEventListener("freeze", () => { note("FROZEN by the phone"); try { localStorage.setItem(LOGKEY, JSON.stringify(lines)); } catch (e) {} });
document.addEventListener("resume", () => note("woken up again"));
window.addEventListener("pagehide", () => { try { localStorage.setItem(LOGKEY, JSON.stringify(lines)); } catch (e) {} });

// ------------------------------------------------------------------ the long quiet sound
function humWav(ms) {
  const rate = 8000, frames = Math.round(rate * ms / 1000), buf = new ArrayBuffer(44 + frames * 2), v = new DataView(buf);
  const w = (o, t) => { for (let i = 0; i < t.length; i++) v.setUint8(o + i, t.charCodeAt(i)); };
  w(0, "RIFF"); v.setUint32(4, 36 + frames * 2, true); w(8, "WAVE"); w(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true);
  v.setUint16(22, 1, true); v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  w(36, "data"); v.setUint32(40, frames * 2, true);
  for (let i = 0; i < frames; i++) v.setInt16(44 + i * 2, Math.round(52 * Math.sin(2 * Math.PI * 40 * i / rate)), true);
  return URL.createObjectURL(new Blob([buf], { type: "audio/wav" }));
}
const anchor = new Audio(humWav(20000));          // 20 s = 800 whole cycles of 40 Hz, so the loop has no click
anchor.loop = true; anchor.preload = "auto"; anchor.id = "webAnchor";
window.webAnchor = anchor;

const busy = () => (typeof WEB.busy === "function" ? WEB.busy() : 0);
const waiting = () => (typeof window.webWaits === "function" ? window.webWaits() : 0);
// 16 Dec 2026: another app's sound comes first. When YouTube (or a call) takes the sound, Android pauses everything here
// by itself. The app did not notice: it still thought it was reading, and this quiet sound was started again every
// second, which took the sound straight back from the other app. Now a pause nobody here asked for means "another app is
// playing": the reading is paused, and nothing here makes a sound again until play is pressed, or until the listener is
// back and gives the app something new to do.
let yielded = false, holdUntil = 0;                // holdUntil: a moment to find out who paused it, before any restart
window.webYielded = () => yielded;
const needed = () => !yielded && !!(playing || busy() || waiting());
let quietSince = 0, refused = "";
function quietNow() { if (!anchor.paused) anchorPause(); quietSince = 0; }
function giveWay(why) {
  if (yielded) return;
  yielded = true; note("another app took the sound (" + why + "): everything here is silent");
  quietNow();
  if (playing) pausePlayback("Paused, because another app or a call is using the sound. Press play to go on.");
}
// our own pauses and plays are marked, so the ones that come from the phone stand out
const rawPause = player.pause.bind(player), rawPlay = player.play.bind(player);
const rawAnchorPause = anchor.pause.bind(anchor);
let ourPause = 0, ourPlay = 0, ourAnchorPause = 0;        // when; an event can be lost when the next clip is loaded, so each counts for a moment only
const fresh = (t) => Date.now() - t < 1500;
player.pause = function () { if (!player.paused) ourPause = Date.now(); return rawPause(); };
player.play = function () { if (player.paused) ourPlay = Date.now(); if (playing) yielded = false; return rawPlay(); };
function anchorPause() { ourAnchorPause = Date.now(); rawAnchorPause(); }
player.addEventListener("pause", () => {
  const ours = fresh(ourPause); ourPause = 0;
  if (ours || player.ended || !playing) return;    // asked for here, or a clip that came to its end
  const src = player.src;
  holdUntil = Date.now() + 1500;
  setTimeout(() => { if (playing && player.paused && !player.ended && player.src === src && !player.error) giveWay("reading"); }, 250);
});
anchor.addEventListener("pause", () => {
  const ours = fresh(ourAnchorPause); ourAnchorPause = 0;
  if (ours) return;
  holdUntil = Date.now() + 1500;
  setTimeout(() => { if (anchor.paused && !(playing && !player.paused)) giveWay("keep-alive sound"); }, 600);
});
// After a call, Android starts again what it had paused: then the reading simply goes on.
player.addEventListener("play", () => {
  const ours = fresh(ourPlay); ourPlay = 0;
  if (ours || playing || qpos < 0) return;
  note("the phone gave the sound back"); yielded = false; pausedAt = 0;
  if (window.webOnHum && window.webOnHum()) { playCurrent(); return; }
  playing = true; setIcon("pause"); musicResume(); say("Reading.");
});
// back in the app and giving it something new to do (a tap, then work begins): it may keep the phone awake again
let tappedAt = 0;
document.addEventListener("pointerdown", () => { tappedAt = Date.now(); }, { capture: true, passive: true });

// ------------------------------------------------------------------ pausing is silent at once; a long pause steps back
let pausedAt = 0;
const pagePause = pausePlayback;
pausePlayback = function () {                      // eslint-disable-line no-global-assign
  const was = playing, out = pagePause.apply(this, arguments);
  if (was) pausedAt = Date.now();
  if (window.webNoRetry) window.webNoRetry();
  if (window.webWoke) window.webWoke();            // waiting for the next part: its quiet sound stops too
  // a fade is made of small timed steps, and a page out of sight gets one step a second: the music went on for 15 seconds
  if (document.hidden || yielded) music.el.forEach((a) => { if (!a.paused) { clearInterval(a._t); a.pause(); } });
  if (!busy() && !waiting()) quietNow();
  return out;
};
const STEP1 = 3 * 60000, STEP2 = 15 * 60000;       // away this long: from the start of the sentence, or one sentence earlier
function stepBack(n) {                             // true when it has started the reading itself
  let pos = qpos, k;
  const same = (p) => p >= 0 && flat[queue[p]].article === flat[queue[qpos]].article;
  if (interlude) {                                 // paused in the quiet between two paragraphs: the next one has not begun
    if (!n || !same(qpos - 1)) return false;
    pos = qpos - 1; k = flat[queue[pos]].els.length - 1;
  } else {
    if (playerUnit !== queue[qpos] || !player.duration || !isFinite(player.duration) || player.ended) return false;
    k = sentNow() - n;
    if (k < 0 && same(pos - 1)) { pos--; k = flat[queue[pos]].els.length - 1; }
    k = Math.max(0, k);
  }
  const f = flat[queue[pos]], at = sentStarts(f)[k];
  if (pos === qpos) { player.currentTime = Math.max(0.01, at * player.duration); litSentence(k); return false; }
  qpos = pos; pendingFrac = at; sigAllowed = false; playCurrent();
  return true;
}
const pageResume = resumePlayback;
resumePlayback = function () {                     // eslint-disable-line no-global-assign
  const away = pausedAt ? Date.now() - pausedAt : 0;
  pausedAt = 0; yielded = false;
  if (qpos >= 0 && window.webOnHum && window.webOnHum()) return playCurrent();     // paused while it was still being made
  if (qpos >= 0 && away >= STEP1 && stepBack(away >= STEP2 ? 1 : 0)) return undefined;
  return pageResume.apply(this, arguments);
};
player.addEventListener("seeking", () => { if (!playing) pausedAt = 0; });         // a place was chosen while paused: stay there
const pageSeek = seekSentence;
seekSentence = function () { pausedAt = 0; return pageSeek.apply(this, arguments); };      // eslint-disable-line no-global-assign
window.webPausedFor = (ms) => { pausedAt = Date.now() - ms; };                     // for tests

function sync() {
  if (yielded && !document.hidden && busy() && Date.now() - tappedAt < 4000) yielded = false;
  if (needed()) {
    quietSince = 0;
    if (Date.now() < holdUntil) return;
    if (anchor.paused) {
      anchor.play().then(() => { if (refused) note("keep-alive sound started after all"); refused = ""; note("keep-alive sound on"); })
        .catch((e) => { const why = (e && e.name) || "refused"; if (why !== refused) note("keep-alive sound refused: " + why); refused = why; });
    }
  } else if (!anchor.paused) {
    if (!quietSince) quietSince = Date.now();
    else if (Date.now() - quietSince > 4000) { quietNow(); note("keep-alive sound off (nothing to do)"); }
  }
}
setInterval(sync, 1000);
WEB.onBusy = sync;
// a tap always counts as the listener's permission to play, so the sound is started from one when it can be
["pointerdown", "keydown"].forEach((t) => document.addEventListener(t, () => setTimeout(sync, 0), { capture: true, passive: true }));

// ------------------------------------------------------------------ what the reading's player does while away
const kind = () => (player.src === anchor.src ? "hum" : player.loop ? "hum" : player.duration && player.duration < 1.6 ? "pause" : "voice");
["play", "ended", "pause", "stalled", "waiting", "error"].forEach((t) => player.addEventListener(t, () => {
  if (t === "play" || t === "pause") sync();
  if (!document.hidden && t !== "error" && t !== "stalled") return;
  if (t === "ended" && kind() === "pause") return;          // too many to be useful
  note("player " + t + " (" + kind() + (player.duration ? ", " + player.duration.toFixed(1) + " s" : "") + ")" +
       (t === "error" && player.error ? " code " + player.error.code : ""));
}));
anchor.addEventListener("pause", () => { if (document.hidden && needed()) note("keep-alive sound was stopped by the phone"); });

const pageFetch = window.fetch;
window.fetch = function (input, init) {
  const url = typeof input === "string" ? input : "";
  const watched = /^\/api\/(read|load|load-pages|scan-page|proofread|sense|translate)(\?|$)/.test(url);
  if (!watched || !document.hidden) return pageFetch.apply(this, arguments);
  const t0 = Date.now(), name = url.slice(5).split("?")[0];
  note(name + ": asked");
  return pageFetch.apply(this, arguments).then((r) => { note(name + ": answered " + r.status + " after " + ((Date.now() - t0) / 1000).toFixed(1) + " s"); return r; },
    (e) => { note(name + ": failed (" + ((e && e.message) || e) + ")"); throw e; });
};

// ------------------------------------------------------------------ More: "Background report"
const sc = el("div", "scrim"); sc.id = "bgSheet";
sc.innerHTML =
  '<div class="bsheet" role="dialog" aria-modal="true" aria-label="Background report"><div class="grab"></div>' +
  '<div class="kick cap">Background report</div>' +
  '<p class="soft">What the app did while the phone was locked or another app was in front. If the reading stops, ' +
  'send this to whoever is helping you. It holds no words from what you read.</p>' +
  '<textarea id="bgText" readonly rows="12" style="width:100%;font:12px/1.4 ui-monospace,monospace;background:transparent;color:inherit;border:1px solid currentColor;opacity:.85;padding:8px"></textarea>' +
  '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">' +
  '<button class="btn primary" type="button" id="bgShare">Share</button><button class="btn" type="button" id="bgCopy">Copy</button>' +
  '<button class="btn" type="button" id="bgClear">Clear</button></div>' +
  '<button class="ghostcta" type="button" data-close-sheet>Done</button></div>';
sc.addEventListener("click", (e) => { if (e.target === sc || e.target.hasAttribute("data-close-sheet")) sheetClose("bgSheet"); });
document.body.appendChild(sc);
const report = () => "Orattrrr background report\n" + lines.join("\n");
function openReport() { $("bgText").value = report(); sheetOpen("bgSheet"); }
$("bgShare").onclick = () => {
  if (navigator.share) navigator.share({ title: "Orattrrr background report", text: report() }).catch(() => {});
  else $("bgCopy").click();
};
$("bgCopy").onclick = () => { navigator.clipboard.writeText(report()).then(() => { $("bgCopy").textContent = "Copied"; }, () => { $("bgText").select(); }); };
$("bgClear").onclick = () => { lines = []; note("report cleared"); $("bgText").value = report(); };

const moreOpen = openMore;
openMore = function () {                           // eslint-disable-line no-global-assign
  moreOpen.apply(this, arguments);
  const b = el("button"); b.type = "button"; b.append("Background report"); b.appendChild(el("small", "", "if the reading stops when the phone is locked"));
  b.onclick = () => { sheetClose("moreSheet"); openReport(); };
  $("moreList").appendChild(b);
};
$("moreBtn").onclick = openMore;
})();
