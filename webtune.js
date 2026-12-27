/* Orator web, 27 Dec 2026: tunes of one genre take turns, and the listener can choose the tune of an article.
   The engine (score.py) says which tunes suit an article (cue.pool). Which of them is played is settled here, only when
   the article is about to be heard: the one heard longest ago. An article keeps its tune when it is opened again.
   A tune the listener chose always wins, also where the piece would have had no music. Kept on this phone only.
   Loaded last: it wraps the page's own music functions. */
(() => {
"use strict";
const KEY = "oratrr.tunes", KEEP = 300;
let mem = { art: {}, heard: {}, n: 0 };            // art: article -> {t: tune, mine: 1 if chosen by hand}; heard: tune -> when
try { const m = JSON.parse(localStorage.getItem(KEY)); if (m && m.art && m.heard) mem = m; } catch (e) {}
function save() {
  const all = Object.keys(mem.art);
  for (const k of all.slice(0, Math.max(0, all.length - KEEP))) delete mem.art[k];
  try { localStorage.setItem(KEY, JSON.stringify(mem)); } catch (e) {}
}
const titleOf = (unit) => { const a = unit && unit.article != null && doc.articles && doc.articles[unit.article]; return clean((a && a.title) || doc.title || "") || "This page"; };
const keyOf = (unit) => titleOf(unit).toLowerCase().slice(0, 90);
function note(k, t, mine) {
  if (!mem.art[k] || mem.art[k].t !== t) mem.heard[t] = ++mem.n;
  delete mem.art[k]; mem.art[k] = mine ? { t, mine: 1 } : { t };      // put last, so the oldest go first
  save();
}

// ------------------------------------------------------------------ which tune
function settle(unit) {
  const cue = unit && cueFor(unit);
  if (!cue || cue.settled) return;
  const k = keyOf(unit), was = mem.art[k], pool = (cue.pool || []).filter((t) => music.tracks[t]);
  if (was && was.mine && music.tracks[was.t]) {
    cue.own = { track: cue.track, music: cue.music };
    cue.track = was.t; cue.music = true;
  } else if (cue.music && pool.length) {
    const when = (t) => mem.heard[t] || 0;
    cue.track = was && pool.includes(was.t) ? was.t : pool.slice().sort((a, b) => when(a) - when(b) || (b === cue.track) - (a === cue.track))[0];
    note(k, cue.track);
  }
  cue.settled = true;
}
const before = musicBefore, after = musicAfter, load = loadCues, goOn = musicResume;
musicBefore = async function (unit) {              // eslint-disable-line no-global-assign
  if (music.on) { await loadCues(); settle(unit); }
  return before.apply(this, arguments);
};
musicAfter = function (unit) {                     // eslint-disable-line no-global-assign
  if (music.on) settle(unit);
  return after.apply(this, arguments);
};
loadCues = function (force) {                      // eslint-disable-line no-global-assign
  const p = load.apply(this, arguments);           // "force": a file is being made, and it reads the tunes straight from the cues
  return force ? p.then(() => { const seen = new Set(); flat.forEach((f) => { if (!seen.has(f.article)) { seen.add(f.article); settle(f); } }); }) : p;
};
let changed = false;                               // another tune was chosen while the reading was paused
musicResume = function () {                        // eslint-disable-line no-global-assign
  if (!changed) return goOn.apply(this, arguments);
  changed = false; music.track = null; play();
};
const here = () => (doc && flat.length ? flat[qpos >= 0 ? queue[qpos] : 0] : null);
function play() {                                  // the tune now settled for what is being read
  const unit = here(), cue = unit && music.on && cueFor(unit);
  if (!cue) return;
  if (cue.music) musicAfter(unit); else musicStop(true, 1.5);
}
function choose(id) {                              // id: a tune, or null for "let Orator choose"
  const unit = here(); if (!unit) return;
  const k = keyOf(unit), cue = cueFor(unit);
  if (id) note(k, id, true); else { delete mem.art[k]; save(); }
  if (cue) { if (cue.own) { cue.track = cue.own.track; cue.music = cue.own.music; delete cue.own; } cue.settled = false; }
  if (!music.on) $("musicToggle").click();
  loadCues().then(() => {
    settle(unit);
    if (playing) play(); else changed = qpos >= 0;
    paint(); if (typeof npUpdate === "function") npUpdate();
  });
}

// ------------------------------------------------------------------ hearing a tune before choosing it
const ear = new Audio(); ear.preload = "none";
let earing = null, paused = false;                 // the tune being tried; whether the reading was paused for it
function hush() { if (earing) { earing = null; ear.pause(); } paintList(); }
function hear(id) {
  if (earing === id) return hush();
  if (playing) { paused = true; pausePlayback("Paused while you try a tune."); }
  musicCut();
  earing = id; ear.src = trackUrl(id); ear.volume = 0.55;
  ear.play().catch(() => { if (earing === id) { hush(); say("This tune could not be loaded. Check the connection and try again.", true); } });
  paintList();
}
ear.onended = hush;
player.addEventListener("play", () => { if (earing && playing) hush(); });
function back() { hush(); if (paused) { paused = false; if (!playing && qpos >= 0) resumePlayback(); } }

// ------------------------------------------------------------------ the list
let LIB = null;
async function library() {
  if (!LIB) LIB = await fetch("py/music_manifest.json").then((r) => r.json());
  return LIB;
}
const nameOf = (id) => ((music.tracks[id] || (LIB && LIB.tracks.find((t) => t.id === id)) || {}).name) || "";
const tuneRow = el("button", "mtune"); tuneRow.type = "button";
tuneRow.innerHTML = "<span><b>Tune</b><i></i></span><em>Change</em>";
document.querySelector("#musicSheet .mvol").before(tuneRow);
const sheet = window.WEBBOOKS.sheetBox("tuneSheet", "Choose the tune"), menu = sheet.querySelector(".menu");
sheet.classList.add("tunesheet"); sheet.querySelector(".ghostcta").textContent = "Done";
const line = el("p", "docline"), list = el("div", "tunelist"); menu.append(line, list);
function state() {
  const unit = here(), cue = unit && cueFor(unit), was = unit && mem.art[keyOf(unit)];
  return { unit, cue, mine: was && was.mine ? was.t : null, now: cue && cue.settled && cue.music ? cue.track : null };
}
function paint() {
  const s = state();
  tuneRow.classList.toggle("hidden", !s.unit);
  tuneRow.querySelector("i").textContent = s.mine ? nameOf(s.mine) + ". Chosen by you for this article."
    : s.cue && !s.cue.music ? "None, because of the subject. You can still choose one."
    : s.now ? nameOf(s.now) + ". Chosen by Orator for this article." : "Chosen by Orator when the reading begins.";
  paintList();
}
const TICK = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
const PLAY = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13l10.5-6.5z"/></svg>', STOP = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7h10v10H7z"/></svg>';
function build() {
  const s = state(), first = s.cue && s.cue.track && (LIB.tracks.find((t) => t.id === (s.cue.own ? s.cue.own.track : s.cue.track)) || {}).genre;
  line.textContent = "For “" + titleOf(s.unit) + "”";
  list.innerHTML = "";
  const row = (id, name, about) => {
    const r = el("div", "tune"); r.dataset.id = id || "";
    if (id) { const h = el("button", "hear"); h.type = "button"; h.onclick = () => hear(id); h.dataset.name = name; r.appendChild(h); }
    const b = el("button", "take"); b.type = "button"; b.setAttribute("aria-pressed", "false");
    const t = el("span"); t.append(el("b", "", name), el("i", "", about)); b.appendChild(t); b.insertAdjacentHTML("beforeend", TICK);
    b.onclick = () => { choose(id); if (id) hush(); if (paused) back(); };
    r.appendChild(b); list.appendChild(r);
  };
  row(null, "Let Orator choose", "By subject. Tunes of the same kind take turns.");
  const order = LIB.genres.slice().sort((a, b) => (b[0] === first) - (a[0] === first));
  for (const [g, label] of order) {
    list.appendChild(el("div", "tunegenre", label));
    LIB.tracks.filter((t) => t.genre === g).forEach((t) => row(t.id, t.name, t.style.replace(/^[^:.]+: /, "").replace(/^./, (c) => c.toUpperCase())));
  }
  list.scrollTop = 0; paintList();
}
function paintList() {
  const s = doc && flat.length ? state() : {};
  list.querySelectorAll(".tune").forEach((r) => {
    const id = r.dataset.id || null, take = r.querySelector(".take"), h = r.querySelector(".hear");
    const mark = id ? s.mine === id : !s.mine;
    r.classList.toggle("on", mark); take.setAttribute("aria-pressed", String(mark));
    r.classList.toggle("now", !!id && !s.mine && s.now === id);
    if (h) { h.innerHTML = earing === id ? STOP : PLAY; h.classList.toggle("on", earing === id); h.setAttribute("aria-label", (earing === id ? "Stop " : "Hear ") + h.dataset.name); }
  });
}
tuneRow.onclick = () => library().then(() => { build(); sheetOpen("tuneSheet"); }).catch(() => { LIB = null; say("The list of tunes could not be opened. Try again.", true); });
new MutationObserver(() => { if (!sheet.classList.contains("open")) { if (earing || paused) back(); paint(); } }).observe(sheet, { attributes: true, attributeFilter: ["class"] });
window.webTunes = { paint, nameOf, mine: () => !!(doc && flat.length && state().mine) };
})();
