// explainer2d engine: every pixel is a pure function of t. window.renderAt(t) poses the page,
// window.safeReport() lists the boxes of the current frame for the 9:16 safe-zone check.
const $ = id => document.getElementById(id);
let SPEC = null, B = null;

const DEFAULT_BOX = { x: 90, y: 620, w: 860, h: 510 };
// Where each prop's origin sits relative to the centre of its box so the default looks centred.
const ANCHOR = { persona: [0, 0], coin: [0, 0], stack: [0, 70], bars: [0, 190], balance: [0, -120], jar: [0, -110], piggy: [0, -60], shield: [0, 0], ribbon: [0, 0], growth: [0, 0], calendar: [0, -75], percent: [0, 0], image: [0, 0], taxyears: [0, 180], juan: [0, 0], bank: [0, 0], coinflow: [0, 0], pile: [0, 0], yearflip: [0, 0], moneybars: [0, 200], stamp: [0, 0], bubble: [0, 0], tags: [0, 0], ficha: [0, 0] };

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
    const x0 = f.x ?? box.x, y0 = f.y ?? box.y, w = f.w ?? box.w, h = f.h ?? box.h, n = f.n ?? 28, color = f.color ?? B.accent, at = f.at ?? 0;
    const rr = rng(1234 + n), lt = tl - at;
    if (lt < 0) continue;
    for (let i = 0; i < n; i++) {
      const px = x0 + rr() * w, py0 = rr(), sp = .18 + rr() * .3, sz = 3 + rr() * 6, ph = rr() * 6;
      let x = px, y, a = 1;
      if (f.type === 'burst') {
        const ang = rr() * 6.283, d = 60 + rr() * 380, k = eOut(P(lt, 0, 1.1));
        x = (f.cx ?? 540) + Math.cos(ang) * d * k; y = (f.cy ?? 875) + Math.sin(ang) * d * k; a = 1 - P(lt, .5, .8);
      } else if (f.type === 'orbit') {
        const ang = lt * (.6 + sp) + ph, rad = (f.r ?? 330) * (.8 + .3 * py0);
        x = (f.cx ?? 540) + Math.cos(ang) * rad; y = (f.cy ?? 875) + Math.sin(ang) * rad * .45; a = .85;
      } else {
        y = y0 + h - ((py0 + lt * sp) % 1) * h; x = px + Math.sin(lt * 1.5 + ph) * 18; a = Math.sin(((y0 + h - y) / h) * Math.PI);
      }
      c.globalAlpha = Math.max(0, a) * .95;
      const g = c.createRadialGradient(x, y, 0, x, y, sz * 4);
      g.addColorStop(0, color); g.addColorStop(.25, color + 'aa'); g.addColorStop(1, color + '00');
      c.fillStyle = g; c.beginPath(); c.arc(x, y, sz * 4, 0, 7); c.fill();
      c.globalAlpha = Math.max(0, a); c.fillStyle = '#fff'; c.beginPath(); c.arc(x, y, sz * .55, 0, 7); c.fill();
    }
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
  $('stage').classList.toggle('canal', canal);
  B.muted = canal ? '#2A3350' : (B.mutedDark ??= B.muted); // bar labels need contrast on the light sky
  drawBg(t, canal, tint);
  drawFx(t, shot, tl);

  // pill + title + sub
  const pillOn = shot.pill ?? scene.pill;
  $('pill').style.display = pillOn ? 'flex' : 'none';
  $('pilltxt').textContent = pillOn ?? '';
  const kIn = eOut(P(tl, 0, .4));
  $('pill').style.opacity = kIn; $('pill').style.transform = `translateY(${(1 - kIn) * -18}px)`;
  setTitle(shot);
  [...$('title').children].forEach((e, i) => {
    const k = eOut(P(tl, .08 + i * .13, .5));
    e.style.opacity = k; e.style.transform = `translateY(${(1 - k) * 34}px) scale(${.96 + .04 * k})`;
  });
  $('sub').style.opacity = eOut(P(tl, .4, .5));

  // stage: box + props, with a small pop on every cut and a slow push
  const boxSpec = shot.box ?? scene.box; // a scene's `box: false` holds for every shot unless a shot sets its own
  const box = boxSpec === false ? null : { ...DEFAULT_BOX, ...(boxSpec || {}) };
  const cx = box ? box.x + box.w / 2 : 540, cy = box ? box.y + box.h / 2 : 875;
  const cam = shot.cam ?? { from: 1, to: 1.12 }; // stronger default push-in: the frame keeps moving
  const zoom = lerp(cam.from ?? 1, cam.to ?? 1.06, P(tl, 0, Math.max(len, .5))) * (1 + .045 * (1 - eOut(P(tl, 0, .35))) * (idx > 0 ? 1 : .4));
  let svg = `<defs>${defs(B)}</defs>`;
  const boxK = box ? eOut(P(tl, 0, .5)) : 1;
  svg += `<g transform="translate(540 875) scale(${zoom}) translate(-540 -875)">`;
  if (box) svg += `<g opacity="${boxK}" transform="translate(0 ${(1 - boxK) * 40})">${glassBox(box, B, t)}</g>`;
  for (const p of shot.props ?? []) {
    const ptl = tl - (p.at ?? 0.15);
    if (ptl < 0 || (p.until != null && tl > p.until)) continue;
    const fn = props[p.type];
    if (!fn) continue;
    const [ax, ay] = ANCHOR[p.type] ?? [0, 0];
    const pk = eBack(P(ptl, 0, .5));
    const out = p.until != null ? 1 - P(tl, p.until - .25, .25) : 1;
    svg += `<g transform="translate(${cx + ax + (p.x ?? 0)} ${cy + ay + (p.y ?? 0)}) scale(${(p.s ?? 1) * Math.max(.001, pk)})" opacity="${clamp(ptl * 6) * out}">${fn(p, ptl, B)}</g>`;
  }
  svg += '</g>';
  $('svg').innerHTML = svg;

  // counter badge
  const bd = shot.badge;
  $('badge').style.display = bd ? 'flex' : 'none';
  if (bd) {
    const btl = tl - (bd.at ?? .3), k = eIO(P(btl, 0, bd.dur ?? 2.2)), v = lerp(bd.from ?? 0, bd.to ?? 100, k);
    const pop = btl < 0 ? 0 : eBack(P(btl, 0, .45));
    const col = bd.color ?? 'accent';
    $('badge').style.top = (bd.y ?? 1150) + 'px';
    $('badge').firstElementChild.style.setProperty('--bcol', { accent: B.accent, up: B.up, info: B.info, gold: '#FFD84D' }[col] ?? col);
    $('badge').firstElementChild.style.transform = `scale(${Math.max(.001, pop)})`;
    $('blabel').textContent = bd.label ?? '';
    $('blabel').style.display = bd.label ? 'block' : 'none';
    const unit = bd.unit ?? '', dec = bd.decimals ?? 0;
    const num = (bd.prefix ?? '') + v.toLocaleString('es-ES', { minimumFractionDigits: dec, maximumFractionDigits: dec });
    $('bnum').innerHTML = num + (unit.trim().length > 2 ? `<span style="font-size:.46em;margin-left:.2em">${unit}</span>` : unit);
  }
  $('wm').textContent = SPEC.watermark ?? '';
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
