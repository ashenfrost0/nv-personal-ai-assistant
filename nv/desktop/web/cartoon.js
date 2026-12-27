/* N-V cartoon character (default avatar): friendly anime-style girl with glowing headphones.
 * Drawn procedurally; driven by the shared NVFace state (blink, gaze, mouth/lip-sync, expression, accent colour).
 * NVFace calls window.NVDrawCartoon(face, ctx, t) inside a translated/scaled context (character box ≈ ±160 × ±200).
 */
"use strict";
(function () {
  const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;
  const INK = "#2b1b3d";
  const SKIN = "#ffe0cc", SKIN_SH = "#f6c3a8", BLUSH = "rgba(255,120,150,0.35)";
  const HAIR = "#3d2a78", HAIR_SH = "#2a1c59", HAIR_HI = "#7a62d6";
  const IRIS_A = "#8f6bff", IRIS_B = "#3a1f9a";

  function outline(ctx, w = 3) { ctx.strokeStyle = INK; ctx.lineWidth = w; ctx.stroke(); }

  window.NVDrawCartoon = function (f, ctx, t) {
    const A = f.acc, st = f.state;
    const bounce = Math.sin(t * 2.2) * 2.5 + (st === "speaking" ? Math.abs(Math.sin(t * 7)) * f.level * 3 : 0);
    const sway = Math.sin(t * 1.1) * 0.03 + f.gaze.x * 0.04;
    ctx.save();
    ctx.translate(0, bounce);
    ctx.lineJoin = "round"; ctx.lineCap = "round";

    // ---------- body: neck + hoodie
    ctx.beginPath(); ctx.moveTo(-16, 88); ctx.lineTo(-18, 118); ctx.lineTo(18, 118); ctx.lineTo(16, 88); ctx.closePath();
    ctx.fillStyle = SKIN_SH; ctx.fill(); outline(ctx, 2.5);
    ctx.beginPath();
    ctx.moveTo(-120, 200); ctx.bezierCurveTo(-118, 150, -80, 122, -30, 114); ctx.quadraticCurveTo(0, 132, 30, 114);
    ctx.bezierCurveTo(80, 122, 118, 150, 120, 200); ctx.closePath();
    const hood = ctx.createLinearGradient(0, 110, 0, 200); hood.addColorStop(0, "#3a2b66"); hood.addColorStop(1, "#1d1538");
    ctx.fillStyle = hood; ctx.fill(); outline(ctx);
    ctx.beginPath(); ctx.moveTo(-30, 116); ctx.quadraticCurveTo(0, 140, 30, 116);
    ctx.strokeStyle = rgba(A, 0.95); ctx.lineWidth = 3; ctx.shadowColor = rgba(A, 1); ctx.shadowBlur = 10; ctx.stroke(); ctx.shadowBlur = 0;
    // hoodie strings + badge
    ctx.strokeStyle = "#cfc4ff"; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(-12, 132); ctx.lineTo(-14, 160); ctx.moveTo(12, 132); ctx.lineTo(14, 158); ctx.stroke();
    ctx.fillStyle = rgba(A, 0.9); ctx.beginPath(); ctx.arc(-58, 160, 7, 0, 7); ctx.fill();
    ctx.fillStyle = "#fff"; ctx.font = "bold 8px sans-serif"; ctx.textAlign = "center"; ctx.fillText("NV", -58, 163);

    ctx.save(); ctx.rotate(sway);

    // ---------- back hair (bob)
    ctx.beginPath();
    ctx.moveTo(-100, -20);
    ctx.bezierCurveTo(-112, -120, 112, -120, 100, -20);
    ctx.bezierCurveTo(104, 30, 98, 70, 84, 92 + Math.sin(t * 1.6) * 2);
    ctx.quadraticCurveTo(60, 98, 50, 70);
    ctx.lineTo(-50, 70);
    ctx.quadraticCurveTo(-60, 98, -84, 92 + Math.sin(t * 1.6 + 1) * 2);
    ctx.bezierCurveTo(-98, 70, -104, 30, -100, -20);
    ctx.fillStyle = HAIR_SH; ctx.fill(); outline(ctx);

    // ---------- head
    ctx.beginPath();
    ctx.moveTo(0, -102);
    ctx.bezierCurveTo(60, -102, 88, -64, 86, -10);
    ctx.bezierCurveTo(84, 40, 52, 86, 0, 92);
    ctx.bezierCurveTo(-52, 86, -84, 40, -86, -10);
    ctx.bezierCurveTo(-88, -64, -60, -102, 0, -102);
    const skin = ctx.createRadialGradient(-20, -30, 10, 0, 0, 110);
    skin.addColorStop(0, "#fff0e4"); skin.addColorStop(0.7, SKIN); skin.addColorStop(1, SKIN_SH);
    ctx.fillStyle = skin; ctx.fill(); outline(ctx);

    // cheeks
    for (const s of [-1, 1]) {
      ctx.fillStyle = BLUSH; ctx.beginPath(); ctx.ellipse(s * 50, 34, 14 + f.ex.smile * 3, 8, 0, 0, 7); ctx.fill();
      ctx.strokeStyle = "rgba(255,110,140,0.5)"; ctx.lineWidth = 1.4;
      for (let i = 0; i < 3; i++) { ctx.beginPath(); ctx.moveTo(s * 44 + i * 5 - 5, 30); ctx.lineTo(s * 44 + i * 5 - 8, 37); ctx.stroke(); }
    }

    // ---------- eyes
    const blink = f.blink, open = Math.max(0.06, (1 - blink) * f.ex.open);
    for (const s of [-1, 1]) {
      const ex = s * 36, ey = 6, rx = 20, ry = 25 * open;
      // white
      ctx.beginPath(); ctx.ellipse(ex, ey, rx, Math.max(2, ry), 0, 0, 7);
      ctx.fillStyle = "#ffffff"; ctx.fill();
      if (open > 0.15) {
        ctx.save(); ctx.clip();
        const ix = ex + f.gaze.x * 7, iy = ey + f.gaze.y * 6 + 2;
        const ig = ctx.createLinearGradient(0, iy - 20, 0, iy + 20);
        ig.addColorStop(0, IRIS_B); ig.addColorStop(0.6, IRIS_A); ig.addColorStop(1, "#c7b5ff");
        ctx.fillStyle = ig; ctx.beginPath(); ctx.ellipse(ix, iy, 15, 19, 0, 0, 7); ctx.fill();
        ctx.fillStyle = "#1a0f33"; ctx.beginPath(); ctx.ellipse(ix, iy + 1, 7 + (st === "listening" ? 1.5 : 0), 9, 0, 0, 7); ctx.fill();
        // sparkle highlights (state-tinted ring)
        ctx.strokeStyle = rgba(A, 0.7); ctx.lineWidth = 1.5; ctx.beginPath(); ctx.ellipse(ix, iy, 12, 16, 0, 0.5, 2.5); ctx.stroke();
        ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.ellipse(ix - 6, iy - 8, 5.5, 6.5, -0.3, 0, 7); ctx.fill();
        ctx.beginPath(); ctx.arc(ix + 6, iy + 8, 2.6, 0, 7); ctx.fill();
        ctx.beginPath(); ctx.arc(ix + 7, iy - 9, 1.6, 0, 7); ctx.fill();
        ctx.restore();
      }
      ctx.beginPath(); ctx.ellipse(ex, ey, rx, Math.max(2, ry), 0, 0, 7); outline(ctx, 2.6);
      // upper lash line (thick) + outer flicks
      ctx.beginPath();
      ctx.ellipse(ex, ey, rx + 1, Math.max(2, ry) + 1, 0, Math.PI * 1.05, Math.PI * 1.95);
      ctx.strokeStyle = INK; ctx.lineWidth = 4.5; ctx.stroke();
      const ox = ex + s * (rx - 1), oy = ey - Math.max(2, ry) * 0.55;
      ctx.lineWidth = 3;
      ctx.beginPath(); ctx.moveTo(ox, oy); ctx.quadraticCurveTo(ox + s * 7, oy - 4, ox + s * 11, oy - 9); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(ox - s * 3, oy - 6); ctx.quadraticCurveTo(ox + s * 3, oy - 11, ox + s * 6, oy - 16); ctx.stroke();
      // happy closed-eye arcs when blinking fully
      if (open < 0.12) { ctx.beginPath(); ctx.arc(ex, ey + 4, rx * 0.8, Math.PI * 1.15, Math.PI * 1.85); ctx.lineWidth = 3.5; ctx.stroke(); }
      // brows
      const by = ey - 36 - f.ex.brow * 7, tilt = f.ex.brow < 0 ? -f.ex.brow * 6 : 0;
      ctx.beginPath(); ctx.moveTo(ex - s * 14, by + 3 + tilt); ctx.quadraticCurveTo(ex, by - 4, ex + s * 15, by + 1);
      ctx.strokeStyle = HAIR; ctx.lineWidth = 4; ctx.stroke();
    }

    // nose
    ctx.beginPath(); ctx.moveTo(-2, 30); ctx.quadraticCurveTo(2, 34, 5, 31); ctx.strokeStyle = "#d8907a"; ctx.lineWidth = 2; ctx.stroke();

    // ---------- mouth
    const m = f.mouth, smile = f.ex.smile;
    if (m > 0.08) {
      const w = 13 - m * 3, h = 6 + m * 14;
      ctx.beginPath();
      ctx.moveTo(-w, 46);
      ctx.quadraticCurveTo(0, 44 - smile * 2, w, 46);
      ctx.quadraticCurveTo(w + 2, 46 + h, 0, 48 + h);
      ctx.quadraticCurveTo(-w - 2, 46 + h, -w, 46);
      ctx.closePath();
      ctx.fillStyle = "#8a2a3e"; ctx.fill();
      ctx.save(); ctx.clip();
      ctx.fillStyle = "#ff8aa0"; ctx.beginPath(); ctx.ellipse(0, 50 + h, w * 0.75, h * 0.4, 0, 0, 7); ctx.fill();
      ctx.fillStyle = "#fff"; ctx.fillRect(-w, 45, w * 2, 3.2);
      ctx.restore();
      outline(ctx, 2.4);
    } else {
      ctx.beginPath(); ctx.moveTo(-12, 45 - smile * 2); ctx.quadraticCurveTo(0, 45 + 6 + smile * 6, 12, 45 - smile * 2);
      ctx.strokeStyle = INK; ctx.lineWidth = 2.8; ctx.stroke();
      if (smile > 0.3) { // little smile dimples
        ctx.lineWidth = 1.6; ctx.beginPath(); ctx.moveTo(-14, 43 - smile * 2); ctx.lineTo(-11, 46 - smile * 2);
        ctx.moveTo(14, 43 - smile * 2); ctx.lineTo(11, 46 - smile * 2); ctx.stroke();
      }
    }

    // ---------- bangs (front hair) with highlight
    ctx.beginPath();
    ctx.moveTo(-90, -6);
    ctx.bezierCurveTo(-98, -96, -40, -122, 4, -118);
    ctx.bezierCurveTo(56, -116, 98, -90, 90, -6);
    // scalloped fringe edge, right → left
    const fr = [[90, -6], [74, -38], [60, -28], [46, -58], [26, -36], [8, -62], [-14, -38], [-34, -60], [-52, -32], [-66, -50], [-78, -20], [-90, -6]];
    for (let i = 1; i < fr.length; i++) {
      const [x0, y0] = fr[i - 1], [x1, y1] = fr[i];
      ctx.quadraticCurveTo((x0 + x1) / 2, Math.max(y0, y1) + 10, x1, y1);
    }
    ctx.closePath();
    const hg = ctx.createLinearGradient(0, -120, 0, -20); hg.addColorStop(0, HAIR); hg.addColorStop(1, HAIR_SH);
    ctx.fillStyle = hg; ctx.fill(); outline(ctx);
    // side locks
    for (const s of [-1, 1]) {
      ctx.beginPath(); ctx.moveTo(s * 86, -30);
      ctx.bezierCurveTo(s * 96, 10, s * 90, 50, s * 76 + Math.sin(t * 1.7 + s) * 2, 74);
      ctx.bezierCurveTo(s * 72, 40, s * 74, 10, s * 70, -20); ctx.closePath();
      ctx.fillStyle = HAIR; ctx.fill(); outline(ctx, 2.5);
    }
    // shine
    ctx.beginPath(); ctx.moveTo(-50, -92); ctx.quadraticCurveTo(-10, -112, 36, -96);
    ctx.strokeStyle = HAIR_HI; ctx.lineWidth = 6; ctx.stroke();
    ctx.beginPath(); ctx.moveTo(44, -92); ctx.lineTo(54, -86); ctx.stroke();
    // little star hair clip
    ctx.save(); ctx.translate(58, -62); ctx.rotate(t * 0.6);
    ctx.beginPath();
    for (let i = 0; i < 10; i++) { const r = i % 2 ? 4 : 9, a = (i / 10) * Math.PI * 2 - Math.PI / 2; ctx.lineTo(Math.cos(a) * r, Math.sin(a) * r); }
    ctx.closePath(); ctx.fillStyle = "#ffd66b"; ctx.fill(); outline(ctx, 1.6); ctx.restore();

    // ---------- headphones (glow = state)
    ctx.beginPath(); ctx.arc(0, -16, 104, Math.PI * 1.08, Math.PI * 1.92);
    ctx.strokeStyle = "#24193f"; ctx.lineWidth = 10; ctx.stroke();
    ctx.strokeStyle = rgba(A, 0.8); ctx.lineWidth = 2.5; ctx.stroke();
    for (const s of [-1, 1]) {
      ctx.beginPath(); ctx.roundRect ? ctx.roundRect(s * 100 - 14, -34, 28, 46, 12) : ctx.rect(s * 100 - 14, -34, 28, 46);
      ctx.fillStyle = "#2a1f4a"; ctx.fill(); outline(ctx, 2.5);
      const glow = st === "listening" ? 0.6 + 0.4 * Math.sin(t * 8) : st === "speaking" ? 0.5 + f.level * 0.5 : 0.45;
      ctx.beginPath(); ctx.ellipse(s * 100, -11, 7, 15, 0, 0, 7);
      ctx.fillStyle = rgba(A, glow); ctx.shadowColor = rgba(A, 1); ctx.shadowBlur = 14; ctx.fill(); ctx.shadowBlur = 0;
      if (st === "listening") { // sound ripples coming in
        for (let k = 0; k < 3; k++) {
          const ph = ((t * 1.4 + k / 3) % 1);
          ctx.beginPath(); ctx.arc(s * 100, -11, 22 + (1 - ph) * 30, s > 0 ? -0.6 : Math.PI - 0.6, s > 0 ? 0.6 : Math.PI + 0.6);
          ctx.strokeStyle = rgba(A, ph * 0.7); ctx.lineWidth = 2; ctx.stroke();
        }
      }
    }
    // mic boom
    ctx.beginPath(); ctx.moveTo(-100, 10); ctx.quadraticCurveTo(-92, 50, -50, 58);
    ctx.strokeStyle = "#24193f"; ctx.lineWidth = 3.5; ctx.stroke();
    ctx.fillStyle = rgba(A, st === "speaking" ? 0.6 + f.level * 0.4 : 0.5);
    ctx.beginPath(); ctx.arc(-48, 58, 4.5, 0, 7); ctx.fill(); outline(ctx, 1.5);

    ctx.restore(); // sway

    // ---------- thinking bubble
    if (st === "thinking") {
      ctx.fillStyle = "rgba(255,255,255,0.92)";
      ctx.beginPath(); ctx.arc(96, -110, 4, 0, 7); ctx.fill();
      ctx.beginPath(); ctx.arc(108, -126, 7, 0, 7); ctx.fill();
      ctx.beginPath(); ctx.ellipse(140, -152, 30, 20, 0, 0, 7); ctx.fill();
      for (let i = 0; i < 3; i++) {
        const a = 0.35 + 0.65 * Math.max(0, Math.sin(t * 6 - i * 0.8));
        ctx.fillStyle = rgba(A, a); ctx.beginPath(); ctx.arc(128 + i * 12, -152, 4, 0, 7); ctx.fill();
      }
    }
    ctx.restore();
  };
})();
