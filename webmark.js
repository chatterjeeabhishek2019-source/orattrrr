/* Orator web, 17 Dec 2026: marking the articles on a photographed page before they are read (the user's proposal).
   Loaded last.

   One photo, opened from the front page or added to an open one, is shown first, with outlines suggested from Google's
   reading of it. The listener corrects them: drag a corner, drag across the page to add one, add a second part to an
   article that bends round something, or say that a box goes with a story. Each article is then read on its own,
   inside its boundary only (marks.py); the first can be heard while the others are still being read. "Read the whole
   page" skips all this and reads the page as before.

   26 Dec 2026: several photos sent together are marked too, one after another on the same screen (the user expected it).
   Each photo has its small picture at the top; an article can go on from one on an earlier photo; the articles are
   then read in the order of the photos. A photo that repeats print already seen on an earlier one (a whole page and its
   close-ups, or overlapping shots) starts without outlines for that print, and "Read as one page" hands all the photos
   to the older way, which joins them by their words. */
(() => {
"use strict";
const WEB = window.ORATTRRR_WEB, B = window.WEBBOOKS;
const PHOTO = /\.(png|jpe?g|tiff?|heic|heif|webp)$/i;
const isPhoto = (f) => !!f && PHOTO.test(f.name || "");
const HUES = ["#c8321f", "#1f5fc8", "#1c7a3e", "#8a2fb0", "#b35a00", "#00747c", "#b01f6b"];
const ZOOM = matchMedia("(pointer: coarse)").matches ? "Two fingers zoom in." : "Press + to zoom in.";
const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");

// ------------------------------------------------------------------ the screen
const dlg = document.createElement("dialog");
dlg.id = "markDialog"; dlg.setAttribute("aria-label", "Mark the articles");
dlg.innerHTML = `<div class="mk">
  <header><div><span class="cap kick" id="mkKick">Before reading</span><h3>Mark the articles</h3></div>
    <div class="mkzoom"><button type="button" id="mkOut" aria-label="Zoom out">−</button><button type="button" id="mkIn" aria-label="Zoom in">+</button><button type="button" id="mkFit" aria-label="Show the whole page">Fit</button></div>
    <button class="tbtn sq" type="button" id="mkClose" aria-label="Close without reading"><svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></header>
  <div class="mkphotos" id="mkPhotos" role="group" aria-label="Photos"></div>
  <div class="mkstage" id="mkStage"><div class="mkpage" id="mkPage"><img id="mkImg" alt="Your photo of the page" draggable="false"><div id="mkBoxes"></div></div><p id="mkWarn" role="alert"></p><p id="mkWait" role="status"></p></div>
  <div class="mksame" id="mkSame"></div>
  <div class="mksel"><p id="mkHelp" role="status"></p><div id="mkSel"></div></div>
  <footer><div class="mkrow"><button class="btn" type="button" id="mkUndo">Undo</button><button class="btn" type="button" id="mkClear">Clear all</button><button class="btn" type="button" id="mkWhole">Read the whole page</button></div>
    <button class="btn primary" type="button" id="mkGo" autofocus>Read</button></footer></div>`;
document.body.appendChild(dlg);

let P = null;                                      // all the photos: { list: [item], k: the one shown, done }
let S = null;                                      // what is being marked on the photo shown: { page, arts: [{ title, side, parts }], sel, part, adding, history, done }
const V = { s: 1, x: 0, y: 0, fit: 1, w: 1, h: 1 };          // the photo's place on the screen
const stage = $("mkStage"), pageEl = $("mkPage"), boxes = $("mkBoxes"), img = $("mkImg");
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const copy = (o) => JSON.parse(JSON.stringify(o));
const hue = (n) => HUES[n % HUES.length];

function apply() {
  const st = stage.getBoundingClientRect(), w = V.w * V.s, h = V.h * V.s;
  V.x = w <= st.width ? (st.width - w) / 2 : clamp(V.x, st.width - w - 30, 30);
  V.y = h <= st.height ? (st.height - h) / 2 : clamp(V.y, st.height - h - 30, 30);
  pageEl.style.transform = "translate(" + V.x + "px," + V.y + "px)";
  pageEl.style.width = w + "px"; pageEl.style.height = h + "px";
}
function fit() { const st = stage.getBoundingClientRect(); V.fit = Math.min(st.width / V.w, st.height / V.h) * 0.98; V.s = V.fit; apply(); }
function zoom(k, cx, cy) {
  const st = stage.getBoundingClientRect(), s = clamp(V.s * k, V.fit, V.fit * 8);
  cx = cx == null ? st.width / 2 : cx; cy = cy == null ? st.height / 2 : cy;
  V.x = cx - (cx - V.x) * s / V.s; V.y = cy - (cy - V.y) * s / V.s; V.s = s; apply();
}
$("mkIn").onclick = () => zoom(1.5); $("mkOut").onclick = () => zoom(1 / 1.5); $("mkFit").onclick = fit;
addEventListener("resize", () => { if (dlg.open && S) fit(); });

// ------------------------------------------------------------------ what the boxes hold
const inBox = (b, l) => { const w = Math.min(b.x + b.w, l[0] + l[2]) - Math.max(b.x, l[0]), h = Math.min(b.y + b.h, l[1] + l[3]) - Math.max(b.y, l[1]); return w > 0 && h > 0 && w * h >= 0.5 * l[2] * l[3]; };
const linesIn = (a) => S.page.lines.filter((l) => a.parts.some((p) => inBox(p, l)));
function nameOf(a) {                               // its headline: as suggested, or the largest print near the top of its first part
  const ls = S.page.lines.filter((l) => inBox(a.parts[0], l) && l[4].replace(/[^\p{L}]/gu, "").length > 2);
  if (!ls.length) return "";
  const usual = ls.map((l) => l[3]).sort((p, q) => p - q)[ls.length >> 1], big = ls.filter((l) => l[3] > 1.5 * usual).sort((p, q) => p[1] - q[1] || p[0] - q[0]);
  const t = (big.length ? big.slice(0, 3) : ls.slice(0, 1)).map((l) => l[4]).join(" ");
  return t.length > 46 ? t.slice(0, 44) + "…" : t;
}
const label = (n) => (n + 1) + (S.arts[n].name ? " · " + S.arts[n].name : "");
// A finger is not a ruler: an edge close to the print it takes in is laid just outside that print.
function snap(b) {
  const ls = S.page.lines.filter((l) => inBox(b, l)); if (!ls.length) return b;
  const x0 = Math.min(...ls.map((l) => l[0])) - 0.005, y0 = Math.min(...ls.map((l) => l[1])) - 0.003, x1 = Math.max(...ls.map((l) => l[0] + l[2])) + 0.005, y1 = Math.max(...ls.map((l) => l[1] + l[3])) + 0.003;
  const near = (a, to) => (Math.abs(a - to) < 0.025 ? clamp(to, 0, 1) : a);
  const l = near(b.x, x0), t = near(b.y, y0), r = near(b.x + b.w, x1), m = near(b.y + b.h, y1);
  return { x: l, y: t, w: r - l, h: m - t };
}
function remember() { S.history.push(copy({ arts: S.arts, sel: S.sel, part: S.part })); if (S.history.length > 40) S.history.shift(); }

// ------------------------------------------------------------------ drawing it
function paint() {
  boxes.innerHTML = ""; $("mkWarn").textContent = "";
  S.arts.forEach((a, n) => {
    a.name = nameOf(a) || a.title || ""; if (a.name.length > 46) a.name = a.name.slice(0, 44) + "…";
    a.parts.forEach((p, k) => {
      const b = el("div", "mkbox" + (S.sel === n ? " on" : "") + (S.sel === n && S.part === k ? " cur" : "") + (a.side ? " side" : "") + (p.y < 0.03 ? " inside" : ""));
      b.style.cssText = "left:" + p.x * 100 + "%;top:" + p.y * 100 + "%;width:" + p.w * 100 + "%;height:" + p.h * 100 + "%;--hue:" + hue(n);
      b.tabIndex = 0; b.setAttribute("role", "button"); b.dataset.n = n; b.dataset.k = k;
      b.setAttribute("aria-pressed", String(S.sel === n && S.part === k));
      b.setAttribute("aria-label", (a.side ? "Side box " : "Article ") + label(n) + (a.parts.length > 1 ? ", part " + (k + 1) + " of " + a.parts.length : "") + ". Arrow keys move it, Shift and arrow keys resize it, Delete removes it.");
      b.appendChild(el("b", "", (n + 1) + (a.parts.length > 1 ? "abcdefghijkl"[k] : "")));
      if (S.sel === n && S.part === k) for (const h of ["nw", "n", "ne", "e", "se", "s", "sw", "w"]) { const d = el("i", "h " + h); d.dataset.h = h; b.appendChild(d); }
      boxes.appendChild(b);
    });
  });
  const sel = $("mkSel"); sel.innerHTML = "";
  const a = S.arts[S.sel];
  if (a) {
    const head = el("div", "mkname"), dot = el("b", "", String(S.sel + 1)); dot.style.background = hue(S.sel); head.appendChild(dot); sel.appendChild(head);
    const row = el("div", "mkrow"), add = el("button", "btn" + (S.adding ? " on" : ""), S.adding ? "Now drag across the page" : "Add another part"), del = el("button", "btn", a.parts.length > 1 ? "Remove this part" : "Remove");
    add.type = del.type = "button"; add.title = "For an article that bends round something, or goes on elsewhere on the page";
    add.onclick = () => { S.adding = !S.adding; paint(); };
    del.onclick = removeSel; row.append(add, del);
    const stories = S.arts.map((x, i) => i).filter((i) => i !== S.sel && !S.arts[i].side), before = others(a);
    const hosts = S.arts.some((x) => x.side && x.side === a.id) ? [] : stories;          // a story with side boxes of its own is not one itself
    if (hosts.length || before.length) {
      const lab = el("label", "mkside"), pick = document.createElement("select");
      pick.id = "mkSide"; pick.setAttribute("aria-label", "What this box is");
      pick.add(new Option("An article of its own", ""));
      before.forEach((b) => pick.add(new Option("Goes on from photo " + (b.k + 1) + ": " + (b.a.name || "article " + (b.n + 1)), "on:" + b.a.id)));
      hosts.forEach((i) => pick.add(new Option("A side box of " + label(i), S.arts[i].id)));
      pick.value = a.on ? "on:" + a.on : a.side || ""; if (pick.selectedIndex < 0) pick.value = "";
      pick.onchange = () => { remember(); const v = pick.value; a.told = true; a.on = v.startsWith("on:") ? v.slice(3) : null; a.side = v && !a.on ? v : null; paint(); };
      lab.appendChild(pick); head.appendChild(lab);
    } else head.appendChild(el("span", "", a.name || "No headline in this box"));
    sel.appendChild(row);
  }
  const n = S.arts.length;
  $("mkHelp").textContent = a ? "" : n ? "Each box is one article, and only what is inside a box is read. Tap a box to change it, drag its corners, or drag across the page to add one. " + ZOOM
      : "Drag across an article to draw a box round it. " + ZOOM;
  $("mkUndo").disabled = !S.history.length; $("mkClear").disabled = !n;
  foot();
}
// ------------------------------------------------------------------ several photos: the small pictures, and what the main button does
const many = () => !!P && P.list.length > 1;
const everyArt = () => (P ? P.list.flatMap((it, k) => (it.S ? it.S.arts.map((a, n) => ({ k, n, a })) : [])) : []);
const beginning = (a) => (a.on && !a.side ? everyArt().find((x) => x.a.id === a.on && !x.a.side) : null);      // the article a goes on from, if it is still marked
function others(a) {                               // the stories on the other photos that a could go on from: those before it first
  const after = (x) => { for (let i = 0; i < 50 && x; i++) { if (x === a) return true; const b = beginning(x); x = b && b.a; } return false; };
  const list = everyArt().filter((x) => x.k !== P.k && !x.a.side && (!x.a.on || x.a.id === a.on) && !after(x.a));
  return list.filter((x) => x.k < P.k).concat(list.filter((x) => x.k > P.k));
}
// 26 Dec 2026 (d): stories that go on from one photo to another are found and joined (webjoin.js). What the listener has
// said about a box stands.
function relink() {
  const list = P.list.flatMap((it, k) => {
    if (!it.S) return [];
    const was = S; S = it.S;
    try { return it.S.arts.filter((a) => !a.side).map((a) => ({ k, id: a.id, a, s: window.webJoin.signs(a.title || nameOf(a), linesIn(a)) })); } finally { S = was; }
  });
  list.forEach((x) => { if (x.a.auto && !x.a.told) { x.a.on = null; x.a.auto = false; } });
  const by = new Map(list.map((x) => [x.id, x.a]));
  window.webJoin.links(list).forEach((l) => { const a = by.get(l.to); if (!a.told && !a.on) { a.on = l.from; a.auto = true; } });
}
const listed = (t) => (t.length < 2 ? t.join("") : t.slice(0, -1).join(", ") + " and " + t[t.length - 1]);
const settled = (it) => it.seen || !!it.error;
const nextPhoto = () => { const after = P.list.findIndex((it, k) => k > P.k && !settled(it)); return after >= 0 ? after : P.list.findIndex((it) => !settled(it)); };
function foot() {
  const go = $("mkGo"), all = everyArt().filter((x) => !beginning(x.a)).length, nx = many() ? nextPhoto() : -1;
  if (nx === P.k) { go.disabled = true; go.textContent = "Looking at photo " + (nx + 1) + "…"; }      // the last one, still on its way
  else if (nx >= 0) { go.disabled = false; go.textContent = "Next: photo " + (nx + 1) + " of " + P.list.length; }
  else {
    go.disabled = !all;
    go.textContent = !all ? "Mark an article first" : "Read " + (all === 1 ? "this article" : many() ? "all " + all + " articles" : "these " + all + " articles");
  }
  $("mkWhole").textContent = many() ? "Skip outlines" : "Read the whole page";
  $("mkWhole").title = many() ? "Read every photo whole, without outlines" : "";
  $("mkKick").textContent = many() ? "Photo " + (P.k + 1) + " of " + P.list.length : "Before reading";
  const bar = $("mkPhotos"); bar.classList.toggle("hidden", !many());
  if (many()) P.list.forEach((it, k) => {
    let b = bar.children[k];
    if (!b) { b = el("button", "mkthumb"); b.type = "button"; b.append(document.createElement("i"), el("b")); b.onclick = () => display(k); bar.appendChild(b); }
    const n = it.S ? it.S.arts.length : 0;
    b.className = "mkthumb" + (k === P.k ? " on" : "") + (it.error ? " bad" : "") + (it.S ? "" : " wait");
    if (it.url && !b.dataset.url) { b.dataset.url = it.url; b.firstChild.style.backgroundImage = "url(" + it.url + ")"; }
    b.lastChild.textContent = it.seen && k !== P.k ? "✓" : String(k + 1);
    if (k === P.k) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
    b.setAttribute("aria-label", "Photo " + (k + 1) + (it.error ? ", could not be read" : !it.S ? ", still being looked at" : ", " + plural(n, "article") + " marked") + (it.seen ? ", seen" : ""));
  });
  const it = P.list[P.k], same = $("mkSame"); same.innerHTML = "";
  if (it.repeats && !it.told) {
    same.append(el("span", "", "This photo repeats print from photo " + (it.repeats.k + 1) + ", so " + (it.repeats.left.length === 1 ? "one article is" : it.repeats.left.length + " articles are") + " not outlined twice."));
    const one = el("button", "btn", "Read as one page"), put = el("button", "btn", "Outline here too");
    one.type = put.type = "button"; one.title = "For a whole page and its close-ups, or overlapping photos: they are joined by their words";
    one.onclick = () => finish("whole");
    put.onclick = () => { remember(); S.arts.push(...it.repeats.left); it.told = true; paint(); };
    const row = el("div", "mkrow"); row.append(one, put); same.appendChild(row);
  }
  const joined = it.S ? it.S.arts.map((a, n) => ({ a, n, b: beginning(a) })).filter((x) => x.b && x.a.auto) : [];
  if (joined.length) {
    const one = joined.length === 1, from = [...new Set(joined.map((x) => x.b.k + 1))].sort((p, q) => p - q);
    same.append(el("span", "", (one ? "Box " : "Boxes ") + listed(joined.map((x) => String(x.n + 1))) + (one ? " goes" : " go") + " on from photo" + (from.length > 1 ? "s " : " ") + listed(from.map(String))
      + (one ? ", so the two are read as one article." : ", so each is joined to its beginning there.")));
    const no = el("button", "btn", one ? "Keep it apart" : "Keep them apart"); no.type = "button";
    no.onclick = () => { remember(); joined.forEach((x) => { x.a.on = null; x.a.auto = false; x.a.told = true; }); paint(); };
    same.append(no);
  }
  same.classList.toggle("hidden", !same.childNodes.length);
}
function removeSel() {
  const a = S.arts[S.sel]; if (!a) return;
  remember(); S.adding = false;
  if (a.parts.length > 1) { a.parts.splice(S.part, 1); S.part = Math.min(S.part, a.parts.length - 1); }
  else { S.arts.splice(S.sel, 1); S.arts.forEach((x) => { if (x.side === a.id) x.side = null; }); S.sel = -1; }
  paint();
}
$("mkUndo").onclick = () => { const h = S.history.pop(); if (h) { Object.assign(S, h, { adding: false }); paint(); } };
$("mkClear").onclick = () => { remember(); S.arts = []; S.sel = -1; S.adding = false; paint(); };
let ids = 0;

// ------------------------------------------------------------------ fingers, the mouse and the keyboard
const at = (e) => { const r = pageEl.getBoundingClientRect(); return { x: clamp((e.clientX - r.left) / r.width, 0, 1), y: clamp((e.clientY - r.top) / r.height, 0, 1) }; };
const pts = new Map(); let g = null;               // the gesture under way
function handleAt(e) {                             // the edge or corner of the chosen box under the finger
  const p = S.arts[S.sel] && S.arts[S.sel].parts[S.part]; if (!p) return "";
  const r = pageEl.getBoundingClientRect(), x0 = r.left + p.x * r.width, x1 = x0 + p.w * r.width, y0 = r.top + p.y * r.height, y1 = y0 + p.h * r.height;
  const reach = e.pointerType === "mouse" ? 10 : 22, rx = Math.min(reach, Math.max(8, (x1 - x0) / 3)), ry = Math.min(reach, Math.max(8, (y1 - y0) / 3));
  const x = e.clientX, y = e.clientY;
  if (x < x0 - reach || x > x1 + reach || y < y0 - reach || y > y1 + reach) return "";
  return (y < y0 + ry ? "n" : y > y1 - ry ? "s" : "") + (x < x0 + rx ? "w" : x > x1 - rx ? "e" : "");
}
function hit(q) {                                  // the smallest box under a point, so one drawn inside another can be chosen
  let best = null;
  S.arts.forEach((a, n) => a.parts.forEach((p, k) => { if (q.x >= p.x && q.x <= p.x + p.w && q.y >= p.y && q.y <= p.y + p.h && (!best || p.w * p.h < best.size)) best = { n, k, size: p.w * p.h }; }));
  return best;
}
stage.addEventListener("pointerdown", (e) => {
  if (!S || (e.pointerType === "mouse" && e.button !== 0)) return;
  e.preventDefault();
  try { stage.setPointerCapture(e.pointerId); } catch (err) {}
  pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
  if (pts.size === 2) {                            // a second finger: zoom and move the page; what the first began is undone
    if (g && g.before) { S.arts = g.before; Object.assign(S, g.was); S.history.pop(); paint(); }
    const [p, q] = [...pts.values()];
    g = { kind: "pinch", d: Math.hypot(p.x - q.x, p.y - q.y), cx: (p.x + q.x) / 2, cy: (p.y + q.y) / 2 };
    return;
  }
  if (pts.size > 2) return;
  const q = at(e), h = S.adding ? "" : handleAt(e), p = S.arts[S.sel] && S.arts[S.sel].parts[S.part];
  const inside = p && q.x >= p.x && q.x <= p.x + p.w && q.y >= p.y && q.y <= p.y + p.h;
  g = { kind: h ? "size" : inside && !S.adding ? "move" : "draw", h, q, sx: e.clientX, sy: e.clientY, from: p ? copy(p) : null, moved: false, before: null };
});
stage.addEventListener("pointermove", (e) => {
  if (!S || !pts.has(e.pointerId)) return;
  pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
  if (!g) return;
  if (g.kind === "pinch") {
    if (pts.size < 2) return;
    const [p, q] = [...pts.values()], d = Math.hypot(p.x - q.x, p.y - q.y), cx = (p.x + q.x) / 2, cy = (p.y + q.y) / 2, st = stage.getBoundingClientRect();
    V.x += cx - g.cx; V.y += cy - g.cy; zoom(d / (g.d || d), cx - st.left, cy - st.top); Object.assign(g, { d, cx, cy }); return;
  }
  if (!g.moved) {
    if (Math.hypot(e.clientX - g.sx, e.clientY - g.sy) < (e.pointerType === "mouse" ? 4 : 9)) return;
    g.moved = true; g.before = copy(S.arts); g.was = { sel: S.sel, part: S.part }; remember();
    if (g.kind === "draw") {
      const b = { x: g.q.x, y: g.q.y, w: 0, h: 0 };
      if (S.adding && S.arts[S.sel]) { S.arts[S.sel].parts.push(b); S.part = S.arts[S.sel].parts.length - 1; }
      else { S.arts.push({ id: "a" + ++ids, title: "", side: null, on: null, parts: [b] }); S.sel = S.arts.length - 1; S.part = 0; }
      paint();
    }
  }
  const q = at(e), p = S.arts[S.sel].parts[S.part];
  if (g.kind === "draw") Object.assign(p, { x: Math.min(q.x, g.q.x), y: Math.min(q.y, g.q.y), w: Math.abs(q.x - g.q.x), h: Math.abs(q.y - g.q.y) });
  else if (g.kind === "move") { p.x = clamp(g.from.x + q.x - g.q.x, 0, 1 - p.w); p.y = clamp(g.from.y + q.y - g.q.y, 0, 1 - p.h); }
  else {
    const dx = q.x - g.q.x, dy = q.y - g.q.y, f = g.from;
    let x0 = f.x, x1 = f.x + f.w, y0 = f.y, y1 = f.y + f.h;
    if (g.h.includes("w")) x0 = clamp(x0 + dx, 0, x1 - 0.015); if (g.h.includes("e")) x1 = clamp(x1 + dx, x0 + 0.015, 1);
    if (g.h.includes("n")) y0 = clamp(y0 + dy, 0, y1 - 0.01); if (g.h.includes("s")) y1 = clamp(y1 + dy, y0 + 0.01, 1);
    Object.assign(p, { x: x0, y: y0, w: x1 - x0, h: y1 - y0 });
  }
  const box = boxes.querySelector('.mkbox[data-n="' + S.sel + '"][data-k="' + S.part + '"]');
  if (box) Object.assign(box.style, { left: p.x * 100 + "%", top: p.y * 100 + "%", width: p.w * 100 + "%", height: p.h * 100 + "%" });
});
function up(e) {
  if (!pts.delete(e.pointerId) || !S) return;
  const was = g;
  if (was && was.kind === "pinch") { if (!pts.size) g = null; return; }
  g = null;
  if (!was) return;
  if (e.type === "pointercancel") { if (was.before) { S.arts = was.before; Object.assign(S, was.was); S.history.pop(); paint(); } return; }
  if (!was.moved) {                                // a tap: choose the box under it, or none
    if (S.adding) return;
    const h = hit(was.q); S.sel = h ? h.n : -1; S.part = h ? h.k : 0; paint(); return;
  }
  const p = S.arts[S.sel].parts[S.part];
  if (was.kind === "draw" && (p.w < 0.02 || p.h < 0.008)) { S.arts = was.before; Object.assign(S, was.was); S.history.pop(); paint(); return; }      // a slip of the finger
  if (was.kind !== "move") Object.assign(p, snap(p));
  S.adding = false; paint();
}
stage.addEventListener("pointerup", up); stage.addEventListener("pointercancel", up);
stage.addEventListener("wheel", (e) => {
  e.preventDefault();
  const st = stage.getBoundingClientRect();
  if (e.ctrlKey || e.metaKey) zoom(Math.exp(-e.deltaY / 200), e.clientX - st.left, e.clientY - st.top);
  else { V.x -= e.deltaX; V.y -= e.deltaY; apply(); }
}, { passive: false });
boxes.addEventListener("keydown", (e) => {
  const b = e.target.closest(".mkbox"); if (!b) return;
  const n = +b.dataset.n, k = +b.dataset.k, p = S.arts[n].parts[k], d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
  const again = () => { paint(); const x = boxes.querySelector('.mkbox[data-n="' + n + '"][data-k="' + k + '"]') || boxes.querySelector(".mkbox"); if (x) x.focus(); };
  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); S.sel = n; S.part = k; again(); }
  else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); S.sel = n; S.part = k; removeSel(); again(); }
  else if (d) {
    e.preventDefault(); e.stopPropagation(); remember(); S.sel = n; S.part = k;
    if (e.shiftKey) { p.w = clamp(p.w + d[0] * 0.005, 0.015, 1 - p.x); p.h = clamp(p.h + d[1] * 0.005, 0.01, 1 - p.y); }
    else { p.x = clamp(p.x + d[0] * 0.005, 0, 1 - p.w); p.y = clamp(p.y + d[1] * 0.005, 0, 1 - p.h); }
    again();
  }
});
dlg.addEventListener("keydown", (e) => e.stopPropagation());                        // the page's own keys (Space plays) stay out of it

// ------------------------------------------------------------------ opening it
// The answer: "whole", null (closed), or the photos with what was marked on each: [{ file, page, arts: [{ id, side, on, parts }] }].
function finish(v) {
  if (!P) return;
  const p = P; P = null; S = null; pts.clear(); g = null;
  if (dlg.open) dlg.close();
  img.onload = img.onerror = null; img.removeAttribute("src"); $("mkPhotos").innerHTML = "";
  p.list.forEach((it) => { if (it.url) URL.revokeObjectURL(it.url); });
  p.done(v);
}
$("mkClose").onclick = () => finish(null);
dlg.addEventListener("cancel", (e) => { e.preventDefault(); finish(null); });
$("mkWhole").onclick = () => finish("whole");
$("mkGo").onclick = () => {
  if (S) {
    const empty = S.arts.findIndex((a) => !linesIn(a).length);
    if (empty >= 0) { S.sel = empty; S.part = 0; paint(); $("mkWarn").textContent = "No print was found inside box " + (empty + 1) + ". Move it, make it larger, or remove it."; return; }
  }
  const nx = many() ? nextPhoto() : -1;
  if (nx === P.k) return;
  if (nx >= 0) return display(nx);
  const out = P.list.filter((it) => it.S && it.S.arts.length).map((it) => {
    const list = [];                               // each story, then the boxes that go with it
    it.S.arts.filter((a) => !a.side).forEach((a) => { list.push(a); list.push(...it.S.arts.filter((b) => b.side === a.id)); });
    return { file: it.file, page: it.page, arts: list.map((a) => ({ id: a.id, side: a.side || null, on: a.on || null, parts: a.parts })) };
  });
  finish(out);
};
function display(k) {                              // one of the photos on the screen, with its boxes as they were left
  const it = P.list[k]; P.k = k; pts.clear(); g = null; S = it.S || null;
  $("mkStage").classList.toggle("empty", !S);
  $("mkWait").textContent = it.error ? it.error + " It is left out." : S ? "" : "Looking at photo " + (k + 1) + "…";
  if (!S) { if (it.error) it.seen = true; boxes.innerHTML = ""; $("mkSel").innerHTML = ""; $("mkHelp").textContent = ""; $("mkWarn").textContent = ""; $("mkUndo").disabled = $("mkClear").disabled = true; foot(); return; }
  it.seen = true; S.adding = false;
  img.onload = () => { if (!P || P.list[P.k] !== it) return; V.w = img.naturalWidth; V.h = img.naturalHeight; paint(); requestAnimationFrame(() => { if (S) fit(); }); };
  img.onerror = () => { if (P && P.list[P.k] === it) { it.error = "This photo could not be shown."; it.S = null; display(k); } };
  img.src = it.url; paint();
  const b = $("mkPhotos").children[k]; if (b && b.scrollIntoView) b.scrollIntoView({ block: "nearest", inline: "nearest" });
}
const plain = (t) => String(t || "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
const MOST = 20;                                   // photos at a time (the engine keeps the last 24)
const REPEAT = 0.5;                                // this share of an article's lines already seen on one earlier photo: it is the same article
function arrive(it, page, url) {                   // a photo has been looked at: its outlines, less what an earlier photo already shows
  it.page = page; it.url = url;
  const all = page.articles.map((a) => ({ id: "a" + ++ids, title: a.title, side: null, on: null, box: a.box, parts: a.parts }));
  it.S = { page, arts: all, sel: -1, part: 0, adding: false, history: [] };
  all.forEach((a, n) => { if (a.box && n) { const host = all.slice(0, n).reverse().find((x) => !x.side); if (host) a.side = host.id; } });
  const long = (l) => { const t = plain(l[4]); return t.length >= 12 ? t : ""; };
  it.prints = new Set(page.lines.map(long).filter(Boolean));
  const was = S; S = it.S;                         // linesIn looks at S
  let best = null;
  P.list.slice(0, P.list.indexOf(it)).forEach((o, k) => {
    if (!o.prints) return;
    const left = all.filter((a) => { const ls = linesIn(a).map(long).filter(Boolean); return ls.length > 2 && ls.filter((t) => o.prints.has(t)).length >= REPEAT * ls.length; });
    if (left.length && (!best || left.length > best.left.length)) best = { k, left };
  });
  S = was;
  if (best) { it.repeats = best; it.S.arts = all.filter((a) => !best.left.includes(a)); it.S.arts.forEach((a) => { if (a.side && best.left.some((x) => x.id === a.side)) a.side = null; }); }
}
const unreadable = new WeakSet();                  // files that could not be looked at: left out when the photos are read whole
const readable = (files) => files.filter((f) => !unreadable.has(f));
// files are looked at one after another; the screen opens with the first that is ready, and the rest arrive behind it
async function mark(files, alive) {
  let done, first = null;
  const answer = new Promise((res) => { done = res; }), mine = { list: files.map((file) => ({ file, S: null, page: null, url: "", seen: false, error: "" })), k: 0, done };
  if (P) finish(null);
  P = mine; ids = 0;
  for (const [k, it] of mine.list.entries()) {
    try {
      const page = await outline(it.file);
      const r = P === mine && alive() ? await fetch("/api/photo?name=" + encodeURIComponent(page.photo) + "&w=2200") : null;
      if (P !== mine) return answer;
      if (!alive()) { finish(null); return answer; }
      if (!r.ok) throw new Error("The photo could not be shown. Try opening it again.");
      arrive(it, page, URL.createObjectURL(await r.blob()));
      if (P !== mine) { URL.revokeObjectURL(it.url); return answer; }
      if (mine.list.length > 1) try { relink(); } catch (e) { console.error(e); }      // no joins found: the photos are still marked
    } catch (e) {
      if (P !== mine) return answer;
      if (/cannot identify image|Could not read this file/i.test(e.message)) e.message = "This file is not a photo that can be opened.";
      it.error = e.message; unreadable.add(it.file); first = first || e;
      if (e.code === "no_key" || mine.list.every((x) => x.error)) { P = null; S = null; if (dlg.open) dlg.close(); $("mkPhotos").innerHTML = ""; throw first; }
    }
    if (!dlg.open && it.S) { dlg.showModal(); display(k); }
    else if (dlg.open) { if (mine.k === k) display(k); else if (S && S.sel >= 0 && !g) paint(); else foot(); }
  }
  return answer;
}

// ------------------------------------------------------------------ a photo larger than the app keeps: each part cut from the original
const KEPT = 4096;
async function sharper(file, page, arts) {
  let pic = null;
  try {
    pic = await createImageBitmap(file, { imageOrientation: "from-image" });
    const big = Math.max(pic.width, pic.height), deg = page.turned;
    if (big < KEPT * 1.15) return;
    const W = pic.width, H = pic.height, side = Math.abs(deg) === 90, UW = side ? H : W, UH = side ? W : H;
    for (const a of arts) for (const p of a.parts) {
      const x0 = Math.max(0, p.x - 0.04), y0 = Math.max(0, p.y - 0.03), x1 = Math.min(1, p.x + p.w + 0.04), y1 = Math.min(1, p.y + p.h + 0.03);
      const k = Math.min(1, Math.sqrt(15e6 / ((x1 - x0) * UW * (y1 - y0) * UH))), c = document.createElement("canvas");
      c.width = Math.round((x1 - x0) * UW * k); c.height = Math.round((y1 - y0) * UH * k);
      const t = c.getContext("2d");
      t.scale(k, k); t.translate(-x0 * UW, -y0 * UH);
      if (deg === 90) t.transform(0, -1, 1, 0, 0, W); else if (deg === -90) t.transform(0, 1, -1, 0, H, 0); else if (deg === 180) t.transform(-1, 0, 0, -1, W, H);
      t.drawImage(pic, 0, 0);
      p.cut = c.toDataURL("image/jpeg", 0.9).split(",")[1]; p.cutBox = { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
      c.width = c.height = 0;
    }
  } catch (e) { arts.forEach((a) => a.parts.forEach((p) => { delete p.cut; delete p.cutBox; })); }      // the photo as kept will do
  finally { if (pic) pic.close(); }
}

// ------------------------------------------------------------------ reading what was marked
const jobs = new Map();                            // job -> { n, got: Map(number -> answer), next, take, end }
WEB.onMarked = (m) => {
  if (m.type === "marked-failed") { for (const j of [...jobs.values()]) j.end(m.error); return; }
  const j = jobs.get(m.job); if (!j) return;
  if (m.type === "marked") { j.got.set(m.n, m.out); pump(j); } else { j.over = true; pump(j); }
};
function pump(j) {                                 // the answers are handed on in the order of the articles
  while (j.got.has(j.next)) { const n = j.next++; try { j.take(j.got.get(n), n); } catch (e) { console.error(e); } if (!jobs.has(j.id)) return; }
  if (j.next >= j.n) return j.end();
  if (j.over) j.end("Not every article could be read.");
}
const busy = () => { WEB.marking = jobs.size; try { WEB.onBusy && WEB.onBusy(); } catch (e) {} };
function cancel(id) { if (!jobs.delete(id)) return; busy(); post("/api/mark-stop", { job: id }).catch(() => {}); }
async function outline(file) {
  const r = await post("/api/outline", null, { method: "POST", headers: { "X-Filename": encodeURIComponent(file.name) }, body: file });
  const page = await r.json();
  if (page.error) throw new Error(page.error);
  return page;
}
async function begin(file, page, arts, take, end) {
  await sharper(file, page, arts);
  const s = await (await post("/api/marked", { photo: page.photo, articles: arts })).json();
  if (s.error) throw new Error(s.error);
  const j = { id: s.job, n: s.count, got: new Map(), next: 0, take, end: (why) => { if (!jobs.delete(s.job)) return; busy(); end(why || ""); } };
  jobs.set(s.job, j); busy();
  return j;
}
// All that was marked, on one photo or several, read and handed on in the order of the photos. An article that goes on
// from an earlier photo comes straight after it, so it can be joined to its end.
//   take(out, i, item): out is { doc } or { error }; item is { k: which photo, to: id of the article it continues, id }
const AT_ONCE = 4;                                 // articles being read at the same time, whatever photo they are on
let batches = 0;
function readAll(list, take, end) {
  const id = "b" + ++batches, order = [], byId = new Map(), got = new Map(), mine = new Set();
  let next = 0, sent = 0, out = 0, sending = false, dead = false;
  list.forEach((p, k) => p.arts.forEach((a, n) => byId.set(a.id, { k, n, id: a.id, side: a.side, on: a.on })));
  const all = [...byId.values()], hosted = (x) => x.side && byId.has(x.side);
  const root = (x) => {
    const seen = [x];
    for (;;) {
      const y = !hosted(x) && x.on && byId.get(x.on);
      if (!y || hosted(y)) return x;
      if (seen.includes(y)) return seen.reduce((p, q) => (all.indexOf(q) < all.indexOf(p) ? q : p));      // each goes on from the other: the first is the beginning
      seen.push(x = y);
    }
  };
  all.forEach((x) => { const r = root(x); x.to = r !== x ? r.id : null; });
  for (const x of all) {
    if (x.to || x.side && byId.has(x.side)) continue;
    const parts = [x].concat(all.filter((y) => y.to === x.id));
    parts.slice(0, -1).forEach((y) => { y.more = true; });
    order.push(...parts, ...parts.flatMap((p) => all.filter((y) => !y.to && y.side === p.id)));
  }
  const key = (k, n) => k + ":" + n;
  const pumpAll = () => {
    while (!dead && next < order.length && got.has(key(order[next].k, order[next].n))) { const i = next++, x = order[i]; take(got.get(key(x.k, x.n)), i, x); }
    if (!dead && next >= order.length) { dead = true; end(""); }
  };
  const more = async () => {
    if (sending) return;
    sending = true;
    while (!dead && sent < list.length && out < AT_ONCE) {
      const k = sent++, p = list[k], left = new Set(p.arts.map((a, n) => n)); out += p.arts.length;
      const fail = (why) => { left.forEach((n) => got.set(key(k, n), { error: why || "This article could not be read." })); out -= left.size; left.clear(); };
      try {
        const j = await begin(p.file, p.page, p.arts.map((a) => ({ side: !!a.side, parts: a.parts })), (a, n) => { left.delete(n); out--; got.set(key(k, n), a); pumpAll(); more(); },
          (why) => { fail(why); pumpAll(); more(); });
        if (dead) cancel(j.id); else mine.add(j.id);
      } catch (e) { fail(e.message); pumpAll(); }
    }
    sending = false;
  };
  // which article that is, of how many: the parts of one story count as one
  const b = { id, n: order.length, stories: order.filter((x) => !x.to).length, story: (i) => order.slice(0, i + 1).filter((x) => !x.to).length, cancel: () => { if (dead) return; dead = true; mine.forEach(cancel); }, over: () => dead };
  more();
  return b;
}
const num = (a) => a || 0;
const sameText = (a, b) => plain(a) === plain(b);
// the first part of a story whose rest is still being read: it is shown without its half sentence and "Turn to page"
const opened = (d, x) => (x && x.more ? Object.assign({}, d, { paras: window.webJoin.open(d.paras, 0) }) : d);
// another article, after those that are here. x: { k: which photo it is on, more: it goes on too }; to: the number of the
// article it goes on from; apart: that article's end is being read aloud
function append(d, add, x, to, apart) {
  const k = x.k;
  const n = d.articles.length, out = Object.assign({}, d), at = (p, a) => Object.assign({}, p, { article: a, page: k + 1 });
  out.articles = d.articles.slice();
  if (to != null && to >= 0) {
    const t = out.articles[to] = Object.assign({}, d.articles[to]), first = add.articles[0] || {};
    t.verified = t.verified === true && first.verified === true; t.issues = (t.issues || []).concat(first.issues || []); t.why = [...new Set((t.why || []).concat(first.why || []))];
    const mine = add.paras.filter((p) => p.article == null || p.article === 0), more = window.webJoin.rest(mine, t.title, first.title);
    const r = window.webJoin.join(d.paras, to, (x.more ? window.webJoin.open(more.map((p) => at(p, 0)), 0) : more).map((p) => at(p, to)), apart);
    out.paras = r.paras; out.seam = r;
    const boxes = add.articles.slice(1);           // a box found inside its boundary stays a box
    out.articles.push(...boxes.map((a) => Object.assign({}, a, { page: k + 1 })));
    out.paras = out.paras.concat(add.paras.filter((p) => p.article > 0).map((p) => at(p, p.article - 1 + n)));
    const head = add.paras.find((p) => p.headline && p.article === 0 && p.ocr !== false);
    add = Object.assign({}, add, { notes: ["\u201c" + t.title + "\u201d goes on in photo " + (k + 1) + (head && !sameText(first.title, t.title) ? ", under the headline \u201c" + first.title + "\u201d" : "") + ": the two parts are joined."].concat(add.notes) });
  } else {
    out.articles = out.articles.concat(add.articles.map((a) => Object.assign({}, a, { page: k + 1 })));
    out.paras = d.paras.concat(add.paras.map((p) => at(p, p.article + n)));
  }
  out.notes = d.notes.concat(add.notes.filter((x) => !d.notes.includes(x)));
  out.sensitive = { names: num((d.sensitive || {}).names) + num((add.sensitive || {}).names), numbers: num((d.sensitive || {}).numbers) + num((add.sensitive || {}).numbers) };
  return out;
}
// The document knows its photos from the start: page n is photo n ("See photo", corrections and the read-through use this).
function firstDoc(d, k, list) {
  if (list.length < 2) return d;
  const out = Object.assign({}, d, { photos: list.map((p) => p.page.photo), photo: list[0].page.photo, pages: list.map((p, n) => n + 1) });
  out.articles = d.articles.map((a) => Object.assign({}, a, { page: k + 1 })); out.paras = d.paras.map((p) => Object.assign({}, p, { page: k + 1 }));
  return out;
}

// all of it at once: for photos added to an open page (webadd.js). null: closed without reading; "whole": several photos,
// to be read as they are.
async function whole(files, how) {
  files = Array.isArray(files) ? files : [files];
  if (files.length > MOST) throw new Error("choose up to " + MOST + " photos at a time.");
  how.tell(files.length > 1 ? "Mark the articles on your photos." : "Mark the articles on your photo.");
  const list = await mark(files, how.alive);
  if (!list || !how.alive()) return null;
  if (list === "whole") { if (files.length > 1) return "whole"; how.tell("Reading the scan… You can go on listening."); return (await sendFile(files[0], false)).json(); }
  let d = null, failed = "", done = 0;
  const at = new Map();                            // article's id -> its number in d
  await new Promise((ok) => {
    const line = () => how.tell("Reading " + (b.stories > 1 ? b.story(done) + " of " + b.stories + " articles" : "the article") + "… You can go on listening.");
    const b = readAll(list, (out, i, x) => {
      done++;
      if (out.error) failed = out.error;
      else { const to = x.to != null && at.has(x.to) ? at.get(x.to) : null; if (to == null) at.set(x.to != null ? x.to : x.id, d ? d.articles.length : 0); d = d ? append(d, to == null ? opened(out.doc, x) : out.doc, x, to) : firstDoc(opened(out.doc, x), x.k, list); }
      if (out.error && x.to != null && d) d = Object.assign({}, d, { paras: window.webJoin.mend(d.paras) });
      if (how.alive()) line();
    }, ok);
    line();
    const t = setInterval(() => { if (b.over()) clearInterval(t); else if (!how.alive()) { clearInterval(t); b.cancel(); ok(); } }, 1000);
  });
  if (!d) throw new Error(failed || "No words could be read inside the boundaries.");
  d.paras = window.webJoin.mend(d.paras); delete d.seam;
  return d;
}

// ------------------------------------------------------------------ the front page: the articles appear one by one
let opening = "";                                  // the job whose first article is being shown just now
let live = null;                                   // { job, left } for the page that is open and still growing
const SWAP_LAST = { one: false };
const pageReadArticle = readArticle;
readArticle = function () { SWAP_LAST.one = true; try { return pageReadArticle.apply(this, arguments); } finally { SWAP_LAST.one = false; } };      // eslint-disable-line no-global-assign
let goOn = false;                                  // a reading of everything: articles that come later are read too
const pageStart = start;
start = function (list) {                          // eslint-disable-line no-global-assign
  const out = pageStart.apply(this, arguments);
  const several = doc && (doc.articles || []).length > 1, of = new Set((list || []).map((i) => flat[i] && flat[i].article));
  goOn = !SWAP_LAST.one && !headlinesMode && !!(list && list.length) && (!several || of.size > 1) && list.every((i, k) => !k || i > list[k - 1]);
  return out;
};
function grow(add, x) {
  if (x && x.to != null && live && live.at.get(x.to) === -1) return window.webCut.late(x.to, add, x.k + 1);      // it goes on from an article deleted meanwhile
  let at0 = doc.paras.length; const reading = qpos >= 0 && queue.length, last = flat.map((f, i) => i).filter((i) => !isHeld(flat[i])).pop();
  const toTheEnd = reading && goOn && queue[queue.length - 1] === last, to = x && x.to != null && live && live.at.has(x.to) ? live.at.get(x.to) : null;
  const apart = to != null && !!reading && queue.some((i) => flat[i].para === window.webJoin.lastOf(doc.paras, to));      // its last paragraph is being listened to: that stays as it is
  const d = append(doc, add, x || { k: 0 }, to, apart), seam = d.seam; delete d.seam;
  if (seam) { at0 = seam.at; if (seam.grown) try { clipLen.clear(); } catch (e) {} }
  d.baseKey = B.key(); d.proofTried = true; d.markWant = live && live.done < live.n ? live.stories : 0;
  window.webSwap({ doc: d, at: at0, count: seam ? seam.count : 0, first: 0 });
  if ($("disc").classList.contains("on") || $("disc").classList.contains("open")) { const l = $("discLang").value; discSync(); $("discLang").value = l; }      // its count of articles
  if (toTheEnd && queue.length) flat.forEach((f, i) => { if (f.para >= at0 && !isHeld(f) && !queue.includes(i)) queue.push(i); });
}
// The rest of a story could not be read: the half sentence held back for it is shown after all. id: the story; none: all of them
function mend(id) {
  if (!doc) return;
  (doc.bin || []).forEach((e) => { if (id == null || e.mid === id) e.paras = window.webJoin.mend(e.paras); });
  const want = id == null ? null : live && live.at.has(id) ? live.at.get(id) : -2;
  for (let k; (k = doc.paras.findIndex((p) => p.tail && (want == null || p.article === want))) >= 0;) {
    const r = window.webJoin.join(doc.paras, doc.paras[k].article, [], qpos >= 0 && queue.some((i) => flat[i].para === k));
    if (r.grown) try { clipLen.clear(); } catch (e) {}
    window.webSwap({ doc: Object.assign({}, doc, { paras: r.paras, baseKey: B.key(), proofTried: true }), at: r.at, count: r.count, first: 0 });
  }
}
function banner() {
  if (!live) return;
  const t = "Reading article " + live.batch.story(live.done) + " of " + live.stories + "… You can listen to what is here already; the rest join it as they are read.";
  proofBanner(t, "");
}
function settle(why) {                             // every article is in: the read-through for sense, once nothing is being read aloud
  const mine = live;
  if (mine && doc && doc.markJob === mine.job) mend();
  live = null;
  if (!mine || !doc || doc.markJob !== mine.job) return;
  const bad = mine.failed.length ? " " + mine.failed.join(" ") : "";
  const done = plural(doc.articles.filter((a) => !a.box).length, "article") + " read inside your boundaries." + (why ? " " + why : "") + bad;
  proofBanner(done, why || bad ? "fail" : "done"); say(done);
  if (!(window.webGem && $("proofreadAuto").checked)) return;
  const id = doc.markJob, go = () => {
    if (!doc || doc.markJob !== id || doc.proofread || doc.fixed || proofreading) return true;
    if (playing || qpos >= 0 || !privacy || document.querySelector("dialog[open]")) return false;
    runProofread(); return true;
  };
  if (go()) return;
  if (playing || qpos >= 0) proofBanner(done + " They are read through for sense once you stop listening.", "done");
  const t = setInterval(() => { if (go()) clearInterval(t); }, 2000);
}
async function open(files) {
  files = Array.isArray(files) ? files : [files];
  if (files.length > MOST) { const t = "Choose up to " + MOST + " photos at a time."; heroFail(t); return say(t, true); }
  const asked = {}, several = files.length > 1; open.asked = asked;            // other files chosen meanwhile: these are dropped
  const looking = several ? "Looking at your " + files.length + " photos…" : "Looking at the page…";
  pendingKind = "photo"; stop(); say(looking); heroBusy(looking);
  try {
    const list = await mark(files, () => open.asked === asked);
    if (open.asked !== asked) return;
    if (!list) { heroFail(several ? "Nothing was read. Choose the photos again when you are ready." : "Nothing was read. Choose the photo again when you are ready."); return; }
    if (list === "whole") return pageLoad(readable(files));
    const n = list.reduce((t, p) => t + p.arts.length, 0), text = (done) => (me.stories > 1 ? "Reading article " + me.batch.story(done) + " of " + me.stories + "…" : "Reading the article…");
    if (live) { live.batch.cancel(); live = null; }
    const me = { job: "", batch: null, at: new Map(), n, done: 0, failed: [], shown: false, stories: n };
    const slow = setTimeout(() => { if (!me.shown && me.batch && !me.batch.over()) { heroBusy("Gemini is busy just now. This can take a few minutes…"); say("Gemini is busy just now. Your articles are still being read; this can take a few minutes."); } }, 45000);
    me.batch = readAll(list, (out, i, x) => {
      if (me.shown && (live !== me || !doc || doc.markJob !== me.job)) return me.batch.cancel();          // another document is open now
      me.done++;
      if (out.error) { me.failed.push(out.error); if (!me.shown) heroBusy(text(me.done)); else { if (x.to != null) mend(x.to); if (me.done < n) banner(); } return; }
      if (!me.shown) {
        const d = firstDoc(opened(out.doc, x), x.k, list);
        clearTimeout(slow); d.markJob = opening = me.job; d.proofTried = true; d.markWant = me.done < n ? me.stories : 0;
        me.shown = true; me.at.set(x.to != null ? x.to : x.id, 0); live = null; pendingKind = "photo"; show(d); live = me;
      } else { const n0 = doc.articles.length; const alone = x.to == null || !me.at.has(x.to); grow(alone ? opened(out.doc, x) : out.doc, x); if (alone) me.at.set(x.to != null ? x.to : x.id, n0); }
      if (me.done < n) banner();
    }, () => {
      clearTimeout(slow); if (me.shown) return settle("");
      const t = me.failed[0] || "No words could be read inside the boundaries."; heroFail(t); say(t, true);
    });
    me.stories = me.batch.stories; heroBusy(text(0)); say(text(0));
    me.job = me.batch.id + Date.now().toString(36);
    if (open.asked !== asked) me.batch.cancel();
  } catch (e) { if (open.asked === asked) { heroFail(e.message); say(e.message, true); } }
}
const pageLoad = loadFiles;
loadFiles = function (files) {                     // eslint-disable-line no-global-assign
  files = [...(files || [])];
  if (dlg.open) return;                            // a file dropped on the marking screen
  open.asked = null;
  if (!files.length || !files.every(isPhoto)) return pageLoad(files);
  return open(files.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true })));       // a phone names photos by the time they were taken
};
$("file").onchange = (e) => { loadFiles(e.target.files); e.target.value = ""; };

// ------------------------------------------------------------------ hooked into the page
const pageShow = show;
show = function (d, how) {                         // eslint-disable-line no-global-assign
  if (!(how && how.keep)) {
    open.asked = null; if (live) { live.batch.cancel(); live = null; }
    if (d.markJob && d.markJob !== opening) {      // a kept copy, opened again: if it was left before the end, it says so
      if ((d.paras || []).some((p) => p.tail)) d.paras = window.webJoin.mend(d.paras);
      if (d.markWant) { const t = "You marked " + d.markWant + " articles and left before all were read; " + ((d.articles || []).length + (d.bin || []).length) + " are here. Open the photos again for the others."; if (!d.notes.includes(t)) d.notes = [t].concat(d.notes); }
      delete d.markJob; delete d.proofTried;       // and it is read through for sense now, if it never was
    }
    opening = "";
  }
  const out = pageShow.apply(this, arguments);
  if (live && doc && doc.markJob === live.job) banner();       // a redraw clears the banner
  return out;
};
const pageReset = resetToStart;
resetToStart = function () { if (body.classList.contains("loaded") && !revealing && live) { live.batch.cancel(); live = null; } return pageReset.apply(this, arguments); };      // eslint-disable-line no-global-assign
$("home").onclick = resetToStart;
// the listener has said where the articles are: nothing sorts the page again
const pageTidy = canTidy;
canTidy = () => !(doc && doc.marked) && pageTidy();                                 // eslint-disable-line no-global-assign
const pageProof = runProofread;
runProofread = function () { if (live) return say("The other articles are still being read. They are checked together once all are here.", true); return pageProof.apply(this, arguments); };      // eslint-disable-line no-global-assign
$("proofread").onclick = $("proofreadNow").onclick = () => runProofread();
// articles deleted or brought back while others are still being read (webcut.js)
const idAt = (n) => { let id = ""; if (live) live.at.forEach((v, k) => { if (v === n) id = k; }); return id; };
const renumber = (art) => { if (live) live.at.forEach((v, k) => live.at.set(k, v < 0 ? -1 : art(v))); };
const back = (id, n) => { if (live && live.at.has(id)) live.at.set(id, n); };
window.webMark = { idAt, renumber, back, isPhoto, readable, whole, open, state: () => S, photos: () => P, view: V };
})();
