/* N-V face — a game-style animated avatar drawn procedurally on a 2D canvas (no image assets).
 *
 *   const face = new NVFace(canvas, { style: "human" | "holo" });
 *   face.setState("idle" | "listening" | "thinking" | "speaking" | "offline");
 *   face.setLevel(0..1)    // her voice level → lip sync
 *   face.draw(t)           // call every animation frame
 *
 * "human": semi-realistic woman — skin shading, eyes with sclera/iris/lashes/eyelids, brows, nose, lips with teeth,
 *          long hair with sheen; a soft violet rim light + earpiece keep her futuristic.
 * "holo" : glowing hologram version.
 * Life: blinking (incl. double blinks), saccadic gaze, head sway + breathing, expressions per state, lip-sync.
 */
"use strict";
(function () {
  const lerp = (a, b, k) => a + (b - a) * k;
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;
  const mix = (c1, c2, k) => [lerp(c1[0], c2[0], k), lerp(c1[1], c2[1], k), lerp(c1[2], c2[2], k)];

  // state accent colours (rim light, earpiece, hologram tint)
  const ACCENT = {
    offline: [90, 90, 120], idle: [150, 110, 255], listening: [60, 210, 255], thinking: [200, 120, 255], speaking: [235, 130, 255],
  };
  // expression targets: [browRaise, smile, eyeOpen, headTilt]
  const EXPR = {
    offline: [0, 0.05, 0.5, 0], idle: [0, 0.35, 1, 0], listening: [0.45, 0.25, 1.1, -0.02],
    thinking: [-0.3, 0.1, 0.9, 0.05], speaking: [0.15, 0.5, 1, 0],
  };

  const SKIN = { light: [248, 214, 192], mid: [232, 180, 152], shade: [196, 132, 108], deep: [150, 90, 74] };
  const HAIR = { base: [34, 22, 30], mid: [58, 36, 48], sheen: [140, 100, 170] };
  const LIP = { top: [196, 98, 112], bottom: [214, 116, 128], line: [120, 52, 64] };
  const IRIS = { outer: [70, 44, 30], inner: [150, 104, 60], ring: [40, 24, 16] };

  class NVFace {
    constructor(canvas, opts = {}) {
      this.c = canvas;
      this.ctx = canvas.getContext("2d");
      this.style = opts.style || "monkey";
      this.state = "idle";
      this.level = 0; this.levelTarget = 0; this.mouth = 0; this.syll = 0;
      this.blink = 0; this.nextBlink = performance.now() + 2000; this.blinkStart = 0;
      this.gaze = { x: 0, y: 0 }; this.gazeT = { x: 0, y: 0 }; this.nextSaccade = 0;
      this.head = { x: 0, y: 0 }; this.headT = { x: 0, y: 0 };
      this.ex = { brow: 0, smile: 0.3, open: 1, tilt: 0 };
      this.acc = [150, 110, 255];
      this.t0 = performance.now();
      this.motes = Array.from({ length: 26 }, () => this._mote(true));
    }
    _mote(r) { return { x: Math.random(), y: r ? Math.random() : 1.05, v: 0.0004 + Math.random() * 0.0009, s: 0.4 + Math.random() * 1.4, a: 0.1 + Math.random() * 0.35 }; }
    setState(s) { this.state = ACCENT[s] ? s : "idle"; }
    setStyle(s) { this.style = ["holo", "human", "cartoon", "monkey"].includes(s) ? s : "monkey"; }
    setLevel(v) { this.levelTarget = Math.max(this.levelTarget, clamp(v, 0, 1)); }

    _update(now) {
      const st = this.state;
      this.acc = mix(this.acc, ACCENT[st], 0.06);
      const e = EXPR[st];
      this.ex.brow = lerp(this.ex.brow, e[0], 0.07); this.ex.smile = lerp(this.ex.smile, e[1], 0.05);
      this.ex.open = lerp(this.ex.open, e[2], 0.08); this.ex.tilt = lerp(this.ex.tilt, e[3], 0.04);
      this.level = lerp(this.level, this.levelTarget, 0.4); this.levelTarget *= 0.8;
      // lip sync: voice energy + syllable rhythm so the jaw doesn't just hold open
      this.syll += 0.33 + this.level * 0.25;
      const talk = st === "speaking" ? clamp(this.level * 1.25 * (0.55 + 0.45 * Math.abs(Math.sin(this.syll))), 0, 1) : 0;
      this.mouth = lerp(this.mouth, talk, talk > this.mouth ? 0.6 : 0.3);
      // blinks
      if (now > this.nextBlink) { this.blinkStart = now; this.nextBlink = now + 2400 + Math.random() * 4000; if (Math.random() < 0.15) this.nextBlink = now + 280; }
      if (this.blinkStart) { const d = (now - this.blinkStart) / 160; this.blink = d < 1 ? Math.sin(d * Math.PI) : 0; if (d >= 1) this.blinkStart = 0; }
      // gaze + head follow
      if (now > this.nextSaccade) {
        if (st === "thinking") this.gazeT = { x: 0.5 + Math.random() * 0.3, y: -0.6 - Math.random() * 0.25 };
        else if (st === "listening") this.gazeT = { x: (Math.random() - 0.5) * 0.15, y: (Math.random() - 0.5) * 0.1 };
        else this.gazeT = { x: (Math.random() - 0.5) * (st === "speaking" ? 0.6 : 0.9), y: (Math.random() - 0.5) * 0.4 };
        this.nextSaccade = now + (st === "listening" ? 1600 : 800) + Math.random() * 2000;
        this.headT = { x: this.gazeT.x * 0.5, y: this.gazeT.y * 0.4 };
      }
      this.gaze.x = lerp(this.gaze.x, this.gazeT.x, 0.25); this.gaze.y = lerp(this.gaze.y, this.gazeT.y, 0.25);
      this.head.x = lerp(this.head.x, this.headT.x, 0.03); this.head.y = lerp(this.head.y, this.headT.y, 0.03);
    }

    draw(now) {
      now = now || performance.now();
      this._update(now);
      const c = this.c, ctx = this.ctx, W = c.clientWidth, H = c.clientHeight;
      if (!W || !H) return;
      const d = Math.min(2, window.devicePixelRatio || 1);
      if (c.width !== Math.round(W * d) || c.height !== Math.round(H * d)) { c.width = Math.round(W * d); c.height = Math.round(H * d); }
      ctx.setTransform(d, 0, 0, d, 0, 0);
      ctx.clearRect(0, 0, W, H);
      const t = (now - this.t0) / 1000;
      const mesh = false;
      const toon = this.style === "cartoon" && window.NVDrawCartoon;
      const monkey = this.style === "monkey" && window.NVDrawMonkey;
      const S = mesh ? Math.min(W / 560, H / 420) : (toon || monkey) ? Math.min(W / 360, H / 420) : Math.min(W / 330, H / 430);
      const cx = W / 2 + (mesh ? 95 * S : 0), cy = H / 2 - (monkey ? 12 : toon ? 4 : 20) * S;
      this._backdrop(ctx, W, H, cx, cy, S, t);
      ctx.save();
      const breathe = Math.sin(t * 1.6) * 1.6;
      ctx.translate(cx + this.head.x * 6 * S, cy + breathe * S + this.head.y * 4 * S);
      ctx.rotate(Math.sin(t * 0.55) * 0.02 + this.ex.tilt + this.head.x * 0.03);
      ctx.scale(S, S);
      ctx.lineJoin = "round"; ctx.lineCap = "round";
      if (monkey) window.NVDrawMonkey(this, ctx, t);
      else if (toon) window.NVDrawCartoon(this, ctx, t);
      else if (mesh) window.NVDrawMesh(this, ctx, t);
      else if (this.style === "holo") this._holo(ctx, t); else this._human(ctx, t, breathe);
      ctx.restore();
    }

    _backdrop(ctx, W, H, cx, cy, S, t) {
      const A = this.acc;
      const g = ctx.createRadialGradient(cx, cy, 30 * S, cx, cy, 230 * S);
      g.addColorStop(0, rgba(A, 0.22 + this.level * 0.15)); g.addColorStop(0.55, rgba(A, 0.06)); g.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
      for (const m of this.motes) {
        m.y -= m.v * (this.state === "thinking" ? 2 : 1); if (m.y < -0.05) Object.assign(m, this._mote(false));
        ctx.fillStyle = rgba(A, m.a * (0.5 + 0.5 * Math.sin(t * 2 + m.x * 30)));
        ctx.beginPath(); ctx.arc(cx + (m.x - 0.5) * 380 * S, cy + (m.y - 0.5) * 420 * S, m.s * S, 0, 7); ctx.fill();
      }
    }

    /* ------------------------------------------------------------------ human style */
    _human(ctx, t, breathe) {
      const A = this.acc, px = this.gaze.x * 3, py = this.gaze.y * 2;   // feature parallax
      const faceP = this._facePath();

      // hair (back mass, falls past shoulders)
      const hb = ctx.createLinearGradient(0, -170, 0, 210);
      hb.addColorStop(0, rgba(HAIR.mid, 1)); hb.addColorStop(0.5, rgba(HAIR.base, 1)); hb.addColorStop(1, rgba(HAIR.base, 0.0));
      ctx.beginPath();
      ctx.moveTo(0, -168);
      ctx.bezierCurveTo(-112, -172, -138, -70, -128, 30);
      ctx.bezierCurveTo(-122, 110, -140, 170, -150, 215);
      ctx.lineTo(150, 215);
      ctx.bezierCurveTo(140, 170, 122, 110, 128, 30);
      ctx.bezierCurveTo(138, -70, 112, -172, 0, -168);
      ctx.fillStyle = hb; ctx.fill();

      // neck + shoulders + outfit
      const neck = ctx.createLinearGradient(0, 80, 0, 170);
      neck.addColorStop(0, rgba(SKIN.shade, 1)); neck.addColorStop(0.35, rgba(SKIN.mid, 1)); neck.addColorStop(1, rgba(SKIN.mid, 1));
      ctx.beginPath(); ctx.moveTo(-30, 70); ctx.lineTo(-33, 140); ctx.quadraticCurveTo(0, 152, 33, 140); ctx.lineTo(30, 70); ctx.closePath();
      ctx.fillStyle = neck; ctx.fill();
      ctx.beginPath(); ctx.moveTo(-160, 230); ctx.bezierCurveTo(-150, 170, -80, 150, -34, 136); ctx.quadraticCurveTo(0, 158, 34, 136);
      ctx.bezierCurveTo(80, 150, 150, 170, 160, 230); ctx.closePath();
      const top = ctx.createLinearGradient(0, 130, 0, 230);
      top.addColorStop(0, "#1a1530"); top.addColorStop(1, "#0b0916");
      ctx.fillStyle = top; ctx.fill();
      ctx.beginPath(); ctx.moveTo(-34, 138); ctx.quadraticCurveTo(0, 166, 34, 138);
      ctx.strokeStyle = rgba(A, 0.9); ctx.lineWidth = 2; ctx.shadowColor = rgba(A, 1); ctx.shadowBlur = 10; ctx.stroke(); ctx.shadowBlur = 0;
      ctx.beginPath(); ctx.moveTo(-120, 190); ctx.lineTo(-70, 160); ctx.moveTo(120, 190); ctx.lineTo(70, 160);
      ctx.strokeStyle = rgba(A, 0.35); ctx.lineWidth = 1.2; ctx.stroke();

      // ears
      for (const s of [-1, 1]) {
        ctx.beginPath(); ctx.ellipse(s * 80, -6, 9, 20, s * 0.15, 0, 7);
        ctx.fillStyle = rgba(SKIN.mid, 1); ctx.fill();
        ctx.beginPath(); ctx.ellipse(s * 81, -6, 4, 12, s * 0.15, 0, 7); ctx.fillStyle = rgba(SKIN.shade, 0.6); ctx.fill();
      }

      // face base + shading
      const skin = ctx.createRadialGradient(-14 + px, -30, 10, 0, -6, 120);
      skin.addColorStop(0, rgba(SKIN.light, 1)); skin.addColorStop(0.55, rgba(SKIN.mid, 1)); skin.addColorStop(1, rgba(SKIN.shade, 1));
      ctx.fillStyle = skin; ctx.fill(faceP);
      ctx.save(); ctx.clip(faceP);
      // temples / jaw / under-cheekbone contour
      const contour = (x, y, r, col, a) => { const g = ctx.createRadialGradient(x, y, 0, x, y, r); g.addColorStop(0, rgba(col, a)); g.addColorStop(1, rgba(col, 0)); ctx.fillStyle = g; ctx.fillRect(x - r, y - r, r * 2, r * 2); };
      contour(-74, -40, 40, SKIN.shade, 0.55); contour(74, -40, 40, SKIN.shade, 0.55);
      contour(-62, 50, 40, SKIN.shade, 0.45); contour(62, 50, 40, SKIN.shade, 0.45);
      contour(-46 + px, 24, 26, [236, 140, 140], 0.22 + this.ex.smile * 0.12); contour(46 + px, 24, 26, [236, 140, 140], 0.22 + this.ex.smile * 0.12);
      contour(px, -70, 40, SKIN.light, 0.35);                    // forehead highlight
      contour(px, 92, 30, SKIN.light, 0.25);                     // chin highlight
      // rim light (futuristic accent)
      ctx.lineWidth = 10; ctx.strokeStyle = rgba(A, 0.18); ctx.stroke(faceP);
      ctx.restore();
      ctx.lineWidth = 1.2; ctx.strokeStyle = rgba(SKIN.deep, 0.35); ctx.stroke(faceP);

      // nose
      ctx.save(); ctx.translate(px * 1.2, py * 0.5);
      const nb = ctx.createRadialGradient(1, 8, 0, 1, 8, 16);
      nb.addColorStop(0, rgba(SKIN.light, 0.45)); nb.addColorStop(1, rgba(SKIN.light, 0));
      ctx.fillStyle = nb; ctx.beginPath(); ctx.ellipse(1, 6, 5, 18, 0, 0, 7); ctx.fill();
      const ns = ctx.createRadialGradient(-9, 14, 0, -9, 14, 12);
      ns.addColorStop(0, rgba(SKIN.shade, 0.35)); ns.addColorStop(1, rgba(SKIN.shade, 0));
      ctx.fillStyle = ns; ctx.beginPath(); ctx.ellipse(-8, 12, 6, 16, 0.1, 0, 7); ctx.fill();
      ctx.beginPath(); ctx.moveTo(-4, -8); ctx.bezierCurveTo(-6, 6, -9, 16, -12, 24);
      ctx.strokeStyle = rgba(SKIN.shade, 0.55); ctx.lineWidth = 1.4; ctx.stroke();
      ctx.beginPath(); ctx.moveTo(-12, 26); ctx.bezierCurveTo(-8, 32, -3, 30, 0, 31); ctx.bezierCurveTo(3, 30, 8, 32, 12, 26);
      ctx.strokeStyle = rgba(SKIN.deep, 0.55); ctx.lineWidth = 1.5; ctx.stroke();
      for (const s of [-1, 1]) { ctx.beginPath(); ctx.ellipse(s * 6, 28, 3, 1.6, s * 0.3, 0, 7); ctx.fillStyle = rgba(SKIN.deep, 0.6); ctx.fill(); }
      ctx.beginPath(); ctx.ellipse(0, 22, 4, 3, 0, 0, 7); ctx.fillStyle = rgba(SKIN.light, 0.5); ctx.fill();
      ctx.restore();

      // eyes, brows
      this._eyesHuman(ctx, px, py, t);

      // mouth
      this._mouthHuman(ctx, px);

      // front hair: side-swept fringe + face-framing strands
      ctx.save();
      const fr = ctx.createLinearGradient(-80, -160, 60, -40);
      fr.addColorStop(0, rgba(HAIR.mid, 1)); fr.addColorStop(0.6, rgba(HAIR.base, 1)); fr.addColorStop(1, rgba(HAIR.base, 1));
      ctx.beginPath();
      ctx.moveTo(-84, 20);
      ctx.bezierCurveTo(-96, -60, -78, -150, 4, -152);
      ctx.bezierCurveTo(70, -152, 98, -90, 86, 10);
      ctx.bezierCurveTo(80, -40, 66, -78, 40, -96);
      ctx.bezierCurveTo(20, -78, -14, -64, -46, -60);
      ctx.bezierCurveTo(-64, -56, -74, -30, -76, 0);
      ctx.closePath();
      ctx.fillStyle = fr; ctx.fill();
      // face-framing locks
      for (const s of [-1, 1]) {
        ctx.beginPath(); ctx.moveTo(s * 78, -60); ctx.bezierCurveTo(s * 92, 0, s * 88, 60, s * 100, 120);
        ctx.bezierCurveTo(s * 104, 60, s * 100, 0, s * 88, -70); ctx.closePath(); ctx.fillStyle = rgba(HAIR.base, 1); ctx.fill();
      }
      // strands + sheen
      ctx.lineWidth = 1;
      for (let i = 0; i < 22; i++) {
        const k = i / 21, x0 = lerp(-72, 74, k), sweep = 26 * (1 - k);
        ctx.beginPath(); ctx.moveTo(lerp(-20, 30, k), -150);
        ctx.bezierCurveTo(x0 * 0.6 + sweep, -132, x0 * 0.95 + sweep * 0.6, -108, x0 * 1.05 - sweep * 0.2, -66 + Math.abs(x0) * 0.35);
        ctx.strokeStyle = rgba(i % 3 ? HAIR.mid : HAIR.sheen, i % 3 ? 0.28 : 0.12); ctx.lineWidth = i % 2 ? 0.8 : 1.2; ctx.stroke();
      }
      const sheen = ctx.createLinearGradient(-60, -140, 40, -110);
      sheen.addColorStop(0, "rgba(0,0,0,0)"); sheen.addColorStop(0.5, rgba(HAIR.sheen, 0.35 + 0.1 * Math.sin(t * 0.8))); sheen.addColorStop(1, "rgba(0,0,0,0)");
      ctx.strokeStyle = sheen; ctx.lineWidth = 6;
      ctx.beginPath(); ctx.moveTo(-58, -110); ctx.bezierCurveTo(-30, -140, 20, -142, 52, -118); ctx.stroke();
      ctx.restore();

      // earpiece (futuristic accent) + subtle state glow on it
      ctx.beginPath(); ctx.roundRect ? ctx.roundRect(83, -18, 8, 26, 4) : ctx.rect(83, -18, 8, 26);
      ctx.fillStyle = "#15122a"; ctx.fill(); ctx.strokeStyle = rgba(A, 0.7); ctx.lineWidth = 1; ctx.stroke();
      ctx.fillStyle = rgba(A, 0.5 + 0.5 * (this.state === "listening" ? 0.5 + 0.5 * Math.sin(t * 7) : this.level));
      ctx.shadowColor = rgba(A, 1); ctx.shadowBlur = 8; ctx.beginPath(); ctx.arc(87, -5, 2.2, 0, 7); ctx.fill(); ctx.shadowBlur = 0;
    }

    _facePath() {
      const p = new Path2D();
      p.moveTo(0, -128);
      p.bezierCurveTo(50, -128, 80, -92, 80, -36);
      p.bezierCurveTo(80, 12, 72, 46, 52, 76);
      p.bezierCurveTo(36, 98, 16, 110, 0, 110);
      p.bezierCurveTo(-16, 110, -36, 98, -52, 76);
      p.bezierCurveTo(-72, 46, -80, 12, -80, -36);
      p.bezierCurveTo(-80, -92, -50, -128, 0, -128);
      return p;
    }

    _eyesHuman(ctx, px, py, t) {
      const eyeY = -20, dx = 33, ew = 19;
      const open = Math.max(0.02, 1 - this.blink) * this.ex.open;
      for (const s of [-1, 1]) {
        const ex = s * dx + px;
        // eye socket shadow + subtle eyeshadow
        const sock = ctx.createRadialGradient(ex, eyeY - 4, 2, ex, eyeY - 2, 30);
        sock.addColorStop(0, rgba([170, 110, 150], 0.10)); sock.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = sock; ctx.beginPath(); ctx.ellipse(ex, eyeY - 8, 26, 13, 0, 0, 7); ctx.fill();
        const top = 10.5 * open, bot = 6.5 * Math.max(0.3, open);
        const eye = new Path2D();
        eye.moveTo(ex - s * ew, eyeY + 2);              // inner corner
        eye.bezierCurveTo(ex - s * ew * 0.5, eyeY - top * 1.15, ex + s * ew * 0.45, eyeY - top * 1.25, ex + s * (ew + 3), eyeY - 2);
        eye.bezierCurveTo(ex + s * ew * 0.5, eyeY + bot * 1.1, ex - s * ew * 0.5, eyeY + bot * 1.15, ex - s * ew, eyeY + 2);
        // sclera
        const sc = ctx.createRadialGradient(ex, eyeY, 2, ex, eyeY, ew);
        sc.addColorStop(0, "#fbf8f6"); sc.addColorStop(0.8, "#e9e1e1"); sc.addColorStop(1, "#cdbfc3");
        ctx.fillStyle = sc; ctx.fill(eye);
        ctx.save(); ctx.clip(eye);
        const ix = ex + this.gaze.x * 8, iy = eyeY + this.gaze.y * 4 + 1, ir = 8.6;
        const ig = ctx.createRadialGradient(ix, iy, 1, ix, iy, ir);
        ig.addColorStop(0, rgba(IRIS.inner, 1)); ig.addColorStop(0.55, rgba(IRIS.outer, 1)); ig.addColorStop(0.92, rgba(IRIS.ring, 1)); ig.addColorStop(1, rgba(IRIS.ring, 1));
        ctx.fillStyle = ig; ctx.beginPath(); ctx.arc(ix, iy, ir, 0, 7); ctx.fill();
        // iris fibres + faint accent ring (futuristic hint)
        ctx.strokeStyle = rgba([200, 150, 90], 0.25); ctx.lineWidth = 0.6;
        for (let a = 0; a < 6.28; a += 0.45) { ctx.beginPath(); ctx.moveTo(ix + Math.cos(a) * 3.5, iy + Math.sin(a) * 3.5); ctx.lineTo(ix + Math.cos(a) * 7.5, iy + Math.sin(a) * 7.5); ctx.stroke(); }
        ctx.strokeStyle = rgba(this.acc, 0.35); ctx.lineWidth = 0.8; ctx.beginPath(); ctx.arc(ix, iy, ir - 1.2, 0, 7); ctx.stroke();
        const pupil = 3.2 + (this.state === "listening" ? 0.7 : 0) - this.level * 0.5;
        ctx.fillStyle = "#0b0608"; ctx.beginPath(); ctx.arc(ix, iy, pupil, 0, 7); ctx.fill();
        ctx.fillStyle = "rgba(255,255,255,0.95)"; ctx.beginPath(); ctx.arc(ix - 3, iy - 3.4, 2, 0, 7); ctx.fill();
        ctx.fillStyle = "rgba(255,255,255,0.5)"; ctx.beginPath(); ctx.arc(ix + 2.6, iy + 2.4, 0.9, 0, 7); ctx.fill();
        // upper lid shadow on the eyeball
        const lidS = ctx.createLinearGradient(0, eyeY - top * 1.2, 0, eyeY - top * 0.2);
        lidS.addColorStop(0, "rgba(60,30,40,0.45)"); lidS.addColorStop(1, "rgba(60,30,40,0)");
        ctx.fillStyle = lidS; ctx.fillRect(ex - 30, eyeY - 20, 60, 20);
        ctx.restore();
        // eyelid skin when blinking (covers the eye from the top)
        if (this.blink > 0.05 || open < 0.3) {
          ctx.save(); ctx.clip(eye);
          ctx.fillStyle = rgba(SKIN.mid, 1);
          ctx.fillRect(ex - 30, eyeY - 20, 60, 20 * clamp(this.blink * 1.3, 0, 1) + (open < 0.3 ? 10 : 0));
          ctx.restore();
        }
        // lash line (upper) — thicker towards the outer corner, flick at the end
        ctx.beginPath();
        ctx.moveTo(ex - s * (ew + 1), eyeY + 2);
        ctx.bezierCurveTo(ex - s * ew * 0.5, eyeY - top * 1.2 - 1, ex + s * ew * 0.45, eyeY - top * 1.3 - 1, ex + s * (ew + 3), eyeY - 2);
        ctx.lineTo(ex + s * (ew + 8), eyeY - 7);
        ctx.strokeStyle = "#1a0f14"; ctx.lineWidth = 2.6; ctx.stroke();
        if (open > 0.35) for (let i = 0; i < 4; i++) { // a few soft lashes at the outer corner
          const k = 0.62 + i * 0.1, lx = ex + s * lerp(-ew, ew + 3, k), ly = eyeY - 2 - top * 1.2 * Math.sin(Math.PI * k) ;
          ctx.beginPath(); ctx.moveTo(lx, ly); ctx.quadraticCurveTo(lx + s * 2.5, ly - 2.5, lx + s * 4.5, ly - 2.2);
          ctx.strokeStyle = "rgba(26,15,20,0.75)"; ctx.lineWidth = 0.9; ctx.stroke();
        }
        // lower lash line (soft)
        ctx.beginPath(); ctx.moveTo(ex - s * ew * 0.7, eyeY + bot * 0.9);
        ctx.quadraticCurveTo(ex, eyeY + bot * 1.25, ex + s * (ew + 2), eyeY);
        ctx.strokeStyle = "rgba(60,30,40,0.35)"; ctx.lineWidth = 1; ctx.stroke();
        // crease
        ctx.beginPath(); ctx.moveTo(ex - s * ew * 0.8, eyeY - top * 1.15 - 5);
        ctx.quadraticCurveTo(ex, eyeY - top * 1.6 - 8, ex + s * ew * 0.95, eyeY - top * 1.05 - 6);
        ctx.strokeStyle = rgba(SKIN.deep, 0.45); ctx.lineWidth = 1.1; ctx.stroke();
        // brow: tapered filled shape with hair strokes
        const by = eyeY - 30 - this.ex.brow * 6, inner = this.ex.brow < 0 ? -this.ex.brow * 4 : 0;
        const b = new Path2D();
        b.moveTo(ex - s * 20, by + 6 + inner);
        b.quadraticCurveTo(ex - s * 2, by - 3, ex + s * 24, by + 4);
        b.quadraticCurveTo(ex + s * 2, by + 1, ex - s * 20, by + 10 + inner);
        b.closePath();
        const bg = ctx.createLinearGradient(ex - s * 20, 0, ex + s * 24, 0);
        bg.addColorStop(0, "rgba(58,36,44,0.55)"); bg.addColorStop(0.35, "rgba(42,24,32,0.95)"); bg.addColorStop(1, "rgba(42,24,32,0.7)");
        ctx.fillStyle = bg; ctx.fill(b);
      }
    }

    _mouthHuman(ctx, px) {
      const my = 56, sm = this.ex.smile * 5, open = this.mouth * 14, w = 23 + sm * 0.6 - this.mouth * 4;
      ctx.save(); ctx.translate(px * 0.8, 0);
      const cornerY = my - sm * 0.6;
      // mouth opening (dark interior + teeth)
      if (open > 0.6) {
        const inside = new Path2D();
        inside.moveTo(-w + 2, cornerY);
        inside.bezierCurveTo(-w * 0.4, my - 2 - open * 0.15, w * 0.4, my - 2 - open * 0.15, w - 2, cornerY);
        inside.bezierCurveTo(w * 0.45, my + open + 2, -w * 0.45, my + open + 2, -w + 2, cornerY);
        ctx.fillStyle = "#3a1018"; ctx.fill(inside);
        ctx.save(); ctx.clip(inside);
        ctx.fillStyle = "#f4efe9"; ctx.fillRect(-w * 0.7, my - 3 - open * 0.15, w * 1.4, Math.min(4.5, open * 0.45));
        ctx.fillStyle = "rgba(200,80,100,0.6)"; ctx.beginPath(); ctx.ellipse(0, my + open, w * 0.45, open * 0.35, 0, 0, 7); ctx.fill();
        ctx.restore();
      }
      // upper lip (cupid's bow)
      const up = new Path2D();
      up.moveTo(-w, cornerY);
      up.bezierCurveTo(-w * 0.6, my - 5, -w * 0.3, my - 8.5, -4, my - 7);
      up.quadraticCurveTo(0, my - 5, 4, my - 7);
      up.bezierCurveTo(w * 0.3, my - 8.5, w * 0.6, my - 5, w, cornerY);
      up.bezierCurveTo(w * 0.4, my - 1 - open * 0.15, -w * 0.4, my - 1 - open * 0.15, -w, cornerY);
      const ug = ctx.createLinearGradient(0, my - 9, 0, my);
      ug.addColorStop(0, rgba(LIP.top, 1)); ug.addColorStop(1, rgba(mix(LIP.top, LIP.line, 0.3), 1));
      ctx.fillStyle = ug; ctx.fill(up);
      // lower lip
      const lo = new Path2D();
      const ly = my + open;
      lo.moveTo(-w, cornerY);
      lo.bezierCurveTo(-w * 0.4, ly + 1, w * 0.4, ly + 1, w, cornerY);
      lo.bezierCurveTo(w * 0.55, ly + 10, -w * 0.55, ly + 10, -w, cornerY);
      const lg = ctx.createLinearGradient(0, ly, 0, ly + 10);
      lg.addColorStop(0, rgba(LIP.bottom, 1)); lg.addColorStop(1, rgba(mix(LIP.bottom, LIP.line, 0.25), 1));
      ctx.fillStyle = lg; ctx.fill(lo);
      // highlight on lower lip
      ctx.fillStyle = "rgba(255,230,235,0.45)"; ctx.beginPath(); ctx.ellipse(-3, ly + 4.5, 7, 1.8, -0.1, 0, 7); ctx.fill();
      // lip line + corners
      ctx.beginPath(); ctx.moveTo(-w, cornerY); ctx.bezierCurveTo(-w * 0.4, my - 1 - open * 0.15, w * 0.4, my - 1 - open * 0.15, w, cornerY);
      ctx.strokeStyle = rgba(LIP.line, 0.8); ctx.lineWidth = 1.1; ctx.stroke();
      for (const s of [-1, 1]) { ctx.beginPath(); ctx.arc(s * (w + 1), cornerY - 1, 2.2, s > 0 ? 2.4 : -0.6, s > 0 ? 3.6 : 0.6); ctx.strokeStyle = rgba(SKIN.deep, 0.35 + this.ex.smile * 0.2); ctx.lineWidth = 1; ctx.stroke(); }
      // philtrum
      ctx.beginPath(); ctx.moveTo(-3, 33); ctx.lineTo(-3.5, my - 8); ctx.moveTo(3, 33); ctx.lineTo(3.5, my - 8);
      ctx.strokeStyle = rgba(SKIN.shade, 0.3); ctx.lineWidth = 1; ctx.stroke();
      ctx.restore();
    }

    /* ------------------------------------------------------------------ hologram style */
    _holo(ctx, t) {
      const A = this.acc, M = mix(A, [255, 255, 255], 0.25), px = this.gaze.x * 3;
      const face = this._facePath();
      const fill = ctx.createRadialGradient(-18, -30, 10, 0, 0, 130);
      fill.addColorStop(0, rgba(M, 0.28)); fill.addColorStop(1, rgba(A, 0.05));
      ctx.fillStyle = fill; ctx.fill(face);
      ctx.shadowColor = rgba(M, 0.9); ctx.shadowBlur = 16; ctx.strokeStyle = rgba(M, 0.85); ctx.lineWidth = 1.6; ctx.stroke(face); ctx.shadowBlur = 0;
      ctx.save(); ctx.clip(face);
      ctx.fillStyle = rgba(M, 0.05);
      for (let y = -130 + ((t * 18) % 4); y < 112; y += 4) ctx.fillRect(-82, y, 164, 1);
      ctx.restore();
      const eyeY = -20, open = Math.max(0.05, 1 - this.blink) * this.ex.open;
      for (const s of [-1, 1]) {
        const ex = s * 33 + px, eye = new Path2D(), top = 10 * open, bot = 7 * Math.max(0.3, open);
        eye.moveTo(ex - 20, eyeY + 1);
        eye.bezierCurveTo(ex - 10, eyeY - top * 1.25, ex + 10, eyeY - top * 1.3, ex + 20, eyeY - 1);
        eye.bezierCurveTo(ex + 10, eyeY + bot * 1.2, ex - 10, eyeY + bot * 1.2, ex - 20, eyeY + 1);
        ctx.fillStyle = "rgba(8,6,20,0.85)"; ctx.fill(eye);
        ctx.save(); ctx.clip(eye);
        const ix = ex + this.gaze.x * 8, iy = eyeY + this.gaze.y * 4;
        const ig = ctx.createRadialGradient(ix, iy, 1, ix, iy, 9);
        ig.addColorStop(0, "#fff"); ig.addColorStop(0.3, rgba(M, 1)); ig.addColorStop(1, rgba(A, 0.3));
        ctx.fillStyle = ig; ctx.beginPath(); ctx.arc(ix, iy, 9, 0, 7); ctx.fill();
        ctx.fillStyle = "#06040f"; ctx.beginPath(); ctx.arc(ix, iy, 3, 0, 7); ctx.fill();
        ctx.restore();
        ctx.strokeStyle = rgba(M, 0.95); ctx.lineWidth = 1.5; ctx.stroke(eye);
        const by = eyeY - 28 - this.ex.brow * 6;
        ctx.beginPath(); ctx.moveTo(ex - s * 20, by + 5); ctx.quadraticCurveTo(ex, by - 3, ex + s * 24, by + 3); ctx.lineWidth = 2.2; ctx.stroke();
      }
      ctx.beginPath(); ctx.moveTo(-2 + px, -6); ctx.quadraticCurveTo(-5 + px, 20, -9 + px, 26); ctx.quadraticCurveTo(px, 31, 9 + px, 26);
      ctx.strokeStyle = rgba(M, 0.45); ctx.lineWidth = 1.2; ctx.stroke();
      const my = 56, open2 = this.mouth * 13, w = 22;
      ctx.beginPath(); ctx.moveTo(-w, my); ctx.bezierCurveTo(-8, my - 6 - open2 * 0.3, 8, my - 6 - open2 * 0.3, w, my);
      ctx.bezierCurveTo(8, my + 6 + open2, -8, my + 6 + open2, -w, my); ctx.fillStyle = rgba(M, 0.35); ctx.fill();
      ctx.strokeStyle = rgba(M, 0.9); ctx.stroke();
    }
  }
  window.NVFace = NVFace;
})();
