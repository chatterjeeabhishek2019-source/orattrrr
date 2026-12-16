/* Orattrrr web, 17 Dec 2026: marking the articles on a photographed page before they are read (the user's proposal).
   Loaded last.

   One photo, opened from the front page or added to an open one, is shown first, with outlines suggested from Google's
   reading of it. The listener corrects them: drag a corner, drag across the page to add one, add a second part to an
   article that bends round something, or say that a box goes with a story. Each article is then read on its own,
   inside its boundary only (marks.py); the first can be heard while the others are still being read. "Read the whole
   page" skips all this and reads the page as before. Several photos sent together (a whole page and its close-ups)
   are not marked. */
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
  <header><div><span class="cap kick">Before reading</span><h3>Mark the articles</h3></div>
    <div class="mkzoom"><button type="button" id="mkOut" aria-label="Zoom out">−</button><button type="button" id="mkIn" aria-label="Zoom in">+</button><button type="button" id="mkFit" aria-label="Show the whole page">Fit</button></div>
    <button class="tbtn sq" type="button" id="mkClose" aria-label="Close without reading"><svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></header>
  <div class="mkstage" id="mkStage"><div class="mkpage" id="mkPage"><img id="mkImg" alt="Your photo of the page" draggable="false"><div id="mkBoxes"></div></div><p id="mkWarn" role="alert"></p></div>
  <div class="mksel"><p id="mkHelp" role="status"></p><div id="mkSel"></div></div>
  <footer><div class="mkrow"><button class="btn" type="button" id="mkUndo">Undo</button><button class="btn" type="button" id="mkClear">Clear all</button><button class="btn" type="button" id="mkWhole">Read the whole page</button></div>
    <button class="btn primary" type="button" id="mkGo" autofocus>Read</button></footer></div>`;
document.body.appendChild(dlg);

let S = null;                                      // what is being marked: { page, arts: [{ title, side, parts }], sel, part, adding, history, done }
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
addEventListener("resize", () => { if (dlg.open) fit(); });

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
      const b = el("div", "mkbox" + (S.sel === n ? " on" : "") + (S.sel === n && S.part === k ? " cur" : "") + (a.side ? " side" : "") + (p.y < 0.03 ? " top" : ""));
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
    const stories = S.arts.map((x, i) => i).filter((i) => i !== S.sel && !S.arts[i].side);
    if (stories.length && !S.arts.some((x) => x.side && x.side === a.id)) {
      const lab = el("label", "mkside"), pick = document.createElement("select");
      pick.id = "mkSide"; pick.setAttribute("aria-label", "What this box is");
      pick.add(new Option("An article of its own", ""));
      stories.forEach((i) => pick.add(new Option("A side box of " + label(i), S.arts[i].id)));
      pick.value = a.side || ""; pick.onchange = () => { remember(); a.side = pick.value || null; paint(); };
      lab.appendChild(pick); head.appendChild(lab);
    } else head.appendChild(el("span", "", a.name || "No headline in this box"));
    sel.appendChild(row);
  }
  const n = S.arts.length;
  $("mkHelp").textContent = a ? "" : n ? "Each box is one article, and only what is inside a box is read. Tap a box to change it, drag its corners, or drag across the page to add one. " + ZOOM
      : "Drag across an article to draw a box round it. " + ZOOM;
  $("mkUndo").disabled = !S.history.length; $("mkClear").disabled = !n; $("mkGo").disabled = !n;
  $("mkGo").textContent = n ? "Read " + (n === 1 ? "this article" : "these " + n + " articles") : "Mark an article first";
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
      else { S.arts.push({ id: "a" + ++ids, title: "", side: null, parts: [b] }); S.sel = S.arts.length - 1; S.part = 0; }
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

// ------------------------------------------------------------------ opening it; the answer is a list of articles, "whole" or null
function finish(v) { if (!S) return; const s = S; S = null; pts.clear(); g = null; if (dlg.open) dlg.close(); if (img.src) URL.revokeObjectURL(img.src); img.removeAttribute("src"); s.done(v); }
$("mkClose").onclick = () => finish(null);
dlg.addEventListener("cancel", (e) => { e.preventDefault(); finish(null); });
$("mkWhole").onclick = () => finish("whole");
$("mkGo").onclick = () => {
  const empty = S.arts.findIndex((a) => !linesIn(a).length);
  if (empty >= 0) { S.sel = empty; S.part = 0; paint(); $("mkWarn").textContent = "No print was found inside box " + (empty + 1) + ". Move it, make it larger, or remove it."; return; }
  const out = [];                                  // each story, then the boxes that go with it
  S.arts.filter((a) => !a.side).forEach((a) => { out.push(a); out.push(...S.arts.filter((b) => b.side === a.id)); });
  finish(out.map((a) => ({ side: !!a.side, parts: a.parts })));
};
async function mark(page) {
  const r = await fetch("/api/photo?name=" + encodeURIComponent(page.photo) + "&w=2200");
  if (!r.ok) throw new Error("The photo could not be shown. Try opening it again.");
  const url = URL.createObjectURL(await r.blob());
  return new Promise((done, fail) => {
    S = { page, arts: page.articles.map((a) => ({ id: "a" + ++ids, title: a.title, side: null, box: a.box, parts: a.parts })), sel: -1, part: 0, adding: false, history: [], done };
    S.arts.forEach((a, n) => { if (a.box && n) { const host = S.arts.slice(0, n).reverse().find((x) => !x.side); if (host) a.side = host.id; } });
    img.onerror = () => { const s = S; S = null; if (dlg.open) dlg.close(); if (s) fail(new Error("The photo could not be shown. Try opening it again.")); };
    img.onload = () => { if (!S) return; V.w = img.naturalWidth; V.h = img.naturalHeight; if (!dlg.open) dlg.showModal(); paint(); requestAnimationFrame(fit); };
    img.src = url;
  });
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
const num = (a) => a || 0;
function append(d, add) {                          // another article of the same photo, after those that are here
  const n = d.articles.length, out = Object.assign({}, d);
  out.articles = d.articles.concat(add.articles); out.paras = d.paras.concat(add.paras.map((p) => Object.assign({}, p, { article: p.article + n })));
  out.notes = d.notes.concat(add.notes.filter((x) => !d.notes.includes(x)));
  out.sensitive = { names: num((d.sensitive || {}).names) + num((add.sensitive || {}).names), numbers: num((d.sensitive || {}).numbers) + num((add.sensitive || {}).numbers) };
  return out;
}

// the whole photo at once: for a photo added to an open page (webadd.js). null: closed without reading.
async function whole(file, how) {
  const page = await outline(file);
  if (!how.alive()) return null;
  how.tell("Mark the articles on your photo.");
  const arts = await mark(page);
  if (!arts) return null;
  if (arts === "whole") { how.tell("Reading the scan… You can go on listening."); return (await sendFile(file, false)).json(); }
  let d = null, failed = "", done = 0;
  const line = () => how.tell("Reading " + (arts.length > 1 ? Math.min(done + 1, arts.length) + " of " + arts.length + " articles" : "the article") + "… You can go on listening.");
  line();
  await new Promise((ok, no) => begin(file, page, arts, (out) => { done++; if (out.error) failed = out.error; else d = d ? append(d, out.doc) : out.doc; if (how.alive()) line(); }, (why) => { failed = why || failed; ok(); })
    .then((j) => { const t = setInterval(() => { if (!jobs.has(j.id)) clearInterval(t); else if (!how.alive()) { clearInterval(t); cancel(j.id); ok(); } }, 1000); }, no));
  if (!d) throw new Error(failed || "No words could be read inside the boundaries.");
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
function grow(add) {
  const at0 = doc.paras.length, reading = qpos >= 0 && queue.length, last = flat.map((f, i) => i).filter((i) => !isHeld(flat[i])).pop();
  const toTheEnd = reading && goOn && queue[queue.length - 1] === last, d = append(doc, add);
  d.baseKey = B.key(); d.proofTried = true; d.markWant = live && live.done < live.n ? live.n : 0;
  window.webSwap({ doc: d, at: at0, count: 0, first: 0 });
  if ($("disc").classList.contains("on") || $("disc").classList.contains("open")) { const l = $("discLang").value; discSync(); $("discLang").value = l; }      // its count of articles
  if (toTheEnd && queue.length) flat.forEach((f, i) => { if (f.para >= at0 && !isHeld(f)) queue.push(i); });
}
function banner() {
  if (!live) return;
  const t = "Reading article " + Math.min(live.done + 1, live.n) + " of " + live.n + "… You can listen to what is here already; the rest join it as they are read.";
  proofBanner(t, "");
}
function settle(why) {                             // every article is in: the read-through for sense, once nothing is being read aloud
  const mine = live; live = null;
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
async function open(file) {
  const asked = {}; open.asked = asked;            // another file chosen meanwhile: this one is dropped
  pendingKind = "photo"; stop(); say("Looking at the page…"); heroBusy("Looking at the page…");
  try {
    const page = await outline(file);
    if (open.asked !== asked) return;
    heroBusy("Mark the articles on your photo…");
    const arts = await mark(page);
    if (open.asked !== asked) return;
    if (!arts) { heroFail("Nothing was read. Choose the photo again when you are ready."); return; }
    if (arts === "whole") return loaded(sendFile(file), "photo");
    const n = arts.length, text = (k) => (n > 1 ? "Reading article " + k + " of " + n + "…" : "Reading the article…");
    heroBusy(text(1)); say(text(1));
    if (live) { cancel(live.job); live = null; }
    const me = { job: "", n, done: 0, failed: [], shown: false };
    const slow = setTimeout(() => { if (!me.shown && jobs.has(me.job)) { heroBusy("Gemini is busy just now. This can take a few minutes…"); say("Gemini is busy just now. Your articles are still being read; this can take a few minutes."); } }, 45000);
    const j = await begin(file, page, arts, (out) => {
      if (me.shown && (live !== me || !doc || doc.markJob !== me.job)) return cancel(me.job);          // another document is open now
      me.done++;
      if (out.error) { me.failed.push(out.error); if (!me.shown) heroBusy(text(Math.min(me.done + 1, n))); return; }
      if (!me.shown) {
        clearTimeout(slow); out.doc.markJob = opening = me.job; out.doc.proofTried = true; out.doc.markWant = me.done < n ? n : 0;
        me.shown = true; live = null; pendingKind = "photo"; show(out.doc); live = me;
      } else grow(out.doc);
      if (me.done < n) banner();
    }, (why) => {
      clearTimeout(slow); if (me.shown) return settle(why);
      const t = why || me.failed[0] || "No words could be read inside the boundaries."; heroFail(t); say(t, true);
    });
    me.job = j.id;
    if (open.asked !== asked) cancel(j.id);
  } catch (e) { if (open.asked === asked) { heroFail(e.message); say(e.message, true); } }
}
const pageLoad = loadFiles;
loadFiles = function (files) {                     // eslint-disable-line no-global-assign
  files = [...(files || [])];
  if (dlg.open) return;                            // a file dropped on the marking screen
  open.asked = null;
  return files.length === 1 && isPhoto(files[0]) ? open(files[0]) : pageLoad(files);
};
$("file").onchange = (e) => { loadFiles(e.target.files); e.target.value = ""; };

// ------------------------------------------------------------------ hooked into the page
const pageShow = show;
show = function (d, how) {                         // eslint-disable-line no-global-assign
  if (!(how && how.keep)) {
    open.asked = null; if (live) { cancel(live.job); live = null; }
    if (d.markJob && d.markJob !== opening) {      // a kept copy, opened again: if it was left before the end, it says so
      if (d.markWant) { const t = "You marked " + d.markWant + " articles on this photo and left before all were read; " + (d.articles || []).length + " are here. Open the photo again for the others."; if (!d.notes.includes(t)) d.notes = [t].concat(d.notes); }
      delete d.markJob; delete d.proofTried;       // and it is read through for sense now, if it never was
    }
    opening = "";
  }
  const out = pageShow.apply(this, arguments);
  if (live && doc && doc.markJob === live.job) banner();       // a redraw clears the banner
  return out;
};
const pageReset = resetToStart;
resetToStart = function () { if (body.classList.contains("loaded") && !revealing && live) { cancel(live.job); live = null; } return pageReset.apply(this, arguments); };      // eslint-disable-line no-global-assign
$("home").onclick = resetToStart;
// the listener has said where the articles are: nothing sorts the page again
const pageTidy = canTidy;
canTidy = () => !(doc && doc.marked) && pageTidy();                                 // eslint-disable-line no-global-assign
const pageProof = runProofread;
runProofread = function () { if (live) return say("The other articles are still being read. They are checked together once all are here.", true); return pageProof.apply(this, arguments); };      // eslint-disable-line no-global-assign
$("proofread").onclick = $("proofreadNow").onclick = () => runProofread();
window.webMark = { isPhoto, whole, open, state: () => S, view: V };
})();
