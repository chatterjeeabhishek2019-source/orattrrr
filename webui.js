/* Orator web: what a phone needs that the Mac does not. Loaded after the Mac page's own script, so it can use its names. */
(() => {
"use strict";
const WEB = window.ORATTRRR_WEB;

// the reader's own look, at once, without waiting for the reading engine
Object.assign(S, WEB.savedSettings()); applyTheme(); applyTextSize(); applyContrast();

// ------------------------------------------------------------------ Cloud only: parts for later versions step aside
const LATER = ["overviewBtn", "saveAudio", "refine", "untidy"];        // Tidy split: Gemini sorts every photographed page
for (let i = MORE.length - 1; i >= 0; i--) if (LATER.includes(MORE[i][0])) MORE.splice(i, 1);
MORE_SW.length = 0;

// the held-back notice and the proofreading banner live with the privacy choice on the Mac, which the web app hides
$("langBox").before($("heldBox"), $("proofBanner"));

// ------------------------------------------------------------------ the key
WEB.openKey = () => {
  document.querySelectorAll(".scrim.open").forEach((s) => s.classList.remove("open"));
  npClose();
  if (!$("settings").open) $("openSettings").click();
  setTimeout(() => $("keySection").scrollIntoView({ block: "start", behavior: "smooth" }), 60);
};
WEB.onNeedKey = () => { WEB.openKey(); paintFoot(); };
$("webKey").onclick = WEB.openKey;
$("forgetKey").onclick = async () => {
  stop();
  try { await post("/api/key-forget", {}); audioCache.clear(); $("key").value = ""; await refreshState(); } catch (e) { $("keyState").textContent = e.message; }
  paintFoot();
};
$("saveKey").addEventListener("click", () => setTimeout(paintFoot, 900));
WEB.onKeys = () => { audioCache.clear(); paintFoot(); paintGem(); refreshState(); };      // a key was changed in another open page
$("siteOrigin").textContent = location.origin + "/*";
function paintFoot() { $("webKey").textContent = WEB.hasKey() ? "Your Google key is saved" : "Add your Google key"; }

// ------------------------------------------------------------------ the Gemini key (optional): the expressive narrator, photos, translation
async function paintGem() {
  try {
    const s = await (await fetch("/api/state")).json();
    $("gemState").textContent = s.hasGemini ? "A Gemini key is saved in this browser. Gemini narrates, sorts photos and translates." : "No Gemini key: the standard voice reads, and photographed pages are sorted by Orator's own rules.";
    $("forgetGem").disabled = !s.hasGemini;
    const ex = s.expressive || {}, rate = Date.now() < Date.UTC(2027, 0, 1) ? 0.81 : 1.62;       // Google's price for an hour of 3.8 Flash speech
    $("gem2State").textContent = !ex.key2 ? "No second key." : "A second key is saved in this browser." + (ex.why2 ? " It is not reading now: " + ex.why2 + "." : "")
      + " This month it has read about " + (ex.paidMinutes || 0) + " minutes here, roughly ₹" + Math.round((ex.paidMinutes || 0) / 60 * rate * 92.4 * 1.18).toLocaleString("en-IN") + " with tax.";
    $("forgetGem2").disabled = !ex.key2;
  } catch (e) {}
}
$("saveGem").onclick = async () => {
  const key = $("gemKey").value.trim();
  if (!key) return;
  try { await post("/api/gemini-key", { key }); $("gemKey").value = ""; } catch (e) { $("gemState").textContent = e.message; return; }
  paintGem(); if (typeof refreshState === "function") refreshState();
};
$("forgetGem").onclick = async () => {
  try { await post("/api/gemini-forget", {}); } catch (e) {}
  paintGem(); if (typeof refreshState === "function") refreshState();
};
$("saveGem2").onclick = async () => {
  const key = $("gemKey2").value.trim();
  if (!key) return;
  try { await post("/api/gemini-key2", { key }); $("gemKey2").value = ""; audioCache.clear(); } catch (e) { $("gem2State").textContent = e.message; return; }
  paintGem(); refreshState();
};
$("forgetGem2").onclick = async () => {
  try { await post("/api/gemini-forget2", {}); } catch (e) {}
  paintGem(); refreshState();
};
$("openSettings").addEventListener("click", () => setTimeout(paintGem, 300));
paintFoot();
WEB.onEngine = () => {
  if (WEB.engine === "failed") heroFail("The reading engine could not start. Check your connection and reload the page.");
  paintFoot();
};
if (WEB.testVoice) { $("testBar").classList.remove("hidden"); }

// ------------------------------------------------------------------ iPhone: sound may only start from a touch
// Every player is started once, silently, during the first touch; after that each may be started by the app itself,
// which the signature needs, because it begins after the voice has been fetched.
const QUIET = "data:audio/wav;base64,UklGRiYAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQIAAAAAAA==";
const woken = new Set();
function wake() {
  const all = [player, sampler, ...Object.values(SIG.els), ...music.el];
  for (const a of all) {
    if (woken.has(a) || !a.paused) continue;
    woken.add(a);
    const blank = !a.getAttribute("src");
    if (blank) a.src = QUIET;
    a.muted = true;
    const p = a.play();
    const done = () => { if (a.muted) { a.pause(); a.muted = false; try { a.currentTime = 0; } catch (e) {} } };
    if (p) p.then(done).catch(() => { woken.delete(a); a.muted = false; });
  }
}
["touchend", "pointerup", "keydown", "click"].forEach((t) => document.addEventListener(t, wake, { capture: true, passive: true }));

// ------------------------------------------------------------------ lock screen and headphone buttons; the screen stays on
let lock = null;
async function holdScreen(on) {
  try {
    if (on && !lock && navigator.wakeLock && !document.hidden) { lock = await navigator.wakeLock.request("screen"); lock.addEventListener("release", () => { lock = null; }); }
    else if (!on && lock) { const l = lock; lock = null; await l.release(); }
  } catch (e) {}
}
function mediaInfo() {
  if (!("mediaSession" in navigator) || !doc) return;
  const unit = qpos >= 0 ? flat[queue[qpos]] : null, art = unit && unit.article != null && doc.articles ? doc.articles[unit.article] : null;
  const title = clean(art ? art.title : doc.title) || "Orator";
  if (navigator.mediaSession.metadata && navigator.mediaSession.metadata.title === title) return;
  navigator.mediaSession.metadata = new MediaMetadata({ title, artist: "Orator", artwork: [{ src: "icons/icon-512.png", sizes: "512x512", type: "image/png" }] });
}
if ("mediaSession" in navigator) {
  const on = (a, fn) => { try { navigator.mediaSession.setActionHandler(a, fn); } catch (e) {} };
  on("play", () => { if (!playing) toggle(); });
  on("pause", () => { if (playing) pausePlayback("Paused."); });
  on("previoustrack", () => step(-1));
  on("nexttrack", () => step(1));
}
player.addEventListener("playing", mediaInfo);
new MutationObserver(() => {
  const speaking = body.classList.contains("speaking");
  holdScreen(speaking);
  if ("mediaSession" in navigator) navigator.mediaSession.playbackState = speaking ? "playing" : "paused";
}).observe(body, { attributes: true, attributeFilter: ["class"] });
document.addEventListener("visibilitychange", () => { if (!document.hidden && body.classList.contains("speaking")) holdScreen(true); });

// ------------------------------------------------------------------ installing, and working again without a connection
const installed = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
const apple = /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
let offer = null;
addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); offer = e; $("installBtn").classList.remove("hidden"); });
addEventListener("appinstalled", () => { $("installBtn").classList.add("hidden"); });
if (apple && !installed) $("installBtn").classList.remove("hidden");
$("installBtn").onclick = async () => {
  if (offer) { offer.prompt(); try { await offer.userChoice; } catch (e) {} offer = null; return; }
  $("installHelp").classList.toggle("hidden");
};
// The app opens from the copy kept on the phone, so a new version arrives in the background. It is looked for each time
// the app comes to the front (a phone may keep an installed app open for days), and once it has arrived the page
// moves to it: at once on the opening screen, or, while something is open or being read, when the listener chooses.
if ("serviceWorker" in navigator && !new URLSearchParams(location.search).has("nosw")) {
  const hadCopy = !!navigator.serviceWorker.controller;
  navigator.serviceWorker.register("sw.js").then((reg) => {
    document.addEventListener("visibilitychange", () => { if (!document.hidden) reg.update().catch(() => {}); });
  }).catch(() => {});
  let moved = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (!hadCopy || moved) return;                       // the very first install: this page is already the newest
    moved = true;
    if (!doc && !body.classList.contains("speaking")) { location.reload(); return; }
    const bar = document.createElement("div");
    bar.className = "updatebar"; bar.setAttribute("role", "status");
    bar.append("A new version of Orator is ready. ");
    const go = document.createElement("button"); go.type = "button"; go.textContent = "Reload";
    go.onclick = () => location.reload();
    bar.appendChild(go); body.appendChild(bar);
  });
}
fitHero();
})();
