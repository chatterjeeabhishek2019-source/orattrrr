/* Orator web, 17 Dec 2026: a brighter voice. Loaded last.
   The user heard the voice as heavy on bass and short of treble, "like a phone call". The app itself changed nothing:
   Google's standard voice (translations, and paragraphs with figures) comes with 3 to 8 dB less treble than the Gemini
   voice. So each clip is measured, and given only the treble it lacks, with a little bass taken away; its loudness stays
   the same, so the music sits under it as before. The clip itself is reworked before the player gets it: nothing is
   added between the player and the phone, so playing with the phone locked is not affected.
   Clips are kept (engine, "Ready with no signal") as Google made them, and brightened as they are played. */
(() => {
"use strict";
// bass: dB taken off below about 200 Hz. presence (2.5-5 kHz) and air (above 5 kHz): how loud they should be, in dB
// against the body of the voice (160-1250 Hz). most: the most that is ever added.
const TONES = {
  bright: { bass: -4, presence: -13.5, air: -14, most: 9 },
  clear: { bass: -2, presence: -16.5, air: -17.5, most: 6 },
  off: null,
};
const TKEY = "orattrrr.tone";
let tone = "bright";
try { const t = localStorage.getItem(TKEY); if (t && t in TONES) tone = t; } catch (e) {}

// ------------------------------------------------------------------ the filters (the usual "cookbook" equaliser shapes)
function coef(kind, f, rate, q, gain) {
  const w = 2 * Math.PI * f / rate, c = Math.cos(w), al = Math.sin(w) / (2 * q), A = Math.pow(10, (gain || 0) / 40), r = 2 * Math.sqrt(A) * al;
  let b0, b1, b2, a0, a1, a2;
  if (kind === "lp") { b1 = 1 - c; b0 = b2 = b1 / 2; a0 = 1 + al; a1 = -2 * c; a2 = 1 - al; }
  else if (kind === "hp") { b1 = -(1 + c); b0 = b2 = (1 + c) / 2; a0 = 1 + al; a1 = -2 * c; a2 = 1 - al; }
  else if (kind === "peak") { b0 = 1 + al * A; b1 = a1 = -2 * c; b2 = 1 - al * A; a0 = 1 + al / A; a2 = 1 - al / A; }
  else {
    const s = kind === "low" ? 1 : -1;
    b0 = A * ((A + 1) - s * (A - 1) * c + r); b1 = s * 2 * A * ((A - 1) - s * (A + 1) * c); b2 = A * ((A + 1) - s * (A - 1) * c - r);
    a0 = (A + 1) + s * (A - 1) * c + r; a1 = -s * 2 * ((A - 1) + s * (A + 1) * c); a2 = (A + 1) + s * (A - 1) * c - r;
  }
  return [b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0];
}
function run(x, [b0, b1, b2, a1, a2], y) {
  let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
  for (let i = 0; i < x.length; i++) { const v = x[i], o = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2; x2 = x1; x1 = v; y2 = y1; y1 = o; y[i] = o; }
  return y;
}
const power = (x) => { let s = 0; for (let i = 0; i < x.length; i++) s += x[i] * x[i]; return s / Math.max(1, x.length); };
const dB = (p) => 10 * Math.log10(p + 1e-12);
function band(x, rate, from, to) {
  const y = new Float32Array(x.length);
  run(x, coef("hp", from, rate, .54, 0), y); run(y, coef("hp", from, rate, 1.31, 0), y);
  if (to) { run(y, coef("lp", to, rate, .54, 0), y); run(y, coef("lp", to, rate, 1.31, 0), y); }
  return power(y);
}
let last = null;                                   // what the last full paragraph needed: a very short clip uses the same
function brighten(x, rate, name) {
  const T = TONES[name]; if (!T || rate < 16000) return x;
  const limit = (v) => Math.max(0, Math.min(T.most, v));
  let need;
  if (x.length < rate * 2.5) need = last && last.name === name ? last : { presence: limit(5), air: limit(5) };
  else {
    const n = Math.min(x.length, rate * 12), at = (x.length - n) >> 1, part = x.subarray(at, at + n);
    const body = dB(band(part, rate, 160, 1250));
    need = last = { name, presence: limit(T.presence - (dB(band(part, rate, 2500, 5000)) - body)), air: limit(T.air - (dB(band(part, rate, 5000, 0)) - body)) };
  }
  const y = new Float32Array(x.length);
  run(x, coef("low", 220, rate, .7, T.bass), y);
  if (need.presence > .3) run(y, coef("peak", 3500, rate, .9, need.presence), y);
  if (need.air > .3) run(y, coef("high", 6000, rate, .7, need.air - need.presence * .25), y);
  const g = Math.sqrt(power(x) / (power(y) + 1e-12));                  // as loud as before
  for (let i = 0; i < y.length; i++) y[i] *= g;
  return tame(y, rate);
}
// The few peaks that would clip are turned down smoothly for a moment (2 ms in, 60 ms out); the rest is left alone.
function tame(y, rate) {
  const TOP = .96, n = y.length; let over = false;
  for (let i = 0; i < n && !over; i++) over = Math.abs(y[i]) > TOP;
  if (!over) return y;
  const k = new Float32Array(n), out = 1 - Math.exp(-1 / (rate * .06)), into = 1 - Math.exp(-1 / (rate * .002));
  for (let i = 0, e = 1; i < n; i++) { const a = Math.abs(y[i]); e += (1 - e) * out; if (a * e > TOP) e = TOP / a; k[i] = e; }
  for (let i = n - 1, e = 1; i >= 0; i--) { e += (1 - e) * into; if (k[i] < e) e = k[i]; y[i] *= e; }
  return y;
}
// a WAV clip (16-bit, one channel) -> the same clip, brighter; anything else is left as it is (null)
function brightWav(buf, name) {
  const v = new DataView(buf); let pos = 12, rate = 0, ok = false;
  if (v.byteLength < 46 || v.getUint32(0) !== 0x52494646) return null;
  while (pos + 8 <= v.byteLength) {
    const id = v.getUint32(pos), size = v.getUint32(pos + 4, true);
    if (id === 0x666d7420) { ok = v.getUint16(pos + 8, true) === 1 && v.getUint16(pos + 10, true) === 1 && v.getUint16(pos + 22, true) === 16; rate = v.getUint32(pos + 12, true); }
    else if (id === 0x64617461) {
      if (!ok) return null;
      const n = Math.floor(Math.min(size, v.byteLength - pos - 8) / 2), x = new Float32Array(n), out = buf.slice(0), w = new DataView(out);
      for (let i = 0; i < n; i++) x[i] = v.getInt16(pos + 8 + i * 2, true) / 32768;
      const y = brighten(x, rate, name);
      for (let i = 0; i < n; i++) w.setInt16(pos + 8 + i * 2, Math.max(-32768, Math.min(32767, Math.round(y[i] * 32768))), true);
      return out;
    }
    pos += 8 + size + (size & 1);
  }
  return null;
}
// 29 Dec 2026: the clip in two equal channels, like the music and the quiet sounds. Chrome gives mono and stereo sounds an
// output each; with one kind only, the voice always goes out at the full rate of the one output (see webHum).
function twoChannels(buf) {
  const v = new DataView(buf); let pos = 12, rate = 0;
  if (v.byteLength < 46 || v.getUint32(0) !== 0x52494646) return null;
  while (pos + 8 <= v.byteLength) {
    const id = v.getUint32(pos), size = v.getUint32(pos + 4, true);
    if (id === 0x666d7420) { if (v.getUint16(pos + 8, true) !== 1 || v.getUint16(pos + 10, true) !== 1 || v.getUint16(pos + 22, true) !== 16) return null; rate = v.getUint32(pos + 12, true); }
    else if (id === 0x64617461) {
      if (!rate) return null;
      const n = Math.floor(Math.min(size, v.byteLength - pos - 8) / 2), out = new ArrayBuffer(44 + n * 4), w = new DataView(out);
      [[0, 0x52494646], [8, 0x57415645], [12, 0x666d7420], [36, 0x64617461]].forEach(([o, x]) => w.setUint32(o, x));
      w.setUint32(4, 36 + n * 4, true); w.setUint32(16, 16, true); w.setUint16(20, 1, true); w.setUint16(22, 2, true); w.setUint32(24, rate, true);
      w.setUint32(28, rate * 4, true); w.setUint16(32, 4, true); w.setUint16(34, 16, true); w.setUint32(40, n * 4, true);
      const from = new Int16Array(buf.slice(pos + 8, pos + 8 + n * 2)), to = new Int16Array(out, 44);
      for (let i = 0; i < n; i++) to[2 * i] = to[2 * i + 1] = from[i];
      return out;
    }
    pos += 8 + size + (size & 1);
  }
  return null;
}
if (typeof window === "undefined" || !window.document) { globalThis.brightWav = brightWav; globalThis.twoChannels = twoChannels; return; }      // the sound test

// ------------------------------------------------------------------ in the app
// Only the last few brightened clips are kept (it takes a moment to make one again); the one playing is never dropped.
const made = new Map(), KEEP = 6;
function toned(url) {
  const name = tone, k = name + "|" + url;
  if (made.has(k)) { const p = made.get(k); made.delete(k); made.set(k, p); return p; }
  const p = fetch(url).then((r) => r.arrayBuffer()).then((b) => { const out = twoChannels((TONES[name] && brightWav(b, name)) || b); return out ? URL.createObjectURL(new Blob([out], { type: "audio/wav" })) : url; })
    .catch(() => url);                              // never lose a paragraph for its tone
  made.set(k, p);
  for (const [old, q] of made) {
    if (made.size <= KEEP) break;
    made.delete(old);
    q.then((u) => { if (u !== old.slice(old.indexOf("|") + 1)) setTimeout(() => { if (player.src !== u) URL.revokeObjectURL(u); }, 60000); });
  }
  return p;
}
const rawFetch = fetchAudio;
window.webRaw = rawFetch;                          // as Google made it: for getting paragraphs ahead, and for keeping
fetchAudio = function (i) { return rawFetch(i).then(toned); };       // eslint-disable-line no-global-assign
player.addEventListener("playing", () => {         // the next paragraph is brightened while this one is read
  if (interlude || qpos < 0 || qpos + 1 >= queue.length) return;
  const p = audioCache.get(audioKey(queue[qpos + 1]));
  if (p) p.then(toned).catch(() => {});
});

// Settings, Voice: Tone. "Hear it" plays in the tone chosen.
const label = el("label", "f", "Tone"), pick = el("select");
label.htmlFor = pick.id = "setTone";
[["bright", "Bright: more treble, less bass"], ["clear", "A little brighter"], ["off", "As Google sends it"]].forEach(([v, t]) => pick.appendChild(new Option(t, v)));
pick.value = tone;
document.querySelector('label[for="setPace"]').before(label, pick);
pick.onchange = () => { tone = pick.value; try { localStorage.setItem(TKEY, tone); } catch (e) {} say("The new tone is heard from the next paragraph."); };
window.webTone = toned;
})();
