/* N-V avatar: cute wireframe cartoon monkey girl with round glasses (default).
 * Glowing neon line-art; the head is a wireframe sphere (latitude/longitude contours) that turns with her gaze.
 * Driven by NVFace state: blink, gaze, mouth (lip-sync), expression (smile/brow), accent colour, state.
 * NVFace calls window.NVDrawMonkey(face, ctx, t) in a translated/scaled context (character box ≈ ±170 × ±200).
 */
"use strict";
(function () {
  const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;

  function glow(ctx, col, blur) { ctx.shadowColor = col; ctx.shadowBlur = blur; }

  window.NVDrawMonkey = function (f, ctx, t) {
    const A = f.acc;                                   // state accent (violet idle, cyan listening, pink speaking…)
    const C = [Math.min(255, A[0] * 0.45 + 90), Math.min(255, A[1] * 0.6 + 120), 255]; // main line colour
    const P = [255, 150, 200];                         // pink accents (bow, blush, mouth)
    const st = f.state;
    const yaw = f.gaze.x * 0.35 + Math.sin(t * 0.6) * 0.08;      // head turn → wireframe meridians shift
    const pitch = f.gaze.y * 0.2;
    const bounce = Math.sin(t * 2.1) * 2.5 + (st === "speaking" ? f.level * 3 : 0);
    const R = 100;                                     // head radius
    ctx.save();
    ctx.translate(f.gaze.x * 6, bounce);
    ctx.rotate(Math.sin(t * 0.9) * 0.03 + f.ex.tilt);
    ctx.lineJoin = "round"; ctx.lineCap = "round";

    // ---------- body (tiny) + tail
    ctx.lineWidth = 2;
    glow(ctx, rgba(C, 0.8), 8);
    ctx.strokeStyle = rgba(C, 0.6);
    ctx.beginPath(); ctx.moveTo(-60, 190); ctx.bezierCurveTo(-58, 130, -30, 104, 0, 104); ctx.bezierCurveTo(30, 104, 58, 130, 60, 190); ctx.stroke();
    ctx.beginPath(); // belly patch
    ctx.ellipse(0, 160, 30, 34, 0, Math.PI, 0); ctx.strokeStyle = rgba(C, 0.35); ctx.stroke();
    ctx.beginPath(); // curly tail
    ctx.moveTo(56, 176);
    ctx.bezierCurveTo(110, 186, 130, 140, 112, 118 + Math.sin(t * 2) * 4);
    ctx.bezierCurveTo(100, 100, 82, 112, 92, 126);
    ctx.strokeStyle = rgba(C, 0.7); ctx.lineWidth = 2.4; ctx.stroke();

    // ---------- ears (behind head)
    for (const s of [-1, 1]) {
      const ex = s * 104, ey = -6, wig = Math.sin(t * 3 + s) * (st === "listening" ? 3 : 1);
      ctx.beginPath(); ctx.ellipse(ex + s * wig, ey, 34, 38, s * 0.2, 0, 7);
      ctx.fillStyle = "rgba(10,10,30,0.85)"; ctx.fill();
      ctx.strokeStyle = rgba(C, 0.95); ctx.lineWidth = 2.6; ctx.stroke();
      ctx.beginPath(); ctx.ellipse(ex + s * wig + s * 2, ey + 2, 20, 24, s * 0.2, 0, 7);
      ctx.strokeStyle = rgba(P, 0.75); ctx.lineWidth = 1.8; ctx.stroke();
      // ear wire hatching
      ctx.strokeStyle = rgba(C, 0.18); ctx.lineWidth = 1;
      for (let k = -2; k <= 2; k++) { ctx.beginPath(); ctx.ellipse(ex + s * wig, ey, 34 * Math.cos(k * 0.5) * 0.98, 38, s * 0.2, -1.4, 1.4); ctx.stroke(); }
      if (st === "listening") {  // sound arcs into the ears
        for (let k = 0; k < 3; k++) {
          const ph = (t * 1.3 + k / 3) % 1;
          ctx.beginPath(); ctx.arc(ex + s * 50, ey, 10 + (1 - ph) * 26, s > 0 ? -0.7 : Math.PI - 0.7, s > 0 ? 0.7 : Math.PI + 0.7);
          ctx.strokeStyle = rgba(A, ph * 0.8); ctx.lineWidth = 2; ctx.stroke();
        }
      }
    }

    // ---------- head: dark fill + wireframe sphere
    ctx.beginPath(); ctx.arc(0, 0, R, 0, 7);
    const hf = ctx.createRadialGradient(-30, -40, 10, 0, 0, R);
    hf.addColorStop(0, rgba(A, 0.22)); hf.addColorStop(1, "rgba(8,8,26,0.92)");
    ctx.fillStyle = hf; ctx.fill();
    ctx.save(); ctx.beginPath(); ctx.arc(0, 0, R, 0, 7); ctx.clip();
    ctx.shadowBlur = 0; ctx.lineWidth = 0.9;
    for (let i = 1; i < 8; i++) {                     // latitudes
      const lat = -Math.PI / 2 + (i / 8) * Math.PI + pitch;
      const y = Math.sin(lat) * R, rx = Math.cos(lat) * R;
      if (rx <= 0) continue;
      ctx.beginPath(); ctx.ellipse(0, y, rx, rx * 0.18, 0, 0, Math.PI); ctx.strokeStyle = rgba(C, 0.22); ctx.stroke();
      ctx.beginPath(); ctx.ellipse(0, y, rx, rx * 0.18, 0, Math.PI, 2 * Math.PI); ctx.strokeStyle = rgba(C, 0.08); ctx.stroke();
    }
    for (let i = 0; i < 10; i++) {                    // meridians (rotate with yaw)
      const lon = (i / 10) * Math.PI + yaw;
      const rx = Math.abs(Math.cos(lon)) * R;
      ctx.beginPath(); ctx.ellipse(0, 0, rx, R, 0, 0, 7);
      ctx.strokeStyle = rgba(C, Math.sin(lon) > 0 ? 0.2 : 0.07); ctx.stroke();
    }
    ctx.restore();
    glow(ctx, rgba(C, 1), 14);
    ctx.beginPath(); ctx.arc(0, 0, R, 0, 7); ctx.strokeStyle = rgba(C, 1); ctx.lineWidth = 2.8; ctx.stroke();

    // ---------- hair tuft + bow
    ctx.lineWidth = 2.4; ctx.strokeStyle = rgba(C, 0.95);
    ctx.beginPath(); ctx.moveTo(-14, -98); ctx.quadraticCurveTo(-10, -126, 6, -122); ctx.quadraticCurveTo(-4, -112, 2, -100);
    ctx.moveTo(4, -100); ctx.quadraticCurveTo(14, -122, 26, -112); ctx.stroke();
    ctx.save(); ctx.translate(40, -86); ctx.rotate(0.35 + Math.sin(t * 2) * 0.05);
    glow(ctx, rgba(P, 1), 12); ctx.strokeStyle = rgba(P, 1); ctx.lineWidth = 2.4;
    for (const s of [-1, 1]) { ctx.beginPath(); ctx.moveTo(0, 0); ctx.quadraticCurveTo(s * 20, -16, s * 24, 0); ctx.quadraticCurveTo(s * 20, 16, 0, 0); ctx.stroke(); }
    ctx.beginPath(); ctx.arc(0, 0, 4.5, 0, 7); ctx.fillStyle = rgba(P, 0.9); ctx.fill();
    ctx.restore();

    // ---------- heart-shaped face mask
    const mx = f.gaze.x * 5;
    ctx.save(); ctx.translate(mx, 6);
    ctx.beginPath();
    ctx.moveTo(0, -38);
    ctx.bezierCurveTo(-18, -70, -78, -66, -76, -18);
    ctx.bezierCurveTo(-74, 22, -52, 50, -30, 66);
    ctx.bezierCurveTo(-16, 78, 16, 78, 30, 66);
    ctx.bezierCurveTo(52, 50, 74, 22, 76, -18);
    ctx.bezierCurveTo(78, -66, 18, -70, 0, -38);
    ctx.closePath();
    ctx.fillStyle = rgba(A, 0.10); ctx.fill();
    glow(ctx, rgba(C, 0.9), 10); ctx.strokeStyle = rgba(C, 0.85); ctx.lineWidth = 2; ctx.stroke();

    // blush
    ctx.shadowBlur = 0;
    for (const s of [-1, 1]) {
      const bg = ctx.createRadialGradient(s * 50, 26, 0, s * 50, 26, 14 + f.ex.smile * 4);
      bg.addColorStop(0, rgba(P, 0.55)); bg.addColorStop(1, rgba(P, 0));
      ctx.fillStyle = bg; ctx.beginPath(); ctx.arc(s * 50, 26, 18, 0, 7); ctx.fill();
    }

    // ---------- eyes behind round glasses
    const open = Math.max(0.05, (1 - f.blink) * f.ex.open);
    for (const s of [-1, 1]) {
      const ex = s * 30, ey = -12;
      if (open > 0.2) {
        ctx.beginPath(); ctx.ellipse(ex, ey, 14, 17 * open, 0, 0, 7);
        ctx.fillStyle = "rgba(240,240,255,0.10)"; ctx.fill();
        glow(ctx, rgba(C, 1), 8); ctx.strokeStyle = rgba(C, 1); ctx.lineWidth = 2; ctx.stroke();
        ctx.save(); ctx.clip();
        const ix = ex + f.gaze.x * 5, iy = ey + f.gaze.y * 4 + 1;
        const ig = ctx.createRadialGradient(ix, iy, 1, ix, iy, 11);
        ig.addColorStop(0, "#fff"); ig.addColorStop(0.35, rgba(A, 1)); ig.addColorStop(1, rgba(A, 0.25));
        ctx.fillStyle = ig; ctx.beginPath(); ctx.arc(ix, iy, 10.5 + (st === "listening" ? 1 : 0), 0, 7); ctx.fill();
        ctx.fillStyle = "rgba(5,5,20,0.95)"; ctx.beginPath(); ctx.arc(ix, iy, 5, 0, 7); ctx.fill();
        ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(ix - 3.5, iy - 4, 2.6, 0, 7); ctx.fill();
        ctx.beginPath(); ctx.arc(ix + 3, iy + 3.5, 1.2, 0, 7); ctx.fill();
        ctx.restore();
      } else { // closed happy arc
        glow(ctx, rgba(C, 1), 8);
        ctx.beginPath(); ctx.arc(ex, ey + 4, 11, Math.PI * 1.15, Math.PI * 1.85); ctx.strokeStyle = rgba(C, 1); ctx.lineWidth = 2.6; ctx.stroke();
      }
      // lashes (she's a girl monkey ✨)
      ctx.strokeStyle = rgba(C, 1); ctx.lineWidth = 2;
      const lx = ex + s * 13, ly = ey - 10 * open;
      ctx.beginPath(); ctx.moveTo(lx, ly); ctx.lineTo(lx + s * 7, ly - 5); ctx.moveTo(lx - s * 3, ly - 4 * open); ctx.lineTo(lx + s * 2, ly - 10); ctx.stroke();
      // brows
      const by = ey - 34 - f.ex.brow * 6;
      ctx.beginPath(); ctx.moveTo(ex - s * 10, by + 2 + (f.ex.brow < 0 ? -f.ex.brow * 5 : 0)); ctx.quadraticCurveTo(ex, by - 4, ex + s * 12, by + 1);
      ctx.lineWidth = 2.4; ctx.stroke();
    }
    // round glasses (frames + bridge + temples + glint)
    glow(ctx, rgba(C, 1), 12);
    ctx.lineWidth = 3; ctx.strokeStyle = rgba(C, 1);
    for (const s of [-1, 1]) { ctx.beginPath(); ctx.arc(s * 30, -12, 25, 0, 7); ctx.stroke(); }
    ctx.beginPath(); ctx.moveTo(-6, -16); ctx.quadraticCurveTo(0, -22, 6, -16); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(-55, -16); ctx.lineTo(-74, -22); ctx.moveTo(55, -16); ctx.lineTo(74, -22); ctx.stroke();
    ctx.shadowBlur = 0;
    const gl = (t * 0.35) % 1;
    if (gl < 0.25) {
      for (const s of [-1, 1]) {
        ctx.save(); ctx.beginPath(); ctx.arc(s * 30, -12, 24, 0, 7); ctx.clip();
        const x = s * 30 - 30 + gl * 4 * 60;
        ctx.strokeStyle = "rgba(255,255,255,0.35)"; ctx.lineWidth = 6; ctx.beginPath(); ctx.moveTo(x - 10, -40); ctx.lineTo(x + 10, 16); ctx.stroke();
        ctx.restore();
      }
    }

    // ---------- muzzle, nose, mouth (lip-sync)
    glow(ctx, rgba(C, 0.9), 8);
    ctx.beginPath(); ctx.ellipse(0, 40, 36, 26, 0, 0, 7);
    ctx.fillStyle = rgba(A, 0.08); ctx.fill(); ctx.strokeStyle = rgba(C, 0.75); ctx.lineWidth = 1.8; ctx.stroke();
    ctx.fillStyle = rgba(C, 0.95);
    for (const s of [-1, 1]) { ctx.beginPath(); ctx.ellipse(s * 6, 26, 3, 2.2, s * 0.4, 0, 7); ctx.fill(); }
    const m = f.mouth, sm = f.ex.smile;
    if (m > 0.08) {
      const w = 14 - m * 3, h = 4 + m * 15;
      ctx.beginPath(); ctx.moveTo(-w, 42); ctx.quadraticCurveTo(0, 40 - sm * 2, w, 42);
      ctx.quadraticCurveTo(w + 2, 42 + h, 0, 44 + h); ctx.quadraticCurveTo(-w - 2, 42 + h, -w, 42); ctx.closePath();
      ctx.fillStyle = "rgba(20,5,30,0.9)"; ctx.fill();
      ctx.strokeStyle = rgba(P, 1); ctx.lineWidth = 2.2; ctx.stroke();
      ctx.save(); ctx.clip();
      ctx.fillStyle = rgba(P, 0.6); ctx.beginPath(); ctx.ellipse(0, 46 + h, w * 0.7, h * 0.45, 0, 0, 7); ctx.fill();
      ctx.restore();
    } else {
      ctx.beginPath(); ctx.moveTo(-15, 40 - sm * 3); ctx.quadraticCurveTo(0, 50 + sm * 7, 15, 40 - sm * 3);
      ctx.strokeStyle = rgba(P, 1); ctx.lineWidth = 2.4; ctx.stroke();
      ctx.beginPath(); ctx.moveTo(0, 30); ctx.lineTo(0, 37); ctx.strokeStyle = rgba(C, 0.6); ctx.lineWidth = 1.5; ctx.stroke();
    }
    ctx.restore(); // face mask translate

    // ---------- thinking bubble
    if (st === "thinking") {
      ctx.shadowBlur = 0;
      ctx.strokeStyle = rgba(C, 0.9); ctx.lineWidth = 1.8;
      ctx.beginPath(); ctx.arc(104, -104, 4, 0, 7); ctx.stroke();
      ctx.beginPath(); ctx.arc(118, -122, 7, 0, 7); ctx.stroke();
      ctx.beginPath(); ctx.ellipse(150, -150, 30, 20, 0, 0, 7); ctx.stroke();
      for (let i = 0; i < 3; i++) {
        ctx.fillStyle = rgba(A, 0.3 + 0.7 * Math.max(0, Math.sin(t * 6 - i * 0.8)));
        ctx.beginPath(); ctx.arc(138 + i * 12, -150, 3.6, 0, 7); ctx.fill();
      }
    }
    ctx.shadowBlur = 0;
    ctx.restore();
  };
})();
