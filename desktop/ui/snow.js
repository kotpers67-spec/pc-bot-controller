(() => {
  'use strict';

  const MAX_FLAKES = 135;
  const BIN_W = 4;
  const MAX_BTN_PARTICLES = 70;
  const MAX_BTN_HEIGHT = 8;
  const MAX_GROUND_HEIGHT = 26;

  let canvas = null;
  let ctx = null;
  let rafId = 0;
  let enabled = true;
  let width = 0;
  let height = 0;
  let dpr = 1;

  const flakes = [];
  const splashParticles = [];
  const btnMap = new WeakMap();
  let visibleButtons = [];
  let lastBtnScan = 0;

  let groundHeights = [];
  let groundParticles = [];

  const tractor = {
    active: false,
    dir: 1, // 1 = left->right, -1 = right->left
    x: -90,
    speed: 1.55,
    wheelAngle: 0,
    scoopParticles: [],
    smokePuffs: [],
    lastSweepTime: 0,
    cooldownMs: 14000,
  };

  function isLightTheme() {
    return document.documentElement.getAttribute('data-theme') === 'light';
  }

  function ensureCanvas() {
    if (canvas) return;
    canvas = document.createElement('canvas');
    canvas.id = 'swa-snow-canvas';
    canvas.setAttribute('aria-hidden', 'true');
    canvas.style.cssText = [
      'position:fixed',
      'inset:0',
      'width:100vw',
      'height:100vh',
      'pointer-events:none',
      'z-index:9990',
    ].join(';');
    document.body.appendChild(canvas);
    ctx = canvas.getContext('2d');
    resize();
  }

  function resize() {
    if (!canvas) return;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    width = window.innerWidth;
    height = window.innerHeight;
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    if (ctx) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const binCount = Math.max(1, Math.ceil(width / BIN_W));
    const prev = groundHeights;
    groundHeights = new Array(binCount).fill(0);
    for (let i = 0; i < Math.min(prev.length, binCount); i++) {
      groundHeights[i] = prev[i];
    }
    groundParticles = groundParticles.filter((p) => p.x <= width);
  }

  function spawnFlake(randomY = false) {
    return {
      x: Math.random() * Math.max(width, 300),
      y: randomY ? Math.random() * Math.max(height, 300) : -6 - Math.random() * 24,
      r: 0.9 + Math.random() * 1.65,
      vy: 0.55 + Math.random() * 1.05,
      vx: (Math.random() - 0.5) * 0.35,
      phase: Math.random() * Math.PI * 2,
      alpha: 0.55 + Math.random() * 0.4,
    };
  }

  function initFlakes() {
    flakes.length = 0;
    for (let i = 0; i < MAX_FLAKES; i++) {
      flakes.push(spawnFlake(true));
    }
  }

  function scanVisibleButtons(now) {
    if (now - lastBtnScan < 260) return;
    lastBtnScan = now;
    const candidates = document.querySelectorAll('.keycap-btn, .tab-btn.is-active, .custom-select-trigger');
    const next = [];
    for (let i = 0; i < candidates.length; i++) {
      const el = candidates[i];
      if (el.offsetParent === null) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width < 24 || rect.height < 18) continue;
      if (rect.bottom < 0 || rect.top > height - 28 || rect.right < 0 || rect.left > width) continue;
      let store = btnMap.get(el);
      if (!store || Math.abs(store.w - rect.width) > 4) {
        const bins = new Array(Math.max(1, Math.floor(rect.width / BIN_W))).fill(0);
        store = { w: rect.width, bins, particles: [] };
        btnMap.set(el, store);
      }
      next.push({ el, rect, store });
    }
    visibleButtons = next;
  }

  function shakeButtonSnow(el) {
    const store = btnMap.get(el);
    if (!store || !store.particles.length) return;
    const rect = el.getBoundingClientRect();
    const count = Math.min(store.particles.length, 28);
    for (let i = 0; i < count; i++) {
      const p = store.particles[i];
      splashParticles.push({
        x: rect.left + p.rx,
        y: rect.top + p.ry,
        vx: (Math.random() - 0.5) * 2.2,
        vy: -0.6 - Math.random() * 1.4,
        r: p.r,
        alpha: 0.9,
      });
    }
    store.particles.length = 0;
    store.bins.fill(0);
  }

  function addSnowToButton(btnEntry, hitX) {
    const { rect, store } = btnEntry;
    if (store.particles.length >= MAX_BTN_PARTICLES) return false;
    const rx = Math.max(3, Math.min(rect.width - 3, hitX - rect.left));
    const binIdx = Math.max(0, Math.min(store.bins.length - 1, Math.floor(rx / BIN_W)));
    const curH = store.bins[binIdx];
    if (curH >= MAX_BTN_HEIGHT) return false;

    const addH = 0.8 + Math.random() * 0.9;
    store.bins[binIdx] = Math.min(MAX_BTN_HEIGHT, curH + addH);
    const ry = -curH + 1.2 + (Math.random() - 0.5) * 1.4;
    store.particles.push({
      rx,
      ry,
      r: 0.9 + Math.random() * 1.1,
      alpha: 0.72 + Math.random() * 0.25,
    });
    return true;
  }

  function addSnowToGround(x, r, alpha) {
    if (!groundHeights.length) return;
    const idx = Math.max(0, Math.min(groundHeights.length - 1, Math.floor(x / BIN_W)));
    const h = groundHeights[idx];
    if (h >= MAX_GROUND_HEIGHT) return;
    const inc = 0.65 + Math.random() * 0.7;
    groundHeights[idx] = Math.min(MAX_GROUND_HEIGHT, h + inc);
    if (groundParticles.length > 2600) {
      groundParticles.shift();
    }
    groundParticles.push({
      x: Math.max(1, Math.min(width - 1, x + (Math.random() - 0.5) * 2)),
      y: height - 1 - h - Math.random() * 1.2,
      r: r * (0.9 + Math.random() * 0.35),
      alpha: Math.min(0.95, alpha + 0.1),
    });
  }

  function maybeStartTractor(now) {
    if (tractor.active) return;
    if (now - tractor.lastSweepTime < tractor.cooldownMs) return;
    if (groundParticles.length < 75) return;

    tractor.active = true;
    tractor.dir = Math.random() < 0.5 ? 1 : -1;
    tractor.x = tractor.dir === 1 ? -75 : width + 75;
    tractor.wheelAngle = 0;
    tractor.scoopParticles = [];
    tractor.smokePuffs = [];
  }

  function updateTractor(now) {
    maybeStartTractor(now);
    if (!tractor.active) return;

    tractor.x += tractor.speed * tractor.dir;
    tractor.wheelAngle += 0.14 * tractor.dir;

    // Blade position in front of tractor
    const bladeX = tractor.dir === 1 ? tractor.x + 48 : tractor.x - 48;
    const clearLeft = Math.min(bladeX - 6, tractor.dir === 1 ? tractor.x + 28 : bladeX);
    const clearRight = Math.max(bladeX + 6, tractor.dir === 1 ? bladeX : tractor.x - 28);

    // Clear ground bins in front of blade
    const bStart = Math.max(0, Math.floor(clearLeft / BIN_W));
    const bEnd = Math.min(groundHeights.length - 1, Math.ceil(clearRight / BIN_W));
    let swept = 0;
    for (let i = bStart; i <= bEnd; i++) {
      if (groundHeights[i] > 0) {
        swept += groundHeights[i];
        groundHeights[i] = 0;
      }
    }

    // Collect swept particles into scoop & toss a few spray flakes
    if (groundParticles.length) {
      const kept = [];
      for (let i = 0; i < groundParticles.length; i++) {
        const p = groundParticles[i];
        if (p.x >= clearLeft && p.x <= clearRight) {
          if (tractor.scoopParticles.length < 95 && Math.random() < 0.65) {
            tractor.scoopParticles.push({
              ox: (Math.random() - 0.5) * 11,
              oy: -Math.random() * Math.min(13, 3 + tractor.scoopParticles.length * 0.12),
              r: p.r,
            });
          } else if (Math.random() < 0.16) {
            splashParticles.push({
              x: bladeX,
              y: height - 6 - Math.random() * 8,
              vx: tractor.dir * (0.7 + Math.random() * 1.4),
              vy: -1.1 - Math.random() * 1.6,
              r: p.r,
              alpha: 0.9,
            });
          }
        } else {
          kept.push(p);
        }
      }
      groundParticles = kept;
    }

    // Exhaust smoke puffs
    if (Math.random() < 0.18) {
      tractor.smokePuffs.push({
        x: tractor.x + (tractor.dir === 1 ? 18 : -18),
        y: height - 30,
        r: 2 + Math.random() * 2,
        alpha: 0.55,
      });
    }
    for (let i = tractor.smokePuffs.length - 1; i >= 0; i--) {
      const s = tractor.smokePuffs[i];
      s.y -= 0.45;
      s.x -= tractor.dir * 0.25;
      s.r += 0.06;
      s.alpha -= 0.015;
      if (s.alpha <= 0) tractor.smokePuffs.splice(i, 1);
    }

    // Finish sweep when offscreen
    if ((tractor.dir === 1 && tractor.x > width + 95) || (tractor.dir === -1 && tractor.x < -95)) {
      tractor.active = false;
      tractor.lastSweepTime = now;
      tractor.scoopParticles.length = 0;
    }
  }

  function drawParticle(x, y, r, alpha, light) {
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    if (light) {
      ctx.fillStyle = `rgba(255, 255, 255, ${alpha})`;
      ctx.shadowColor = 'rgba(100, 150, 210, 0.45)';
      ctx.shadowBlur = 2.5;
    } else {
      ctx.fillStyle = `rgba(240, 248, 255, ${alpha})`;
      ctx.shadowBlur = 0;
    }
    ctx.fill();
  }

  function drawTractor(now) {
    if (!tractor.active) return;
    const light = isLightTheme();
    const baseY = height;

    // Smoke
    for (let i = 0; i < tractor.smokePuffs.length; i++) {
      const s = tractor.smokePuffs[i];
      ctx.beginPath();
      ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
      ctx.fillStyle = light ? `rgba(120, 130, 145, ${s.alpha})` : `rgba(200, 215, 235, ${s.alpha})`;
      ctx.fill();
    }

    ctx.save();
    ctx.translate(tractor.x, baseY);
    if (tractor.dir === -1) {
      ctx.scale(-1, 1);
    }

    // Headlight beam
    const grad = ctx.createLinearGradient(28, -14, 78, -6);
    grad.addColorStop(0, 'rgba(254, 240, 138, 0.36)');
    grad.addColorStop(1, 'rgba(254, 240, 138, 0)');
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.moveTo(28, -16);
    ctx.lineTo(78, -24);
    ctx.lineTo(78, 0);
    ctx.lineTo(28, -10);
    ctx.closePath();
    ctx.fill();

    // Exhaust pipe
    ctx.fillStyle = '#475569';
    ctx.fillRect(16, -29, 3, 12);

    // Engine hood
    ctx.fillStyle = '#ef4444';
    ctx.beginPath();
    ctx.roundRect(4, -20, 24, 12, 3);
    ctx.fill();

    // Cab
    ctx.fillStyle = '#dc2626';
    ctx.beginPath();
    ctx.roundRect(-18, -28, 23, 20, 4);
    ctx.fill();

    // Cab window
    ctx.fillStyle = '#bae6fd';
    ctx.beginPath();
    ctx.roundRect(-14, -25, 15, 10, 2);
    ctx.fill();

    // Beacon light (blinking amber)
    const blink = Math.sin(now * 0.015) > 0;
    ctx.fillStyle = blink ? '#f59e0b' : '#b45309';
    ctx.beginPath();
    ctx.arc(-6, -30, 3, 0, Math.PI * 2);
    ctx.fill();
    if (blink) {
      ctx.fillStyle = 'rgba(251, 191, 36, 0.35)';
      ctx.beginPath();
      ctx.arc(-6, -30, 7, 0, Math.PI * 2);
      ctx.fill();
    }

    // Chassis bar
    ctx.fillStyle = '#334155';
    ctx.fillRect(-19, -9, 48, 4);

    // Front plow arm & curved snow blade
    ctx.strokeStyle = '#64748b';
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.moveTo(26, -10);
    ctx.lineTo(39, -6);
    ctx.stroke();

    ctx.fillStyle = '#f59e0b';
    ctx.beginPath();
    ctx.moveTo(38, -17);
    ctx.quadraticCurveTo(46, -9, 48, -1);
    ctx.lineTo(42, -1);
    ctx.quadraticCurveTo(40, -8, 35, -15);
    ctx.closePath();
    ctx.fill();

    // Snow pile carried inside the scoop (as particles!)
    for (let i = 0; i < tractor.scoopParticles.length; i++) {
      const sp = tractor.scoopParticles[i];
      ctx.beginPath();
      ctx.arc(46 + sp.ox * 0.45, -2 + sp.oy, sp.r, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(248, 252, 255, 0.94)';
      ctx.fill();
    }

    // Wheels (rear big, front smaller)
    const drawWheel = (wx, wy, wr) => {
      ctx.save();
      ctx.translate(wx, wy);
      ctx.rotate(tractor.wheelAngle);
      ctx.fillStyle = '#1e293b';
      ctx.beginPath();
      ctx.arc(0, 0, wr, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = '#94a3b8';
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(-wr * 0.55, 0);
      ctx.lineTo(wr * 0.55, 0);
      ctx.moveTo(0, -wr * 0.55);
      ctx.lineTo(0, wr * 0.55);
      ctx.stroke();
      ctx.fillStyle = '#eab308';
      ctx.beginPath();
      ctx.arc(0, 0, wr * 0.32, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    };
    drawWheel(-10, -7, 7);
    drawWheel(17, -5.5, 5.5);

    ctx.restore();
  }

  function step(now) {
    if (!enabled) return;
    if (!ctx) {
      rafId = requestAnimationFrame(step);
      return;
    }

    ctx.clearRect(0, 0, width, height);
    scanVisibleButtons(now);
    const light = isLightTheme();

    // 1. Update & draw falling snowflakes
    for (let i = 0; i < flakes.length; i++) {
      const f = flakes[i];
      f.phase += 0.025;
      f.x += f.vx + Math.sin(f.phase) * 0.35;
      f.y += f.vy;

      if (f.x < -5) f.x = width + 4;
      if (f.x > width + 5) f.x = -4;

      // Check collision with top edge of visible buttons
      let settledOnBtn = false;
      for (let b = 0; b < visibleButtons.length; b++) {
        const entry = visibleButtons[b];
        const r = entry.rect;
        if (f.y >= r.top - 1.5 && f.y <= r.top + 4.5 && f.x >= r.left + 3 && f.x <= r.right - 3) {
          if (Math.random() < 0.55 && addSnowToButton(entry, f.x)) {
            settledOnBtn = true;
            break;
          }
        }
      }
      if (settledOnBtn) {
        flakes[i] = spawnFlake(false);
        continue;
      }

      // Check collision with ground snow
      const gIdx = Math.max(0, Math.min(groundHeights.length - 1, Math.floor(f.x / BIN_W)));
      const groundTop = height - 1 - (groundHeights[gIdx] || 0);
      if (f.y >= groundTop) {
        addSnowToGround(f.x, f.r, f.alpha);
        flakes[i] = spawnFlake(false);
        continue;
      }

      drawParticle(f.x, f.y, f.r, f.alpha, light);
    }

    // 2. Draw accumulated snow particles on visible buttons
    for (let b = 0; b < visibleButtons.length; b++) {
      const { rect, store } = visibleButtons[b];
      const parts = store.particles;
      for (let p = 0; p < parts.length; p++) {
        const pt = parts[p];
        drawParticle(rect.left + pt.rx, rect.top + pt.ry, pt.r, pt.alpha, light);
      }
    }

    // 3. Draw accumulated ground snow particles
    for (let i = 0; i < groundParticles.length; i++) {
      const gp = groundParticles[i];
      drawParticle(gp.x, gp.y, gp.r, gp.alpha, light);
    }

    // 4. Update & draw splash particles (from button clicks or tractor plow)
    for (let i = splashParticles.length - 1; i >= 0; i--) {
      const sp = splashParticles[i];
      sp.x += sp.vx;
      sp.y += sp.vy;
      sp.vy += 0.08;
      sp.alpha -= 0.025;
      if (sp.alpha <= 0 || sp.y > height) {
        splashParticles.splice(i, 1);
      } else {
        drawParticle(sp.x, sp.y, sp.r, sp.alpha, light);
      }
    }

    // 5. Update & draw mini-tractor clearing bottom snow
    updateTractor(now);
    drawTractor(now);

    ctx.shadowBlur = 0;
    rafId = requestAnimationFrame(step);
  }

  function start() {
    ensureCanvas();
    if (!flakes.length) initFlakes();
    if (!rafId) {
      tractor.lastSweepTime = performance.now() - 4000;
      rafId = requestAnimationFrame(step);
    }
  }

  function stop() {
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
    if (ctx) {
      ctx.clearRect(0, 0, width, height);
    }
  }

  function setEnabled(next) {
    enabled = Boolean(next);
    if (enabled) {
      start();
    } else {
      stop();
    }
  }

  window.SwaSnow = { setEnabled };

  window.addEventListener('resize', resize);
  window.addEventListener('scroll', () => { lastBtnScan = 0; }, true);
  document.addEventListener('click', (e) => {
    const btn = e.target.closest?.('.keycap-btn, .tab-btn, .custom-select-trigger');
    if (btn) shakeButtonSnow(btn);
    lastBtnScan = 0;
  }, true);

  function boot() {
    try {
      const prefs = JSON.parse(localStorage.getItem('swa_ui_prefs') || 'null');
      if (prefs && (prefs.snow === false || prefs.motion === 'off')) {
        enabled = false;
        return;
      }
    } catch {}
    start();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
