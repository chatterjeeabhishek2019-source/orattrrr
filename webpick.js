/* Orator web, 16 Dec 2026: choosing articles with a thumb, and translating them one at a time. Loaded after webease.js.

   1. Choosing. The list "On this page" was a sideways strip of cards on a phone, with an 18-pixel tick box in each, and
      the button that reads the ticked ones was further down. Now it is a list: touching a title picks it, and the circle
      shows its place (1, 2, 3) in the order the listener touched them, which is the order they are read in. While
      something is picked, a bar above the player says how much it is and reads it. A round play button on each row reads
      just that one, as touching the title used to.
      The tick boxes in the text stay what decides (one paragraph can still be left out); `order` only says who is first.

   2. Translating one article: a button at the head of each article, and in the bar for what is picked. The others stay as
      printed (the listener's choice, 16 Dec 2026). webflow.js keeps which article is in which language (window.webTr). */
(() => {
"use strict";
const B = window.WEBBOOKS, TR = window.webTr, LAST = "orattrrr.trLang";
const unit = (n) => (doc && doc.book ? (n === 1 ? "chapter" : "chapters") : n === 1 ? "article" : "articles");
const short = (chars) => minutes(chars).replace("under a minute", "1 min");
const arts = () => (doc && doc.articles) || [];
const SVG = { play: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13l11-6.5z"/></svg>' };

// ------------------------------------------------------------------ the order of picking
let order = [], barOff = false;                    // barOff: what is picked is being read; the bar is out of the way
function counts() {                                // article -> [ticked paragraphs, all its paragraphs]
  const c = new Map();
  boxes().forEach((b) => { const a = doc.paras[+b.dataset.para].article; if (a == null) return; const r = c.get(a) || [0, 0]; r[1]++; if (b.checked) r[0]++; c.set(a, r); });
  return c;
}
function syncOrder() {
  const c = doc ? counts() : new Map();
  order = order.filter((n) => c.has(n) && c.get(n)[0] > 0);
  c.forEach((r, n) => { if (r[0] > 0 && !order.includes(n)) order.push(n); });
  return c;
}
window.webPickOrder = (idx) => {                   // units to read: article by article, in the order they were picked
  if (order.length < 2) return idx;
  const at = (i) => (flat[i].article == null ? -1 : order.indexOf(flat[i].article));
  return idx.map((i) => [at(i), i]).sort((a, b) => a[0] - b[0] || a[1] - b[1]).map((x) => x[1]);
};
const pageTick = tickChanged;
tickChanged = function () {                        // eslint-disable-line no-global-assign
  const out = pageTick.apply(this, arguments);
  barOff = false; paintPicks();
  return out;
};
$("selectAll").addEventListener("change", () => { order = []; paintPicks(); });           // everything: in the page's order
const picked = () => { const t = new Set(boxes().filter((b) => b.checked).map((b) => +b.dataset.para)); return window.webPickOrder(flat.map((f, i) => (t.has(f.para) ? i : -1)).filter((i) => i >= 0)); };
$("readTicked").onclick = () => { if (!privacy) webCloud(); barOff = true; start(picked()); paintPicks(); };
function clearPicks() { boxes().forEach((b) => { b.checked = false; b.indeterminate = false; }); order = []; document.querySelectorAll("#contentsList .cbox").forEach((c) => { c.checked = false; c.indeterminate = false; }); tickChanged(); }

// ------------------------------------------------------------------ the list
const SHORT = 8;                                   // a longer list (a book's chapters) shows this many, and a button for the rest
let opened = false;
const moreRows = el("button", "btn pickmore hidden"); moreRows.type = "button";
moreRows.onclick = () => { opened = true; paintFold(); };
$("contentsList").after(moreRows);
function paintFold() {
  const rows = [...$("contentsList").children], long = rows.length > SHORT + 2 && !opened;
  rows.forEach((li, n) => li.classList.toggle("hidden", long && n >= SHORT));
  moreRows.classList.toggle("hidden", !long);
  moreRows.textContent = "Show all " + rows.length + " " + unit(2);
}
function dress() {                                 // each row: a circle, the title, what it is, and play
  const many = arts().length > 1;
  $("contents").classList.toggle("picks", many);
  if (!many) return paintFold();
  const len = new Map(); flat.forEach((f) => len.set(f.article, (len.get(f.article) || 0) + f.text.length));
  [...$("contentsList").children].forEach((li, n) => {
    if (li.querySelector(".pickc")) return;
    const title = [...li.children].find((x) => x.tagName === "BUTTON"), box = li.querySelector(".cbox");
    if (!title || !box) return;
    const name = clean(arts()[n].title);
    title.classList.add("artgo"); title.title = "Pick this " + unit(1);
    const flip = () => { box.checked = !box.checked; box.onchange(); };
    title.onclick = flip;
    box.tabIndex = -1; box.setAttribute("aria-hidden", "true");
    const c = el("button", "pickc"); c.type = "button"; c.appendChild(el("span")); c.onclick = flip; c.setAttribute("aria-label", "Pick " + name);
    const go = el("button", "pickgo"); go.type = "button"; go.innerHTML = SVG.play; go.title = "Read this " + unit(1) + " now"; go.setAttribute("aria-label", "Read now: " + name);
    go.onclick = () => { if (!privacy) webCloud(); readArticle(n); };
    const foot = el("div", "pickfoot");
    foot.appendChild(el("span", "pickmeta", short(len.get(n) || 0))); foot.appendChild(el("span", "picklang"));
    const ctl = li.querySelector(".plctl"); if (ctl) foot.appendChild(ctl);
    li.prepend(c); title.after(foot); foot.after(go);
  });
  paintFold();
}
function paintPicks() {
  const c = syncOrder(), whole = [...c.values()].filter((r) => r[0]).every((r) => r[0] === r[1]);
  document.querySelectorAll("#contentsList .pickc").forEach((x, n) => {
    const at = order.indexOf(n), r = c.get(n) || [0, 0];
    x.classList.toggle("on", at >= 0); x.classList.toggle("part", at >= 0 && r[0] < r[1]);
    x.setAttribute("aria-pressed", at >= 0); x.firstChild.textContent = at >= 0 ? at + 1 : "";
    x.parentElement.classList.toggle("picked", at >= 0);
  });
  const ticked = doc ? boxes().filter((b) => b.checked) : [], show = ticked.length > 0 && !barOff;
  bar.classList.toggle("hidden", !show); document.body.classList.toggle("picking", show);
  if (!show) return;
  const set = new Set(ticked.map((b) => +b.dataset.para)), chars = flat.reduce((n, f) => n + (set.has(f.para) ? f.text.length : 0), 0);
  const n = order.length;
  bar.querySelector(".pn").textContent = n && whole ? n + " " + unit(n) : ticked.length + " paragraph" + (ticked.length === 1 ? "" : "s");
  bar.querySelector(".pm").textContent = short(chars);
  bar.querySelector(".pt").classList.toggle("hidden", !n && arts().length > 0);
  const px = bar.querySelector(".px"); if (px) px.classList.toggle("hidden", !n || !whole || !!doc.book || n >= arts().length);        // whole articles only, and never all of them
}

// the articles picked, for the bar's Delete (webcut.js): every one with something ticked
window.webPick = { whole: () => { syncOrder(); return order.slice(); } };

// ------------------------------------------------------------------ the bar above the player
const bar = el("div", "pickbar hidden"); bar.id = "pickBar"; bar.setAttribute("role", "region"); bar.setAttribute("aria-label", "What you picked");
bar.innerHTML = '<button type="button" class="pclr" aria-label="Clear what is picked" title="Clear">×</button><span class="pw"><b class="pn"></b><small class="pm"></small></span>' +
  '<button type="button" class="pt">Translate</button><button type="button" class="pgo">' + SVG.play + "<span>Listen</span></button>";
document.body.appendChild(bar);
bar.querySelector(".pclr").onclick = clearPicks;
bar.querySelector(".pgo").onclick = () => $("readTicked").click();
bar.querySelector(".pt").onclick = () => askLang(order.length ? order.slice() : ["all"]);

// ------------------------------------------------------------------ into which language
const sheet = B.sheetBox("trSheet", "Translate");
function askLang(keys) {
  const menu = sheet.querySelector(".menu"); menu.innerHTML = "";
  const all = keys[0] === "all", now = [...new Set(keys.map((k) => (all ? narrate() : TR.langOf(k))))];
  menu.appendChild(el("p", "soft savewhat", all ? "The whole text" : keys.length === 1 ? "“" + clean(arts()[keys[0]].title) + "”" : "The " + keys.length + " " + unit(keys.length) + " you picked"));
  let last = ""; try { last = localStorage.getItem(LAST) || ""; } catch (e) {}
  const list = Object.keys(LANGS).sort((a, b) => (b === last) - (a === last));
  const add = (label, lang, note) => {
    const b = el("button"); b.type = "button"; b.append(label);
    const on = now.length === 1 && now[0] === lang; if (on || note) b.appendChild(el("small", "", on ? "Shown now" : note));
    b.onclick = () => { sheetClose("trSheet"); choose(keys, lang); };
    menu.appendChild(b);
  };
  if (now.some(Boolean)) add("As printed", "", "no translation");
  list.forEach((l) => add(TR.name(l), l, l === last ? "last used" : ""));
  menu.appendChild(el("p", "soft savenote", all ? "It is shown and read in that language." : arts().length > keys.length ? "The other " + unit(2) + " stay as they are. Each is read in the language it is shown in." : "It is shown and read in that language."));
  sheetOpen("trSheet");
}
function choose(keys, lang) {
  if (lang) try { localStorage.setItem(LAST, lang); } catch (e) {}
  if (!privacy) webCloud();
  if (keys[0] === "all") { $("narrate").value = lang; $("narrate").onchange(); return; }
  const hearing = TR.keyNow();
  keys.forEach((k) => TR.setOwn(k, lang));
  const what = keys.length === 1 ? "this " + unit(1) : "these " + keys.length + " " + unit(keys.length);
  if (hearing != null && keys.includes(hearing)) say((lang ? "Showing " + TR.name(lang) : "Showing it as printed") + ". The reading under way keeps its language; press play on the " + unit(1) + " to hear the new one.");
  else say(lang ? "Translating " + what + " into " + TR.name(lang) + (proofreading ? ", after the proofreading." : "…") : "Showing " + what + " as printed.");
}
// a text without articles has no article heads: one button for the whole of it
const whole = el("button", "btn hidden", "Translate"); whole.type = "button"; whole.id = "trWhole"; whole.onclick = () => askLang(["all"]);
$("overviewBtn").after(whole);

// ------------------------------------------------------------------ the button at the head of each article
function heads() {
  document.querySelectorAll("#doc .arthead").forEach((h) => {
    if (h.querySelector(".trbtn")) return;
    let p = h.nextElementSibling; while (p && !p.classList.contains("para")) p = p.nextElementSibling;
    const b = p && p.querySelector(".box"), n = b ? doc.paras[+b.dataset.para].article : null;
    if (n == null) return;
    const t = el("button", "btn trbtn"); t.type = "button"; t.dataset.art = n; t.append(el("span", "spin"), el("span", "tx"));
    t.onclick = () => { const s = TR.state(n); if (s.state === "failed") return TR.setOwn(n, s.lang); askLang([n]); };
    h.appendChild(t);
  });
}
window.webArtPaint = () => {
  if (!doc) return;
  const st = new Map(), of = (n) => { if (!st.has(n)) st.set(n, TR.state(n)); return st.get(n); };
  document.querySelectorAll("#doc .trbtn").forEach((b) => {
    const s = of(+b.dataset.art), name = s.lang ? TR.name(s.lang) : "";
    b.classList.toggle("busy", s.state === "working");
    b.querySelector(".tx").textContent = !s.lang ? "Translate" : s.state === "working" ? "Into " + name + "…" : s.state === "ready" ? name + " ✓" : s.state === "failed" ? "Try " + name + " again" : name + " when played";
    b.title = !s.lang ? "Show and read this " + unit(1) + " in another language" : s.state === "failed" ? "Not translated: " + s.why : "Change the language of this " + unit(1);
  });
  [...$("contentsList").children].forEach((li, n) => {
    const x = li.querySelector(".picklang"); if (!x) return;
    const s = of(n); x.textContent = !s.lang ? "" : TR.name(s.lang) + (s.state === "working" ? "…" : s.state === "failed" ? ": failed" : "");
  });
};

// ------------------------------------------------------------------ a document opened, or drawn again
const pageShow = show;
show = function (d, how) {                         // eslint-disable-line no-global-assign
  // drawn again (a correction, an article moved or added): what was picked stays picked
  const keep = how && how.keep && doc && order.length ? TR.ids() : null, c = keep ? counts() : null;
  const was = keep ? order.filter((n) => c.get(n)[0] === c.get(n)[1]).map((n) => keep[n]) : [], off = barOff;
  order = []; if (!(how && how.keep)) opened = false;
  const out = pageShow.apply(this, arguments);
  if (!doc) return out;
  try {
    dress(); heads(); whole.classList.toggle("hidden", arts().length > 0);
    if (was.length) {
      const ids = TR.ids();
      was.forEach((id) => { const n = ids.indexOf(id); if (n >= 0) { order.push(n); boxes().forEach((b) => { if (doc.paras[+b.dataset.para].article === n) b.checked = true; }); } });
      document.querySelectorAll("#contentsList .cbox").forEach((x) => { x.checked = order.includes(+x.dataset.art); });
      tickChanged(); barOff = off;
    }
    paintPicks(); window.webArtPaint();
  } catch (e) { console.error(e); }
  return out;
};
const pageReset = resetToStart;
resetToStart = function () { barOff = true; paintPicks(); return pageReset.apply(this, arguments); };      // eslint-disable-line no-global-assign
$("home").onclick = resetToStart;
})();
