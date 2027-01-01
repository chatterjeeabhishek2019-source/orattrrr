/* Orator web, 14 Dec 2026: two things the user asked for. Loaded last.

   1. Corrections one after another. When parts of a photographed page could not be read, the listener types what the
      print says, spot by spot. Before, after each one they had to scroll back to the top and press "Enter the
      corrections" again. Now saving a spot opens the next one at once ("2 of 5 left"), and "Skip" moves on without
      typing; a skipped spot stays held back. When none is left, the dialog closes and says so.

   2. Moving around the app while it reads. The page used to scroll to every sentence as it was read, pulling the
      listener back whenever they scrolled away. Now the sentence being read is still highlighted, but as soon as the
      listener scrolls, the page stops following; a "Back to the reading" button (pointing up or down) brings it back.
      Scrolling back to the sentence by hand, or starting a reading, makes the page follow again. */
(() => {
"use strict";

// ------------------------------------------------------------------ 2. following the reading only until you scroll away
let follow = true, settle = null;
const pill = el("button", "btn primary webback hidden", "");
pill.type = "button";
pill.setAttribute("aria-label", "Back to the sentence being read");
document.body.appendChild(pill);
const css = document.createElement("style");
css.textContent = ".webback{position:fixed;left:50%;transform:translateX(-50%);z-index:60;box-shadow:0 6px 24px rgba(0,0,0,.25);white-space:nowrap}" +
  ".webback.hidden{display:none}";
document.head.appendChild(css);

const lit = () => document.querySelector("#doc .s.now");
function place() {                                 // just above the player at the foot of the screen
  const picks = $("pickBar"), dock = picks && !picks.classList.contains("hidden") ? picks : $("dock"), h = dock && !dock.classList.contains("hidden") ? dock.getBoundingClientRect() : null;
  pill.style.bottom = (h && h.height ? innerHeight - h.top + 12 : 24) + "px";
}
function paint() {
  const e = lit(), show = !follow && !!e && (playing || qpos >= 0);
  pill.classList.toggle("hidden", !show);
  if (!show) return;
  place();
  const r = e.getBoundingClientRect();
  pill.textContent = (r.top < 0 ? "↑ " : r.top > innerHeight ? "↓ " : "") + "Back to the reading";
}
function goBack() {
  follow = true; paint();
  const e = lit(); if (e) e.scrollIntoView({ behavior: "smooth", block: "center" });
}
pill.onclick = goBack;
window.webFollow = (e) => {                        // the page asks to show the sentence being read (litSentence)
  if (!follow) { paint(); return; }
  e.scrollIntoView({ behavior: "smooth", block: "center" });
};
window.webLeave = () => { if (playing || qpos >= 0) { follow = false; paint(); } };      // going to another article by the list (webhome.js)
// the listener moving the page: a finger, the mouse wheel, the scroll keys, or the scroll bar
function moved(e) {
  if (!(playing || qpos >= 0)) return;
  const t = e.target;
  if (t && t.closest && t.closest("dialog, .scrim, #np, #dock, #srcView, .webback, .pickbar")) return;   // sheets, the tray, the player
  if (follow) { follow = false; paint(); }
  clearTimeout(settle);
  settle = setTimeout(caughtUp, 700);
}
function caughtUp() {                              // scrolled back to the sentence by hand: follow again
  const e = lit(); if (!e || follow) return;
  const r = e.getBoundingClientRect(), dock = $("dock"), foot = dock ? dock.getBoundingClientRect().top : innerHeight;
  if (r.top > innerHeight * 0.15 && r.bottom < foot - 20) { follow = true; paint(); }
}
addEventListener("wheel", moved, { passive: true });
addEventListener("touchmove", moved, { passive: true });
addEventListener("keydown", (e) => { if (["PageUp", "PageDown", "Home", "End", "ArrowUp", "ArrowDown"].includes(e.key) && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) moved(e); });
addEventListener("mousedown", (e) => { if (e.target === document.documentElement && e.clientX >= document.documentElement.clientWidth) moved(e); });
addEventListener("scroll", () => { if (!follow) { paint(); clearTimeout(settle); settle = setTimeout(caughtUp, 700); } }, { passive: true });
addEventListener("resize", paint);
setInterval(paint, 1500);                          // the reading moves on, or ends
const pageStart = start;
start = function () {                              // eslint-disable-line no-global-assign
  follow = true; paint();                          // a new reading: the page follows it again
  return pageStart.apply(this, arguments);
};

// ------------------------------------------------------------------ 1. corrections one after another
const dlg = $("gapDialog");
const count = el("p", "note", ""); count.id = "gapCount";
$("gapLabel").before(count);
const skip = el("button", "btn", "Skip this one"); skip.type = "button"; skip.id = "gapSkip";
$("gapSave").after(skip);
let skipped = new Set(), movingUntil = 0;                 // a close while moving on to the next spot is not the end
const idOf = (c) => { const s = c.closest("[data-pi]"); return s ? s.dataset.pi + ":" + s.dataset.si + ":" + c.dataset.k : ""; };
const chips = () => [...document.querySelectorAll("#doc .gapchip")];
const left = () => chips().filter((c) => !skipped.has(idOf(c)));
function paintCount() {
  const n = left().length;
  count.textContent = n > 1 ? "Corrections: this one and " + (n - 1) + " more" + (skipped.size ? " (" + skipped.size + " skipped)" : "") + "."
    : n === 1 ? "The last correction" + (skipped.size ? " (" + skipped.size + " skipped)" : "") + "." : "";
}
function openNext(after) {                          // the next spot after `after` (pi, si) in reading order, else the first one left
  const list = left();
  if (!list.length) {
    if (dlg.open) dlg.close();
    const stillHeld = Object.keys(held).length;
    say(skipped.size ? "Done. " + skipped.size + " spot" + (skipped.size === 1 ? " was" : "s were") + " skipped and stay" + (skipped.size === 1 ? "s" : "") + " held back."
      : "All the corrections are in." + (stillHeld ? "" : " Nothing is held back now."));
    skipped = new Set();
    return;
  }
  const pos = (c) => { const s = c.closest("[data-pi]"); return [+s.dataset.pi, +s.dataset.si, +c.dataset.k]; };
  const later = (a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2];
  const next = (after && list.find((c) => later(pos(c), after) > 0)) || list[0];
  movingUntil = Date.now() + 1500;
  if (dlg.open) dlg.close();
  next.scrollIntoView({ block: "center" });
  next.click();                                    // opens the dialog on it (openGap)
  paintCount();
}
function saveAndGoOn() {
  const was = gapNow ? [gapNow.pi, gapNow.si, gapNow.k - 1] : null;   // its own chip is gone once saved: the one after it
  const before = chips().length;
  movingUntil = Date.now() + 1500;
  saveGap();
  if (dlg.open || chips().length === before) { movingUntil = 0; return; }   // nothing typed yet: stay on it
  setTimeout(() => openNext(was), 0);
}
$("gapSave").onclick = saveAndGoOn;
$("gapValue").onkeydown = (e) => { if (e.key === "Enter") saveAndGoOn(); };
skip.onclick = () => {
  if (!gapNow) return;
  const c = chips().find((x) => { const s = x.closest("[data-pi]"); return +s.dataset.pi === gapNow.pi && +s.dataset.si === gapNow.si && +x.dataset.k === gapNow.k; });
  if (c) skipped.add(idOf(c));
  openNext([gapNow.pi, gapNow.si, gapNow.k]);
};
dlg.addEventListener("close", () => { if (Date.now() > movingUntil) skipped = new Set(); });
// the dialog opened by a chip or by "Enter the corrections": show how many there are
const pageOpenGap = openGap;
openGap = function () {                            // eslint-disable-line no-global-assign
  const out = pageOpenGap.apply(this, arguments);
  paintCount();
  return out;
};
})();
