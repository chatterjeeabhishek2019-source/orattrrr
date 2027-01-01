/* Orator web, 1 Jan 2027: easier to move around. Loaded last (before webtune.js). Five things the user asked for.

   1. The articles list, from anywhere. Once the list at the top has scrolled away, a slim bar under the header says which
      article this is; touching it opens the list as a sheet, with the one on screen and the one being read marked.
   2. Checks and notes. What was proofread, mended and held back stood between the list and the articles (2,400 pixels of it
      on a photographed page). It is now one line above the text, and the whole of it opens as a sheet.
   3. A photo can always be closed: the Close button says so, the page buttons scroll beside it instead of pushing it off
      the screen (five photos were enough to do that), and the phone's Back button closes whatever is open.
   4. Settings: closed sections, with "Keys and payments" first. Each voice says whether it is working, has one button to
      pay by UPI on Google's own page and one box for its key. A key pasted in the wrong box is saved where it belongs.
   5. When the Gemini credit runs out, the page says so once, with the way to add to it, instead of only changing voice. */
(() => {
"use strict";
const WEB = window.ORATTRRR_WEB, B = window.WEBBOOKS;
const PAY_GEMINI = "https://aistudio.google.com/billing", PAY_GOOGLE = "https://console.cloud.google.com/billing/payment";
const arts = () => (doc && doc.articles) || [];
const unit = (n) => (doc && doc.book ? (n === 1 ? "chapter" : "chapters") : n === 1 ? "article" : "articles");
const cap = (t) => t.replace(/^./, (c) => c.toUpperCase());
const btn = (cls, text, fn) => { const b = el("button", cls, text); b.type = "button"; if (fn) b.onclick = fn; return b; };
const titleOf = (n) => { const b = document.querySelectorAll("#contentsList li")[n], t = b && [...b.children].find((x) => x.tagName === "BUTTON" && !x.classList.contains("pickc")); return clean(t ? t.lastChild.textContent : arts()[n].title); };   // translated, if the list is

// ------------------------------------------------------------------ 1. the articles, from anywhere
const artBar = el("button", "artbar hidden"); artBar.type = "button"; artBar.id = "artBar";
artBar.innerHTML = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h10"/></svg><span class="abk"></span><span class="abt"></span><svg class="i abv" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10l5 5 5-5"/></svg>';
document.body.appendChild(artBar);
const artSheet = B.sheetBox("artSheet", "Articles");
let heads = [];                                    // [article, its heading bar]
function hereNow() {                               // the article at the reading line, a third of the way down
  const line = innerHeight * 0.34; let at = -1;
  for (const [n, h] of heads) { if (h.getBoundingClientRect().top <= line) at = n; else break; }
  return at;
}
const hearing = () => (qpos >= 0 && flat[queue[qpos]] && flat[queue[qpos]].article != null ? flat[queue[qpos]].article : -1);
let barAsked = false;
function paintBar() {
  barAsked = false;
  const many = arts().length > 1 && body.classList.contains("loaded");
  const list = $("contents").getBoundingClientRect(), top = $("top").getBoundingClientRect().bottom;
  const gone = !list.height || list.bottom < top + 30;            // a wide screen keeps the list beside the text
  const show = many && gone && $("reader").getBoundingClientRect().top < innerHeight * 0.6 && $("srcView").hidden;
  artBar.classList.toggle("hidden", !show);
  if (!show) return;
  const at = hereNow();
  artBar.querySelector(".abk").textContent = at < 0 ? cap(unit(2)) : (at + 1) + " of " + arts().length;
  artBar.querySelector(".abt").textContent = at < 0 ? arts().length + " on this page" : titleOf(at);
  artBar.setAttribute("aria-label", "All the " + unit(2) + (at < 0 ? "" : ". This is " + (at + 1) + " of " + arts().length + ": " + titleOf(at)));
}
const askBar = () => { if (!barAsked) { barAsked = true; requestAnimationFrame(paintBar); } };
addEventListener("scroll", askBar, { passive: true }); addEventListener("resize", askBar);
setInterval(() => { if (!document.hidden) askBar(); }, 1500);

function goTo(n) {                                 // to an article's text; a reading under way is not pulled along
  const h = heads.find((x) => x[0] === n); if (!h) return;
  if (body.classList.contains("np-open")) npClose();
  if (window.webLeave) window.webLeave();
  const y = scrollY + h[1].getBoundingClientRect().top - $("top").offsetHeight - 46;
  scrollTo({ top: y, behavior: reduceMotion || Math.abs(y - scrollY) > 6000 ? "auto" : "smooth" });
}
function goList() {                                // to the full list at the top, where articles are picked, moved and deleted
  if (body.classList.contains("np-open")) npClose();
  if (!$("srcView").hidden) closeSrc();
  if (window.webLeave) window.webLeave();
  const box = $("contents").getBoundingClientRect().height ? $("contents") : $("reader");
  scrollTo({ top: scrollY + box.getBoundingClientRect().top - $("top").offsetHeight - 14, behavior: "auto" });
}
function openArts() {
  const menu = artSheet.querySelector(".menu"); menu.innerHTML = ""; menu.classList.add("artmenu");
  artSheet.querySelector(".kick").textContent = doc.book ? "Chapters" : "Articles on this page";
  const here = hereNow(), now = hearing();
  const len = new Map(); flat.forEach((f) => len.set(f.article, (len.get(f.article) || 0) + f.text.length));
  arts().forEach((a, n) => {
    if (!heads.some((x) => x[0] === n)) return;
    const row = el("div", "artrow" + (n === here ? " here" : "")), go = btn("artto", "", () => { sheetClose("artSheet"); goTo(n); });
    go.appendChild(el("b", "", n + 1)); const t = el("span"); t.append(titleOf(n)); t.dir = "auto";
    const bits = [n === now ? (playing ? "Being read" : "Paused here") : n === here ? "On screen" : "", held[n] ? "Held back: needs mending" : minutes(len.get(n) || 0)].filter(Boolean);
    t.appendChild(el("small", "", bits.join(" · "))); go.appendChild(t);
    const play = btn("pickgo", "", () => { sheetClose("artSheet"); if (!privacy) webCloud(); readArticle(n); });
    play.innerHTML = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13l11-6.5z"/></svg>';
    play.title = "Read this " + unit(1); play.setAttribute("aria-label", "Read now: " + titleOf(n)); play.disabled = !!held[n];
    row.append(go, play); menu.appendChild(row);
  });
  const all = btn("artall", "Go to the full list", () => { sheetClose("artSheet"); goList(); });
  all.appendChild(el("small", "", "pick several, reorder, delete"));
  menu.appendChild(all);
  sheetOpen("artSheet");
  const at = menu.querySelector(".here"); if (at) setTimeout(() => at.scrollIntoView({ block: "nearest" }), 60);
}
artBar.onclick = openArts;
// the same list from Now playing
const npArts = btn("nplist", "", openArts); npArts.id = "npArts";
$("npTitle").after(npArts);

// ------------------------------------------------------------------ 2. checks and notes: one line, and a sheet
const noteSheet = B.sheetBox("noteSheet", "Checks and notes");
const noteIn = noteSheet.querySelector(".menu"); noteIn.className = "notein";
const line = btn("noteline hidden", "", () => sheetOpen("noteSheet")); line.id = "noteLine";
line.innerHTML = '<i class="nd" aria-hidden="true"></i><span class="nt" role="status"></span><span class="nv">View</span>';
const quiet = el("p", "soft notenone", "Nothing to report on this page."), noteHead = el("p", "cap notehead", "");
$("langBox").before(line);
noteIn.append($("heldBox"), $("proofBanner"), $("pageCheck"), quiet, noteHead, $("notes"));
const shown = (x) => !x.classList.contains("hidden") && !!x.textContent.trim();
const first = (t) => { const m = /^.*?[.…](?=\s|$)/.exec(t.trim()); return (m ? m[0] : t.trim()).replace(/\.$/, ""); };
const textOf = (box) => { const c = box.cloneNode(true); c.querySelectorAll("button").forEach((b) => b.remove()); return c.textContent.replace(/\s+/g, " ").trim(); };
function paintNotes() {
  const boxes = [$("proofBanner"), $("pageCheck")].filter(shown);
  const busy = boxes.find((b) => !/\b(done|fail)\b/.test(b.className)), bad = boxes.find((b) => b.classList.contains("fail"));
  const back = Object.keys(held).length, n = $("notes").children.length;
  const whole = back === 1 && held.all !== undefined;
  const many = n + (n === 1 ? " note" : " notes");
  const text = busy ? first(textOf(busy)) : back ? (whole ? "This text is held back: it needs a word from you" : back + " " + unit(back) + " held back: " + (back === 1 ? "it needs" : "they need") + " a word from you")
    : bad ? first(textOf(bad)) : boxes.length ? first(textOf(boxes[0])) + (n ? " · " + many : "") : n ? many + " on how this page was read" : "";
  const was = line.querySelector(".nt");
  if (was.textContent !== text) was.textContent = text;
  line.className = "noteline" + (busy ? " busy" : back || bad ? " bad" : "") + (text ? "" : " hidden");
  line.querySelector(".nv").textContent = back && !busy ? "Mend" : "View";
  if (noteHead.textContent !== (n ? many : "")) noteHead.textContent = n ? many : "";      // only when it changes: this runs on every change in here
  noteHead.classList.toggle("hidden", !n);
  quiet.classList.toggle("hidden", !!(n || back || boxes.length));
}
new MutationObserver(paintNotes).observe(noteIn, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["class"] });
// a button in there that acts on the page (type the corrections, show what was mended) puts the sheet away first
noteIn.addEventListener("click", (e) => { if (e.target.closest("button")) sheetClose("noteSheet"); }, true);

// the language line: when nothing is under way, one line ("4 of 9 articles in Hinglish"), and the rest at a touch
const langMore = btn("lbmore", "Options", () => { langOpen = !langOpen; leanLang(); }); $("langBox").append(langMore);
let langOpen = false;
function leanLang() {
  const b = $("langBox"), idle = b.classList.contains("done") && ![...$("langButtons").children].some((x) => /ticked/.test(x.textContent));
  b.classList.toggle("lean", idle && !langOpen); b.classList.toggle("canlean", idle); langMore.textContent = langOpen ? "Less" : "Options";
  langMore.setAttribute("aria-expanded", langOpen);
  const all = $("langText").dataset.all || "", said = idle && !langOpen ? first(all) : all;
  if ($("langText").textContent !== said) $("langText").textContent = said;
}
const drawLang = langBox;
langBox = function (text) { drawLang.apply(this, arguments); $("langText").dataset.all = text || ""; if (!text) langOpen = false; leanLang(); };      // eslint-disable-line no-global-assign

const pageShow = show;
show = function () {                               // eslint-disable-line no-global-assign
  const out = pageShow.apply(this, arguments);
  heads = []; const seen = new Set();
  document.querySelectorAll("#doc .arthead").forEach((h) => {      // the bars stand in the order the text does
    let row = h.nextElementSibling; while (row && !row.querySelector(".box")) row = row.nextElementSibling;
    const p = row && doc.paras[+row.querySelector(".box").dataset.para], n = p ? p.article : null;
    if (n == null || seen.has(n)) return;
    seen.add(n); heads.push([n, h]);
    if (held[n]) {                                 // held back: its own button mends it, here
      const go = [...h.querySelectorAll(".btn")].find((b) => b.disabled && /^Held/.test(b.textContent));
      if (go) { go.disabled = false; go.classList.add("mend"); go.textContent = "Mend it"; go.onclick = () => mend(n); }
    }
  });
  npArts.classList.toggle("hidden", arts().length < 2);
  npArts.textContent = "All " + arts().length + " " + unit(2);
  paintNotes(); askBar();
  return out;
};
function mend(n) {                                 // the first unreadable spot of this article, else what is known about it
  const c = [...document.querySelectorAll("#doc .gapchip")].find((x) => { const s = x.closest("[data-pi]"); return s && doc.paras[+s.dataset.pi].article === n; });
  if (c) c.click(); else sheetOpen("noteSheet");
}
const pageReset = resetToStart;
resetToStart = function () { heads = []; artBar.classList.add("hidden"); return pageReset.apply(this, arguments); };      // eslint-disable-line no-global-assign

// ------------------------------------------------------------------ 3. closing things: the photo, and the phone's Back button
$("svClose").classList.add("svx"); $("svClose").appendChild(el("span", "", "Close"));
const pageOpenSrc = openSrc;
openSrc = function () {                            // eslint-disable-line no-global-assign
  const out = pageOpenSrc.apply(this, arguments);
  [...$("svPages").children].forEach((b, n) => { b.setAttribute("aria-label", "Page " + (n + 1)); b.innerHTML = '<span class="pgw">Page </span>' + (n + 1); });
  askBar(); watch();
  return out;
};
const pageSvShow = svShowPage;
svShowPage = function (k) {                        // eslint-disable-line no-global-assign
  const out = pageSvShow.apply(this, arguments), b = $("svPages").children[k];
  if (b) { const r = b.getBoundingClientRect(), q = $("svPages").getBoundingClientRect(); $("svPages").scrollLeft += r.left + r.width / 2 - q.left - q.width / 2; }
  return out;
};
const pageCloseSrc = closeSrc;
closeSrc = function () { const out = pageCloseSrc.apply(this, arguments); askBar(); return out; };      // eslint-disable-line no-global-assign
$("svClose").onclick = () => closeSrc();

function topmost() {                               // what Back should close: the uppermost thing that is open
  const dlg = [...document.querySelectorAll("dialog[open]")].pop();
  if (dlg) return () => { if (dlg.dispatchEvent(new Event("cancel", { cancelable: true })) && dlg.open) dlg.close(); };
  if (!$("srcView").hidden && !SV.side) return closeSrc;
  const sc = [...document.querySelectorAll(".scrim.open")].pop();
  if (sc) return () => sc.click();                 // a touch beside a sheet closes it, each in its own way
  if (body.classList.contains("np-open")) return npClose;
  if (!$("srcView").hidden) return closeSrc;
  if (!$("comfort").classList.contains("hidden")) return () => toggleComfort(false);
  return null;
}
// While something is open the page has one extra step in the browser's history, for Back to use up. Closed by its own
// button, the step is taken back quietly.
try { history.scrollRestoration = "manual"; } catch (e) {}      // else using up that step also moves the page back to where the sheet was opened
let guard = false, skip = 0;
function watch() {
  const open = !!topmost();
  if (open && !guard) { guard = true; try { history.pushState({ orator: 1 }, ""); } catch (e) { guard = false; } }
  else if (!open && guard) { guard = false; skip++; history.back(); }
}
addEventListener("popstate", () => {
  if (skip) { skip--; return; }
  if (!guard) return;
  guard = false;
  const shut = topmost(); if (shut) shut();
  setTimeout(watch, 80);                           // something else may still be open underneath
});
let watching = 0;
const soon = () => { clearTimeout(watching); watching = setTimeout(watch, 350); };      // one thing often closes as the next opens
document.addEventListener("click", soon, true); document.addEventListener("keyup", soon, true); setInterval(watch, 1200);

// ------------------------------------------------------------------ 4. Settings: closed sections, keys and payments first
const sheetEl = document.querySelector("#settings .sheet"), secs = [...sheetEl.querySelectorAll(":scope > section")];
function foldUp(sec, title) {
  const h = sec.querySelector("h2"), inner = el("div", "setin"), b = btn("sethead", "");
  b.append(el("span", "", title || h.textContent)); b.insertAdjacentHTML("beforeend", '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10l5 5 5-5"/></svg>');
  while (h.nextSibling) inner.appendChild(h.nextSibling);
  h.textContent = ""; h.appendChild(b); sec.appendChild(inner); sec.classList.add("setfold");
  b.onclick = () => unfold(sec, !sec.classList.contains("open"));
  unfold(sec, false);
}
function unfold(sec, on) { sec.classList.toggle("open", on); sec.querySelector(".sethead").setAttribute("aria-expanded", on); }
const byHead = (re) => secs.find((s) => { const h = s.querySelector("h2"); return h && re.test(h.textContent); });
const COMFORT = byHead(/^Reading comfort/), VOICE = byHead(/^Voice/), USES = $("useSection"), SAY = byHead(/^Say it/), TYPED = byHead(/^Typed/);

// the small print of a key, folded away
const more = (label, ...nodes) => { const d = el("details", "keymore"); d.appendChild(el("summary", "", label)); nodes.filter(Boolean).forEach((n) => d.appendChild(n)); return d; };
const pay = el("section", "paysec"); pay.id = "paySection"; pay.appendChild(el("h2", "", "Keys and payments"));
function card(id, name, what, payUrl) {
  const c = el("div", "paycard"); c.id = id;
  const head = el("div", "payhead"); head.append(el("b", "", name), el("span", "paystate"));
  const a = el("a", "btn primary paygo", "Pay by UPI"); a.href = payUrl; a.target = "_blank"; a.rel = "noopener noreferrer";
  const keyBtn = btn("btn paykey", "Add key", () => openKeys(c, c.querySelector(".keybox").classList.contains("hidden")));
  const row = el("div", "payrow"); row.append(a, keyBtn);
  c.append(head, el("p", "paywhat", what), row);
  return c;
}
const openKeys = (c, on) => { c.querySelector(".keybox").classList.toggle("hidden", !on); c.querySelector(".paykey").setAttribute("aria-expanded", on); };
const gemCard = card("gemCard", "Gemini voice", "The expressive Indian narrator, proofreading and translation. Paid in advance: Google calls it credit.", PAY_GEMINI);
const gooCard = card("gooCard", "Google voice", "The standard voice, and reading photos. Free up to Google’s monthly limit; past it, Google sends a bill.", PAY_GOOGLE);
// the boxes and buttons are the ones Settings always had, moved here
function keyBox(c, sec, steps) {
  const box = el("div", "keybox hidden"), pair = sec.querySelector(".pair"), input = pair.querySelector("input");
  const paste = btn("btn primary keypaste", "Paste my key", async () => {
    let t = ""; try { t = (await navigator.clipboard.readText()).trim(); } catch (e) {}
    if (!/^[A-Za-z0-9_.\-]{20,200}$/.test(t)) { input.focus(); keySay(c, t ? "What you copied is not a key. Copy the key on Google’s page, then press this again." : "Press and hold in the box below, then choose Paste."); return; }
    input.value = t; saveAny(c, input);
  });
  box.append(steps, paste, pair); c.appendChild(box);
  const said = el("p", "keysaid hidden"); said.setAttribute("role", "status"); box.appendChild(said);
  return box;
}
const keySay = (c, t) => { const s = c.querySelector(".keysaid"); s.textContent = t || ""; s.classList.toggle("hidden", !t); };
const step = (html) => { const p = el("p", "keystep"); p.innerHTML = html; return p; };
const G = $("gemSection"), K = $("keySection");
const gBox = keyBox(gemCard, G, step('1. Open <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener noreferrer">Google’s key page</a> and copy your key.<br>2. Come back here and press the button.'));
const kBox = keyBox(gooCard, K, step('1. Open <a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noopener noreferrer">Google’s key page</a>, press “Show key” and copy it.<br>2. Come back here and press the button.'));
const gNotes = [...G.querySelectorAll(".keynote")], second = [...G.children].slice([...G.children].findIndex((x, n) => n && x.tagName === "H2"));
const gForget = $("forgetGem").parentElement;
second[0].className = "keysub"; second[0].removeAttribute("style");
gBox.append($("gemState"), gForget, more("About this key", gNotes[0]), more("A second key, for a free first key", ...second.slice(1)));
kBox.append($("keyState"), $("forgetKey").parentElement, more("Making a key for the first time", K.querySelector(".keysteps")), more("Where the key and your pages go", K.querySelector(".keynote"), $("usage")));
pay.append(gemCard, gooCard);
const upi = more("If Google asks for a card or bank account");
upi.classList.add("upihelp");
upi.appendChild(el("ol", "keysteps"));
["Press “Change” (or “Add payment method”) beside the card, and choose UPI.",
 "For Gemini, leave “Auto-reload” off. That is the part meant for cards; a single payment takes UPI.",
 "Choose the amount, press Pay, and Google shows a QR code for any UPI app.",
 "On the phone that shows the code: take a screenshot, then in your UPI app open Scan and choose the picture."].forEach((t) => upi.lastChild.appendChild(el("li", "", t)));
pay.append(el("p", "paynote", "Google’s own page opens. Sign in there with the Google account your keys belong to. The payment is between you and Google: Orator never sees it."), upi);
sheetEl.querySelector("header").after(pay);
[G, K].forEach((s) => s.remove());
gemCard.id = "gemSection"; gooCard.id = "keySection";         // the rest of the page still finds them by these names

// which section holds what: the voice keeps its choices, and the narrator's long account of itself folds away
if (VOICE) { const st = $("expressiveState"), at = el("span"); st.before(at); at.replaceWith(more("How the narrator is doing", st, $("checkGemini").parentElement, $("checkedGemini"))); }
if (USES) {                                        // the monthly stop belongs with what it costs
  const label = document.querySelector('label[for="setStop"]'), note = $("usesNote");
  note.before(label, $("setStop"), $("stopState"));
  [...USES.querySelectorAll("a.btn")].forEach((a) => a.parentElement.remove());
}
[[COMFORT, ""], [VOICE, "Voice and pace"], [USES, "Used so far, and the monthly limit"], [SAY, "Pronunciations"], [TYPED, ""]].forEach(([s, t]) => { if (s) foldUp(s, t); });

const pageStop = showStop;
showStop = function () { if (USES) unfold(USES, true); return pageStop.apply(this, arguments); };      // eslint-disable-line no-global-assign
function toPay(c, keys) {                          // Settings, at a voice's card
  document.querySelectorAll(".scrim.open").forEach((s) => s.classList.remove("open"));
  npClose();
  if (!$("settings").open) $("openSettings").click();
  if (keys) openKeys(c, true);
  setTimeout(() => c.scrollIntoView({ block: "start", behavior: "smooth" }), 60);
}
WEB.openKey = () => toPay(gooCard, !WEB.macKey);
$("webKey").onclick = () => WEB.openKey();
$("openSettings").addEventListener("click", () => { [COMFORT, VOICE, USES, SAY, TYPED].forEach((s) => s && unfold(s, false)); [gemCard, gooCard].forEach((c) => { openKeys(c, false); keySay(c, ""); }); document.querySelector("#settings").scrollTop = 0; }, true);

// one way in for any key: the engine asks Google what it is for, and keeps it there
async function saveAny(c, input) {
  const key = input.value.trim(); if (!key) return;
  const all = [...pay.querySelectorAll(".keybox .btn")]; all.forEach((b) => { b.disabled = true; });
  keySay(c, "Checking the key with Google…");
  try {
    const r = await (await post("/api/key-any", { key })).json();
    input.value = ""; audioCache.clear();
    const other = (r.saved === "gemini") !== (c === gemCard);
    keySay(c, other ? (r.saved === "gemini" ? "This is a Gemini key, so it is saved for the Gemini voice." : "This is a Google voice key, so it is saved for the Google voice.") : "Saved. " + r.note);
  } catch (e) { keySay(c, e.message); }
  all.forEach((b) => { b.disabled = false; });
  await refreshState(); $("openSettings").dispatchEvent(new Event("orator-keys")); if (WEB.onKeys) WEB.onKeys();
}
$("saveGem").onclick = () => saveAny(gemCard, $("gemKey"));
$("saveKey").onclick = () => saveAny(gooCard, $("key"));

// ------------------------------------------------------------------ 5. what each voice is doing, and when the credit runs out
const creditBar = el("div", "creditbar hidden"); creditBar.id = "creditBar"; creditBar.setAttribute("role", "status");
const creditText = el("span", "", "Your Gemini credit has run out, so the standard voice is reading.");
const creditPay = el("a", "btn primary", "Add credit"); creditPay.href = PAY_GEMINI; creditPay.target = "_blank"; creditPay.rel = "noopener noreferrer";
creditBar.append(creditText, creditPay, btn("btn credit2", "I have paid", () => tryAgain()), btn("creditx", "×", () => { creditBar.classList.add("hidden"); said = true; }));
creditBar.lastChild.setAttribute("aria-label", "Put this notice away");
line.before(creditBar);
let said = false;
async function tryAgain() {
  const b = creditBar.querySelector(".credit2"); b.disabled = true; creditText.textContent = "Asking Google…";
  let t = ""; try { t = (await (await post("/api/gemini-check", {})).json()).lines.join(" "); } catch (e) { t = e.message; }
  b.disabled = false; audioCache.clear(); await refreshState();
  if (!creditBar.classList.contains("hidden")) creditText.textContent = /run out/.test(t) ? "Google still shows no credit. A UPI payment can take a few minutes to arrive." : t;
  else say("Gemini is reading again.");
}
const state = (c, text, kind) => { const s = c.querySelector(".paystate"); s.textContent = text; s.className = "paystate " + (kind || ""); };
function paintPay(s) {
  const ex = s.expressive || {}, left = Math.max(0, 1000000 - s.used), over = s.used >= s.guard - 5000;
  state(gemCard, !ex.key ? "No key yet" : ex.credit ? "Credit has run out" : ex.on === false ? "Switched off in Voice" : ex.resting ? "Resting: " + ex.why : ex.paid1 || ex.key2 ? "Working, on your credit" : "Working, on the free allowance", !ex.key || ex.credit ? "bad" : ex.resting ? "" : "ok");
  state(gooCard, !s.hasKey ? "No key yet" : over ? "Stopped at your monthly limit" : "Working · " + (left ? left.toLocaleString("en-IN") + " free characters left this month" : "past the free amount"), !s.hasKey || over ? "bad" : "ok");
  const mac = !!(s.macKey || WEB.macKey);
  [[gemCard, ex.key], [gooCard, s.hasKey]].forEach(([c, has]) => {
    const k = c.querySelector(".paykey"); k.textContent = mac && c === gooCard ? "About the key" : has ? "Change key" : "Add key";
    k.classList.toggle("primary", !has); c.querySelector(".paygo").classList.toggle("primary", !!(c === gemCard ? ex.credit : has && !left)); c.querySelector(".paygo").classList.toggle("hidden", !has);
  });
  const show = !!ex.credit && ex.on !== false && !said;
  if (show && creditBar.classList.contains("hidden")) creditText.textContent = "Your Gemini credit has run out, so the standard voice is reading.";
  creditBar.classList.toggle("hidden", !show);
  $("openSettings").classList.toggle("alert", !!ex.credit && ex.on !== false);
  if (!ex.credit) said = false;
}
const pageUses = paintUses;
paintUses = function (s) { const out = pageUses.apply(this, arguments); paintPay(s); return out; };      // eslint-disable-line no-global-assign

// ---------------------------------------------------------------- a better voice from Google (1 Jan 2027)
// About once a day the app looks at Google's list of models (free, nothing of the reader's is sent). A newer voice is offered
// here and in Settings, with both voices to hear. It never changes by itself.
const NEWS = "orator-voice-news", news = () => { try { return JSON.parse(localStorage.getItem(NEWS)) || {}; } catch (e) { return {}; } };
const keepNews = (n) => { try { localStorage.setItem(NEWS, JSON.stringify(n)); } catch (e) { /* asked again next time */ } };
const hearBoth = () => btn("btn hearboth", "Hear both", () => compare()), useIt = () => btn("btn primary useit", "Use the new voice", () => choose(offered && offered.id));
const newsBar = el("button", "noteline newsline hidden"), newsText = el("span", "nt"); newsBar.id = "newsBar"; newsBar.type = "button";      // one line on the front page; the reading is left alone
newsBar.append(el("span", "nd"), newsText, el("span", "nv", "Hear it"));
newsBar.onclick = () => { if (!$("settings").open) $("openSettings").click(); if (VOICE) unfold(VOICE, true); setTimeout(() => newsRow.scrollIntoView({ block: "end", behavior: "smooth" }), 80); };
$("recent").before(newsBar);
const newsRow = el("div", "newsrow"), rowText = el("p", "keynote"), rowSaid = el("p", "keynote newssaid"), rowBtns = el("div", "newsbtns");
const rowBack = btn("btn", "Go back to the earlier voice", () => choose(""));
const rowAsk = btn("btn", "Look for a newer voice", async () => { rowAsk.disabled = true; rowText.textContent = "Asking Google…"; const ok = await askVoices(true); rowAsk.disabled = false; if (!ok) rowText.textContent = "Google’s list could not be had just now. Try again later."; });
const rowNot = btn("btn", "Not now", () => { const n = news(); n.put = (n.put || []).concat(offered ? offered.id : []); keepNews(n); paintNews(); });
rowBtns.append(hearBoth(), useIt(), rowNot, rowBack, rowAsk); newsRow.append(rowText, rowSaid, rowBtns);
if (VOICE) VOICE.append(newsRow);
let offered = null, voiceNow = { chosen: "", main: "3.8 Flash" };
function paintNews() {
  const n = news();
  offered = (n.found || []).find((m) => m.id !== voiceNow.chosen) || null;
  if (offered && voiceNow.chosen && (n.found || []).findIndex((m) => m.id === voiceNow.chosen) >= 0 && (n.found || []).findIndex((m) => m.id === voiceNow.chosen) < n.found.indexOf(offered)) offered = null;      // older than the one in use
  const mine = voiceNow.chosen ? ((n.found || []).find((m) => m.id === voiceNow.chosen) || { name: voiceNow.chosen }).name : voiceNow.main;
  newsText.textContent = offered ? "A newer voice is out: Gemini " + offered.name : "";
  newsBar.classList.toggle("hidden", !offered || (n.put || []).includes(offered.id));
  const day = n.t ? new Date(n.t).toLocaleDateString("en-IN", { day: "numeric", month: "long" }) : "";
  rowText.textContent = offered ? "A newer voice is out: Gemini " + offered.name + ". You are listening to " + mine + ". Google may charge a different rate for it."
    : "Your voice is Gemini " + mine + (n.t ? ", the newest Google offers for reading. Checked " + day + "; the app checks again by itself and tells you when there is a better one." : ". The app looks for a newer one about once a day, and tells you.");
  newsRow.querySelectorAll(".hearboth, .useit").forEach((b) => b.classList.toggle("hidden", !offered));
  rowNot.classList.toggle("hidden", newsBar.classList.contains("hidden"));
  rowBack.classList.toggle("hidden", !voiceNow.chosen);
}
const tellNews = (t) => { rowSaid.textContent = t; };
async function compare() {
  if (!offered) return;
  const both = [...document.querySelectorAll(".hearboth")], lang = { hinglish: "hg", hindi: "hi", bengali: "bn" }[readLang()] || "en", was = offered;
  both.forEach((x) => { x.disabled = true; }); pauseReading();
  try {
    tellNews("Having one sentence read in both voices…");
    const clips = [];
    for (const model of [voiceNow.chosen, was.id]) clips.push(await window.webTone(URL.createObjectURL(await (await post("/api/voice-try", { model, lang })).blob())));
    for (const [i, src] of clips.entries()) {
      tellNews(i ? "Now the new voice, " + was.name + "." : "First, the voice you have.");
      await new Promise((done, bad) => { sampler.onended = done; sampler.onerror = () => bad(new Error("The sample would not play.")); sampler.src = src; sampler.play().catch(bad); });
      await new Promise((r) => setTimeout(r, 500));
    }
    tellNews("That was the new one second. Keep whichever you like better.");
  } catch (e) { tellNews(e.message); }
  sampler.onended = sampler.onerror = null;
  both.forEach((x) => { x.disabled = false; });
}
function pauseReading() { if (playing) pausePlayback("Paused while you hear the two voices."); }
async function choose(model) {
  if (model === null || model === undefined) return;
  S.voiceModel = model; audioCache.clear(); await saveSettings(); await refreshState(); tellNews("");
  say(model ? "The new voice reads from the next article you open or play." : "The earlier voice is back.");
}
async function askVoices(now, pretend) {
  const n = news();
  if (!now && (navigator.onLine === false || Date.now() - (n.t || 0) < 20 * 3600e3)) return false;
  try {
    const r = await (await post("/api/voice-news", pretend ? { pretend } : {})).json();
    if (!r.asked) return false;
    keepNews(Object.assign(news(), { t: Date.now(), found: r.new })); paintNews(); return true;
  } catch (e) { return false; }
}
const payState = paintPay;
paintPay = function (s) { payState(s); const ex = s.expressive || {}; voiceNow = { chosen: ex.chosen || "", main: ex.main || "3.8 Flash" }; paintNews(); if (ex.key) setTimeout(() => { if (!playing) askVoices(false); }, 15000); };      // eslint-disable-line no-func-assign
window.webHome = { askVoices, openArts, goTo, goList, topmost, paintNotes };
refreshState().catch(() => {});
})();
