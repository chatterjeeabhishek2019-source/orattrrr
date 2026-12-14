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
const needed = () => !!(playing || busy() || waiting());
let quietSince = 0, refused = "";
function sync() {
  if (needed()) {
    quietSince = 0;
    if (anchor.paused) {
      anchor.play().then(() => { if (refused) note("keep-alive sound started after all"); refused = ""; note("keep-alive sound on"); })
        .catch((e) => { const why = (e && e.name) || "refused"; if (why !== refused) note("keep-alive sound refused: " + why); refused = why; });
    }
  } else if (!anchor.paused) {
    if (!quietSince) quietSince = Date.now();
    else if (Date.now() - quietSince > 4000) { anchor.pause(); quietSince = 0; note("keep-alive sound off (nothing to do)"); }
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
