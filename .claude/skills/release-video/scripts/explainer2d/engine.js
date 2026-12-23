// explainer2d engine: every pixel is a pure function of t. window.renderAt(t) poses the page,
// window.safeReport() lists the boxes of the current frame for the 9:16 safe-zone check.
const $ = id => document.getElementById(id);
let SPEC = null, B = null;

const DEFAULT_BOX = { x: 90, y: 620, w: 860, h: 510 };
// Where each prop's origin sits relative to the centre of its box so the default looks centred.
const ANCHOR = { persona: [0, 0], coin: [0, 0], stack: [0, 70], bars: [0, 190], balance: [0, -120], jar: [0, -110], piggy: [0, -60], shield: [0, 0], ribbon: [0, 0], growth: [0, 0], calendar: [0, -75], percent: [0, 0], image: [0, 0], taxyears: [0, 180], juan: [0, 0], bank: [0, 0], coinflow: [0, 0], pile: [0, 0], yearflip: [0, 0], moneybars: [0, 200], stamp: [0, 0], bubble: [0, 0], tags: [0, 0], ficha: [0, 0], cash: [0, 0], counter: [0, 0], globe: [0, 0], split: [0, 0], cart: [0, 0], pricetag: [0, 80], shrinkcoin: [0, -60], monster: [0, 0], hpbar: [0, 0], impact: [0, 0], sketch: [0, 0] };

function rng(seed) {
  return () => { seed |= 0; seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}

const STARS = (() => {
  const r = rng(7), a = [];
  for (let i = 0; i < 170; i++) a.push({ x: r() * 1080, y: r() * 1920, s: .6 + r() * 1.9, f: .4 + r() * 1.6, p: r() * 6.28, big: r() > .93 });
  return a;
})();

// Canal theme: bright toy-world sky, sun, two hills and drifting clouds (light backdrop for white type).
const TINTS = {
  sky: { g: ['#4FB8FF', '#A8E2FF', '#FFF1C9', '#FFE2A8'], h: ['#8FDB7E', '#6CC96A', '#4FB35D'], sun: '#FFD84D' },
  warm: { g: ['#FF9A5A', '#FFC48A', '#FFE9B8', '#FFF3D6'], h: ['#F2B66B', '#E59A55', '#C97B3E'], sun: '#FFF6B0' },
  mint: { g: ['#2BC48A', '#7FE3B8', '#D9F7E6', '#F2FFF7'], h: ['#8FDB7E', '#6CC96A', '#4FB35D'], sun: '#FFF6B0' },
  alert: { g: ['#E5484D', '#FF8A8E', '#FFD1D3', '#FFF0F0'], h: ['#C93A3F', '#A82D32', '#8A2226'], sun: '#FFF6B0' },
  night: { g: ['#1B2A5C', '#3A4F9A', '#7C8FD6', '#C9D3FF'], h: ['#2C3A78', '#222E63', '#19234E'], sun: '#FFF6B0' },
};
function drawCanalBg(t, tint) {
  const P_ = TINTS[tint] ?? TINTS.sky;
  const c = $('bg').getContext('2d');
  c.clearRect(0, 0, 1080, 1920);
  const g = c.createLinearGradient(0, 0, 0, 1920);
  g.addColorStop(0, P_.g[0]); g.addColorStop(.55, P_.g[1]); g.addColorStop(.8, P_.g[2]); g.addColorStop(1, P_.g[3]);
  c.fillStyle = g; c.fillRect(0, 0, 1080, 1920);
  const sun = c.createRadialGradient(830, 330, 40, 830, 330, 260);
  sun.addColorStop(0, '#FFF6B0'); sun.addColorStop(.45, '#FFD84D66'); sun.addColorStop(1, '#FFD84D00');
  c.fillStyle = sun; c.fillRect(0, 0, 1080, 1920);
  c.fillStyle = P_.sun; c.beginPath(); c.arc(830, 330, 74, 0, 7); c.fill();
  for (let i = 0; i < 4; i++) {
    const x = ((i * 380 + t * (14 + i * 4)) % 1400) - 160, y = 470 + (i % 2) * 90;
    c.fillStyle = 'rgba(255,255,255,.92)';
    c.beginPath(); c.ellipse(x, y, 100, 36, 0, 0, 7); c.ellipse(x + 70, y + 8, 70, 30, 0, 0, 7); c.ellipse(x - 60, y + 10, 60, 26, 0, 0, 7); c.fill();
  }
  c.fillStyle = P_.h[0]; c.beginPath(); c.ellipse(120, 1640, 760, 300, 0, 0, 7); c.fill();
  c.fillStyle = P_.h[1]; c.beginPath(); c.ellipse(980, 1700, 720, 260, 0, 0, 7); c.fill();
  c.fillStyle = P_.h[2]; c.fillRect(0, 1780, 1080, 140);
}


// Anime theme (style: anime): 80s cel look from the canal-curiosidades style kit: sunset sky, painted cloud streaks,
// ink-dark skyline, 4-point sparkles, speed lines on cuts. Tints pick the sky; props get an ink outline via #ink.
const ANIME_SKIES = {
  sky: ['#18161C', '#221B31', '#301263', '#4E2092', '#6A2EBF'],
  warm: ['#18161C', '#2b1a30', '#4E2092', '#8f4466', '#D9672C'],
  mint: ['#18161C', '#162036', '#243a80', '#4667D0', '#7290F0'],
  alert: ['#18161C', '#2a1620', '#5c1a14', '#8C1F00', '#CC402F'],
  night: ['#18161C', '#1B1920', '#221B31', '#301263', '#4E2092'],
};
const TOWN = (() => { const r = rng(21), a = []; let x = -40; while (x < 1160) { const w = 62 + r() * 110; a.push({ x, w, h: 170 + r() * 260, win: r() }); x += w; } return a; })();
function drawAnimeBg(t, tint) {
  const sk = ANIME_SKIES[tint] ?? ANIME_SKIES.sky;
  const c = $('bg').getContext('2d');
  c.clearRect(0, 0, 1080, 1920);
  const g = c.createLinearGradient(0, 0, 0, 1700);
  [0, .3, .56, .76, .9].forEach((o, i) => g.addColorStop(o, sk[i]));
  c.fillStyle = g; c.fillRect(0, 0, 1080, 1920);
  const sx = 280, sy = 1180;
  const sun = c.createRadialGradient(sx, sy, 0, sx, sy, 520);
  sun.addColorStop(0, '#F9F9FA'); sun.addColorStop(.3, '#A98EF7dd'); sun.addColorStop(1, '#7F3FE800');
  c.fillStyle = sun; c.fillRect(0, 0, 1080, 1920);
  const streaks = [[320, 360, 460, 40, '#A98EF7', .85], [850, 520, 420, 52, '#7F3FE8', .9], [1100, 250, 380, 34, '#6A2EBF', .85], [200, 760, 380, 38, '#C6B7FB', .95], [760, 980, 520, 44, '#A98EF7', .9], [900, 1300, 330, 26, '#DED7FD', .9], [150, 1500, 400, 30, '#C6B7FB', .8]];
  for (const [x, y, rx, ry, col, a] of streaks) {
    const dx = ((x - t * 22 + 700) % 1700) - 350;
    c.globalAlpha = a * .8; c.fillStyle = col; c.beginPath(); c.ellipse(dx, y, rx, ry, 0, 0, 7); c.fill();
  }
  c.globalAlpha = 1;
  const base = 1790, drift = t * 7;
  for (let i = 0; i < TOWN.length; i++) {
    const b = TOWN[i], x = b.x - (drift * .4 % 1200) , y = base - b.h;
    for (const xx of [x, x + 1200]) {
      c.fillStyle = i % 3 ? '#28262D' : '#221B31'; c.fillRect(xx, y, b.w + 1, 400);
      c.fillStyle = '#C6B7FB'; c.globalAlpha = .75;
      for (let wy = y + 24; wy < base - 20; wy += 42) for (let wx = xx + 10; wx < xx + b.w - 18; wx += 30) if (((wx * 7 + wy * 13 + i * 31) % 11) < 3) c.fillRect(wx, wy, 12, 18);
      c.globalAlpha = 1;
    }
  }
  c.fillStyle = '#18161C'; c.fillRect(0, 1840, 1080, 80);
  const v = c.createRadialGradient(540, 960, 700, 540, 960, 1300);
  v.addColorStop(0, 'rgba(24,22,28,0)'); v.addColorStop(1, 'rgba(24,22,28,.45)');
  c.fillStyle = v; c.fillRect(0, 0, 1080, 1920);
}
function drawAnimeFx(t, tl, idx) {
  const c = $('fx').getContext('2d');
  c.clearRect(0, 0, 1080, 1920);
  const r = rng(55);
  for (let i = 0; i < 16; i++) {
    const x = r() * 1080, y = 280 + r() * 1180, sz = 10 + r() * 22, ph = r() * 6.28, sp = .8 + r() * 1.6;
    const k = Math.max(0, Math.sin(t * sp + ph)); if (k < .2) continue;
    const s = sz * k;
    c.fillStyle = '#DED7FD'; c.globalAlpha = .85; c.save(); c.translate(x, y); c.beginPath();
    c.moveTo(0, -s * 2); c.quadraticCurveTo(s * .12, -s * .12, s * 2, 0); c.quadraticCurveTo(s * .12, s * .12, 0, s * 2); c.quadraticCurveTo(-s * .12, s * .12, -s * 2, 0); c.quadraticCurveTo(-s * .12, -s * .12, 0, -s * 2); c.fill(); c.restore();
  }
  // no speed-line burst on cuts: hard cut between shots (user: transition not needed)
  c.globalAlpha = 1;
}

// Vector theme (style: vector): flat DS-palette shapes, no ink outline, no gradients. Tints pick the flat palette.
const VECTOR_SKIES = {
  sky: { base: '#301263', c: ['#4E2092', '#6A2EBF', '#7F3FE8'], hl: '#C6B7FB' },
  warm: { base: '#3A1D12', c: ['#5A2A14', '#8A3F18', '#EF752E'], hl: '#FFD84D' },
  mint: { base: '#0F3B2E', c: ['#14513F', '#1B7457', '#2AC77E'], hl: '#FFD84D' },
  alert: { base: '#4A1612', c: ['#6E1F18', '#9A2B20', '#CC402F'], hl: '#FFD84D' },
  night: { base: '#18161C', c: ['#221B31', '#28262D', '#301263'], hl: '#C6B7FB' },
};
function drawVectorBg(t, tint) {
  const sk = VECTOR_SKIES[tint] ?? VECTOR_SKIES.sky;
  const c = $('bg').getContext('2d');
  c.clearRect(0, 0, 1080, 1920);
  c.fillStyle = sk.base; c.fillRect(0, 0, 1080, 1920);
  const disc = (x, y, r, col, a = 1) => { c.globalAlpha = a; c.fillStyle = col; c.beginPath(); c.arc(x, y, r, 0, 7); c.fill(); };
  disc(930 + Math.sin(t * .3) * 34, 520, 430, sk.c[0]);
  disc(120 + Math.cos(t * .26) * 30, 1250, 560, sk.c[1], .55);
  disc(820 + Math.sin(t * .22 + 1) * 36, 1560, 330, sk.c[0]);
  disc(930 + Math.sin(t * .3) * 34, 520, 150, sk.c[2], .35);
  c.globalAlpha = .5; c.fillStyle = sk.c[1];
  c.beginPath(); c.moveTo(0, 1010); c.lineTo(1080, 790); c.lineTo(1080, 1000); c.lineTo(0, 1220); c.fill();
  c.globalAlpha = 1; c.fillStyle = '#28262D'; c.fillRect(0, 1700, 1080, 220);
  c.fillStyle = sk.c[2]; c.fillRect(0, 1700, 1080, 10);
  c.globalAlpha = 1;
}
function drawVectorFx(t, tl, idx) {
  const c = $('fx').getContext('2d');
  c.clearRect(0, 0, 1080, 1920);
  const r = rng(91);
  c.strokeStyle = c.fillStyle = '#C6B7FB'; c.lineWidth = 6; c.lineCap = 'round';
  for (let i = 0; i < 16; i++) {
    const x0 = r() * 1080, y0 = 1500 + r() * 400, sp = 18 + r() * 30, k = r(), sz = 10 + r() * 16, ph = r() * 6.28;
    const y = 1900 - ((y0 + t * sp) % 1650), x = x0 + Math.sin(t * .8 + ph) * 22;
    if (y < 280 || y > 1700) continue;
    c.globalAlpha = .32;
    if (k < .4) { c.beginPath(); c.arc(x, y, sz, 0, 7); c.stroke(); }
    else if (k < .7) { c.beginPath(); c.arc(x, y, sz * .5, 0, 7); c.fill(); }
    else { c.beginPath(); c.moveTo(x - sz, y); c.lineTo(x + sz, y); c.moveTo(x, y - sz); c.lineTo(x, y + sz); c.stroke(); }
  }
  if (t > .1 && tl < .32) {
    const k = eOut(tl / .32), x = k * (1080 + 220);
    c.globalAlpha = 1; c.fillStyle = '#7F3FE8';
    c.beginPath(); c.moveTo(x, 0); c.lineTo(1080 + 220, 0); c.lineTo(1080, 1920); c.lineTo(x - 220, 1920); c.closePath(); c.fill();
  }
  c.globalAlpha = 1;
}
const VECTOR_CSS = `#stage.vector #title{font-weight:900;color:#F9F9FA;letter-spacing:-.01em;text-shadow:none}
#stage.vector #title b{text-shadow:none}
#stage.vector #pill span{background:#F9F9FA;border:none;color:#18161C;box-shadow:none;backdrop-filter:none}
#stage.vector #pill i{background:#7F3FE8;box-shadow:none}
#stage.vector #sub,#stage.vector #wm{color:#F9F9FA}
#stage.vector #badge div{background:#F9F9FA;color:#18161C;box-shadow:none}
#stage.vector #badge small{color:#28262D}
#stage.vector #svg [fill]:not([fill="none"])[stroke="#1D2233"],#stage.vector #svg [fill]:not([fill="none"])[stroke="#E0A67C"],#stage.vector #svg [fill]:not([fill="none"])[stroke="#C48A1A"],#stage.vector #svg [fill]:not([fill="none"])[stroke="#2A8A7E"],#stage.vector #svg [fill]:not([fill="none"])[stroke="#7A1F2B"]{stroke:none}`;

// Breakdown theme (style: breakdown): blueprint / teardown look. Deep navy field with a drifting measuring grid, a framed
// figure panel under the headline (corner brackets, edge rulers, dimension line), mono tags and a sweep on every cut.
const BD_TINTS = {
  sky: { bg: ['#0A1630', '#10285A', '#081126'], line: '#5BB4FF', hl: '#7FD0FF' },
  warm: { bg: ['#1E1210', '#3A2112', '#150D0A'], line: '#FFB066', hl: '#FFC27A' },
  mint: { bg: ['#06201F', '#0B3B3A', '#041514'], line: '#4CE0B0', hl: '#6BF0C4' },
  alert: { bg: ['#2A0D16', '#4A1220', '#1A0710'], line: '#FF7A86', hl: '#FF9AA2' },
  night: { bg: ['#06070F', '#0F1226', '#04050B'], line: '#9DA8FF', hl: '#B6BEFF' },
};
const BD_CSS = `#stage.bd #title{font-weight:800;color:#fff;letter-spacing:-.015em;text-shadow:0 4px 0 rgba(0,0,0,.35),0 8px 30px rgba(0,0,0,.45)}
#stage.bd #title b{color:var(--hl);text-shadow:0 4px 0 rgba(0,0,0,.35),0 0 30px var(--hlglow)}
#stage.bd #pill span{background:rgba(6,10,24,.78);border:3px solid var(--hl);color:var(--hl);border-radius:6px;padding:12px 28px;font:700 30px 'Martian Mono','Instrument Sans';letter-spacing:.1em;backdrop-filter:none;box-shadow:0 0 0 6px rgba(255,255,255,.04),0 10px 26px rgba(0,0,0,.4)}
#stage.bd #pill i{background:var(--hl);box-shadow:none;border-radius:2px;width:14px;height:14px}
#stage.bd #sub{color:#C7D3EE}
#stage.bd #badge div{background:rgba(6,10,24,.88);border:3px solid var(--bcol);border-radius:10px;box-shadow:0 0 0 6px rgba(255,255,255,.04),0 14px 36px rgba(0,0,0,.5)}
#stage.bd #badge small{color:#B9C6E4}
#stage.bd #wm{color:rgba(199,211,238,.7)}`;
function drawBreakdownBg(t, tint, shot) {
  if (!$('bdcss')) { const st = document.createElement('style'); st.id = 'bdcss'; st.textContent = BD_CSS; document.head.appendChild(st); }
  const T = BD_TINTS[tint] ?? BD_TINTS.sky;
  const c = $('bg').getContext('2d');
  c.clearRect(0, 0, 1080, 1920);
  const g = c.createLinearGradient(0, 0, 0, 1920);
  g.addColorStop(0, T.bg[0]); g.addColorStop(.5, T.bg[1]); g.addColorStop(1, T.bg[2]);
  c.fillStyle = g; c.fillRect(0, 0, 1080, 1920);
  const glow = c.createRadialGradient(540, 1010, 0, 540, 1010, 720);
  glow.addColorStop(0, T.line + '38'); glow.addColorStop(1, T.line + '00');
  c.fillStyle = glow; c.fillRect(0, 0, 1080, 1920);
  // measuring grid: fine every 45 px, strong every 225, drifting up
  const dy = (t * 9) % 225;
  c.lineWidth = 1; c.strokeStyle = T.line;
  for (let i = 0; i < 46; i++) {
    const y = i * 45 - dy, k = Math.round((y + dy) / 45);
    c.globalAlpha = k % 5 === 0 ? .2 : .08;
    c.beginPath(); c.moveTo(0, y); c.lineTo(1080, y); c.stroke();
  }
  for (let x = 0; x <= 1080; x += 45) {
    c.globalAlpha = (x / 45) % 5 === 0 ? .2 : .08;
    c.beginPath(); c.moveTo(x, 0); c.lineTo(x, 1920); c.stroke();
  }
  // figure panel
  const top = shot && shot.sub ? 740 : 630, bot = 1400, L = 54, R = 1026, h = bot - top;
  c.globalAlpha = 1; c.fillStyle = 'rgba(8,14,34,.45)'; c.fillRect(L, top, R - L, h);
  c.globalAlpha = .45; c.lineWidth = 2; c.strokeRect(L, top, R - L, h);
  c.globalAlpha = 1; c.lineWidth = 7; c.lineCap = 'square';
  for (const [x, y, sx, sy] of [[L, top, 1, 1], [R, top, -1, 1], [L, bot, 1, -1], [R, bot, -1, -1]]) {
    c.beginPath(); c.moveTo(x + sx * 64, y); c.lineTo(x, y); c.lineTo(x, y + sy * 64); c.stroke();
  }
  // edge rulers inside the panel, ticks sliding slowly
  c.lineWidth = 2; c.globalAlpha = .55;
  const off = (t * 14) % 30;
  for (let y = top + 80 - off + 30; y < bot - 70; y += 30) {
    if (y < top + 80) continue;
    const len = Math.round((y + off) / 30) % 5 === 0 ? 26 : 13;
    c.beginPath(); c.moveTo(L, y); c.lineTo(L + len, y); c.moveTo(R, y); c.lineTo(R - len, y); c.stroke();
  }
  // dimension line under the panel
  const dyl = bot + 34;
  c.globalAlpha = .7; c.lineWidth = 3; c.fillStyle = T.line;
  c.beginPath(); c.moveTo(L, dyl); c.lineTo(R, dyl); c.moveTo(L, dyl - 14); c.lineTo(L, dyl + 14); c.moveTo(R, dyl - 14); c.lineTo(R, dyl + 14); c.stroke();
  for (const dir of [1, -1]) { const x = dir > 0 ? L : R; c.beginPath(); c.moveTo(x, dyl); c.lineTo(x + dir * 22, dyl - 10); c.lineTo(x + dir * 22, dyl + 10); c.closePath(); c.fill(); }
  // scale strip under the panel, sliding sideways, with a fixed centre marker
  c.globalAlpha = .5; c.lineWidth = 2; c.strokeStyle = T.line;
  const ox = (t * 24) % 36;
  for (let x = L - ox; x <= R; x += 36) {
    if (x < L) continue;
    const long = Math.round((x + ox - L) / 36) % 5 === 0;
    c.beginPath(); c.moveTo(x, 1500); c.lineTo(x, 1500 + (long ? 30 : 16)); c.stroke();
  }
  c.globalAlpha = .9; c.fillStyle = T.line; c.beginPath(); c.moveTo(540, 1494); c.lineTo(528, 1478); c.lineTo(552, 1478); c.closePath(); c.fill();
  // sweep line travelling the panel
  const sw = top + ((t * 120) % (h + 200)) - 100;
  if (sw > top && sw < bot) { c.globalAlpha = .5; c.fillRect(L, sw, R - L, 2); c.globalAlpha = .08; c.fillRect(L, sw - 60, R - L, 60); }
  c.globalAlpha = 1;
  const v = c.createRadialGradient(540, 960, 700, 540, 960, 1300);
  v.addColorStop(0, 'rgba(0,0,0,0)'); v.addColorStop(1, 'rgba(0,0,0,.4)');
  c.fillStyle = v; c.fillRect(0, 0, 1080, 1920);
  $('stage').style.setProperty('--hl', T.hl); $('stage').style.setProperty('--hlglow', T.hl + '80');
}
function drawBreakdownFx(t, tl, idx) {
  const c = $('fx').getContext('2d');
  c.clearRect(0, 0, 1080, 1920);
  const r = rng(31);
  for (let i = 0; i < 14; i++) { // drifting plus marks
    const x = r() * 1080, y0 = r() * 1920, sp = 10 + r() * 18, y = (y0 - t * sp + 4000) % 1920;
    if (y > 1450 || y < 240) continue;
    c.strokeStyle = '#CFE3FF'; c.globalAlpha = .28; c.lineWidth = 2;
    c.beginPath(); c.moveTo(x - 9, y); c.lineTo(x + 9, y); c.moveTo(x, y - 9); c.lineTo(x, y + 9); c.stroke();
  }
  if (idx > 0 && tl < .4) { // cut: sweep flash
    const k = 1 - tl / .4;
    c.globalAlpha = k * .8; c.fillStyle = '#CFE3FF'; c.fillRect(0, 620 + (1 - k) * 780, 1080, 3);
  }
  c.globalAlpha = 1;
}

function drawBg(t, canal, tint) {
  if (canal) return drawCanalBg(t, tint);
  const c = $('bg').getContext('2d');
  c.clearRect(0, 0, 1080, 1920);
  const g = c.createLinearGradient(0, 0, 0, 1920);
  g.addColorStop(0, '#0a0916'); g.addColorStop(.5, '#14102a'); g.addColorStop(1, '#0b0a14');
  c.fillStyle = g; c.fillRect(0, 0, 1080, 1920);
  for (const [x, y, r, col, a] of [[200, 520 + Math.sin(t * .4) * 20, 700, B.cta, .26], [900, 1250 + Math.cos(t * .35) * 24, 760, B.info, .2], [540, 900, 520, B.accent, .1]]) {
    const rg = c.createRadialGradient(x, y, 0, x, y, r);
    rg.addColorStop(0, col + Math.round(a * 255).toString(16).padStart(2, '0')); rg.addColorStop(1, col + '00');
    c.fillStyle = rg; c.fillRect(0, 0, 1080, 1920);
  }
  for (const s of STARS) {
    const a = .35 + .65 * (.5 + .5 * Math.sin(t * s.f + s.p));
    c.globalAlpha = a; c.fillStyle = s.big ? B.soft : '#fff';
    c.beginPath(); c.arc(s.x, s.y + (t * 2 * s.s) % 40 * 0, s.s, 0, 7); c.fill();
    if (s.big) { c.globalAlpha = a * .5; c.fillRect(s.x - 9, s.y - .5, 18, 1); c.fillRect(s.x - .5, s.y - 9, 1, 18); }
  }
  c.globalAlpha = 1;
  const v = c.createRadialGradient(540, 960, 600, 540, 960, 1250);
  v.addColorStop(0, 'rgba(0,0,0,0)'); v.addColorStop(1, 'rgba(0,0,0,.45)');
  c.fillStyle = v; c.fillRect(0, 0, 1080, 1920);
}

function drawFx(t, shot, tl) {
  const c = $('fx').getContext('2d');
  c.clearRect(0, 0, 1080, 1920);
  // ambient dust, always on
  const r = rng(99);
  for (let i = 0; i < 38; i++) {
    const x = r() * 1080, y0 = r() * 1920, sp = 14 + r() * 26, s = 1.5 + r() * 3, y = (y0 - t * sp + 4000) % 1920;
    c.globalAlpha = .12 + .2 * Math.sin(t * 1.3 + i); c.fillStyle = B.soft;
    c.beginPath(); c.arc(x + Math.sin(t * .6 + i) * 14, y, s, 0, 7); c.fill();
  }
  for (const f of shot.fx ?? []) {
    const box = shot.box === false ? DEFAULT_BOX : { ...DEFAULT_BOX, ...(shot.box || {}) };
    const x0 = f.x ?? box.x, y0 = f.y ?? box.y, w = f.w ?? box.w, h = f.h ?? box.h, n = f.n ?? (f.type === 'orbit' ? 16 : 24), color = f.color ?? B.accent, at = f.at ?? 0;
    const rr = rng(1234 + n), lt = tl - at;
    if (lt < 0) continue;
    for (let i = 0; i < n; i++) {
      const px = x0 + rr() * w, py0 = rr(), sp = .18 + rr() * .3, sz = 2.5 + rr() * 2.5, ph = rr() * 6;
      let x = px, y, a = 1;
      if (f.type === 'burst') {
        const ang = rr() * 6.283, d = 60 + rr() * 380, k = eOut(P(lt, 0, 1.1));
        x = (f.cx ?? 540) + Math.cos(ang) * d * k; y = (f.cy ?? 875) + Math.sin(ang) * d * k; a = 1 - P(lt, .5, .8);
      } else if (f.type === 'orbit') {
        const ang = lt * (.35 + sp * .6) + ph, rad = (f.r ?? 380) * (.9 + .25 * py0);
        x = (f.cx ?? 540) + Math.cos(ang) * rad; y = (f.cy ?? 875) + Math.sin(ang) * rad * .42; a = .35 + .65 * (.5 + .5 * Math.sin(ang * 2));
      } else {
        y = y0 + h - ((py0 + lt * sp) % 1) * h; x = px + Math.sin(lt * 1.5 + ph) * 18; a = Math.sin(((y0 + h - y) / h) * Math.PI);
      }
      c.globalAlpha = Math.max(0, a) * .95;
      const g = c.createRadialGradient(x, y, 0, x, y, sz * 2.6);
      g.addColorStop(0, color + 'cc'); g.addColorStop(.4, color + '55'); g.addColorStop(1, color + '00');
      c.fillStyle = g; c.beginPath(); c.arc(x, y, sz * 2.6, 0, 7); c.fill();
      c.globalAlpha = Math.max(0, a); c.fillStyle = B.soft; c.beginPath(); c.arc(x, y, sz * .9, 0, 7); c.fill();
    }
  }
  for (const f of shot.flash ?? []) { // white hit flash: shot.flash [{at, dur, color}]
    const lt = tl - f.at, d = f.dur ?? .22;
    if (lt > 0 && lt < d) { c.globalAlpha = .75 * (1 - lt / d); c.fillStyle = f.color ?? '#fff'; c.fillRect(0, 0, 1080, 1920); }
  }
  c.globalAlpha = 1;
}

function parseTitle(s) {
  return s.split('\n').map(l => l.replace(/\*([^*]+)\*/g, '<b>$1</b>'));
}

let lastTitleKey = '';
function setTitle(shot) {
  const key = (shot.title ?? '') + '|' + (shot.sub ?? '') + '|' + (shot.size ?? '');
  if (key === lastTitleKey) return;
  lastTitleKey = key;
  const T = $('title');
  T.innerHTML = parseTitle(shot.title ?? '').map(l => `<span class="ln">${l}</span>`).join('');
  T.style.fontSize = (shot.size ?? 112) + 'px';
  let guard = 0; // shrink until every line fits the 960 px between the margins
  while (guard++ < 30 && [...T.children].some(e => e.scrollWidth > 960)) T.style.fontSize = parseFloat(T.style.fontSize) - 4 + 'px';
  const bottom = 345 + T.offsetHeight;
  $('sub').style.top = bottom + 16 + 'px';
  $('sub').innerHTML = shot.sub ?? '';
}
// Clean theme (style: clean): white corporate look. Paper background, a barely-there lavender wash, a hairline floor.
// No sparkles, no skyline, no outlines; dark ink text. Tint only nudges the wash colour.
const CLEAN_WASH = { sky: '#EDE8FB', warm: '#FBEFE4', mint: '#E3F5EC', alert: '#FBE7E4', night: '#E9E7F0' };
function drawCleanBg(t, tint) {
  const c = $('bg').getContext('2d');
  c.clearRect(0, 0, 1080, 1920);
  const g = c.createLinearGradient(0, 0, 0, 1920); g.addColorStop(0, '#FFFFFF'); g.addColorStop(1, '#F3F4F9');
  c.fillStyle = g; c.fillRect(0, 0, 1080, 1920);
  const wash = CLEAN_WASH[tint] ?? CLEAN_WASH.sky;
  const disc = (x, y, r, a) => { c.globalAlpha = a; c.fillStyle = wash; c.beginPath(); c.arc(x, y, r, 0, 7); c.fill(); };
  disc(960 + Math.sin(t * .25) * 24, 420, 460, .75);
  disc(60 + Math.cos(t * .2) * 24, 1320, 520, .55);
  c.globalAlpha = .55; c.strokeStyle = '#E3E5EE'; c.lineWidth = 2;
  for (let y = 1480; y <= 1480; y += 90) { c.beginPath(); c.moveTo(0, y); c.lineTo(1080, y); c.stroke(); }
  c.globalAlpha = 1;
}
const CLEAN_CSS = `#stage.clean{color:#18161C}
#stage.clean #title{font-weight:800;color:#18161C;letter-spacing:-.02em;text-shadow:none}
#stage.clean #title b{color:#6A2EBF;text-shadow:none}
#stage.clean #pill span{background:#fff;border:1.5px solid #DADCE8;color:#3A3848;box-shadow:0 2px 10px rgba(24,22,28,.06);backdrop-filter:none}
#stage.clean #pill i{background:#7F3FE8;box-shadow:none}
#stage.clean #sub,#stage.clean #wm{color:#4A4858}
#stage.clean #badge div{background:#fff;color:#18161C;border:1.5px solid #DADCE8;box-shadow:0 6px 24px rgba(24,22,28,.08)}
#stage.clean #badge small{color:#6B6980}
#stage.clean #badge strong{color:var(--bink)}
#stage.clean #badge div{border:3px solid var(--bcol)}
#stage.clean #svg [fill]:not([fill="none"])[stroke="#1D2233"],#stage.clean #svg [fill]:not([fill="none"])[stroke="#E0A67C"],#stage.clean #svg [fill]:not([fill="none"])[stroke="#C48A1A"],#stage.clean #svg [fill]:not([fill="none"])[stroke="#2A8A7E"],#stage.clean #svg [fill]:not([fill="none"])[stroke="#7A1F2B"]{stroke:none}`;


function pickShot(t, scene) {
  const shots = scene.shots ?? [scene];
  let i = 0;
  for (let k = 0; k < shots.length; k++) if (t - scene.start >= (shots[k].at ?? 0)) i = k;
  const at = scene.start + (shots[i].at ?? 0), nxt = shots[i + 1] ? scene.start + (shots[i + 1].at ?? 0) : scene.end;
  return { shot: shots[i], tl: t - at, len: nxt - at, idx: i };
}

function renderAt(t) {
  const scene = SPEC.scenes.find(s => t >= s.start && t < s.end) ?? SPEC.scenes[SPEC.scenes.length - 1];
  const { shot, tl, len, idx } = pickShot(t, scene);
  const tint = shot.tint ?? scene.tint, canal = (shot.theme ?? scene.theme) === 'canal' || !!tint;
  const anime = SPEC.style === 'anime', vector = SPEC.style === 'vector', brk = SPEC.style === 'breakdown', clean = SPEC.style === 'clean';
  B.clean = clean;
  if (vector && !$('vstyle')) { const st = document.createElement('style'); st.id = 'vstyle'; st.textContent = VECTOR_CSS; document.head.appendChild(st); }
  if (clean && !$('cstyle')) { const st = document.createElement('style'); st.id = 'cstyle'; st.textContent = CLEAN_CSS; document.head.appendChild(st); }
  $('stage').classList.toggle('clean', clean);
  $('stage').classList.toggle('canal', canal && !anime && !vector && !brk && !clean);
  $('stage').classList.toggle('bd', brk);
  $('stage').classList.toggle('anime', anime);
  $('stage').classList.toggle('vector', vector);
  B.muted = clean ? '#4A4858' : brk ? '#B9C6E4' : anime || vector ? '#FFFFFF' : canal ? '#2A3350' : (B.mutedDark ??= B.muted); // bar labels need contrast on the light sky
  if (vector) $('stage').style.setProperty('--hl', (VECTOR_SKIES[tint ?? 'sky'] ?? VECTOR_SKIES.sky).hl);
  if (clean) { drawCleanBg(t, tint ?? 'sky'); $('fx').getContext('2d').clearRect(0, 0, 1080, 1920); } else if (brk) { drawBreakdownBg(t, tint ?? 'sky', shot); drawBreakdownFx(t, tl, idx); } else if (anime) { drawAnimeBg(t, tint ?? 'sky'); drawAnimeFx(t, tl, idx); } else if (vector) { drawVectorBg(t, tint ?? 'sky'); drawVectorFx(t, tl, idx); } else { drawBg(t, canal, tint); drawFx(t, shot, tl); }

  // pill + title + sub
  const pillOn = shot.pill ?? scene.pill;
  $('pill').style.display = pillOn ? 'flex' : 'none';
  $('pilltxt').textContent = pillOn ?? '';
  // scene.intro === false: the first shot opens already composed (frame 0 is what a feed shows), nothing pops in
  const pre = scene.intro === false && idx === 0;
  const kIn = pre ? 1 : eOut(P(tl, 0, .4));
  $('pill').style.opacity = kIn; $('pill').style.transform = `translateY(${(1 - kIn) * -18}px)`;
  setTitle(shot);
  [...$('title').children].forEach((e, i) => {
    const k = pre ? 1 : eOut(P(tl, .08 + i * .13, .5));
    e.style.opacity = k; e.style.transform = `translateY(${(1 - k) * 34}px) scale(${.96 + .04 * k})`;
  });
  $('sub').style.opacity = pre ? 1 : eOut(P(tl, .4, .5));

  // stage: box + props, with a small pop on every cut and a slow push
  const boxSpec = shot.box ?? scene.box; // a scene's `box: false` holds for every shot unless a shot sets its own
  const box = boxSpec === false ? null : { ...DEFAULT_BOX, ...(boxSpec || {}) };
  const cx = box ? box.x + box.w / 2 : 540, cy = box ? box.y + box.h / 2 : 875;
  const cam = shot.cam ?? { from: 1, to: 1.12 }; // stronger default push-in: the frame keeps moving
  // scene.drift: one slow push-in across the whole scene, so a cut between shots never re-zooms the stage
  const zoom = scene.drift != null ? 1 + scene.drift * P(t, scene.start, scene.end - scene.start)
    : lerp(cam.from ?? 1, cam.to ?? 1.06, P(tl, 0, Math.max(len, .5))) * (1 + .045 * (1 - eOut(P(tl, 0, .35))) * (idx > 0 ? 1 : .4));
  let svg = `<defs>${defs(B)}</defs>`;
  const boxK = box && !pre ? eOut(P(tl, 0, .5)) : 1;
  let shx = 0, shy = 0; // screen shake on hits: shot.shake [{at, dur, amp}]
  for (const s of shot.shake ?? []) { const lt = tl - s.at, d = s.dur ?? .45; if (lt > 0 && lt < d) { const a = (s.amp ?? 22) * (1 - lt / d); shx += Math.sin(lt * 83) * a; shy += Math.cos(lt * 71) * a * .7; } }
  svg += `<g transform="translate(${540 + shx} ${875 + shy}) scale(${zoom}) translate(-540 -875)">`;
  if (box) svg += `<g opacity="${boxK}" transform="translate(0 ${(1 - boxK) * 40})">${glassBox(box, B, t)}</g>`;
  const tlp = anime ? Math.floor(tl * 10) / 10 : tl; // cels held on threes
  // backdrop: a full-bleed illustrated scene (1080x1920 PNG) under everything, slow push-in and drift, no pop, no shadow
  for (const p of shot.props ?? []) {
    if (p.type !== 'backdrop' || p.front) continue;
    const k = 1 + (p.push ?? .06) * eOut(P(tl, 0, p.dur ?? 8)), dx = (p.pan ?? 0) * eOut(P(tl, 0, p.dur ?? 8));
    svg += `<g transform="translate(${540 + dx} ${(p.cy ?? 960)}) scale(${k}) translate(-540 -960)"><image href="${p.href}" x="0" y="0" width="1080" height="1920" preserveAspectRatio="xMidYMid slice"/></g>`;
  }
  for (const p of shot.props ?? []) {
    if (p.type === 'backdrop') { // a front layer is drawn where it sits in the list: what comes after it stands in front of it
      if (!p.front) continue;
      const k = 1 + (p.push ?? .06) * eOut(P(tl, 0, p.dur ?? 8)), dx = (p.pan ?? 0) * eOut(P(tl, 0, p.dur ?? 8));
      svg += `<g transform="translate(${540 + dx} ${(p.cy ?? 960)}) scale(${k}) translate(-540 -960)"><image href="${p.href}" x="0" y="0" width="1080" height="1920"/></g>`;
      continue;
    }
    const here = pre && (p.at ?? 0.15) <= 0.2; // on screen from frame 0
    const ptl = here ? tlp + 0.6 : tlp - (p.at ?? 0.15);
    if (ptl < 0 || (p.until != null && tl > p.until)) continue;
    const fn = props[p.type];
    if (!fn) continue;
    const [ax, ay] = ANCHOR[p.type] ?? [0, 0];
    const pk = eBack(P(ptl, 0, .5));
    const out = p.until != null ? 1 - P(tl, p.until - .25, .25) : 1;
    svg += `<g transform="translate(${cx + ax + (p.x ?? 0)} ${cy + ay + (p.y ?? 0) + (shot.dy ?? scene.dy ?? 0)}) scale(${(p.s ?? 1) * Math.max(.001, pk)})" opacity="${clamp(ptl * 6) * out}">${fn(p, ptl, B)}</g>`;
  }
  svg += '</g>';
  $('svg').innerHTML = svg;
  $('svg').style.filter = anime ? 'url(#ink)' : '';

  // counter badge
  const bd = shot.badge;
  $('badge').style.display = bd ? 'flex' : 'none';
  if (bd) {
    const btl = tl - (bd.at ?? .3), k = eIO(P(btl, 0, bd.dur ?? 2.2)), v = lerp(bd.from ?? 0, bd.to ?? 100, k);
    const pop = btl < 0 ? 0 : eBack(P(btl, 0, .45));
    const col = bd.color ?? 'accent';
    $('badge').style.top = (bd.y ?? 1150) + 'px';
    $('badge').firstElementChild.style.setProperty('--bcol', { accent: B.accent, up: B.up, info: B.info, gold: '#FFD84D' }[col] ?? col);
    // clean = white card: the light brand colours fail 3:1 there, so the number takes a dark shade of the same hue
    $('badge').firstElementChild.style.setProperty('--bink', { accent: '#6A2EBF', up: '#178554', info: '#2D5BD6', gold: '#B45309' }[col] ?? 'var(--bcol)');
    $('badge').firstElementChild.style.transform = `scale(${Math.max(.001, pop)})`;
    $('blabel').textContent = bd.label ?? '';
    $('blabel').style.display = bd.label ? 'block' : 'none';
    const unit = bd.unit ?? '', dec = bd.decimals ?? 0;
    const num = (bd.prefix ?? '') + v.toLocaleString('es-ES', { minimumFractionDigits: dec, maximumFractionDigits: dec });
    $('bnum').innerHTML = num + (unit.trim().length > 2 ? `<span style="font-size:.46em;margin-left:.2em">${unit}</span>` : unit);
  }
  const wmTxt = shot.wm ?? scene.wm ?? SPEC.watermark ?? '';
  $('wm').textContent = wmTxt; $('wm').style.top = (shot.wmy ?? scene.wmy ?? 1300) + 'px';
  $('wm').style.whiteSpace = wmTxt.length > 44 ? 'normal' : 'nowrap'; $('wm').style.width = wmTxt.length > 44 ? '780px' : 'auto';
  window._last = { t, scene: scene.id ?? '', shot: idx, box, pillOn: !!pillOn, badge: !!bd };
}

function safeReport() {
  const out = [];
  const add = (name, el) => { const r = el.getBoundingClientRect(), s = parseFloat($('stage').style.transform.replace(/[^0-9.]/g, '')) || 1; if (r.width) out.push({ name, x1: r.left / s, y1: r.top / s, x2: r.right / s, y2: r.bottom / s }); };
  if ($('pill').style.display !== 'none') add('pill', $('pill').firstElementChild);
  add('title', $('title'));
  if ($('sub').textContent) add('sub', $('sub'));
  if ($('badge').style.display !== 'none') add('badge', $('badge').firstElementChild);
  add('wm', $('wm'));
  if (window._last.box) out.push({ name: 'box', x1: window._last.box.x, y1: window._last.box.y, x2: window._last.box.x + window._last.box.w, y2: window._last.box.y + window._last.box.h });
  return out;
}

async function boot() {
  SPEC = await (await fetch('./spec.json')).json();
  B = { bg: '#18161C', text: '#F9F9FA', muted: '#B3AFBD', border: '#3B3942', accent: '#A98EF7', cta: '#7F3FE8', info: '#4C8DFF', soft: '#DED7FD', up: '#2AC77E', ...(SPEC.brand || {}) };
  const root = document.documentElement.style;
  root.setProperty('--accent', B.accent); root.setProperty('--muted', B.muted);
  const hl = SPEC.highlight ?? '#FFD84D';
  root.setProperty('--hl', hl); root.setProperty('--hlglow', hl + '80');
  const s = SPEC.width / 1080;
  $('stage').style.transform = `scale(${s})`;
  await document.fonts.load('800 100px Epilogue'); await document.fonts.load('700 30px "Instrument Sans"');
  window.renderAt = renderAt; window.safeReport = safeReport;
  renderAt(0);
  window.ready = true;
}
boot();
