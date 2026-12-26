/* Orator web, 9 Dec 2026: a calmer Now playing tray, and a music sheet with a volume slider.
   Loaded after webbooks.js, so it can rearrange what that file added. The page's own controls (the Music switch and
   the music volume slider in the computer's player bar) stay the single source of truth: this sheet works them. */
(() => {
"use strict";

// ------------------------------------------------------------------ the tray: three tidy rows
// Before: five buttons round the play button (save sitting where a skip should be) and six or seven options squeezed
// under it. Now: the top bar holds the occasional things (save the audio, see the photo, more); the transport is
// symmetrical round the play button (again, previous, PLAY, next, bookmark); five options sit underneath.
const bar = document.querySelector("#np .npbar"), more = $("npMore");
const right = el("div", "npright");
more.before(right);
["npPage", "npSave"].forEach((id) => { const b = $(id); if (b) right.appendChild(b); });
right.appendChild(more);
const save = $("npSave");
if (save) { save.className = "tbtn sq"; save.title = "Save the audio"; save.setAttribute("aria-label", "Save the audio"); }
const page = $("npPage");
if (page) { page.title = "See the photo"; page.setAttribute("aria-label", "See the photographed page"); }
$("npAgain").after($("npPrev"));                   // again, previous, PLAY, next, bookmark
$("npPrev").title = "Previous sentence"; $("npNext").title = "Next sentence";

// ------------------------------------------------------------------ the music sheet
// The Music option opens a sheet rather than flicking the music on and off unseen: a switch, a large volume slider,
// and which music was chosen for the piece.
const NAMES = {
  light_acoustic: "Light acoustic", modern_minimal: "Modern minimal", cafe_jazz: "Café jazz", intimate_piano: "Piano and cello",
  indian_folk: "Indian folk", upbeat_bright: "Bright and upbeat", tense_pulse: "Tense pulse", hopeful_strings: "Hopeful strings",
  dreamy_ambient: "Dreamy ambient", business_pulse: "Business", economy_markets: "Economy and markets",
  politics_newsroom: "Politics", world_affairs: "World affairs", sports_drive: "Sport: match day",
  sports_glory: "Sport: the big moment", tech_future: "Technology", bollywood_buzz: "Entertainment",
};
const nameOf = (id) => NAMES[id] || String(id || "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

const sc = el("div", "scrim"); sc.id = "musicSheet";
sc.innerHTML =
  '<div class="bsheet" role="dialog" aria-modal="true" aria-label="Music"><div class="grab"></div>' +
  '<div class="kick cap">Music</div>' +
  '<label class="mrow"><span><b>Background music</b><i id="msWhy"></i></span>' +
  '<input type="checkbox" class="mswitch" id="msOn" role="switch"></label>' +
  '<div class="mvol"><div class="mvhead"><b>Music volume</b><span id="msPct"></span></div>' +
  '<div class="mvline"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M4.5 9.5h3l4-3.5v12l-4-3.5h-3z"/></svg>' +
  '<input type="range" id="msVol" min="0" max="2" step="0.05" aria-label="Music volume">' +
  '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M4.5 9.5h3l4-3.5v12l-4-3.5h-3zM15 9a4 4 0 0 1 0 6M17.5 6.5a7.5 7.5 0 0 1 0 11"/></svg></div>' +
  '<p class="soft mvnote" id="msNote"></p></div>' +
  '<button class="ghostcta" type="button" data-close-sheet>Done</button></div>';
sc.addEventListener("click", (e) => { if (e.target === sc || e.target.hasAttribute("data-close-sheet")) sheetClose("musicSheet"); });
document.body.appendChild(sc);

const on = $("msOn"), vol = $("msVol"), pct = $("msPct"), why = $("msWhy");
function paintSheet() {
  on.checked = music.on;
  const s = Number($("musicVol").value);           // 0 silent, 1 the usual level, 2 four times as loud (reader.html, gainAt)
  vol.value = s; pct.textContent = s <= 0 ? "Silent" : Math.abs(s - 1) < 0.03 ? "Usual level" : Math.round(s * 50) + "%";
  vol.setAttribute("aria-valuetext", pct.textContent);
  vol.style.setProperty("--p", s * 50 + "%");
  const cue = doc && music.cues && cueFor(flat[qpos >= 0 ? queue[qpos] : 0] || {}), heard = !music.el[0].paused && music.level > 0;
  $("msNote").textContent = !music.on ? "" : heard ? "You hear the change as you move it. The music always stays under the voice."
    : cue && !cue.music ? "This piece has no music, because of its subject. The level is kept for the next one."
    : playing ? "The music is resting at this point of the piece. It comes back at this level." : "Nothing is playing now. You will hear this level when the reading goes on.";
  sc.querySelector(".mvol").classList.toggle("dim", !music.on);
  why.textContent = !music.on ? "Off. Music is chosen for each piece, and left out for grave subjects."
    : music.track ? "Playing: " + nameOf(music.track) + ". Chosen for this piece."
    : "On. Chosen for each piece, and left out for grave subjects.";
}
on.onchange = () => {
  if ($("musicToggle").checked !== on.checked) $("musicToggle").click();
  setTimeout(() => { paintSheet(); if (typeof npUpdate === "function") npUpdate(); }, 60);
};
vol.oninput = () => {
  $("musicVol").value = vol.value;
  $("musicVol").dispatchEvent(new Event("input"));
  paintSheet();
};
$("musicVol").addEventListener("input", () => { if (sc.classList.contains("open")) paintSheet(); });
$("npMusic").onclick = () => { paintSheet(); sheetOpen("musicSheet"); };
$("npMusic").title = "Music: on or off, and its volume";
$("musicVol").title = "Music volume";
})();
