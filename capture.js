/* Orattrrr camera: take photos of a page from inside the app.
 *
 *   OratrrCapture.open({ onDone: (files) => ... })     files: JPEG File objects, full camera resolution
 *
 * Guided: it watches the live picture and says what to do (point at the page, hold steady,
 * waiting for focus). When the picture is steady and sharp it takes the photo by itself;
 * the big button takes one by hand. Several photos can be taken (one per column or article).
 * Runs entirely in the browser; nothing is sent anywhere until the photos are opened.
 * Plain script, no libraries, so the same file can be used by a website later.
 */
(function () {
  "use strict";

  const MOTION_MAX = 3.0;        // mean change per pixel (0-255) between two looks that still counts as steady
  const SHARP_FRACTION = 0.8;    // sharp enough = at least this much of the best seen in the last few seconds
  const STEADY_TICKS = 5;        // consecutive good looks (~0.6 s) before the photo is taken
  const TICK_MS = 120;
  const MIN_EDGES = 0.02;        // below this the camera is not looking at printed text

  // ---------------------------------------------------------------- measuring (also used by tests)

  /** gray: Uint8ClampedArray of w*h grey values. Returns how crisp the picture is (variance of the
   *  Laplacian: high = crisp) and how much of it is edges (printed text is full of them). */
  function measure(gray, w, h) {
    let sum = 0, sum2 = 0, n = 0, edges = 0;
    for (let y = 1; y < h - 1; y++) {
      const row = y * w;
      for (let x = 1; x < w - 1; x++) {
        const i = row + x;
        const lap = gray[i - 1] + gray[i + 1] + gray[i - w] + gray[i + w] - 4 * gray[i];
        sum += lap; sum2 += lap * lap; n++;
        const gx = gray[i + 1] - gray[i - 1], gy = gray[i + w] - gray[i - w];
        if (gx * gx + gy * gy > 400) edges++;          // gradient above ~20
      }
    }
    const mean = sum / n;
    return { sharp: sum2 / n - mean * mean, edges: edges / n };
  }

  function motion(a, b) {
    if (!a || !b || a.length !== b.length) return 99;
    let d = 0;
    for (let i = 0; i < a.length; i += 3) d += Math.abs(a[i] - b[i]);
    return d / Math.ceil(a.length / 3);
  }

  /** The guidance for one look. history: sharpness values over the last few seconds. */
  function judge(look, history) {
    const best = Math.max.apply(null, history.concat([look.sharp]));
    // Nothing like print in view. But a page that was in view a moment ago and is now only
    // blurred (the camera hunting for focus) is not "no page".
    const seenPage = Math.max.apply(null, history.concat([0])) > 500;
    if (look.edges < MIN_EDGES) return { state: seenPage ? "focus" : "nopage", best };
    if (look.motion > MOTION_MAX) return { state: "move", best };
    if (look.sharp < SHARP_FRACTION * best) return { state: "focus", best };
    return { state: "good", best };
  }

  const MESSAGES = {
    start: "Starting the camera…",
    nopage: "Point the camera at the page",
    move: "Hold steady",
    focus: "Waiting for focus…",
    steady: "Good. Keep still…",
    go: "Taking the photo",
  };

  // ---------------------------------------------------------------- the screen

  const CSS = `
  #oc-back{position:fixed;inset:0;z-index:1000;background:#0a0a0b;color:#ecebe7;display:flex;flex-direction:column;font-family:"Jost","Futura",system-ui,sans-serif;animation:oc-in .5s cubic-bezier(.22,1,.36,1)}
  @keyframes oc-in{from{opacity:0}}
  #oc-back *{box-sizing:border-box}
  #oc-top{display:flex;align-items:center;justify-content:space-between;padding:14px 18px;padding-top:max(14px,env(safe-area-inset-top));gap:10px}
  #oc-top b{font:400 22px/1.1 "Bodoni Moda","Didot",Georgia,serif;letter-spacing:-.005em}
  #oc-close,#oc-bar button,#oc-bar label.b{font:500 10.5px/1 "Jost","Futura",system-ui,sans-serif;letter-spacing:.22em;text-transform:uppercase;color:#ecebe7;background:none;border:1px solid rgba(236,235,231,.2);border-radius:0;padding:0 16px;min-height:44px;display:inline-flex;align-items:center;cursor:pointer;transition:border-color .3s,background .3s}
  #oc-close:hover,#oc-bar button:hover:not(:disabled),#oc-bar label.b:hover{border-color:rgba(236,235,231,.6)}
  #oc-stage{position:relative;flex:1;min-height:0;display:flex;align-items:center;justify-content:center;background:#000;overflow:hidden}
  #oc-video{max-width:100%;max-height:100%;object-fit:contain}
  #oc-guide{--c:rgba(236,235,231,.75);position:absolute;inset:6% 8%;pointer-events:none;transition:transform .5s cubic-bezier(.22,1,.36,1);
    background:linear-gradient(var(--c),var(--c)) 0 0/30px 1px,linear-gradient(var(--c),var(--c)) 0 0/1px 30px,
      linear-gradient(var(--c),var(--c)) 100% 0/30px 1px,linear-gradient(var(--c),var(--c)) 100% 0/1px 30px,
      linear-gradient(var(--c),var(--c)) 0 100%/30px 1px,linear-gradient(var(--c),var(--c)) 0 100%/1px 30px,
      linear-gradient(var(--c),var(--c)) 100% 100%/30px 1px,linear-gradient(var(--c),var(--c)) 100% 100%/1px 30px;background-repeat:no-repeat}
  #oc-guide.good{--c:#c9b58c;transform:scale(.985)}
  #oc-guide.bad{--c:#d6b16c}
  #oc-msg{position:absolute;left:50%;top:18px;transform:translateX(-50%);max-width:92%;background:rgba(10,10,11,.6);-webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px);padding:11px 20px;border:1px solid rgba(236,235,231,.14);font:italic 400 19px/1.3 "Newsreader",Georgia,serif;text-align:center;transition:color .3s,border-color .3s}
  #oc-msg.good{border-color:#c9b58c;color:#c9b58c}
  #oc-flash{position:absolute;inset:0;background:#fff;opacity:0;pointer-events:none;transition:opacity .25s}
  #oc-meter{height:1px;background:rgba(236,235,231,.1)}
  #oc-meter i{display:block;height:100%;width:0;background:#c9b58c;transition:width .12s,background .12s}
  #oc-bar{display:flex;align-items:center;justify-content:center;gap:16px;padding:14px 16px;padding-bottom:max(16px,env(safe-area-inset-bottom));flex-wrap:wrap}
  #oc-bar button:disabled{opacity:.35;cursor:default}
  #oc-bar .primary{background:#ecebe7;color:#0a0a0b;border-color:#ecebe7}
  #oc-bar .primary:hover:not(:disabled){background:#fff}
  #oc-shutter{position:relative;width:74px;height:74px;min-height:0!important;border-radius:50%!important;border:1px solid rgba(236,235,231,.85)!important;background:transparent!important;padding:0!important}
  #oc-shutter::after{content:"";position:absolute;inset:6px;border-radius:50%;background:#ecebe7;transition:transform .2s cubic-bezier(.22,1,.36,1)}
  #oc-shutter:active::after{transform:scale(.88)}
  #oc-shots{display:flex;gap:10px;padding:10px 14px 8px;overflow-x:auto;min-height:0}
  #oc-shots .shot{position:relative;flex:none}
  #oc-shots img{height:64px;border-radius:0;border:1px solid rgba(236,235,231,.22);display:block}
  #oc-shots .shot.soft img{border-color:#d6b16c}
  #oc-shots button{position:absolute;top:-7px;right:-7px;width:22px;height:22px;border-radius:50%;border:1px solid rgba(236,235,231,.45);background:#0a0a0b;color:#ecebe7;font-size:12px;line-height:20px;padding:0;cursor:pointer}
  #oc-note{padding:0 18px 10px;font:italic 400 15px/1.45 "Newsreader",Georgia,serif;color:rgba(236,235,231,.6);text-align:center}
  #oc-back label.tick{display:flex;align-items:center;gap:8px;font:500 10.5px/1 "Jost","Futura",system-ui,sans-serif;letter-spacing:.2em;text-transform:uppercase;color:rgba(236,235,231,.72);cursor:pointer}
  #oc-back input[type=checkbox]{width:16px;height:16px;margin:0;accent-color:#c9b58c}
  @media (prefers-reduced-motion:reduce){#oc-back,#oc-guide,#oc-shutter::after{animation:none;transition:none}}
  `;

  function h(tag, attrs, text) {
    const e = document.createElement(tag);
    if (attrs) for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (text != null) e.textContent = text;
    return e;
  }

  function beep(ctx, freq, ms) {
    try {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = freq; g.gain.value = 0.08;
      o.connect(g); g.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + ms / 1000);
    } catch (e) { /* no sound is fine */ }
  }

  function supported() {
    return !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  }

  function open(opts) {
    opts = opts || {};
    const onDone = opts.onDone || function () {};
    if (document.getElementById("oc-back")) return;
    if (!document.getElementById("oc-css")) { const s = h("style"); s.id = "oc-css"; s.textContent = CSS; document.head.appendChild(s); }

    const back = h("div", { id: "oc-back", role: "dialog", "aria-modal": "true", "aria-label": "Take a photo of the page" });
    const top = h("div", { id: "oc-top" });
    top.appendChild(h("b", null, "Take photos of the page"));
    const close = h("button", { id: "oc-close", type: "button", "aria-label": "Close camera" }, "Close");
    top.appendChild(close);
    const stage = h("div", { id: "oc-stage" });
    const video = h("video", { id: "oc-video", playsinline: "", muted: "", autoplay: "" });
    video.muted = true;
    const guide = h("div", { id: "oc-guide" });
    const msg = h("div", { id: "oc-msg", "aria-live": "polite" }, MESSAGES.start);
    const flash = h("div", { id: "oc-flash" });
    stage.append(video, guide, msg, flash);
    const meter = h("div", { id: "oc-meter" }); const meterFill = h("i"); meter.appendChild(meterFill);
    const shots = h("div", { id: "oc-shots" });
    const note = h("div", { id: "oc-note" }, "Fill the frame with one column or article, flat and well lit. Take one photo per part of the page.");
    const bar = h("div", { id: "oc-bar" });
    const torchBtn = h("button", { type: "button" }, "Light"); torchBtn.style.display = "none";
    const shutter = h("button", { id: "oc-shutter", type: "button", "aria-label": "Take photo" });
    const autoLab = h("label", { class: "tick" }); const auto = h("input", { type: "checkbox" }); auto.checked = true;
    autoLab.append(auto, document.createTextNode("Take it for me"));
    const voiceLab = h("label", { class: "tick" }); const voice = h("input", { type: "checkbox" }); voice.checked = !!window.speechSynthesis;
    voiceLab.append(voice, document.createTextNode("Speak instructions"));
    if (!window.speechSynthesis) voiceLab.style.display = "none";
    const nativeLab = h("label", { class: "b" }, "Phone camera");
    const nativeIn = h("input", { type: "file", accept: "image/*", capture: "environment" }); nativeIn.style.display = "none";
    nativeLab.appendChild(nativeIn);
    const done = h("button", { type: "button", class: "primary" }, "Use these photos"); done.disabled = true;
    bar.append(autoLab, voiceLab, torchBtn, shutter, nativeLab, done);
    back.append(top, stage, meter, shots, note, bar);
    document.body.appendChild(back);

    const taken = [];            // {file, url, soft}
    let stream = null, track = null, imageCapture = null, timer = null, closed = false;
    let audio = null, lastSpoken = "", lastSpokenAt = 0;
    const history = [], canvas = h("canvas"), cx = canvas.getContext("2d", { willReadFrequently: true });
    let prevGray = null, stable = 0, lastShot = 0, openedAt = Date.now(), busy = false, torchOn = false;

    function say(text, kind) {
      msg.textContent = text; msg.className = kind === "good" ? "good" : "";
      guide.className = kind === "good" ? "good" : kind === "bad" ? "bad" : "";
      if (voice.checked && window.speechSynthesis && text !== lastSpoken && Date.now() - lastSpokenAt > 2500) {
        try { speechSynthesis.cancel(); speechSynthesis.speak(new SpeechSynthesisUtterance(text.replace("…", ""))); } catch (e) { /* ignore */ }
        lastSpoken = text; lastSpokenAt = Date.now();
      }
    }

    function refreshShots() {
      shots.innerHTML = "";
      taken.forEach((t, i) => {
        const w = h("div", { class: "shot" + (t.soft ? " soft" : ""), title: t.soft ? "This one may be blurry. Retake it if the text is not sharp." : "" });
        const im = h("img", { src: t.url, alt: "Photo " + (i + 1) });
        const x = h("button", { type: "button", "aria-label": "Remove photo " + (i + 1) }, "×");
        x.onclick = () => { URL.revokeObjectURL(t.url); taken.splice(i, 1); refreshShots(); };
        w.append(im, x); shots.appendChild(w);
      });
      done.disabled = taken.length === 0;
      done.textContent = taken.length ? "Use " + (taken.length === 1 ? "this photo" : "these " + taken.length + " photos") : "Use these photos";
    }

    function stop() {
      closed = true;
      clearInterval(timer);
      if (stream) stream.getTracks().forEach((t) => t.stop());
      try { speechSynthesis.cancel(); } catch (e) { /* ignore */ }
      window.removeEventListener("keydown", onKey, true);
      taken.forEach((t) => URL.revokeObjectURL(t.url));
      back.remove();
    }
    function onKey(e) {
      if (e.key === "Escape") { e.preventDefault(); stop(); }
      else if ((e.key === " " || e.key === "Enter") && document.activeElement === document.body) { e.preventDefault(); shoot(true); }
    }
    window.addEventListener("keydown", onKey, true);
    close.onclick = stop;

    async function addBlob(blob, soft) {
      // Re-draw through a canvas: this applies the phone's rotation, so the photo is upright
      // wherever it is opened, and keeps the camera's full pixel size.
      let bmp;
      try { bmp = await createImageBitmap(blob); } catch (e) { bmp = null; }
      let out = blob;
      if (bmp) {
        const c = h("canvas"); c.width = bmp.width; c.height = bmp.height;
        c.getContext("2d").drawImage(bmp, 0, 0);
        out = await new Promise((r) => c.toBlob(r, "image/jpeg", 0.95));
        bmp.close && bmp.close();
      }
      const file = new File([out], "photo-" + (taken.length + 1) + ".jpg", { type: "image/jpeg" });
      taken.push({ file, url: URL.createObjectURL(file), soft: !!soft });
      refreshShots();
    }

    async function shoot(byHand) {
      if (busy || closed || !stream) return;
      busy = true; lastShot = Date.now(); stable = 0;
      try {
        let blob = null;
        if (imageCapture) {
          try {
            const caps = await imageCapture.getPhotoCapabilities();
            const s = {};
            if (caps.imageWidth && caps.imageHeight) { s.imageWidth = caps.imageWidth.max; s.imageHeight = caps.imageHeight.max; }
            blob = await imageCapture.takePhoto(s);
          } catch (e) { blob = null; }
        }
        let soft = false;
        if (!blob) {
          const c = h("canvas"); c.width = video.videoWidth; c.height = video.videoHeight;
          c.getContext("2d").drawImage(video, 0, 0);
          blob = await new Promise((r) => c.toBlob(r, "image/jpeg", 0.95));
        }
        const last = history.length ? history[history.length - 1] : 0, best = Math.max.apply(null, history.concat([1]));
        soft = byHand && last < 0.6 * best;
        flash.style.opacity = "0.85"; setTimeout(() => { flash.style.opacity = "0"; }, 120);
        if (audio) beep(audio, 880, 90);
        await addBlob(blob, soft);
        say(taken.length + (taken.length === 1 ? " photo taken. " : " photos taken. ") + "Take another part of the page, or press Use.", "good");
      } finally { busy = false; }
    }
    shutter.onclick = () => shoot(true);

    done.onclick = () => { const files = taken.map((t) => t.file); stop(); onDone(files); };

    nativeIn.onchange = async () => {
      for (const f of nativeIn.files) await addBlob(f, false);
      nativeIn.value = "";
    };

    torchBtn.onclick = async () => {
      torchOn = !torchOn;
      try { await track.applyConstraints({ advanced: [{ torch: torchOn }] }); torchBtn.textContent = torchOn ? "Light on" : "Light"; } catch (e) { torchOn = false; }
    };

    function tick() {
      if (closed || busy || !video.videoWidth) return;
      const w = 480, hh = Math.round(480 * video.videoHeight / video.videoWidth);
      if (canvas.width !== w) { canvas.width = w; canvas.height = hh; }
      cx.drawImage(video, 0, 0, w, hh);
      const px = cx.getImageData(0, 0, w, hh).data, gray = new Uint8ClampedArray(w * hh);
      for (let i = 0, j = 0; i < px.length; i += 4, j++) gray[j] = (px[i] * 77 + px[i + 1] * 150 + px[i + 2] * 29) >> 8;
      const m = measure(gray, w, hh);
      const look = { sharp: m.sharp, edges: m.edges, motion: motion(prevGray, gray) };
      prevGray = gray;
      const verdict = judge(look, history);
      history.push(m.sharp); if (history.length > 25) history.shift();
      meterFill.style.width = Math.round(100 * Math.min(1, m.sharp / (verdict.best || 1))) + "%";
      meterFill.style.background = verdict.state === "good" ? "#c9b58c" : "rgba(236,235,231,.45)";
      if (verdict.state === "good") {
        stable++;
        const ready = stable >= STEADY_TICKS;
        say(ready ? MESSAGES.go : MESSAGES.steady, "good");
        if (ready && auto.checked && Date.now() - lastShot > 2500 && Date.now() - openedAt > 1500) shoot(false);
      } else {
        stable = 0;
        say(MESSAGES[verdict.state], "bad");
      }
    }

    async function start() {
      if (!supported()) {
        say("This browser cannot open the camera here. Use “Phone camera app” below.");
        shutter.disabled = true; auto.disabled = true; return;
      }
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: "environment" }, width: { ideal: 4096 }, height: { ideal: 4096 } }, audio: false });
      } catch (e) {
        const why = e && e.name === "NotAllowedError" ? "Camera access was refused. Allow it in the browser's address bar, or use “Phone camera app”."
          : "No camera could be opened. Use “Phone camera app” below.";
        say(why); shutter.disabled = true; auto.disabled = true; return;
      }
      if (closed) { stream.getTracks().forEach((t) => t.stop()); return; }
      track = stream.getVideoTracks()[0];
      video.srcObject = stream;
      try { await video.play(); } catch (e) { /* autoplay rules: the user already clicked */ }
      try {
        const caps = track.getCapabilities ? track.getCapabilities() : {};
        const adv = [];
        if (caps.focusMode && caps.focusMode.indexOf("continuous") >= 0) adv.push({ focusMode: "continuous" });
        if (adv.length) await track.applyConstraints({ advanced: adv });
        if (caps.torch) torchBtn.style.display = "";
      } catch (e) { /* optional */ }
      if (window.ImageCapture) { try { imageCapture = new ImageCapture(track); } catch (e) { imageCapture = null; } }
      try { audio = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { audio = null; }
      openedAt = Date.now();
      timer = setInterval(tick, TICK_MS);
    }
    start();
  }

  window.OratrrCapture = { open, supported, _measure: measure, _motion: motion, _judge: judge };
})();
