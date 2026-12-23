// 2D animated SVG props. Each prop is f(o, tl, B) -> SVG markup drawn around (0,0).
// o = options of the prop, tl = seconds since it appeared, B = brand tokens.
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const P = (t, a, d) => clamp((t - a) / d);
const lerp = (a, b, k) => a + (b - a) * k;
const eOut = k => 1 - Math.pow(1 - k, 3);
const eIO = k => (k < .5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);
const eBack = k => { const c = 1.70158; return 1 + (c + 1) * Math.pow(k - 1, 3) + c * Math.pow(k - 1, 2); };
// Damped swing: overshoots then settles on 1.
const eSpring = k => (k <= 0 ? 0 : k >= 1 ? 1 : 1 - Math.exp(-6 * k) * Math.cos(k * 11));
// Shrink a font size until the text fits maxW (measured with the real font on a canvas).
const _mc = typeof document !== 'undefined' ? document.createElement('canvas').getContext('2d') : null;
const fit = (text, size, maxW, family = 'Epilogue', weight = 800, ls = 0) => {
  if (!_mc) return size;
  const plain = String(text).replace(/<[^>]*>/g, '');
  _mc.font = `${weight} ${size}px ${family}`;
  const w = _mc.measureText(plain).width + ls * plain.length;
  return w > maxW ? size * maxW / w : size;
};
const GOLD = ['#FFE58A', '#F5B93A', '#B9801A'];
// Text colour for a solid #rrggbb fill: near-black or white, whichever has the higher WCAG contrast.
const lum = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) / 255).map(c => (c <= .03928 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4)).reduce((s, c, i) => s + c * [.2126, .7152, .0722][i], 0);
const onFill = h => {
  if (!/^#[0-9a-f]{6}$/i.test(h)) return '#fff';
  const L = lum(h), dark = (L + .05) / (lum('#18161C') + .05), light = 1.05 / (L + .05);
  return dark > light ? '#18161C' : '#fff';
};

function defs(B) {
  return `
  <linearGradient id="Pgold" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${GOLD[0]}"/><stop offset=".55" stop-color="${GOLD[1]}"/><stop offset="1" stop-color="${GOLD[2]}"/></linearGradient>
  <linearGradient id="Pacc" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${B.soft}"/><stop offset=".45" stop-color="${B.accent}"/><stop offset="1" stop-color="${B.cta}"/></linearGradient>
  <linearGradient id="Pinfo" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#9CC2FF"/><stop offset="1" stop-color="${B.info}"/></linearGradient>
  <linearGradient id="Pup" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8CF0BE"/><stop offset="1" stop-color="${B.up}"/></linearGradient>
  <linearGradient id="Pglass" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".16"/><stop offset=".5" stop-color="#fff" stop-opacity=".04"/><stop offset="1" stop-color="#fff" stop-opacity=".09"/></linearGradient>
  <linearGradient id="Pedge" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${B.soft}" stop-opacity=".75"/><stop offset=".5" stop-color="${B.accent}" stop-opacity=".18"/><stop offset="1" stop-color="${B.info}" stop-opacity=".6"/></linearGradient>
  <filter id="Psh" x="-30%" y="-30%" width="160%" height="170%"><feDropShadow dx="0" dy="22" stdDeviation="20" flood-color="#000" flood-opacity=".5"/></filter>
  <filter id="Pglow" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="14"/></filter>`;
}

const col = (name) => ({ accent: 'url(#Pacc)', info: 'url(#Pinfo)', up: 'url(#Pup)', gold: 'url(#Pgold)' }[name] || name || 'url(#Pacc)');
const solid = (name, B) => ({ accent: B.accent, info: B.info, up: B.up, gold: GOLD[1], muted: B.muted }[name] || name || B.accent);

function path(pts, w, h, close) {
  // Catmull-Rom through points given as [x 0..1, y 0..1]; y=1 is the top.
  const p = pts.map(([x, y]) => [x * w, -y * h]);
  let d = `M${p[0][0]},${p[0][1]}`;
  for (let i = 0; i < p.length - 1; i++) {
    const a = p[i - 1] || p[i], b = p[i], c = p[i + 1], e = p[i + 2] || c;
    d += `C${b[0] + (c[0] - a[0]) / 6},${b[1] + (c[1] - a[1]) / 6} ${c[0] - (e[0] - b[0]) / 6},${c[1] - (e[1] - b[1]) / 6} ${c[0]},${c[1]}`;
  }
  return close ? `${d}L${p[p.length - 1][0]},0L0,0Z` : d;
}

function coinFace(r, sx, o) {
  const sym = o.label ?? '€', front = sx >= 0, rx = Math.abs(sx) * r;
  return `
  <ellipse cx="${front ? -3 : 3}" cy="2" rx="${rx}" ry="${r}" fill="#8a5a0c"/>
  <ellipse cx="0" cy="0" rx="${rx}" ry="${r}" fill="url(#Pgold)" stroke="#FFF3B8" stroke-width="3"/>
  <ellipse cx="0" cy="0" rx="${rx * .8}" ry="${r * .8}" fill="none" stroke="#B9801A" stroke-width="5" opacity=".55"/>
  <g transform="scale(${Math.max(.02, Math.abs(sx))},1)"><text x="0" y="${r * .3}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(sym, r * .95, r * 1.35)}" fill="#8a5a0c" opacity=".85">${sym}</text></g>
  <ellipse cx="${-rx * .35}" cy="${-r * .45}" rx="${rx * .22}" ry="${r * .1}" fill="#fff" opacity=".45" transform="rotate(-30 ${-rx * .35} ${-r * .45})"/>`;
}

const lab = (y, text, B, size = 34) => (text ? `<text y="${y}" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="${size}" fill="${B.text}">${text}</text>` : '');

// Ink for text floating straight on the backdrop: white in the anime theme (dark sunset sky), dark otherwise.
const floatInk = () => (document.getElementById('stage').classList.contains('anime') || document.getElementById('stage').classList.contains('vector') || document.getElementById('stage').classList.contains('bd') ? '#fff' : '#1D2233');
const props = {
  // persona: flat toy-style 2D character (round head, block body, rosy cheeks, dot eyes). {shirt, pose: wow|point|shrug|think, skin, hair}
  persona(o, tl) {
    const shirt = o.shirt ?? '#FF5A5F', skin = o.skin ?? '#F6C7A1', hair = o.hair ?? '#3A2A22', pose = o.pose ?? 'wow';
    const sway = Math.sin(tl * 4) * 10, bob = Math.sin(tl * 3) * 6, blink = (tl % 3.2) > 3.05 ? .1 : 1;
    const arm = (x0, x1, y1) => `<path d="M${x0},70 Q${(x0 + x1) / 2},${(70 + y1) / 2 - 40} ${x1},${y1}" stroke="${shirt}" stroke-width="58" stroke-linecap="round" fill="none"/>
      <circle cx="${x1}" cy="${y1}" r="40" fill="${skin}"/>`;
    let arms;
    if (pose === 'wow') arms = arm(-112, -236, -210 + sway) + arm(112, 236, -210 - sway);
    else if (pose === 'point') arms = arm(-112, -190, 200) + arm(112, 250, -170 + sway);
    else if (pose === 'think') arms = arm(-112, -120, 40) + arm(112, 170, -90 + sway * .5);
    else arms = arm(-112, -220, 120 + sway * .4) + arm(112, 220, 120 - sway * .4);
    const mouth = pose === 'wow'
      ? `<ellipse cx="0" cy="-58" rx="36" ry="30" fill="#7A1F2B"/><ellipse cx="0" cy="-44" rx="22" ry="12" fill="#FF7A8A"/>`
      : `<path d="M-36,-70 Q0,-38 36,-70" stroke="#7A1F2B" stroke-width="9" stroke-linecap="round" fill="none"/>`;
    return `<ellipse cx="0" cy="300" rx="150" ry="26" fill="#000" opacity=".22"/>
    <g transform="translate(0 ${bob})">
      <rect x="-118" y="60" width="236" height="200" rx="70" fill="${shirt}"/>
      <rect x="-100" y="236" width="90" height="62" rx="30" fill="#2D2A4A"/><rect x="10" y="236" width="90" height="62" rx="30" fill="#2D2A4A"/>
      <ellipse cx="-62" cy="300" rx="54" ry="26" fill="#1D1B30"/><ellipse cx="62" cy="300" rx="54" ry="26" fill="#1D1B30"/>
      ${arms}
      <circle cx="0" cy="-110" r="136" fill="${skin}"/>
      <path d="M-136,-110 Q-150,-250 0,-252 Q150,-250 136,-110 Q110,-190 40,-196 Q-40,-180 -136,-110Z" fill="${hair}"/>
      <ellipse cx="-80" cy="-60" rx="26" ry="16" fill="#FF7A8A" opacity=".7"/><ellipse cx="80" cy="-60" rx="26" ry="16" fill="#FF7A8A" opacity=".7"/>
      <g transform="scale(1 ${blink})"><circle cx="-46" cy="-120" r="15" fill="#1D1B30"/><circle cx="46" cy="-120" r="15" fill="#1D1B30"/>
      <circle cx="-41" cy="-125" r="5" fill="#fff"/><circle cx="51" cy="-125" r="5" fill="#fff"/></g>
      ${mouth}
    </g>`;
  },
  // coin: one spinning coin. {r, label, spin (turns/s, 0 = still), bob}
  coin(o, tl) {
    const r = o.r ?? 120, a = tl * (o.spin ?? 0.8) * Math.PI * 2, y = Math.sin(tl * 2.2) * (o.bob ?? 10);
    return `<ellipse cx="0" cy="${r + 40}" rx="${r * .85}" ry="${r * .14}" fill="#000" opacity="${.35 - y / 120}"/>
    <g transform="translate(0 ${y})">${coinFace(r, Math.cos(a), o)}</g>`;
  },
  // stack: coins dropping into a column. {n, r, gap, every}
  stack(o, tl) {
    const n = o.n ?? 6, r = o.r ?? 130, ry = r * .34, th = o.gap ?? 30, every = o.every ?? 0.28;
    let s = `<ellipse cx="0" cy="${ry + 18}" rx="${r * 1.05}" ry="${ry * .9}" fill="#000" opacity=".35"/>`;
    for (let i = 0; i < n; i++) {
      const t0 = tl - i * every, k = P(t0, 0, .5), rest = -i * th;
      if (k <= 0) continue;
      const y = lerp(rest - 520, rest, eOut(k)) - (k < 1 ? 0 : Math.max(0, Math.sin((t0 - .5) * 14)) * 10 * Math.exp(-(t0 - .5) * 6));
      s += `<g transform="translate(0 ${y})" opacity="${clamp(k * 4)}">
      <path d="M${-r},0v${th * .9}a${r},${ry} 0 0 0 ${2 * r},0v${-th * .9}z" fill="#9a6a10"/>
      <ellipse rx="${r}" ry="${ry}" fill="url(#Pgold)" stroke="#FFF3B8" stroke-width="3"/>
      <ellipse rx="${r * .78}" ry="${ry * .78}" fill="none" stroke="#B9801A" stroke-width="3" opacity=".6"/></g>`;
    }
    return s;
  },
  // bars: growing columns, one or two series. {values, values2, labels, w, h, color, color2, show, unit, delay}
  bars(o, tl, B) {
    const v = o.values ?? [3, 5, 4, 8], v2 = o.values2, w = o.w ?? 560, h = o.h ?? 380;
    const max = Math.max(...v, ...(v2 || [0]), 1e-9), n = v.length, slot = w / n, bw = slot * (v2 ? .36 : .56);
    let s = `<rect x="${-w / 2 - 20}" y="0" width="${w + 40}" height="6" rx="3" fill="${B.border}"/>`;
    (o.legend ?? []).forEach((l, i) => { s += `<g transform="translate(${-w / 2 + i * 270} ${-h - 70})" opacity="${clamp((tl - .3) * 3)}"><rect width="28" height="28" rx="9" fill="${col(l.color)}"/><text x="42" y="24" font-family="Instrument Sans" font-weight="700" font-size="32" fill="${B.text}">${l.text}</text></g>`; });
    for (let i = 0; i < n; i++) {
      for (const [j, series, c] of [[0, v, o.color ?? 'accent'], [1, v2, o.color2 ?? 'info']]) {
        if (!series) continue;
        const k = eBack(P(tl, (o.delay ?? 0.1) + i * .14 + j * .07, .7)), bh = series[i] / max * h * k;
        const x = -w / 2 + slot * i + slot / 2 + (v2 ? (j ? 1 : -1) * bw * .55 : 0) - bw / 2;
        s += `<rect x="${x}" y="${-bh}" width="${bw}" height="${bh}" rx="16" fill="${col(o.colors?.[i] ?? c)}"/>
        <rect x="${x + 6}" y="${-bh + 6}" width="${bw * .22}" height="${Math.max(0, bh - 22)}" rx="8" fill="#fff" opacity=".18"/>`;
        if (o.show && k > .9) s += `<text x="${x + bw / 2}" y="${-bh - 16}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="34" fill="${B.text}">${series[i]}${o.unit ?? ''}</text>`;
      }
      if (o.labels) s += `<text x="${-w / 2 + slot * i + slot / 2}" y="52" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="30" fill="${B.muted}">${o.labels[i]}</text>`;
    }
    return s;
  },
  // taxyears: realized gains, losses and net per tax year, bars grow in turn; then the years cycle with their detail.
  // {years [{label, gain, loss, net}], note, delay, step, w, h}
  taxyears(o, tl, B) {
    const Y = o.years ?? [], w = o.w ?? 880, h = o.h ?? 330, d0 = o.delay ?? .3, step = o.step ?? .55;
    const max = Math.max(1, ...Y.flatMap(y => [y.gain, y.loss, Math.abs(y.net)]));
    const slot = w / Math.max(1, Y.length), bw = Math.min(64, slot * .2);
    const SER = [['gain', 'up', 'Ganancias'], ['loss', '#E5484D', 'Pérdidas'], ['net', 'gold', 'Neto']];
    const fmt = v => Math.round(v).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.') + ' €';
    const short = v => (v / 1000).toFixed(1).replace('.', ',') + 'k';
    let s = `<rect x="${-w / 2 - 20}" y="0" width="${w + 40}" height="6" rx="3" fill="${B.border}"/>`;
    SER.forEach(([, c, t], j) => { s += `<g transform="translate(${-w / 2 + j * 260} ${-h - 80})" opacity="${clamp((tl - .2) * 3)}"><rect width="28" height="28" rx="9" fill="${col(c)}"/><text x="42" y="24" font-family="Instrument Sans" font-weight="700" font-size="32" fill="${B.text}">${t}</text></g>`; });
    const tEnd = d0 + Y.length * step + .6;
    const active = tl < tEnd ? Math.min(Y.length - 1, Math.floor((tl - d0) / step)) : Math.floor((tl - tEnd) / 1.8) % Math.max(1, Y.length);
    Y.forEach((y, i) => {
      const t0 = d0 + i * step;
      const on = i === active && tl > t0;
      s += `<rect x="${-w / 2 + slot * i + slot * .08}" y="${-h - 20}" width="${slot * .84}" height="${h + 40}" rx="26" fill="#fff" opacity="${on ? .08 : 0}"/>`;
      SER.forEach(([key, c], j) => {
        const v = Math.max(0, y[key] ?? 0), k = eBack(P(tl, t0 + j * .08, .6)), bh = v / max * h * k;
        const x = -w / 2 + slot * i + slot / 2 + (j - 1) * (bw + 10) - bw / 2;
        s += `<rect x="${x}" y="${-bh}" width="${bw}" height="${bh}" rx="14" fill="${col(c)}"/>`;
        if (k > .9 && v > 0) s += `<text x="${x + bw / 2}" y="${-bh - 14}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="26" fill="${B.text}">${short(v)}</text>`;
      });
      s += `<text x="${-w / 2 + slot * i + slot / 2}" y="60" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="34" fill="${on ? B.text : B.muted}">${y.label}</text>`;
    });
    if (tl > d0 && active >= 0 && Y[active]) {
      const y = Y[active];
      s += `<g opacity="${clamp((tl - d0) * 4)}"><text y="150" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="40" fill="${B.text}">${y.label}</text>
      <text y="200" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="30" fill="${B.muted}">Ganancias ${fmt(y.gain)} · Pérdidas ${fmt(y.loss)} · Neto ${fmt(y.net)}</text></g>`;
    }
    if (o.note) s += `<text y="250" text-anchor="middle" font-family="Instrument Sans" font-weight="600" font-size="26" fill="${B.muted}">${o.note}</text>`;
    return s;
  },
  // balance: coins drop one by one into each pan (left first, then right); each landing tips the beam
  // and a spring settles it, so equal weights end level. {lcoins, rcoins, left, right, lcolor, rcolor, delay, every, pause}
  balance(o, tl, B) {
    const L = 230, DEG = o.kick ?? 3.6, gap = o.every ?? .34, d0 = o.delay ?? .3, FALL = .6, DROP = 170;
    const nL = o.lcoins ?? 2, nR = o.rcoins ?? 4;
    const ev = [];
    for (let i = 0; i < nL; i++) ev.push({ side: -1, i, t0: d0 + i * gap });
    const r0 = d0 + nL * gap + (o.pause ?? .7);
    for (let i = 0; i < nR; i++) ev.push({ side: 1, i, t0: r0 + i * gap });
    ev.forEach(e => { e.land = e.t0 + FALL; });
    // beam: sum of one spring kick per landed coin (+ = right heavy)
    let ang = 0;
    for (const e of ev) if (tl >= e.land) ang += e.side * DEG * eSpring(P(tl, e.land, 1.3));
    const rad = ang * Math.PI / 180, lx = -Math.cos(rad) * L, ly = -Math.sin(rad) * L, rx = Math.cos(rad) * L, ry = Math.sin(rad) * L;
    const coin = (e, side) => {
      const rest = 100 - Math.floor(e.i / 3) * 18 - 6, cx = (e.i % 3 - 1) * 34;
      const k = P(tl, e.t0, FALL), fall = DROP * (1 - k) * (1 - k);
      const b = tl > e.land ? 9 * Math.exp(-(tl - e.land) * 7) * Math.abs(Math.sin((tl - e.land) * 16)) : 0;
      const op = clamp((tl - e.t0) * 10);
      return op ? `<ellipse cx="${cx}" cy="${rest - fall - b}" rx="30" ry="11" fill="url(#Pgold)" stroke="#FFF3B8" stroke-width="2" opacity="${op}"/>` : '';
    };
    const pan = (x, y, label, c, mine) => `<g transform="translate(${x} ${y})"><path d="M0,0L-86,106M0,0L86,106" stroke="${B.muted}" stroke-width="4"/>
      <path d="M-110,106h220a110,36 0 0 1 -220,0z" fill="${col(c)}"/>${mine.map(e => coin(e, e.side)).join('')}${lab(212, label, B, 32)}</g>`;
    const done = ev.length ? Math.max(...ev.map(e => e.land)) : 0;
    const glow = eOut(P(tl, done, .5)) * (.22 + .1 * Math.sin(tl * 4));
    return `<path d="M-120,300h240l-30,-24h-180z" fill="#2a2733" stroke="${B.border}" stroke-width="3"/>
    <rect x="-12" y="-6" width="24" height="290" rx="10" fill="#4a4656"/>
    <circle cy="-6" r="110" fill="url(#Pgold)" opacity="${glow}" filter="url(#Pglow)"/>
    <g>${pan(lx, ly, o.left, o.lcolor ?? 'info', ev.filter(e => e.side < 0))}${pan(rx, ry, o.right, o.rcolor ?? 'accent', ev.filter(e => e.side > 0))}
    <path d="M${lx},${ly}L${rx},${ry}" stroke="#F5B93A" stroke-width="14" stroke-linecap="round"/>
    <circle r="22" fill="url(#Pgold)" stroke="#FFF3B8" stroke-width="3"/></g>`;
  },
  // jar: glass jar filling with coins. {fill 0..1, label, delay}
  jar(o, tl, B) {
    const fill = o.fill ?? .7, f = eOut(P(tl, o.delay ?? 0.3, 1.8)) * fill, top = 250 - 330 * f;
    let coins = '';
    for (let i = 0; i < 14; i++) {
      const k = P(tl, (o.delay ?? 0.3) + i * .11, .55), x = ((i * 53) % 150) - 75, rest = 240 - Math.floor(i / 3) * 22;
      const y = k >= 1 ? rest : lerp(-300, rest, eIO(k));
      if (k > 0) coins += `<ellipse cx="${x}" cy="${y}" rx="40" ry="14" fill="url(#Pgold)" stroke="#FFF3B8" stroke-width="2"/>`;
    }
    const jar = 'M-110,-20h220v250a40,40 0 0 1 -40,40h-140a40,40 0 0 1 -40,-40z';
    return `<clipPath id="jc"><path d="${jar}"/></clipPath>
    <ellipse cx="0" cy="285" rx="150" ry="22" fill="#000" opacity=".4"/>
    <g clip-path="url(#jc)"><rect x="-120" y="${top}" width="240" height="320" fill="${B.accent}" opacity=".18"/>${coins}</g>
    <path d="${jar}" fill="url(#Pglass)" stroke="url(#Pedge)" stroke-width="6"/>
    <rect x="-126" y="-52" width="252" height="36" rx="14" fill="url(#Pacc)"/>
    <path d="M-88,10v220" stroke="#fff" stroke-width="10" stroke-linecap="round" opacity=".22"/>${lab(340, o.label, B)}`;
  },
  // piggy: piggy bank, a coin drops in the slot. {label, delay}
  piggy(o, tl, B) {
    const d0 = o.delay ?? 0.3, k = P(tl, d0, .9), cy = lerp(-260, -60, eIO(k));
    const wob = k >= 1 ? Math.sin(tl * 9) * 2 * Math.exp(-(tl - d0 - .9) * 3) : 0;
    return `<ellipse cx="0" cy="236" rx="190" ry="26" fill="#000" opacity=".4"/>
    <g transform="rotate(${wob} 0 100)">
    <path d="M-120,200v70h56v-50M60,220v50h56v-70" fill="#E58BB8"/>
    <ellipse cx="0" cy="70" rx="190" ry="150" fill="#F7A8CD"/>
    <ellipse cx="-30" cy="20" rx="110" ry="70" fill="#fff" opacity=".18"/>
    <path d="M-120,-30l-38,-66l82,34z" fill="#E58BB8"/>
    <ellipse cx="190" cy="70" rx="48" ry="42" fill="#E58BB8"/><circle cx="178" cy="62" r="7" fill="#8a3b64"/><circle cx="204" cy="62" r="7" fill="#8a3b64"/>
    <circle cx="105" cy="10" r="12" fill="#2a1830"/><circle cx="109" cy="6" r="4" fill="#fff"/>
    <rect x="-52" y="-72" width="104" height="14" rx="7" fill="#8a3b64"/>
    <path d="M-190,60q-48,-10 -30,-60" fill="none" stroke="#E58BB8" stroke-width="14" stroke-linecap="round"/></g>
    ${k < 1 ? `<ellipse cx="0" cy="${cy}" rx="46" ry="46" fill="url(#Pgold)" stroke="#FFF3B8" stroke-width="3"/>` : ''}${lab(330, o.label, B)}`;
  },
  // shield: protection. {icon: check|lock, color, delay}
  shield(o, tl, B) {
    const k = P(tl, .2, .7), chk = P(tl, o.delay ?? 0.7, .5), pul = (tl * .9) % 1, c = o.color ?? 'accent';
    const d = 'M0,-190C70,-150 130,-140 170,-140v150c0,110 -80,170 -170,210c-90,-40 -170,-100 -170,-210v-150c40,0 100,-10 170,-50z';
    const icon = o.icon === 'lock'
      ? `<rect x="-52" y="-10" width="104" height="84" rx="18" fill="#fff"/><path d="M-32,-10v-30a32,32 0 0 1 64,0v30" fill="none" stroke="#fff" stroke-width="16"/>`
      : `<path d="M-70,10l44,50l96,-110" fill="none" stroke="#fff" stroke-width="30" stroke-linecap="round" stroke-linejoin="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="${1 - eOut(chk)}"/>`;
    return `<path d="${d}" fill="none" stroke="${solid(c, B)}" stroke-width="6" opacity="${(1 - pul) * .7}" transform="scale(${1 + pul * .35})"/>
    <path d="${d}" fill="${solid(c, B)}" opacity=".25" filter="url(#Pglow)"/>
    <path d="${d}" fill="${col(c)}" stroke="${B.soft}" stroke-width="5" transform="scale(${eBack(k)})"/>
    <path d="M-150,-120C-90,-100 -40,-100 0,-170" fill="none" stroke="#fff" stroke-width="10" opacity=".18" stroke-linecap="round"/>
    <g transform="translate(0 10) scale(${eBack(k)})">${icon}</g>`;
  },
  // checklist: cards that slide in, each with its check drawn. {items [text..], color, delay, stagger, w, y}
  checklist(o, tl, B) {
    const items = o.items ?? [], c = solid(o.color ?? 'up', B), W = o.w ?? 640, H = 96, gap = 116, y0 = o.y ?? -170;
    const d0 = o.delay ?? .3, stagger = o.stagger ?? .55;
    let s = '';
    items.forEach((txt, i) => {
      const t0 = d0 + i * stagger, k = eBack(P(tl, t0, .45)), chk = eOut(P(tl, t0 + .25, .4));
      if (k <= 0) return;
      s += `<g transform="translate(0 ${y0 + i * gap}) scale(${k})">
      <rect x="${-W / 2}" y="${-H / 2}" width="${W}" height="${H}" rx="30" fill="${B.bg}" stroke="${B.border}" stroke-width="3"/>
      <g transform="translate(${-W / 2 + 58} 0)"><circle r="30" fill="${c}"/>
      <path d="M-12,2l9,10l18,-20" fill="none" stroke="#fff" stroke-width="7" stroke-linecap="round" stroke-linejoin="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="${1 - chk}"/></g>
      <text x="${-W / 2 + 110}" y="14" font-family="Instrument Sans" font-weight="700" font-size="44" fill="${B.text}">${txt}</text></g>`;
    });
    return s;
  },
  // ribbon: line chart that draws itself. {points [[x,y]..], points2, w, h, marks [{at,label}], color, color2, delay, dur}
  ribbon(o, tl, B) {
    const w = o.w ?? 640, h = o.h ?? 340, pts = o.points ?? [[0, .1], [.2, .25], [.4, .2], [.6, .55], [.8, .5], [1, .95]];
    const k = eIO(P(tl, o.delay ?? 0.2, o.dur ?? 2.2)), c = solid(o.color ?? 'accent', B), c2 = solid(o.color2 ?? 'info', B);
    const d = path(pts, w, h), dd = path(pts, w, h, true), tip = pts[pts.length - 1];
    let s = '';
    for (let i = 0; i <= 3; i++) s += `<path d="M0,${-h * i / 3}h${w}" stroke="${B.border}" stroke-width="2" opacity=".6" stroke-dasharray="4 10"/>`;
    s += `<clipPath id="rc"><rect x="0" y="${-h - 40}" width="${w * k}" height="${h + 60}"/></clipPath>
    <path d="${dd}" fill="${c}" opacity=".16" clip-path="url(#rc)"/>`;
    if (o.points2) s += `<path d="${path(o.points2, w, h)}" fill="none" stroke="${c2}" stroke-width="10" stroke-linecap="round" pathLength="1" stroke-dasharray="${k} 1" opacity=".9"/>`;
    s += `<path d="${d}" fill="none" stroke="${c}" stroke-width="22" stroke-linecap="round" opacity=".35" filter="url(#Pglow)" pathLength="1" stroke-dasharray="${k} 1"/>
    <path d="${d}" fill="none" stroke="${c}" stroke-width="10" stroke-linecap="round" pathLength="1" stroke-dasharray="${k} 1"/>`;
    for (const m of o.marks ?? []) {
      const mk = eBack(P(k, m.at - .04, .12)), i = Math.min(pts.length - 1, Math.round(m.at * (pts.length - 1))), [x, y] = pts[i];
      if (mk > 0) s += `<g transform="translate(${x * w} ${-y * h}) scale(${mk})"><circle r="16" fill="${B.bg}" stroke="${B.text}" stroke-width="6"/>
      <text y="-34" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="30" fill="${B.text}">${m.label ?? ''}</text></g>`;
    }
    if (k > 0.98) s += `<circle cx="${tip[0] * w}" cy="${-tip[1] * h}" r="${14 + Math.sin(tl * 6) * 3}" fill="${c}"/>`;
    return `<g transform="translate(${-w / 2} ${h / 2})">${s}</g>`;
  },
  // growth: portfolio value line drawn from today, then a dotted projection running on to the horizon.
  // {points [[x,y]..] real part (0..1, y=1 top), proj [[x,y]..] dotted continuation from the last real point,
  //  w, h, color, delay, dur, labels {start, end, proj}}
  growth(o, tl, B) {
    const w = o.w ?? 760, h = o.h ?? 380;
    const real = o.points ?? [[0, .04], [.15, .08], [.3, .14], [.45, .24], [.6, .36]];
    const proj = o.proj ?? [real[real.length - 1], [.8, .6], [1, .9]];
    const c = solid(o.color ?? 'up', B), L = o.labels ?? {};
    const k = eIO(P(tl, o.delay ?? 0.2, o.dur ?? 2.4)), kp = eIO(P(tl, (o.delay ?? 0.2) + (o.dur ?? 2.4) * .8, .5));
    const end = real[real.length - 1], tip = proj[proj.length - 1];
    let s = '';
    for (let i = 0; i <= 3; i++) s += `<path d="M0,${-h * i / 3}h${w}" stroke="${B.border}" stroke-width="2" opacity=".6" stroke-dasharray="4 10"/>`;
    s += `<path d="${path(real, w, h)}" fill="none" stroke="${c}" stroke-width="22" stroke-linecap="round" opacity=".35" filter="url(#Pglow)" pathLength="1" stroke-dasharray="${k} 1"/>
    <path d="${path(real, w, h)}" fill="none" stroke="${c}" stroke-width="10" stroke-linecap="round" pathLength="1" stroke-dasharray="${k} 1"/>`;
    s += `<path d="${path(proj, w, h)}" fill="none" stroke="${B.text}" stroke-width="7" stroke-linecap="round" stroke-dasharray="2 18" opacity="${kp}"/>`;
    if (k > .98) s += `<circle cx="${end[0] * w}" cy="${-end[1] * h}" r="12" fill="${c}"/>`;
    if (kp > .02) s += `<circle cx="${tip[0] * w}" cy="${-tip[1] * h}" r="${12 * kp}" fill="none" stroke="${B.text}" stroke-width="5" opacity="${kp}"/>`;
    const lab = (x, y, t, fill) => `<text x="${x}" y="${y}" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="30" fill="${fill}" opacity="${k > .3 ? 1 : 0}">${t}</text>`;
    if (L.start) s += lab(real[0][0] * w, 52, L.start, B.muted);
    if (L.end) s += lab(end[0] * w, -end[1] * h - 36, L.end, B.text);
    if (L.proj && kp > .3) s += `<text x="${tip[0] * w}" y="${-tip[1] * h - 34}" text-anchor="end" font-family="Instrument Sans" font-weight="700" font-size="30" fill="${B.text}" opacity="${kp}">${L.proj}</text>`;
    return `<g transform="translate(${-w / 2} ${h / 2})">${s}</g>`;
  },
  // calendar: month grid with days ticking, or a clock. {kind: calendar|clock, month, marks (n days), from, to (clock hours)}
  // window: a sale in the middle and the N months either side, for "antes o después" rules. {n (months each side), venta, months: [labels], delay}
  window(o, tl, B) {
    const n = o.n ?? 2, cells = [];
    for (let m = -n; m <= n; m++) cells.push(m);
    const cw = 150, gap = 16, total = cells.length * cw + (cells.length - 1) * gap, x0 = -total / 2;
    let s = '';
    cells.forEach((m, i) => {
      const k = eBack(P(tl, (o.delay ?? 0.2) + Math.abs(m) * .12, .6)), x = x0 + i * (cw + gap), h = 100 * k;
      const venta = m === 0, c = venta ? 'gold' : 'accent';
      if (venta) s += `<rect x="${x - 8}" y="${-h - 8}" width="${cw + 16}" height="${h + 16}" rx="28" fill="${B.gold ?? GOLD[1]}" opacity="${k * (.18 + .12 * Math.sin(tl * 3.2))}" filter="url(#Pglow)"/>`;
      s += `<rect x="${x}" y="${-h}" width="${cw}" height="${h}" rx="22" fill="${col(c)}" opacity="${venta ? 1 : .55 + .15 * k}"/>`;
      s += `<text x="${x + cw / 2}" y="${-h - 16}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="34" fill="${venta ? B.text : B.muted}">${venta ? (o.venta ?? 'Venta') : (m < 0 ? `${m}` : `+${m}`)}</text>`;
    });
    const span = n * (cw + gap), hasWindow = P(tl, (o.delay ?? 0.2) + .5, .6);
    s += `<path d="M${-span - cw / 2 + 0},40 H${span + cw / 2}" stroke="${B.info}" stroke-width="6" stroke-linecap="round" fill="none" stroke-dasharray="${1400 * hasWindow} 1400"/>`;
    const d0 = o.delay ?? 0.2, loop = 2.2, u = tl > d0 + .6 ? ((tl - d0 - .6) % loop) / loop : 0;
    if (tl > d0 + .6) {
      const sx = lerp(x0 - 90, x0 + total + 90, u);
      s += `<rect x="${sx - 70}" y="-150" width="140" height="${150 + 10}" rx="30" fill="#fff" opacity="${.22 * Math.sin(Math.PI * u)}"/>`;
      s += `<circle cx="${lerp(-span - cw / 2, span + cw / 2, u)}" cy="40" r="15" fill="${col('gold')}" opacity="${hasWindow}" filter="url(#Pglow)"/>`;
    }
    s += `<rect x="${x0 - 20}" y="0" width="${total + 40}" height="6" rx="3" fill="${B.border}"/>`;
    // one at a time: the sale, then the window before it, then the window after it
    const grp = (x, text, at) => `<text x="${x}" y="${110 + 40}" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="36" fill="${B.text}" opacity="${eOut(P(tl, at, .5))}">${text}</text>`;
    s += grp(-span / 2 - cw / 2 + 4, o.leftLabel ?? `${n} meses antes`, d0 + 1.0) + grp(span / 2 + cw / 2 - 4, o.rightLabel ?? `${n} meses después`, d0 + 2.0);
    return s;
  },
  calendar(o, tl, B) {
    if (o.kind === 'clock') {
      const k = eIO(P(tl, o.delay ?? .3, o.dur ?? 2)), hr = lerp(o.from ?? 0, o.to ?? 12, k);
      let t = '';
      for (let i = 0; i < 12; i++) t += `<path d="M0,-150v${i % 3 ? 14 : 26}" stroke="${B.muted}" stroke-width="${i % 3 ? 4 : 7}" transform="rotate(${i * 30})"/>`;
      return `<circle r="190" fill="url(#Pglass)" stroke="url(#Pedge)" stroke-width="8"/><circle r="170" fill="#0e0c16" opacity=".6"/>${t}
      <path d="M0,0V-110" stroke="${B.text}" stroke-width="14" stroke-linecap="round" transform="rotate(${hr * 30})"/>
      <path d="M0,0V-150" stroke="${B.accent}" stroke-width="8" stroke-linecap="round" transform="rotate(${hr * 360})"/><circle r="14" fill="url(#Pgold)"/>`;
    }
    const n = o.marks ?? 12, W = 440, cell = W / 7;
    let g = '';
    const D = o.days ?? 31; // days in the month shown: a real month, never more than 31
    for (let i = 0; i < D; i++) {
      const x = (i % 7) * cell + cell / 2 - W / 2, y = Math.floor(i / 7) * cell + 20, k = eBack(P(tl, (o.delay ?? .5) + i * .09, .35)), on = i < n;
      g += `<circle cx="${x}" cy="${y}" r="${cell * .36}" fill="${on ? B.accent : 'none'}" opacity="${on ? clamp(k) : 0}" stroke="none" transform="translate(${x} ${y}) scale(${on ? Math.max(.01, k) : 1}) translate(${-x} ${-y})"/>
      <text x="${x}" y="${y + 9}" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="26" fill="${on && k > .5 ? onFill(B.accent) : B.text}" fill-opacity="${on && k > .5 ? 1 : .78}">${i + 1}</text>`;
    }
    const last = Math.min(n, D) - 1, lx = (last % 7) * cell + cell / 2 - W / 2, ly = Math.floor(last / 7) * cell + 20;
    const lk = eBack(P(tl, (o.delay ?? .5) + last * .09, .35)), rg = (tl * .9) % 1;
    g += `<circle cx="${lx}" cy="${ly}" r="${cell * .36 * (1 + rg * .9)}" fill="none" stroke="${B.up}" stroke-width="4" opacity="${(1 - rg) * .8 * clamp(lk)}"/>`;
    return `<rect x="${-W / 2 - 34}" y="-150" width="${W + 68}" height="${cell * 5 + 190}" rx="40" fill="url(#Pglass)" stroke="url(#Pedge)" stroke-width="4"/>
    <path d="M${-W / 2 - 34},-90h${W + 68}" stroke="${B.border}" stroke-width="3"/>
    <text y="-100" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="46" fill="${B.text}">${o.month ?? 'Cada mes'}</text>${g}`;
  },
  // image: a designed mockup (PNG) shown as a rounded card, pop-in. {href (data URI, filled by the renderer from src), w, h, id, delay}
  image(o, tl, B) {
    const w = o.w ?? 960, h = o.h ?? 640, r = o.radius ?? 40, d = o.delay ?? 0, id = `Pimg${o.id ?? 'a'}`;
    const still = !!o.still; // still: a screen inside the scene (a phone in a hand), so no float, pop, push, slide, glint or shadow
    const k = still ? 1 : eBack(P(tl, d, .6));
    const bob = still ? 0 : Math.sin(tl * 1.1) * 9;                      // gentle float, never still
    const push = still ? 1 : 1 + .035 * eOut(P(tl, d, 7));                // slow push-in over the shot
    const gx = lerp(-w * .8, w * .8, eIO(P(tl, d + .7, 1.4))); // one glint crossing the card
    const gop = still ? 0 : Math.sin(Math.PI * P(tl, d + .7, 1.4)) * .55;
    const iw = o.iw ?? 1920, ih = o.ih ?? 1280, sc = Math.max(w / iw, h / ih), dw = iw * sc, dh = ih * sc, ox = -dw / 2, oy = -dh / 2;
    const slide = still ? 0 : (1 - eOut(P(tl, d, .7))) * 140;
    // typed reveal: each block of text is hidden, then filled left to right in short steps ("pum, pum, pum"), like a reply being written
    const ms = o.marks ?? [];
    let hide = '', show = '', caret = '';
    for (const m of ms) {
      const x = ox + m.x * sc, y = oy + m.y * sc, mw = m.w * sc, mh = m.h * sc;
      const at = m.at ?? 1, dur = m.dur ?? .9, steps = m.steps ?? 7;
      const p = clamp((tl - at) / dur), rw = mw * Math.floor(p * steps) / steps;
      hide += `<rect x="${x}" y="${y}" width="${mw}" height="${mh}" fill="#000"/>`;
      if (rw > 0) show += `<rect x="${x}" y="${y}" width="${rw}" height="${mh}" fill="#fff"/>`;
      if (p > 0 && p < 1) caret += `<rect x="${x + rw - 4}" y="${y + mh * .12}" width="6" height="${mh * .76}" rx="3" fill="${solid(m.color ?? 'gold', B)}" opacity="${.5 + .5 * Math.sin(tl * 14)}"/>`;
    }
    const reveal = ms.length ? `<mask id="${id}m" maskUnits="userSpaceOnUse" x="${-w * 2}" y="${-h * 2}" width="${w * 4}" height="${h * 4}"><rect x="${-w * 2}" y="${-h * 2}" width="${w * 4}" height="${h * 4}" fill="#fff"/>${hide}${show}</mask>` : '';
    return `<defs><clipPath id="${id}"><rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="${r}"/></clipPath>
    <linearGradient id="${id}g" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity="1"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>${reveal}</defs>
    <g transform="translate(0 ${bob + slide}) scale(${k})">
      ${still ? '' : `<rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="${r}" fill="#000" opacity=".45" filter="url(#Psh)"/>`}
      <g clip-path="url(#${id})">
        <g transform="scale(${push})"><image href="${o.href}" x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" preserveAspectRatio="xMidYMid slice"${ms.length ? ` mask="url(#${id}m)"` : ''}/>${caret}</g>
        <rect x="${gx - 110}" y="${-h / 2}" width="220" height="${h}" fill="url(#${id}g)" opacity="${gop}" transform="skewX(-14)"/>
      </g>
    </g>`;
  },

  // juan: big expressive character. {pose: hi|shrug|meh|shock|facepalm|happy|think, shirt, from: left|right|none, flip}
  juan(o, tl) {
    const who = o.who ?? 'juan', shirt = o.shirt ?? ({ lucia: '#3FB6A8', clerk: '#2D3A6A' }[who] ?? '#F2B33D'), skin = '#F6C7A1', hair = o.hair ?? ({ lucia: '#7A3E22', clerk: '#9AA0AE' }[who] ?? '#3A2A22'), pose = o.pose ?? 'hi', INK = '#1D2233';
    const edge = o.ninja ? '#141A33' : { lucia: '#2A8A7E', clerk: '#1D2233' }[who] ?? '#C48A1A', front = pose === 'ready' || pose === 'punch';
    const enter = o.from === 'none' ? 1 : eSpring(P(tl, 0, .8)), dx = (o.from === 'right' ? 1 : -1) * (1 - enter) * 520;
    // combo: [{t, a: jab|uppercut|kick|dodge|block}] in shot seconds; the character lunges, strikes and recovers
    const cst = tl + (o.at ?? .15); let act = null, al = 0;
    for (const c of o.combo ?? []) { const lt = cst - c.t, D = { jab: .5, uppercut: .6, kick: .65, dodge: .6, block: .5 }[c.a] ?? .5; if (lt >= 0 && lt < D) { act = c.a; al = lt; } }
    const env = !act ? 0 : act === 'dodge' ? Math.sin(Math.PI * P(al, 0, .6)) : act === 'block' ? eOut(P(al, 0, .08)) * (1 - eIO(P(al, .35, .15))) : eOut(P(al, .06, .1)) * (1 - eIO(P(al, .24, .3)));
    const strikeAct = act === 'jab' || act === 'uppercut' || act === 'kick';
    const fx = act ? { jab: 150, uppercut: 130, kick: 175, dodge: -80, block: -45 }[act] * env : 0, fy = act ? { uppercut: -45, kick: -60, dodge: -110 }[act] ?? 0 : 0;
    const fstep = pose === 'ready' && !act ? Math.sin(cst * 5) * 12 : 0, fhop = pose === 'ready' && !act ? -Math.abs(Math.sin(cst * 5.2)) * 10 : 0;
    const dn = pose === 'dance', bob = dn ? Math.abs(Math.sin(tl * 6.283)) * -26 : pose === 'cheer' ? -Math.abs(Math.sin(tl * 7)) * 80 : Math.sin(tl * 3.2) * 6, wave = Math.sin(tl * 9), shake = pose === 'shock' ? Math.sin(tl * 40) * 5 * Math.exp(-tl * 1.2) : 0;
    const sq = dn ? 1 + .06 * Math.cos(tl * 12.566) : pose === 'shock' ? 1 + .05 * Math.exp(-tl * 5) * Math.sin(tl * 22) : 1;
    const blink = pose === 'meh' || pose === 'facepalm' || pose === 'sleep' ? 1 : ((tl % 3.1) > 2.95 ? .1 : 1);
    const arm = (x0, x1, y1, ex) => `<path d="M${x0},80 Q${ex ?? (x0 + x1) / 2},${(80 + y1) / 2 + 30} ${x1},${y1}" stroke="${shirt}" stroke-width="58" stroke-linecap="round" fill="none"/><circle cx="${x1}" cy="${y1}" r="38" fill="${skin}" stroke="#E0A67C" stroke-width="3"/>`;
    let arms, brows, mouth, eyes, extra = '';
    const eyeY = -118;
    eyes = pose === 'meh'
      ? `<path d="M-72,${eyeY}h52M20,${eyeY}h52" stroke="${INK}" stroke-width="10" stroke-linecap="round"/>`
      : dn ? `<path d="M-70,${eyeY + 6}q25,-22 50,0M20,${eyeY + 6}q25,-22 50,0" stroke="${INK}" stroke-width="9" fill="none" stroke-linecap="round"/>`
      : pose === 'facepalm' || pose === 'sleep' ? `<path d="M-70,${eyeY + 4}q25,18 50,0M20,${eyeY + 4}q25,18 50,0" stroke="${INK}" stroke-width="9" fill="none" stroke-linecap="round"/>`
      : `<g transform="scale(1 ${blink})" style="transform-origin:0 ${eyeY}px"><circle cx="-46" cy="${eyeY}" r="${pose === 'shock' ? 20 : 15}" fill="${pose === 'shock' ? '#fff' : INK}" stroke="${INK}" stroke-width="5"/><circle cx="46" cy="${eyeY}" r="${pose === 'shock' ? 20 : 15}" fill="${pose === 'shock' ? '#fff' : INK}" stroke="${INK}" stroke-width="5"/>${pose === 'shock' ? `<circle cx="-46" cy="${eyeY}" r="6" fill="${INK}"/><circle cx="46" cy="${eyeY}" r="6" fill="${INK}"/>` : `<circle cx="-41" cy="${eyeY - 5}" r="5" fill="#fff"/><circle cx="51" cy="${eyeY - 5}" r="5" fill="#fff"/>`}</g>`;
    const switchPose = () => { switch (pose) {
      case 'shrug': arms = arm(-112, -250, 60 + wave * 5, -210) + arm(112, 250, 60 - wave * 5, 210); brows = [[-1, -6], [1, 6]]; mouth = `<path d="M-30,-52 Q0,-34 30,-52" stroke="#7A1F2B" stroke-width="9" fill="none" stroke-linecap="round"/>`; break;
      case 'calm': arms = arm(-112, -140, 210) + arm(112, 140, 210); brows = [[0, 0], [0, 0]]; mouth = `<path d="M-40,-72 Q0,-26 40,-72" stroke="#7A1F2B" stroke-width="9" fill="none" stroke-linecap="round"/>`; break;
      case 'sleep': arms = arm(-112, -130, 230) + arm(112, 130, 230); brows = [[0, -2], [0, 2]]; mouth = `<path d="M-26,-52 Q0,-38 26,-52" stroke="#7A1F2B" stroke-width="9" fill="none" stroke-linecap="round"/>`; extra = [0, 1, 2].map(i => { const k = ((tl * .5 + i / 3) % 1); return `<text x="${150 + k * 70}" y="${-190 - k * 150}" font-family="Epilogue" font-weight="800" font-size="${46 + i * 14}" fill="#5B6B8C" opacity="${1 - k}">Z</text>`; }).join(''); break;
      case 'ready': arms = arm(-112, -168, -24, -200) + arm(112, 172, -20 + wave * 6, 210); brows = [[1, 12], [1, -12]]; mouth = `<rect x="-36" y="-76" width="72" height="26" rx="10" fill="#fff" stroke="#7A1F2B" stroke-width="6"/><path d="M-36,-63h72M-12,-76v26M12,-76v26" stroke="#7A1F2B" stroke-width="3"/>`; break;
      case 'punch': arms = arm(-112, -150, 120, -170) + `<path d="M112,80 Q250,40 ${300 + 24 * eOut(P(tl, 0, .12))},-10" stroke="${shirt}" stroke-width="62" stroke-linecap="round" fill="none"/><circle cx="${300 + 24 * eOut(P(tl, 0, .12))}" cy="-10" r="54" fill="${skin}" stroke="#E0A67C" stroke-width="3"/><path d="M${270 + 24 * eOut(P(tl, 0, .12))},-30h44M${270 + 24 * eOut(P(tl, 0, .12))},-8h44" stroke="#E0A67C" stroke-width="5" stroke-linecap="round"/>`; brows = [[1, 14], [1, -14]]; mouth = `<path d="M-52,-80 Q0,-24 52,-80Z" fill="#7A1F2B"/><path d="M-40,-72h80" stroke="#fff" stroke-width="9"/>`; break;
      case 'meh': arms = arm(-112, -130, 230) + arm(112, 130, 230); brows = [[0, 0], [0, 0]]; mouth = `<path d="M-30,-50h60" stroke="#7A1F2B" stroke-width="9" stroke-linecap="round"/>`; break;
      case 'shock': arms = arm(-112, -190, -180 + wave * 4, -230) + arm(112, 190, -180 - wave * 4, 230); brows = [[-1, -12], [1, 12]]; mouth = `<ellipse cx="0" cy="-48" rx="30" ry="${38 + Math.sin(tl * 10) * 2}" fill="#7A1F2B"/><ellipse cx="0" cy="-34" rx="18" ry="10" fill="#FF7A8A"/>`; extra = `<g opacity="${.9}"><path d="M150,-190q14,26 0,40q-14,-14 0,-40z" fill="#7CC6FF"/><path d="M-170,-170q12,22 0,34q-12,-12 0,-34z" fill="#7CC6FF"/></g>`; break;
      case 'facepalm': arms = arm(-112, -110, 240) + `<path d="M112,80 Q250,0 60,-130" stroke="${shirt}" stroke-width="58" stroke-linecap="round" fill="none"/><ellipse cx="40" cy="-120" rx="70" ry="62" fill="${skin}" stroke="#E0A67C" stroke-width="3"/>`; brows = [[1, 8], [0, 0]]; mouth = `<path d="M-40,-44 Q-10,-30 20,-46" stroke="#7A1F2B" stroke-width="9" fill="none" stroke-linecap="round"/>`; break;
      case 'happy': arms = arm(-112, -230, -200 + wave * 14, -220) + arm(112, 230, -200 - wave * 14, 220); brows = [[0, -4], [0, 4]]; mouth = `<path d="M-52,-72 Q0,-10 52,-72Z" fill="#7A1F2B"/><path d="M-30,-60 Q0,-40 30,-60" fill="#fff"/>`; break;
      case 'cheer': arms = arm(-112, -240, -230 + wave * 22, -230) + arm(112, 240, -230 - wave * 22, 230); brows = [[-1, -6], [-1, 6]]; mouth = `<path d="M-60,-80 Q0,0 60,-80Z" fill="#7A1F2B"/><path d="M-40,-64 Q0,-42 40,-64" fill="#FF7A8A"/>`; break;
      case 'dance': { const b = tl * 12.566, nd = (sx, ph) => { let d = `M${sx * 112},84`, hx = 0, hy = 0; for (let i = 1; i <= 14; i++) { const k = i / 14; hx = sx * (112 + k * (150 + 40 * Math.sin(b / 2 + ph))); hy = 84 - k * (40 + 70 * Math.sin(b / 2 + ph + 1)) + 55 * k * k * Math.sin(b - k * 5 + ph * 2); d += ` L${hx.toFixed(1)},${hy.toFixed(1)}`; } return `<path d="${d}" stroke="${shirt}" stroke-width="50" stroke-linecap="round" stroke-linejoin="round" fill="none"/><circle cx="${hx}" cy="${hy}" r="36" fill="${skin}" stroke="#E0A67C" stroke-width="3"/>`; }; arms = nd(-1, 0) + nd(1, Math.PI); brows = [[-1, -4], [-1, 4]]; mouth = `<ellipse cx="0" cy="-60" rx="${26 + 8 * Math.sin(b)}" ry="${22 + 14 * Math.abs(Math.sin(b / 2))}" fill="#7A1F2B"/><ellipse cx="0" cy="-46" rx="16" ry="8" fill="#FF7A8A"/>`; extra = [0, 1, 2].map(i => { const k = (tl * .8 + i / 3) % 1; return `<text x="${(i % 2 ? 190 : -230) + Math.sin(k * 9) * 20}" y="${-120 - k * 260}" font-family="Epilogue" font-weight="800" font-size="70" fill="#FFD84D" stroke="#1D2233" stroke-width="7" paint-order="stroke" opacity="${1 - k}">♪</text>`; }).join(''); break; }
      case 'think': arms = arm(-112, -120, 120) + arm(112, 120, -30 + wave * 3, 190); brows = [[0, -8], [0, 8]]; mouth = `<path d="M-26,-52 Q0,-60 34,-46" stroke="#7A1F2B" stroke-width="9" fill="none" stroke-linecap="round"/>`; break;
      default: arms = arm(-112, -140, 200) + arm(112, 250, -190 + wave * 26, 260); brows = [[0, 0], [0, 0]]; mouth = `<path d="M-40,-72 Q0,-26 40,-72" stroke="#7A1F2B" stroke-width="9" fill="none" stroke-linecap="round"/>`;
    } };
    switchPose();
    const grit = `<path d="M-52,-80 Q0,-24 52,-80Z" fill="#7A1F2B"/><path d="M-40,-72h80" stroke="#fff" stroke-width="9"/>`, fist = (x, y) => `<circle cx="${x}" cy="${y}" r="54" fill="${skin}" stroke="#E0A67C" stroke-width="3"/><path d="M${x - 30},${y - 20}h44M${x - 30},${y + 2}h44" stroke="#E0A67C" stroke-width="5" stroke-linecap="round"/>`;
    if (act === 'jab') { const X = 150 + 170 * env; arms = arm(-112, -150, 120, -170) + `<path d="M112,80 Q${(112 + X) / 2},40 ${X},-10" stroke="${shirt}" stroke-width="62" stroke-linecap="round" fill="none"/>` + fist(X, -10); brows = [[1, 14], [1, -14]]; mouth = grit; }
    if (act === 'uppercut') { const hx = 200 + 90 * env, hy = 150 - 330 * env; arms = arm(-112, -150, 120, -170) + `<path d="M112,80 Q290,${110 - 90 * env} ${hx},${hy}" stroke="${shirt}" stroke-width="62" stroke-linecap="round" fill="none"/>` + fist(hx, hy); brows = [[1, 14], [1, -14]]; mouth = grit; }
    if (act === 'kick') { arms = arm(-112, -200, -60, -180) + arm(112, 190, -110, 190); brows = [[1, 14], [1, -14]]; mouth = grit; }
    if (act === 'dodge') { arms = arm(-112, -190, -130, -200) + arm(112, 190, -130, 200); brows = [[-1, -12], [1, 12]]; mouth = `<ellipse cx="0" cy="-48" rx="26" ry="32" fill="#7A1F2B"/>`; }
    if (act === 'block') { arms = arm(-112, 80, -40, -20) + arm(112, 120, -70, 170); brows = [[1, 14], [1, -14]]; mouth = grit; }
    const streak = strikeAct && al < .4 ? `<g opacity="${.55 * env}" stroke="#fff" stroke-width="10" stroke-linecap="round">${[-170, -60, 50, 160].map((y, i) => `<path d="M${-330 - i * 20},${y} h${150 + (i % 2) * 40}"/>`).join('')}</g>` : '';
    const kickK = act === 'kick' ? env : 0;
    const br = (x, [mv, rot]) => `<path d="M${x - 30},${-160 + mv * 8} L${x + 30},${-160 + mv * 8}" stroke="${hair}" stroke-width="10" stroke-linecap="round" transform="rotate(${rot} ${x} ${-160 + mv * 8})"/>`;
    const sc = (o.flip ? -1 : 1), lunge = pose === 'punch' ? 70 * eOut(P(tl, 0, .12)) * (1 - P(tl, .5, .4)) : 0;
    return `<g transform="translate(${dx + shake + (lunge + fx + fstep) * sc + (dn ? Math.sin(tl * 6.283) * 48 : 0)} ${fy + fhop}) rotate(${dn ? Math.sin(tl * 6.283) * 9 : act === 'kick' ? -14 * env : act === 'dodge' ? -9 * env : 0} 0 310) scale(${sc * (dn ? 1 - (sq - 1) * .7 : 1)} ${sq})">
      <ellipse cx="0" cy="${318 - fy - fhop}" rx="160" ry="24" fill="#000" opacity=".2"/>${streak}
      <g transform="translate(0 ${bob})">
        <g transform="translate(0 ${dn ? -Math.max(0, Math.sin(tl * 6.283)) * 42 : 0})"><rect x="-96" y="240" width="80" height="70" rx="28" fill="#2D3A6A"/><ellipse cx="-60" cy="312" rx="52" ry="22" fill="#1D2233"/></g><g transform="translate(0 ${dn ? -Math.max(0, -Math.sin(tl * 6.283)) * 42 : 0}) translate(56 250) rotate(${-80 * kickK}) scale(1 ${1 + .7 * kickK}) translate(-56 -250)"><rect x="16" y="240" width="80" height="70" rx="28" fill="#2D3A6A"/><ellipse cx="60" cy="312" rx="52" ry="22" fill="#1D2233"/></g>
        <rect x="-122" y="52" width="244" height="210" rx="72" fill="${shirt}" stroke="${edge}" stroke-width="4"/>
        ${o.ninja ? '<rect x="-120" y="176" width="240" height="26" fill="#E5484D" stroke="#7A1F2B" stroke-width="3"/><path d="M60,190 q22,40 -6,66 M72,190 q36,30 20,70" stroke="#E5484D" stroke-width="12" fill="none" stroke-linecap="round"/>' : ''}
        <path d="M-30,52 L0,92 L30,52" fill="#fff"/>
        ${who === 'clerk' ? '<path d="M-14,70 L14,70 L20,160 L0,184 L-20,160Z" fill="#E5484D" stroke="#7A1F2B" stroke-width="4" stroke-linejoin="round"/><path d="M-30,52 L0,92 L30,52" fill="none" stroke="#fff" stroke-width="6"/>' : ''}
        ${who === 'lucia' ? `<path d="M-150,-110 Q-176,40 -126,104 Q-110,70 -104,20 L104,20 Q110,70 126,104 Q176,40 150,-110Z" fill="${hair}"/>` : ''}
        ${front ? '' : arms}
        <circle cx="0" cy="-110" r="136" fill="${skin}" stroke="#E0A67C" stroke-width="4"/>
        <path d="M-138,-110 Q-152,-256 0,-258 Q152,-256 138,-110 Q112,-190 40,-198 Q-40,-182 -138,-110Z" fill="${hair}"/>
        ${o.ninja ? `<path d="M-122,-176 Q0,-150 122,-176 L128,-200 Q0,-226 -128,-200Z" fill="#E5484D" stroke="#7A1F2B" stroke-width="4" stroke-linejoin="round"/><rect x="-34" y="-208" width="68" height="34" rx="6" fill="#C9CED8" stroke="#1D2233" stroke-width="4"/><path d="M-12,-200 l24,0 M-12,-190 l24,0" stroke="#1D2233" stroke-width="4"/><path d="M-126,-190 q-50,${14 + 12 * Math.sin(tl * 7)} -96,${34 + 20 * Math.sin(tl * 7 + 1)} M-126,-184 q-56,${40 + 12 * Math.sin(tl * 7 + 2)} -86,${74 + 16 * Math.sin(tl * 7 + 2)}" stroke="#E5484D" stroke-width="14" fill="none" stroke-linecap="round"/>` : ''}
        <ellipse cx="-84" cy="-62" rx="26" ry="16" fill="#FF7A8A" opacity=".65"/><ellipse cx="84" cy="-62" rx="26" ry="16" fill="#FF7A8A" opacity=".65"/>
        ${who === 'lucia' ? `<path d="M-68,${eyeY - 14}l-12,-10M68,${eyeY - 14}l12,-10M-24,${eyeY - 18}l-4,-12M24,${eyeY - 18}l4,-12" stroke="${INK}" stroke-width="6" stroke-linecap="round"/><circle cx="-134" cy="-70" r="12" fill="#FFD84D"/><circle cx="134" cy="-70" r="12" fill="#FFD84D"/>` : ''}
        ${eyes}${brows.map((b, i) => br(i ? 46 : -46, b)).join('')}${pose === 'facepalm' ? '' : mouth}${front ? arms : ''}
        ${pose === 'facepalm' ? `<path d="M112,80 Q250,0 60,-130" stroke="${shirt}" stroke-width="58" stroke-linecap="round" fill="none"/><ellipse cx="40" cy="-120" rx="70" ry="62" fill="${skin}" stroke="#E0A67C" stroke-width="3"/>` : ''}
        ${extra}
      </g></g>`;
  },
  // bank: building that rises. {label}
  bank(o, tl) {
    const k = eBack(P(tl, 0, .7)), W = 300, lab = o.label ?? 'BANCO';
    const pulse = o.pulse ? 1 + .04 * Math.sin(tl * 9) : 1;
    return `<g transform="scale(${pulse}) translate(0 ${(1 - eOut(P(tl, 0, .6))) * 260})" opacity="${clamp(tl * 5)}">
      <ellipse cx="0" cy="196" rx="${W * .62}" ry="20" fill="#000" opacity=".2"/>
      <path d="M${-W / 2 - 30},-60 L0,-170 L${W / 2 + 30},-60Z" fill="#5B6B8C" stroke="#1D2233" stroke-width="5" stroke-linejoin="round"/>
      <rect x="${-W / 2 - 30}" y="-60" width="${W + 60}" height="30" rx="6" fill="#8A97B5" stroke="#1D2233" stroke-width="5"/>
      ${[-1, -.33, .33, 1].map(f => `<rect x="${f * W * .4 - 22}" y="-30" width="44" height="190" rx="8" fill="#E8EDF8" stroke="#1D2233" stroke-width="5"/>`).join('')}
      <rect x="${-W / 2 - 40}" y="160" width="${W + 80}" height="38" rx="8" fill="#8A97B5" stroke="#1D2233" stroke-width="5"/>
      <rect x="-90" y="-122" width="180" height="46" rx="12" fill="#1D2233"/><text y="-87" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="34" fill="#FFC93C" letter-spacing="4">${lab}</text>
    </g>`;
  },
  // coinflow: coins arcing from A to B. {from [x,y], to [x,y], n, every, r, arc, color, label}
  coinflow(o, tl) {
    const [x0, y0] = o.from ?? [-200, 0], [x1, y1] = o.to ?? [200, 0], n = o.n ?? 12, every = o.every ?? .22, r = o.r ?? 34, arc = o.arc ?? 150, dur = o.dur ?? .9;
    let s = '';
    for (let i = 0; i < n; i++) {
      const k = P(tl - i * every, 0, dur);
      if (k <= 0 || k >= 1) continue;
      const x = lerp(x0, x1, eIO(k)), y = lerp(y0, y1, eIO(k)) - Math.sin(k * Math.PI) * arc, sx = Math.cos(k * 14 + i);
      s += `<g transform="translate(${x} ${y}) scale(${1 - .35 * k})" opacity="${1 - P(k, .85, .15)}">${coinFace(r, sx, { label: o.label ?? '€' })}</g>`;
    }
    return s;
  },
  // pile: coins resting in a heap that grows with a spring. {n, r, every, label, scale}
  pile(o, tl) {
    const n = o.n ?? 10, r = o.r ?? 40, every = o.every ?? .2;
    const pos = i => { const row = Math.floor((Math.sqrt(8 * i + 1) - 1) / 2), c = i - row * (row + 1) / 2; return [(c - row / 2) * r * 1.7, -row * r * .62]; };
    let s = `<ellipse cx="0" cy="${r * .5}" rx="${r * 3}" ry="${r * .35}" fill="#000" opacity=".2"/>`;
    for (let i = n - 1; i >= 0; i--) {
      const t0 = tl - i * every, k = P(t0, 0, .5); if (k <= 0) continue;
      const [x, y] = pos(i);
      s += `<g transform="translate(${x} ${y - (1 - eOut(k)) * 380})" opacity="${clamp(k * 5)}">${coinFace(r, 1, { label: o.label ?? '€' })}</g>`;
    }
    return s;
  },
  // yearflip: calendar page with a rolling year counter. {from, to, label, dur, delay}
  yearflip(o, tl) {
    const d0 = o.delay ?? .2, dur = o.dur ?? 2.2, k = eIO(P(tl, d0, dur)), v = lerp(o.from ?? 1, o.to ?? 30, k), n = Math.round(v);
    const pop = eBack(P(tl, 0, .5)), flick = (v % 1);
    const W = 360, H = 400;
    return `<g transform="scale(${pop})"><rect x="${-W / 2}" y="${-H / 2}" width="${W}" height="${H}" rx="40" fill="#fff" stroke="#1D2233" stroke-width="6"/>
      <path d="M${-W / 2},${-H / 2 + 100}h${W}v-60a40,40 0 0 0 -40,-40h${-W + 80}a40,40 0 0 0 -40,40z" fill="#E5484D" stroke="#1D2233" stroke-width="6" stroke-linejoin="round"/>
      <circle cx="${-W / 2 + 70}" cy="${-H / 2}" r="12" fill="#1D2233"/><circle cx="${W / 2 - 70}" cy="${-H / 2}" r="12" fill="#1D2233"/>
      <text y="${-H / 2 + 72}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="46" fill="#fff" letter-spacing="6">${o.label ?? 'AÑO'}</text>
      <g transform="translate(0 ${30 + flick * 0})"><text y="${50 + (flick > .5 ? (flick - .5) * -6 : 0)}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${n >= 1000 ? 120 : n >= 10 ? 190 : 230}" fill="#1D2233" style="font-variant-numeric:tabular-nums">${n}</text></g>
      <rect x="${-W / 2 + 30}" y="${H / 2 - 50}" width="${W - 60}" height="14" rx="7" fill="#E4E8F2"/><rect x="${-W / 2 + 30}" y="${H / 2 - 50}" width="${(W - 60) * k}" height="14" rx="7" fill="#2AC77E"/></g>`;
  },
  // moneybars: bars with live € counters. {bars: [{v, color, label, delay, dur}], max, w, h, unit, slice: {bar, from, to, at, label}}
  moneybars(o, tl) {
    const bars = o.bars ?? [], max = o.max ?? Math.max(...bars.map(b => b.v)), w = o.w ?? 800, h = o.h ?? 420, slot = w / bars.length, bw = o.bw ?? slot * .56, INK = '#1D2233';
    const fmt = v => Math.round(v).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.') + (o.unit ?? ' €');
    let s = `<rect x="${-w / 2 - 20}" y="0" width="${w + 40}" height="10" rx="5" fill="${INK}" opacity=".85"/>`;
    bars.forEach((b, i) => {
      const k = eOut(P(tl, b.delay ?? .2, b.dur ?? 1.6)), v = b.v * k, bh = v / max * h, x = -w / 2 + slot * i + slot / 2 - bw / 2;
      const fill = b.color === 'up' ? '#2AC77E' : b.color === 'red' ? '#E5484D' : (b.color ?? '#8A8F98');
      s += `<rect x="${x}" y="${-bh}" width="${bw}" height="${bh}" rx="18" fill="${fill}" stroke="${INK}" stroke-width="6"/><rect x="${x + 10}" y="${-bh + 10}" width="${bw * .16}" height="${Math.max(0, bh - 26)}" rx="8" fill="#fff" opacity=".28"/>`;
      if (bh > 4) s += `<text x="${x + bw / 2}" y="${-bh - 20}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(fmt(b.v), b.size ?? 58, slot - 10)}" fill="${floatInk()}" style="font-variant-numeric:tabular-nums">${fmt(v)}</text>`;
      if (b.label) s += `<text x="${x + bw / 2}" y="64" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="${fit(b.label, 36, slot - 10, "Instrument Sans", 700)}" fill="${floatInk()}">${b.label}</text>`;
      if (o.slice && o.slice.bar === i) {
        const sl = o.slice, ks = eOut(P(tl, sl.at ?? 1, .6)), y0 = -sl.from / max * h, y1 = -sl.to / max * h, hh = (y0 - y1) * ks;
        if (ks > 0) s += `<g><clipPath id="slc"><rect x="${x}" y="${y1}" width="${bw}" height="${y0 - y1}"/></clipPath><rect x="${x - 8}" y="${y0 - (y0 - y1) * ks}" width="${bw + 16}" height="${hh}" fill="#E5484D" clip-path="url(#slc)" opacity=".95"/>
          <g clip-path="url(#slc)" opacity="${ks}">${Array.from({ length: 12 }, (_, j) => `<path d="M${x - 40 + j * 36},${y0}l50,${y1 - y0}" stroke="#fff" stroke-width="7" opacity=".55"/>`).join('')}</g>
          <rect x="${x - 8}" y="${y1}" width="${bw + 16}" height="${y0 - y1}" rx="14" fill="none" stroke="${INK}" stroke-width="6" stroke-dasharray="14 10" opacity="${ks}"/></g>`;
      }
    });
    return s;
  },
  // stamp: tilted slam. {text, sub, color, rot, w, at}
  stamp(o, tl) {
    const d0 = o.at ?? 0, k = P(tl, d0, .28), sc = k <= 0 ? 0 : lerp(2.6, 1, eOut(k)), rot = o.rot ?? -8, c = o.color ?? '#E5484D', w = o.w ?? 640;
    const hit = tl - d0 - .28, jig = hit > 0 && hit < .5 ? Math.sin(hit * 60) * 8 * (1 - hit * 2) : 0;
    if (k <= 0) return '';
    return `<g transform="translate(${jig} ${jig * .4}) rotate(${rot}) scale(${sc})" opacity="${clamp(k * 3)}">
      <rect x="${-w / 2}" y="-92" width="${w}" height="${o.sub ? 190 : 140}" rx="22" fill="#fff" fill-opacity=".92" stroke="${c}" stroke-width="12"/>
      <rect x="${-w / 2 + 14}" y="-78" width="${w - 28}" height="${o.sub ? 162 : 112}" rx="14" fill="none" stroke="${c}" stroke-width="3"/>
      <text y="${o.sub ? -22 : 20}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(o.text, o.size ?? 52, w - 70, "Epilogue", 800, 3)}" fill="${c}" letter-spacing="3">${o.text}</text>
      ${o.sub ? `<text y="52" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(o.sub, o.subsize ?? 84, w - 70)}" fill="${c}" style="font-variant-numeric:tabular-nums">${o.sub}</text>` : ''}</g>`;
  },
  // bubble: speech bubble. {text, side: l|r (tail corner), up: true flips it vertically so the tail hangs from the top, w, size, at}
  bubble(o, tl) {
    const k = eBack(P(tl, o.at ?? 0, .35)), w = o.w ?? 420, h = o.h ?? 120, sd = o.side === 'r' ? 1 : -1, r = 40;
    const x1 = sd * (w / 2 - 90), x2 = sd * (w / 2 - 170), tip = sd * (w / 2 - 10), hi = Math.max(x1, x2), lo = Math.min(x1, x2);
    const mid = (a, b) => a + (b - a) / 2;
    return `<g transform="scale(${k})"><path transform="scale(1 ${o.up ? -1 : 1})" d="M${-w / 2 + r},${-h / 2} H${w / 2 - r} a${r},${r} 0 0 1 ${r},${r} V${h / 2 - r} a${r},${r} 0 0 1 ${-r},${r} H${hi} L${tip},${h / 2 + 64} L${lo},${h / 2} H${-w / 2 + r} a${r},${r} 0 0 1 ${-r},${-r} V${-h / 2 + r} a${r},${r} 0 0 1 ${r},${-r}z" fill="#fff" stroke="#1D2233" stroke-width="6" stroke-linejoin="round"/>
      <text y="${fit(o.text, o.size ?? 54, w - 90) * .34}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(o.text, o.size ?? 54, w - 90)}" fill="#1D2233">${o.text}</text></g>`;
  },
  // tags: floating text pops that rise and fade. {text, n, every, color, size, spread}
  tags(o, tl) {
    const n = o.n ?? 6, every = o.every ?? .45; let s = '';
    for (let i = 0; i < n; i++) {
      const k = P(tl - i * every, 0, 1.2); if (k <= 0 || k >= 1) continue;
      const x = ((i * 97) % 5 - 2) * (o.spread ?? 55), y = -k * 220;
      s += `<text x="${x}" y="${y}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${o.size ?? 54}" fill="${o.color ?? '#E5484D'}" stroke="#fff" stroke-width="10" paint-order="stroke" opacity="${1 - P(k, .6, .4)}">${o.text ?? '−1,7 %'}</text>`;
    }
    return s;
  },
  // ficha: the fund page drawn natively; a ring zooms onto the TER line. {name, ter, ringAt, w}
  ficha(o, tl) {
    const W = o.w ?? 880, H = 560, k = eBack(P(tl, 0, .55)), INK = '#1D2233', ring = P(tl, o.ringAt ?? 1.1, .5);
    const zoom = 1 + .22 * eOut(P(tl, (o.ringAt ?? 1.1) + .2, 1.2));
    const pul = 1 + .035 * Math.sin(tl * 7);
    return `<g transform="scale(${k * zoom}) translate(0 ${-30 * (zoom - 1) * 6})">
      <rect x="${-W / 2}" y="${-H / 2}" width="${W}" height="${H}" rx="44" fill="#0F1115" stroke="${INK}" stroke-width="8" filter="url(#Psh)"/>
      <text x="${-W / 2 + 44}" y="${-H / 2 + 62}" font-family="Instrument Sans" font-weight="700" font-size="26" fill="#8A8F98" letter-spacing="3">FONDO DE INVERSIÓN</text>
      <text x="${-W / 2 + 44}" y="${-H / 2 + 124}" font-family="Epilogue" font-weight="800" font-size="58" fill="#F2F4F8">${o.name ?? 'Fondo Bolsa Global'}</text>
      <rect x="${-W / 2 + 44}" y="${-H / 2 + 160}" width="${W / 2 - 66}" height="130" rx="22" fill="#171A21" stroke="#262B35" stroke-width="2"/>
      <text x="${-W / 2 + 70}" y="${-H / 2 + 206}" font-family="Instrument Sans" font-weight="600" font-size="26" fill="#8A8F98">Valor liquidativo</text>
      <text x="${-W / 2 + 70}" y="${-H / 2 + 262}" font-family="Epilogue" font-weight="800" font-size="52" fill="#F2F4F8">18,42 €</text>
      <rect x="${22}" y="${-H / 2 + 160}" width="${W / 2 - 66}" height="130" rx="22" fill="#171A21" stroke="#262B35" stroke-width="2"/>
      <text x="${48}" y="${-H / 2 + 206}" font-family="Instrument Sans" font-weight="600" font-size="26" fill="#8A8F98">Rentabilidad 1 a</text>
      <text x="${48}" y="${-H / 2 + 262}" font-family="Epilogue" font-weight="800" font-size="52" fill="#2FD18B">+9,8 %</text>
      <text x="${-W / 2 + 44}" y="${-H / 2 + 336}" font-family="Instrument Sans" font-weight="700" font-size="26" fill="#8A8F98" letter-spacing="3">COSTE</text>
      <rect x="${-W / 2 + 44}" y="${-H / 2 + 358}" width="${W - 88}" height="140" rx="26" fill="#171A21" stroke="#E5484D" stroke-width="${3 + ring * 5}"/>
      <text x="${-W / 2 + 80}" y="${-H / 2 + 446}" font-family="Epilogue" font-weight="800" font-size="46" fill="#F2F4F8">Comisiones (TER)</text>
      <text x="${W / 2 - 80}" y="${-H / 2 + 450}" text-anchor="end" font-family="Epilogue" font-weight="800" font-size="${68 * pul}" fill="#E5484D">${o.ter ?? '1,70 %'}</text>
      <g opacity="${ring}"><rect x="${-W / 2 + 26}" y="${-H / 2 + 340}" width="${W - 52}" height="176" rx="34" fill="none" stroke="#FFC93C" stroke-width="10" stroke-dasharray="${(1 - ring) * 60 + 1} 0"/>
      <circle cx="${W / 2 - 60}" cy="${-H / 2 + 520}" r="${24 + Math.sin(tl * 8) * 3}" fill="#FFC93C" opacity=".85"/></g>
    </g>`;
  },
  // percent: pop-in badge. {text: '+8 %', color, r}
  percent(o, tl, B) {
    const r = o.r ?? 150, k = eBack(P(tl, .1, .6)), c = o.color ?? 'up', ring = (tl * .7) % 1;
    return `<circle r="${r * (1 + ring * .5)}" fill="none" stroke="${solid(c, B)}" stroke-width="5" opacity="${(1 - ring) * .6}"/>
    <circle r="${r * 1.1}" fill="${solid(c, B)}" opacity=".25" filter="url(#Pglow)"/>
    <g transform="scale(${k}) rotate(${(1 - k) * -20})"><circle r="${r}" fill="${col(c)}" stroke="#fff" stroke-opacity=".5" stroke-width="4"/>
    <ellipse cx="${-r * .3}" cy="${-r * .55}" rx="${r * .5}" ry="${r * .22}" fill="#fff" opacity=".22"/>
    <text y="${r * .22}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(o.text ?? '%', r * .66, r * 1.6)}" fill="#fff">${o.text ?? '%'}</text></g>`;
  },
  // cash: a stack of banknotes that builds up. {n, every, label}
  cash(o, tl) {
    const n = o.n ?? 7, every = o.every ?? .14, w = 330, h = 62, INK = '#1D2233';
    let s = `<ellipse cx="0" cy="40" rx="${w * .62}" ry="22" fill="#000" opacity=".2"/>`;
    for (let i = 0; i < n; i++) {
      const k = P(tl - i * every, 0, .4); if (k <= 0) continue;
      const y = -i * 30 - (1 - eOut(k)) * 360, rot = (i % 2 ? 1 : -1) * (2 + (i * 7) % 4);
      s += `<g transform="translate(${((i * 37) % 5 - 2) * 5} ${y}) rotate(${rot})" opacity="${clamp(k * 5)}">
      <rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="10" fill="#7FD3A0" stroke="${INK}" stroke-width="6"/>
      <rect x="${-w / 2 + 14}" y="${-h / 2 + 10}" width="${w - 28}" height="${h - 20}" rx="6" fill="none" stroke="#2F8F5B" stroke-width="3"/>
      <circle r="18" fill="#B9F0CE" stroke="#2F8F5B" stroke-width="4"/><text y="8" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="22" fill="#2F8F5B">€</text></g>`;
    }
    if (o.label) {
      const tk = eBack(P(tl, n * every + .1, .4));
      if (tk > 0) s += `<g transform="translate(0 ${110}) scale(${tk})"><rect x="-190" y="-52" width="380" height="104" rx="30" fill="#fff" stroke="${INK}" stroke-width="6"/><text y="${fit(o.label, 64, 330) * .34}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(o.label, 64, 330)}" fill="${INK}" style="font-variant-numeric:tabular-nums">${o.label}</text></g>`;
    }
    return s;
  },
  // counter: bank counter that slides up; draw it AFTER the clerk so it hides his legs. {w}
  counter(o, tl) {
    const w = o.w ?? 620, k = eOut(P(tl, 0, .5)), INK = '#1D2233';
    return `<g transform="translate(0 ${(1 - k) * 220})">
      <rect x="${-w / 2}" y="-40" width="${w}" height="36" rx="12" fill="#D9A065" stroke="${INK}" stroke-width="6"/>
      <rect x="${-w / 2 + 18}" y="-6" width="${w - 36}" height="220" rx="12" fill="#A56B33" stroke="${INK}" stroke-width="6"/>
      ${[0, 1, 2].map(i => `<rect x="${-w / 2 + 44 + i * (w - 88) / 3}" y="26" width="${(w - 88) / 3 - 20}" height="150" rx="10" fill="#B77B3F" stroke="#7A4A1F" stroke-width="4"/>`).join('')}
    </g>`;
  },
  // globe: spinning world. {r, label}
  globe(o, tl) {
    const r = o.r ?? 150, k = eBack(P(tl, 0, .6)), shift = (tl * 55) % (2 * r), INK = '#1D2233';
    const blobs = `<path d="M-90,-60 q40,-40 80,-10 q20,30 -10,50 q-50,20 -70,-40z M20,10 q40,-20 70,20 q10,40 -30,60 q-30,-20 -40,-80z M-60,60 q20,-20 40,0 q0,30 -30,30z" fill="#3FC47C"/>`;
    let s = `<g transform="scale(${k})"><clipPath id="gcl"><circle r="${r}"/></clipPath>
    <circle r="${r}" fill="#4C8DFF" stroke="${INK}" stroke-width="7"/>
    <g clip-path="url(#gcl)"><g transform="translate(${shift - r} 0)">${blobs}</g><g transform="translate(${shift - r - 2 * r} 0)">${blobs}</g>
      ${[0, 1, 2, 3].map(i => `<ellipse rx="${r * Math.abs(Math.cos((tl * .8 + i * Math.PI / 4)))}" ry="${r}" fill="none" stroke="#fff" stroke-width="3" opacity=".4"/>`).join('')}
      <path d="M${-r},0h${2 * r}M${-r},${-r * .5}h${2 * r}M${-r},${r * .5}h${2 * r}" stroke="#fff" stroke-width="3" opacity=".35"/>
      <ellipse cx="${-r * .35}" cy="${-r * .5}" rx="${r * .4}" ry="${r * .16}" fill="#fff" opacity=".35" transform="rotate(-30 ${-r * .35} ${-r * .5})"/></g>
    <circle r="${r}" fill="none" stroke="${INK}" stroke-width="7"/></g>`;
    if (o.label) s += `<g transform="translate(0 ${r + 80}) scale(${k})"><rect x="-230" y="-48" width="460" height="96" rx="28" fill="#fff" stroke="${INK}" stroke-width="6"/><text y="${fit(o.label, 48, 410) * .34}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(o.label, 48, 410)}" fill="${INK}">${o.label}</text></g>`;
    return s;
  },
  // split: vertical divider with a header pill per side. {left, right, h, colorL, colorR}
  split(o, tl) {
    const h = o.h ?? 900, k = eOut(P(tl, 0, .6)), INK = '#1D2233';
    const pill = (x, text, c, d) => { const pk = eBack(P(tl, d, .4)); return pk > 0 ? `<g transform="translate(${x} ${-h / 2 - 10}) scale(${pk})"><rect x="-200" y="-48" width="400" height="96" rx="48" fill="${c}" stroke="${INK}" stroke-width="6"/><text y="${fit(text, 48, 350) * .34}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(text, 48, 350)}" fill="#fff" letter-spacing="2">${text}</text></g>` : ''; };
    return `<path d="M0,${-h / 2 + 50}V${-h / 2 + 50 + (h - 50) * k}" stroke="${INK}" stroke-width="8" stroke-dasharray="22 16" stroke-linecap="round" opacity=".7"/>${pill(-250, o.left ?? 'BANCO', o.colorL ?? '#8A8F98', .2)}${pill(250, o.right ?? 'INDEXADO', o.colorR ?? '#2AC77E', .35)}`;
  },
  // cart: shopping cart with groceries dropping in. {items}
  cart(o, tl) {
    const INK = '#1D2233', k = eOut(P(tl, 0, .5));
    const item = (i) => {
      const t0 = .3 + i * .22, ik = eBack(P(tl, t0, .4)); if (ik <= 0) return '';
      const x = [-90, 0, 90][i % 3], y = -110 - (1 - eOut(P(tl, t0, .4))) * 220;
      const g = [
        `<circle r="40" fill="#E5484D" stroke="${INK}" stroke-width="6"/><path d="M0,-40q6,-24 22,-26" stroke="#2F8F5B" stroke-width="8" fill="none" stroke-linecap="round"/>`,
        `<rect x="-34" y="-58" width="68" height="100" rx="10" fill="#fff" stroke="${INK}" stroke-width="6"/><rect x="-34" y="-58" width="68" height="34" rx="10" fill="#4C8DFF" stroke="${INK}" stroke-width="6"/>`,
        `<ellipse rx="52" ry="34" fill="#E8B96A" stroke="${INK}" stroke-width="6"/><path d="M-24,-14q12,-14 24,0M0,-14q12,-14 24,0" stroke="#B9801A" stroke-width="5" fill="none" stroke-linecap="round"/>`,
      ][i % 3];
      return `<g transform="translate(${x} ${y}) scale(${ik})">${g}</g>`;
    };
    return `<g transform="scale(${k})"><ellipse cx="0" cy="150" rx="200" ry="20" fill="#000" opacity=".2"/>
      ${[0, 1, 2].map(item).join('')}
      <path d="M-210,-170 H-150 L-110,70 H130 L180,-90 H-130" fill="#fff" fill-opacity=".85" stroke="${INK}" stroke-width="8" stroke-linejoin="round" stroke-linecap="round"/>
      <path d="M-110,70 L-96,118 H110" fill="none" stroke="${INK}" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="-70" cy="140" r="22" fill="#8A97B5" stroke="${INK}" stroke-width="6"/><circle cx="90" cy="140" r="22" fill="#8A97B5" stroke="${INK}" stroke-width="6"/></g>`;
  },
  // pricetag: swinging tag whose price counts up. {from, to, unit, delay, dur, color}
  pricetag(o, tl) {
    const k = eBack(P(tl, 0, .5)), d0 = o.delay ?? .6, v = lerp(o.from ?? 100, o.to ?? 128, eIO(P(tl, d0, o.dur ?? 1.4))), swing = Math.sin(tl * 3.4) * 5 * Math.exp(-tl * .25);
    const c = P(tl, d0, o.dur ?? 1.4) > 0 ? (o.color ?? '#E5484D') : '#F2B33D', txt = Math.round(v) + (o.unit ?? ' €'), INK = '#1D2233';
    return `<g transform="scale(${k}) rotate(${swing})"><path d="M0,-250V-150" stroke="${INK}" stroke-width="6"/>
      <path d="M-170,-150 H120 L190,0 L120,150 H-170 Q-200,150 -200,120 V-120 Q-200,-150 -170,-150Z" fill="${c}" stroke="${INK}" stroke-width="7" stroke-linejoin="round"/>
      <circle cx="-150" cy="0" r="18" fill="#fff" stroke="${INK}" stroke-width="5"/>
      <text x="-10" y="${fit(txt, 110, 240) * .34}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(txt, 110, 240)}" fill="#fff" style="font-variant-numeric:tabular-nums">${txt}</text></g>`;
  },
  // shrinkcoin: a coin that loses size while its value ticks down; the dashed ghost keeps the original size. {from, to, delay, dur, ghost}
  shrinkcoin(o, tl) {
    const r = 170, d0 = o.delay ?? .8, dur = o.dur ?? 1.6, kk = eIO(P(tl, d0, dur)), v = lerp(o.from ?? 20000, o.to ?? 15618, kk), sc = lerp(1, o.end ?? .78, kk), pop = eBack(P(tl, 0, .5));
    const fmt = x => Math.round(x).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.') + ' €', INK = '#1D2233', txt = fmt(v);
    return `<g transform="scale(${pop})"><circle r="${r * 1.04}" fill="none" stroke="${INK}" stroke-width="6" stroke-dasharray="18 14" opacity="${.55 * kk}"/>
      ${o.ghost ? `<text y="${-r * 1.04 - 24}" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="${fit(o.ghost, 38, 420, 'Instrument Sans', 700)}" fill="${floatInk()}" opacity="${kk}">${o.ghost}</text>` : ''}
      <g transform="scale(${sc})">${coinFace(r, 1, { label: '€' })}</g>
      <text y="${r + 120}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(fmt(o.from ?? 20000), 96, 640)}" fill="${floatInk()}" style="font-variant-numeric:tabular-nums">${txt}</text></g>`;
  },
  // compare: the product's "same money" view. Two lines from the book's first day, deposits marked on the same dates.
  // {left, right, caption, deposits, t_dep (ticks start), t_left, t_right (line starts), t_same (index dots + caption), w, h}
  compare(o, tl) {
    const W = o.w ?? 920, H = o.h ?? 700, INK = '#1D2233', C1 = '#7CC6FF', C2 = '#FFD84D';
    const px0 = -W / 2 + 70, px1 = W / 2 - 70, py0 = H / 2 - 210, py1 = -H / 2 + 170, N = 40, dep = o.deposits ?? 9;
    const tD = o.t_dep ?? .3, tL = o.t_left ?? .6, tR = o.t_right ?? 2.6, tS = o.t_same ?? 4.2;
    const A = u => .72 * u + .1 * Math.sin(u * Math.PI * 1.7) + .012 * Math.sin(u * 31);        // tu cartera
    const Bf = u => .8 * Math.pow(u, 1.05) + .008 * Math.sin(u * 23);   // índice
    const X = u => px0 + (px1 - px0) * u, Y = v => py0 + (py1 - py0) * (v / 1.12);
    const path = (f, k) => { let d = ''; const n = Math.max(1, Math.floor(N * k)); for (let i = 0; i <= n; i++) { const u = Math.min(i / N, k); d += (i ? 'L' : 'M') + X(u).toFixed(1) + ',' + Y(f(u)).toFixed(1); } return d; };
    const kA = eIO(P(tl, tL, 1.9)), kB = eIO(P(tl, tR, 1.5)), on = (t, d = .3) => eBack(P(tl, t, d));
    let g = `<rect x="${-W / 2}" y="${-H / 2}" width="${W}" height="${H}" rx="48" fill="#120F26" opacity=".94" stroke="#fff" stroke-opacity=".18" stroke-width="3"/>`;
    // legend
    g += `<g transform="translate(${-W / 2 + 56} ${-H / 2 + 62})" opacity="${on(.1)}"><circle r="14" fill="${C1}"/><text x="30" y="12" font-family="Epilogue" font-weight="800" font-size="40" fill="#fff">${o.left ?? 'Tu cartera'}</text></g>`;
    g += `<g transform="translate(${W / 2 - 56} ${-H / 2 + 62})" opacity="${on(tR - .2)}"><circle cx="${-(String(o.right ?? 'Índice').length * 23 + 28)}" r="14" fill="${C2}"/><text x="0" y="12" text-anchor="end" font-family="Epilogue" font-weight="800" font-size="40" fill="#fff">${o.right ?? 'Índice'}</text></g>`;
    // baseline + first day flag
    g += `<path d="M${px0 - 20},${py0} H${px1 + 20}" stroke="#fff" stroke-opacity=".35" stroke-width="4" stroke-linecap="round"/>`;
    [.25, .5, .75, 1].forEach(v => { g += `<path d="M${px0 - 20},${Y(v)} H${px1 + 20}" stroke="#fff" stroke-opacity=".07" stroke-width="3"/>`; });
    g += `<g opacity="${on(.15)}"><path d="M${px0},${py0 + 8} V${py1 - 20}" stroke="#fff" stroke-opacity=".5" stroke-width="3" stroke-dasharray="8 8"/><text x="${px0 - 30}" y="${py0 + 62}" text-anchor="start" font-family="Epilogue" font-weight="800" font-size="36" fill="#fff">Tu primer día</text><text x="${px1 + 30}" y="${py0 + 62}" text-anchor="end" font-family="Epilogue" font-weight="800" font-size="34" fill="#fff">Hoy</text></g>`;
    // deposits: same dates on both lines
    for (let i = 0; i < dep; i++) {
      const u = (i + .5) / dep, t0 = tD + i * .16, k = on(t0, .35), both = on(tS + i * .06, .3);
      g += `<g transform="translate(${X(u)} 0)" opacity="${clamp(k * 3)}"><path d="M0,${py0} V${Y(Math.min(A(u), Bf(u))) + 6}" stroke="#fff" stroke-opacity="${.2 + .35 * P(tl, tS, .4)}" stroke-width="3" stroke-dasharray="6 7"/>
        <g transform="translate(0 ${py0 + 2}) scale(${Math.max(.01, k)})"><circle r="19" fill="#FFD84D" stroke="${INK}" stroke-width="4"/><text y="8" text-anchor="middle" font-family="Epilogue" font-weight="900" font-size="22" fill="${INK}">€</text></g></g>`;
      if (both > 0.01) { g += `<circle cx="${X(u)}" cy="${Y(Bf(u))}" r="${12 * both}" fill="${C2}" stroke="${INK}" stroke-width="4" opacity="${kB > u ? 1 : 0}"/>`; }
    }
    // gap between the two lines, once both are drawn
    if (kB >= 1) { const m = 40; let d = ''; for (let i = 0; i <= m; i++) d += (i ? 'L' : 'M') + X(i / m).toFixed(1) + ',' + Y(Bf(i / m)).toFixed(1); for (let i = m; i >= 0; i--) d += 'L' + X(i / m).toFixed(1) + ',' + Y(A(i / m)).toFixed(1); g += `<path d="${d}Z" fill="${C2}" opacity="${.22 * on(tR + 1.5, .5)}"/>`; }
    // lines
    g += `<path d="${path(Bf, kB)}" fill="none" stroke="${INK}" stroke-width="22" stroke-linecap="round" stroke-linejoin="round" opacity="${kB > 0 ? 1 : 0}"/><path d="${path(Bf, kB)}" fill="none" stroke="${C2}" stroke-width="12" stroke-linecap="round" stroke-linejoin="round" opacity="${kB > 0 ? 1 : 0}"/>`;
    g += `<path d="${path(A, kA)}" fill="none" stroke="${INK}" stroke-width="22" stroke-linecap="round" stroke-linejoin="round" opacity="${kA > 0 ? 1 : 0}"/><path d="${path(A, kA)}" fill="none" stroke="${C1}" stroke-width="12" stroke-linecap="round" stroke-linejoin="round" opacity="${kA > 0 ? 1 : 0}"/>`;
    if (kA > 0 && kA < 1) g += `<circle cx="${X(kA)}" cy="${Y(A(kA))}" r="20" fill="#fff" stroke="${C1}" stroke-width="8"/>`;
    if (kB > 0 && kB < 1) g += `<circle cx="${X(kB)}" cy="${Y(Bf(kB))}" r="20" fill="#fff" stroke="${C2}" stroke-width="8"/>`;
    // caption pill
    const cap = o.caption ?? 'Mismo dinero · mismas fechas', k5 = on(tS, .4);
    g += `<g transform="translate(0 ${H / 2 - 62}) scale(${Math.max(.01, k5)})"><rect x="-340" y="-40" width="680" height="80" rx="40" fill="#2AC77E" stroke="${INK}" stroke-width="6"/><text y="14" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(cap, 44, 620)}" fill="#fff">✓ ${cap}</text></g>`;
    return `<g>${g}</g>`;
  },
  // monster: the enemy "inflación", faces left. {hp 0-1 (size), pose: idle|roar|dizzy, hits: [shot seconds], from: right|none, label}
  monster(o, tl) {
    const hp = o.hp ?? 1, pose = o.pose ?? 'idle', INK = '#1D2233', st = tl + (o.at ?? .15);
    const enter = o.from === 'none' ? 1 : eSpring(P(tl, 0, .8)), dx = (1 - enter) * 520;
    let rx = 0, flash = 0, sq = 1, spin = false, gulp = 0, gulpT = -1, atk = 0, warn = 0;
    // attacks: [shot s] — winds up with a "!", lunges at the hero, retreats
    for (const a of o.attacks ?? []) { const lt = st - a; if (lt > 0 && lt < .85) { atk = lt > .2 && lt < .55 ? 1 : 0; if (lt < .28) { warn = lt; rx += 55 * eOut(P(lt, 0, .25)); sq *= 1 + .06 * Math.sin(lt * 40); } else if (lt < .38) rx += lerp(55, -230, eOut(P(lt, .28, .1))); else if (lt < .55) rx += -230; else rx += lerp(-230, 0, eIO(P(lt, .55, .3))); } }
    for (const g of o.gulps ?? []) { const lt = st - g; if (lt > 0 && lt < .9) { sq *= 1 + .12 * Math.exp(-lt * 9) * Math.cos(lt * 26); gulp = 1; gulpT = lt; } }
    if (o.deflate != null) { const lt = st - o.deflate; if (lt > 0) sq *= 1 - .07 * eOut(P(lt, 0, .5)) + .04 * Math.sin(lt * 30) * Math.exp(-lt * 6); }
    for (const h of o.hits ?? []) { if (o.spiral && st - h > 0 && st - h < .9) spin = true; const lt = st - h; if (lt > 0 && lt < 1) { rx += 90 * Math.exp(-lt * 5.5) * Math.min(1, lt * 20); flash = Math.max(flash, 1 - lt / .22); sq *= 1 - .16 * Math.exp(-lt * 8) * Math.cos(lt * 24); } }
    const R = 150, sz = lerp(.78, 1.12, clamp(hp)) * (o.puff ?? 1) * (o.deflate != null && st - o.deflate > 0 ? 1 - .06 * eOut(P(st - o.deflate, 0, .5)) : 1), bob = Math.sin(tl * 3.4) * 7, roar = pose === 'roar' || atk ? 1 : 0, shake = roar ? Math.sin(tl * 46) * 4 : 0;
    const spikes = Array.from({ length: 9 }, (_, i) => { const a = (-165 + i * 18.75) * Math.PI / 180, a1 = a - .13, a2 = a + .13; return `<path d="M${Math.cos(a1) * R * .95},${Math.sin(a1) * R * .95} L${Math.cos(a) * (R + 62 + (i % 2) * 22)},${Math.sin(a) * (R + 62 + (i % 2) * 22)} L${Math.cos(a2) * R * .95},${Math.sin(a2) * R * .95}Z" fill="#B3262E" stroke="${INK}" stroke-width="5" stroke-linejoin="round"/>`; }).join('');
    const eye = (cx, px) => pose === 'dizzy' || spin
      ? `<circle cx="${cx}" cy="-34" r="32" fill="#fff" stroke="${INK}" stroke-width="5"/><path d="M${cx - 18},-34 a18,18 0 1 1 18,18 a9,9 0 1 1 -9,-9" fill="none" stroke="${INK}" stroke-width="5" stroke-linecap="round" transform="rotate(${tl * 300} ${cx} -34)"/>`
      : `<ellipse cx="${cx}" cy="-34" rx="30" ry="${roar ? 40 : 34}" fill="#fff" stroke="${INK}" stroke-width="5"/><circle cx="${cx + px}" cy="-30" r="${roar ? 10 : 14}" fill="${INK}"/>`;
    const mw = roar ? 1.25 : 1, mouth = pose === 'dizzy'
      ? `<path d="M-60,58 q15,-22 30,0 q15,22 30,0 q15,-22 30,0 q15,22 30,0" fill="none" stroke="${INK}" stroke-width="9" stroke-linecap="round"/>`
      : `<path d="M${-90 * mw},40 Q0,${roar ? 170 : 120} ${90 * mw},40 Q0,${roar ? 70 : 62} ${-90 * mw},40Z" fill="#4A0F18" stroke="${INK}" stroke-width="6" stroke-linejoin="round"/>` + [-60, -30, 0, 30, 60].map(x => `<path d="M${x * mw - 11},${46 - Math.abs(x) * .06} l11,24 l11,-24z" fill="#fff" stroke="${INK}" stroke-width="3" stroke-linejoin="round"/>`).join('');
    const brows = pose === 'dizzy' ? '' : `<path d="M-100,-96 L-18,-66" stroke="${INK}" stroke-width="15" stroke-linecap="round"/><path d="M100,-96 L18,-66" stroke="${INK}" stroke-width="15" stroke-linecap="round"/>`;
    const stars = pose === 'dizzy' ? [0, 1, 2].map(i => { const a = tl * 4 + i * 2.094; return `<path transform="translate(${Math.cos(a) * 120} ${-R - 70 + Math.sin(a) * 26}) rotate(${tl * 120})" d="M0,-26 L8,-8 L26,-6 L12,6 L16,24 L0,14 L-16,24 L-12,6 L-26,-6 L-8,-8Z" fill="#FFD84D" stroke="${INK}" stroke-width="4" stroke-linejoin="round"/>`; }).join('') : '';
    const labelW = 330, lab = o.label === false ? '' : `<g transform="translate(0 ${R + 70})"><rect x="${-labelW / 2}" y="-34" width="${labelW}" height="68" rx="16" fill="#E5484D" stroke="${INK}" stroke-width="6"/><text y="14" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="40" fill="#fff" letter-spacing="3">${o.label ?? 'INFLACIÓN'}</text></g>`;
    return `<g transform="translate(${dx + rx + shake} ${bob}) scale(${sz * (1 + (1 - sq) * -1)} ${sz * sq})">
      <ellipse cx="0" cy="${R + 22}" rx="190" ry="22" fill="#000" opacity=".22"/>
      ${spikes}
      <ellipse cx="-72" cy="${R - 4}" rx="52" ry="26" fill="#6E1620" stroke="${INK}" stroke-width="5"/><ellipse cx="72" cy="${R - 4}" rx="52" ry="26" fill="#6E1620" stroke="${INK}" stroke-width="5"/>
      <circle r="${R}" fill="#E5484D" stroke="${INK}" stroke-width="6"/>
      <ellipse cx="0" cy="62" rx="104" ry="70" fill="#FF8A7A" opacity=".45"/>
      <ellipse cx="-62" cy="-96" rx="58" ry="26" fill="#fff" opacity=".22" transform="rotate(-24 -62 -96)"/>
      <text x="92" y="${R - 40}" font-family="Epilogue" font-weight="800" font-size="62" fill="#6E1620" opacity=".75" transform="rotate(-14 92 ${R - 40})">%</text>
      <path d="M-${R - 6},34 Q-${R + 78},${roar ? -40 : 10} -${R + 40},${roar ? -70 : -22}" stroke="#B3262E" stroke-width="40" stroke-linecap="round" fill="none"/><circle cx="-${R + 40}" cy="${roar ? -70 : -22}" r="30" fill="#B3262E" stroke="${INK}" stroke-width="5"/>
      <path d="M${R - 6},34 Q${R + 70},${roar ? -30 : 40} ${R + 30},${roar ? -60 : 60}" stroke="#B3262E" stroke-width="40" stroke-linecap="round" fill="none"/><circle cx="${R + 30}" cy="${roar ? -60 : 60}" r="30" fill="#B3262E" stroke="${INK}" stroke-width="5"/>
      ${eye(-52, -7)}${eye(52, -7)}${brows}${mouth}
      <circle r="${R}" fill="#fff" opacity="${flash * .85}"/>
      ${stars}${lab}</g>${warn > 0 ? `<g transform="translate(${dx + rx} ${-250 + bob})"><text text-anchor="middle" font-family="Epilogue" font-weight="900" font-size="150" fill="#FFD84D" stroke="${INK}" stroke-width="16" paint-order="stroke" transform="rotate(${Math.sin(warn * 60) * 6})">!</text></g>` : ''}${gulp ? `<g transform="translate(${dx + 40} ${-230 - gulpT * 90}) rotate(${-8})" opacity="${1 - P(gulpT, .4, .5)}"><text text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${64 * (o.puff ?? 1)}" fill="#FFD84D" stroke="${INK}" stroke-width="10" paint-order="stroke">¡GLUP!</text></g>` : ''}${o.deflate != null && st - o.deflate > 0 && st - o.deflate < 1.3 ? `<g transform="translate(${dx + 60} ${-250 - (st - o.deflate) * 50})" opacity="${1 - P(st - o.deflate, .8, .5)}"><text text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="70" fill="#fff" stroke="${INK}" stroke-width="10" paint-order="stroke">¡PFFFF!</text></g>` : ''}`;
  },
  // hpbar: fight health bar that drains. {name, side: l|r, from, to (0-1), delay, dur, w, color}
  hpbar(o, tl) {
    const w = o.w ?? 450, h = 46, INK = '#1D2233', k = eOut(P(tl + (o.at ?? .15) + 1, 0, .4)), d0 = o.delay ?? 0, dur = o.dur ?? .35;
    const v = lerp(o.from ?? 1, o.to ?? o.from ?? 1, eOut(P(tl + (o.at ?? .15), d0, dur))), gv = lerp(o.from ?? 1, o.to ?? o.from ?? 1, eIO(P(tl + (o.at ?? .15), d0 + .3, .5)));
    const r = o.side === 'r', c = o.color ?? '#2AC77E', x0 = -w / 2, hit = (o.from ?? 1) !== (o.to ?? o.from ?? 1) && P(tl + (o.at ?? .15), d0, dur) > 0 && P(tl + (o.at ?? .15), d0, dur + .3) < 1;
    const bar = (val, fill) => r ? `<rect x="${x0 + w * (1 - val)}" y="0" width="${w * val}" height="${h}" rx="12" fill="${fill}"/>` : `<rect x="${x0}" y="0" width="${w * val}" height="${h}" rx="12" fill="${fill}"/>`;
    return `<g transform="translate(0 ${(1 - eOut(k)) * -50})"><text x="${r ? w / 2 : x0}" y="-14" text-anchor="${r ? 'end' : 'start'}" font-family="Epilogue" font-weight="800" font-size="38" fill="#fff" stroke="#18161C" stroke-width="9" paint-order="stroke" letter-spacing="2">${o.name ?? ''}</text>
      <rect x="${x0 - 6}" y="-6" width="${w + 12}" height="${h + 12}" rx="18" fill="#18161C"/>
      <rect x="${x0}" y="0" width="${w}" height="${h}" rx="12" fill="#3A3744"/>
      ${bar(gv, '#fff')}${bar(v, hit ? '#FFD84D' : c)}
      <rect x="${x0 + 10}" y="6" width="${w - 20}" height="9" rx="4" fill="#fff" opacity=".3"/></g>`;
  },
  // impact: anime hit burst with speed lines and a shouted word. {text, color, r, rot, size, lines}
  impact(o, tl) {
    const INK = '#18161C', k = P(tl, 0, .22), sc = k <= 0 ? 0 : lerp(.25, 1, eBack(k)), rot = o.rot ?? -8, c = o.color ?? '#FFD84D', R = o.r ?? 250, n = 13;
    const spikes = Array.from({ length: n * 2 }, (_, i) => { const a = i / (n * 2) * Math.PI * 2, rr = i % 2 ? R * .64 : R * (1 + .1 * Math.sin(i * 7.3)); return `${Math.cos(a) * rr},${Math.sin(a) * rr}`; }).join(' ');
    const f = Math.floor(tl * 16), lines = o.lines === false ? '' : Array.from({ length: 26 }, (_, i) => { const a = (i + ((f + i) % 3) * .13) / 26 * Math.PI * 2, a2 = a + .035 + ((i * 5 + f) % 4) * .012, r1 = R * 1.15, r2 = R * (2.6 + ((i * 3 + f) % 5) * .2); return `<path d="M${Math.cos(a) * r1},${Math.sin(a) * r1} L${Math.cos(a) * r2},${Math.sin(a) * r2} L${Math.cos(a2) * r2},${Math.sin(a2) * r2}Z" fill="#fff" opacity=".55"/>`; }).join('');
    const size = fit(o.text, o.size ?? 120, R * 1.7);
    return `<g>${lines}<g transform="rotate(${rot}) scale(${sc})"><polygon points="${spikes}" fill="${c}" stroke="${INK}" stroke-width="9" stroke-linejoin="round"/>
      <text y="${size * .34}" text-anchor="middle" font-family="Epilogue" font-weight="900" font-style="italic" font-size="${size}" fill="#fff" stroke="${INK}" stroke-width="16" paint-order="stroke" stroke-linejoin="round">${o.text ?? '¡PAF!'}</text></g></g>`;
  },
};

function glassBox(b, B, t) {
  const { x, y, w, h } = b, r = 54;
  // clean: the props inside draw light ink, so the box is a solid dark card (not dark glass washed grey by the paper)
  if (B.clean) return `<g transform="translate(${x} ${y})"><filter id="Pshc" x="-20%" y="-20%" width="140%" height="150%"><feDropShadow dx="0" dy="18" stdDeviation="22" flood-color="#18161C" flood-opacity=".18"/></filter>
  <rect width="${w}" height="${h}" rx="${r}" fill="#1F1D2B" filter="url(#Pshc)"/><path d="M${r},5H${w - r}" stroke="#fff" stroke-opacity=".18" stroke-width="2" stroke-linecap="round"/></g>`;
  return `<g transform="translate(${x} ${y})"><rect width="${w}" height="${h}" rx="${r}" fill="#0d0b17" opacity=".55" filter="url(#Psh)"/>
  <rect width="${w}" height="${h}" rx="${r}" fill="url(#Pglass)" stroke="url(#Pedge)" stroke-width="4"/>
  <path d="M${r},6H${w - r}" stroke="#fff" stroke-opacity=".5" stroke-width="3" stroke-linecap="round"/>
  <path d="M${w * .08},${h}L${w * .34},0H${w * .46}L${w * .2},${h}Z" fill="#fff" opacity=".045"/>
  <ellipse cx="${w / 2}" cy="${h - 6}" rx="${w * .42}" ry="26" fill="${B.accent}" opacity="${.16 + .05 * Math.sin(t * 2)}" filter="url(#Pglow)"/></g>`;
}

// ───────── clean-style props (style: clean): flat, adult proportions, no outlines ─────────
const CI = { ink: '#18161C', mut: '#6B6980', line: '#DADCE8', card: '#FFFFFF', bg: '#F3F4F9', acc: '#7F3FE8', up: '#1F9D63', dn: '#D6453D', navy: '#2D3A6A' };

Object.assign(props, {
  // person: flat adult figure. origin = chest. {pose: calm|oath|phone|stiff|sleep|shock|shrug|think|point|cheer|facepalm, shirt, hair, skin, who: man|woman, from, flip, look: l|r}
  person(o, tl) {
    const pose = o.pose ?? 'calm', who = o.who ?? 'man', shirt = o.shirt ?? '#4A5BA8', skin = o.skin ?? '#EFC4A1', hair = o.hair ?? (who === 'woman' ? '#6B3A22' : '#2A2230'), trou = o.trou ?? '#2B2F4A';
    const enter = o.from === 'none' || o.from === undefined ? 1 : eOut(P(tl, 0, .6)), dx = (o.from === 'right' ? 1 : -1) * (1 - enter) * 420 * (o.from && o.from !== 'none' ? 1 : 0);
    const breathe = Math.sin(tl * 2.2) * 3, sc = o.flip ? -1 : 1, w = Math.sin(tl * 6);
    const OL = o.outline ? ' stroke="#2A2230" stroke-width="5" stroke-linejoin="round"' : '';
    const sw = 40, arm = (sx, x1, y1, bend = 0) => { const d = `M${sx * 64},-70 Q${sx * 64 + (x1 - sx * 64) * .5 + bend},${(-70 + y1) / 2 + 22} ${x1},${y1}`; return (o.outline ? `<path d="${d}" stroke="#2A2230" stroke-width="${sw + 10}" stroke-linecap="round" fill="none"/>` : '') + `<path d="${d}" stroke="${shirt}" stroke-width="${sw}" stroke-linecap="round" fill="none"/><circle cx="${x1}" cy="${y1}" r="21" fill="${skin}"${OL}/>`; };
    const eyeY = -168, lk = o.look === 'l' ? -5 : o.look === 'r' ? 5 : 0;
    let arms, mouth, eyes, brows = '', extra = '', tilt = 0, headDy = 0;
    const dots = (dy = 0, r = 7) => `<circle cx="${-24 + lk}" cy="${eyeY + dy}" r="${r}" fill="${CI.ink}"/><circle cx="${24 + lk}" cy="${eyeY + dy}" r="${r}" fill="${CI.ink}"/>`;
    const arcs = (dy = 0) => `<path d="M-36,${eyeY + dy}q12,12 24,0M12,${eyeY + dy}q12,12 24,0" stroke="${CI.ink}" stroke-width="5" fill="none" stroke-linecap="round"/>`;
    const brow = (l, r) => `<path d="M-38,${eyeY - 22 + l}h28M10,${eyeY - 22 + r}h28" stroke="${hair}" stroke-width="6" stroke-linecap="round"/>`;
    const smile = (w2 = 26, d = 14) => `<path d="M${-w2},-118 Q0,${-118 + d} ${w2},-118" stroke="#8A3B3B" stroke-width="5" fill="none" stroke-linecap="round"/>`;
    eyes = dots(); mouth = smile(); arms = arm(-1, -82, 120) + arm(1, 82, 120);
    switch (pose) {
      case 'oath': { const up = eOut(P(tl, .1, .35)); arms = arm(-1, lerp(-82, -22, up), lerp(120, -20, up), 10) + arm(1, lerp(82, 112, up), lerp(120, -190, up), 28) + `<path d="M${lerp(82, 112, up) - 15},${lerp(120, -190, up) - 14}v-22M${lerp(82, 112, up) - 5},${lerp(120, -190, up) - 18}v-26M${lerp(82, 112, up) + 6},${lerp(120, -190, up) - 16}v-24M${lerp(82, 112, up) + 16},${lerp(120, -190, up) - 10}v-18" stroke="${skin}" stroke-width="9" stroke-linecap="round"/>`; brows = brow(-3, -3); mouth = smile(24, 10); break; }
      case 'phone': { arms = arm(-1, -82, 120) + arm(1, 48, -62, -10); extra = `<rect x="22" y="-106" width="54" height="88" rx="9" fill="${CI.ink}" transform="rotate(-8 49 -62)"/><rect x="27" y="-101" width="44" height="76" rx="5" fill="${Math.sin(tl * 9) > 0 ? '#CFEFDD' : '#F6D5D2'}" transform="rotate(-8 49 -62)"/>`; eyes = dots(8, 7); brows = brow(-2, -2); mouth = `<path d="M-18,-116h36" stroke="#8A3B3B" stroke-width="5" stroke-linecap="round"/>`; headDy = 4; tilt = 4; break; }
      case 'stiff': { eyes = dots(0, 8); mouth = `<rect x="-34" y="-132" width="68" height="26" rx="8" fill="#fff" stroke="#8A3B3B" stroke-width="4"/><path d="M-34,-119h68M-17,-132v26M0,-132v26M17,-132v26" stroke="#8A3B3B" stroke-width="2.5"/>`; arms = arm(-1, -78, 130) + arm(1, 78, 130); brows = brow(-6, -6); extra = `<path d="M70,-215q8,18 0,28q-8,-10 0,-28z" fill="#7CC6FF" opacity="${.5 + .5 * Math.sin(tl * 3)}"/>`; break; }
      case 'sleep': { eyes = arcs(2); mouth = `<ellipse cx="0" cy="-116" rx="10" ry="${6 + 4 * Math.sin(tl * 2)}" fill="#8A3B3B"/>`; arms = arm(-1, -70, 130) + arm(1, 70, 130); tilt = 10; extra = [0, 1, 2].map(i => { const k = (tl * .45 + i / 3) % 1; return `<text x="${70 + k * 60}" y="${-250 - k * 130}" font-family="Epilogue" font-weight="800" font-size="${34 + i * 10}" fill="${CI.mut}" opacity="${1 - k}">Z</text>`; }).join(''); break; }
      case 'shock': { eyes = `<circle cx="-24" cy="${eyeY}" r="12" fill="#fff" stroke="${CI.ink}" stroke-width="4"/><circle cx="24" cy="${eyeY}" r="12" fill="#fff" stroke="${CI.ink}" stroke-width="4"/><circle cx="-24" cy="${eyeY}" r="4" fill="${CI.ink}"/><circle cx="24" cy="${eyeY}" r="4" fill="${CI.ink}"/>`; mouth = `<ellipse cx="0" cy="-114" rx="13" ry="18" fill="#8A3B3B"/>`; arms = arm(-1, -112, -150, -30) + arm(1, 112, -150, 30); brows = brow(-10, -10); break; }
      case 'shrug': arms = arm(-1, -150, 30 + w * 3, -50) + arm(1, 150, 30 - w * 3, 50); brows = brow(-5, 3); mouth = `<path d="M-20,-114h40" stroke="#8A3B3B" stroke-width="5" stroke-linecap="round"/>`; break;
      case 'think': arms = arm(-1, -82, 120) + arm(1, 20, -112, 30); brows = brow(-6, 2); mouth = `<path d="M-14,-116h30" stroke="#8A3B3B" stroke-width="5" stroke-linecap="round"/>`; eyes = dots(0, 7); extra = `<g opacity=".9"><circle cx="86" cy="-250" r="7" fill="${CI.line}"/><circle cx="108" cy="-280" r="11" fill="${CI.line}"/></g>`; break;
      case 'point': arms = arm(-1, -82, 120) + arm(1, 200 + Math.sin(tl * 5) * 4, -80, 20); break;
      case 'cheer': arms = arm(-1, -120, -210 + w * 8, -30) + arm(1, 120, -210 - w * 8, 30); mouth = `<path d="M-30,-122 Q0,-86 30,-122Z" fill="#8A3B3B"/>`; eyes = arcs(-2); break;
      case 'facepalm': arms = arm(-1, -82, 120) + arm(1, 30, -150, 30); eyes = arcs(2); mouth = `<path d="M-18,-112 Q0,-122 18,-112" stroke="#8A3B3B" stroke-width="5" fill="none" stroke-linecap="round"/>`; break;
      default: break;
    }
    const hairPath = who === 'woman'
      ? `<path d="M-62,-170 Q-70,-250 0,-252 Q70,-250 62,-170 Q60,-110 78,-70 Q40,-86 40,-176 Q0,-210 -40,-176 Q-40,-86 -78,-70 Q-60,-110 -62,-170Z" fill="${hair}"${OL}/>`
      : `<path d="M-62,-172 Q-68,-246 0,-248 Q68,-246 62,-172 Q40,-212 0,-208 Q-40,-212 -62,-172Z" fill="${hair}"${OL}/>`;
    return `<g transform="translate(${dx} 0) scale(${sc} 1)"><ellipse cx="0" cy="${o.seat ? 346 : 330}" rx="130" ry="14" fill="#18161C" opacity="${o.seat ? .16 : .08}"/>
      <g transform="translate(0 ${breathe})">
        ${o.seat ? '' : `<rect x="-62" y="140" width="52" height="176" rx="18" fill="${trou}"${OL}/><rect x="10" y="140" width="52" height="176" rx="18" fill="${trou}"${OL}/>
        <rect x="-78" y="300" width="72" height="24" rx="12" fill="${CI.ink}"/><rect x="6" y="300" width="72" height="24" rx="12" fill="${CI.ink}"/>`}
        <rect x="-84" y="-92" width="168" height="250" rx="46" fill="${shirt}"${OL}/>
        <path d="M-26,-92 L0,-50 L26,-92Z" fill="#fff"/>
        ${o.seat ? `<rect x="-58" y="214" width="44" height="118" rx="16" fill="${trou}"${OL}/><rect x="14" y="214" width="44" height="118" rx="16" fill="${trou}"${OL}/>
        <rect x="-72" y="120" width="64" height="108" rx="30" fill="${trou}"${OL}/><rect x="8" y="120" width="64" height="108" rx="30" fill="${trou}"${OL}/>
        <path d="M-86,346 Q-86,318 -56,316 L-18,316 Q-8,318 -8,334 L-8,346Z" fill="${CI.ink}"/><path d="M86,346 Q86,318 56,316 L18,316 Q8,318 8,334 L8,346Z" fill="${CI.ink}"/>` : ''}
        ${arms}
        <g transform="translate(0 ${headDy}) rotate(${tilt} 0 -90)">
          <rect x="-16" y="-110" width="32" height="40" rx="12" fill="${skin}"${OL}/>
          <ellipse cx="-60" cy="-158" rx="9" ry="16" fill="${skin}"${OL}/><ellipse cx="60" cy="-158" rx="9" ry="16" fill="${skin}"${OL}/><ellipse cx="0" cy="-160" rx="60" ry="70" fill="${skin}"${OL}/>
          ${hairPath}${eyes}${brows}${mouth}
        </g>
        ${extra}
      </g></g>`;
  },

  // clock: wall clock whose hour hand sweeps. {r, from, to (hours), delay, dur}
  clock(o, tl) {
    const r = o.r ?? 120, k = eIO(P(tl, o.delay ?? 0, o.dur ?? 2.5)), hr = lerp(o.from ?? 9, o.to ?? 18, k), min = (hr % 1) * 360 + 0, ang = h => (h % 12) * 30;
    const tk = Array.from({ length: 12 }, (_, i) => `<path d="M0,${-r + 8}v${i % 3 ? 8 : 16}" stroke="${CI.mut}" stroke-width="${i % 3 ? 3 : 5}" stroke-linecap="round" transform="rotate(${i * 30})"/>`).join('');
    const pop = eBack(P(tl, 0, .4));
    return `<g transform="scale(${pop})"><circle r="${r}" fill="#fff" stroke="${CI.line}" stroke-width="6"/>${tk}
      <path d="M0,0V${-r * .5}" stroke="${CI.ink}" stroke-width="9" stroke-linecap="round" transform="rotate(${ang(hr)})"/>
      <path d="M0,0V${-r * .74}" stroke="${CI.ink}" stroke-width="5" stroke-linecap="round" transform="rotate(${min})"/><circle r="8" fill="${CI.acc}"/></g>`;
  },

  // device: phone screen with simple flat UI. {kind: broker|news|chat|guru|sheet|stop|tabs|msg, w, h, rot, at, label}
  device(o, tl, B) {
    const w = o.w ?? 330, h = o.h ?? 600, d = o.at ?? 0, k = eBack(P(tl, d, .45)), t = Math.max(0, tl - d), r = 38, x0 = -w / 2 + 18, iw = w - 36;
    const bob = Math.sin(tl * 1.4) * 4;
    const txt = (x, y, s, size, fill = CI.ink, wt = 700, anchor = 'start') => `<text x="${x}" y="${y}" font-family="Instrument Sans" font-weight="${wt}" font-size="${fit(s, size, anchor === 'middle' ? iw - 10 : iw - (x - x0) - 8, 'Instrument Sans', wt)}" fill="${fill}" text-anchor="${anchor}">${s}</text>`;
    let s = '';
    const top = -h / 2 + 64;
    switch (o.kind) {
      case 'broker': {
        const v0 = Math.sin(t * 7) + Math.sin(t * 13) * .5, v = o.dir ? (o.dir === 'up' ? 1 : -1) * (1.3 + Math.abs(v0) * .4) : v0, up = v > 0, c = up ? CI.up : CI.dn;
        const pct = (up ? '+' : '−') + (Math.abs(v) * .6 + .1).toFixed(2).replace('.', ',') + ' %';
        s += txt(x0, top + 22, 'Mi cartera', 28, CI.mut, 700);
        s += `<text x="${x0}" y="${top + 100}" font-family="Epilogue" font-weight="800" font-size="${fit('38.210 €', 74, iw)}" fill="${CI.ink}">38.210 €</text>`;
        s += `<rect x="${x0}" y="${top + 124}" width="170" height="52" rx="26" fill="${up ? '#DDF3E8' : '#F8DEDB'}"/>` + txt(x0 + 85, top + 160, pct, 30, c, 800, 'middle');
        let pts = ''; for (let i = 0; i <= 28; i++) { const y = Math.sin(i * .9 + t * 6) * 26 + Math.sin(i * 2.1 + t * 11) * 16; pts += `${i ? 'L' : 'M'}${x0 + i * iw / 28},${top + 300 + y}`; }
        s += `<path d="${pts}" stroke="${c}" stroke-width="6" fill="none" stroke-linejoin="round"/>`;
        for (let i = 0; i < 3; i++) s += `<rect x="${x0}" y="${top + 380 + i * 62}" width="${iw}" height="46" rx="12" fill="${CI.bg}"/>`;
        break; }
      case 'news': {
        const rows = o.rows ?? [['SUBE', 'Los mercados suben'], ['BAJA', 'Los mercados caen'], ['SUBE', 'Récord en bolsa'], ['BAJA', 'Miedo en los mercados'], ['SUBE', 'Los inversores confían'], ['BAJA', 'Se dispara la volatilidad']];
        s += txt(x0, top + 22, 'Noticias', 28, CI.mut, 700);
        rows.forEach((rw, i) => { const y = top + 56 + i * 82, on = P(t, .12 * i, .3), up = rw[0] === 'SUBE', c = up ? CI.up : CI.dn;
          s += `<g opacity="${on}" transform="translate(${(1 - on) * 40} 0)"><rect x="${x0}" y="${y}" width="${iw}" height="68" rx="14" fill="${up ? '#E6F5EC' : '#FBE6E3'}"/><rect x="${x0}" y="${y}" width="8" height="68" rx="4" fill="${c}"/>${txt(x0 + 24, y + 42, rw[1], 26, CI.ink, 700)}</g>`; });
        break; }
      case 'chat': {
        s += `<rect x="${x0 - 18}" y="${-h / 2 + 18}" width="${w}" height="74" rx="${r - 8}" fill="${CI.acc}"/>` + txt(x0, top - 6, 'Señales VIP · 1.248', 28, '#fff', 800);
        const msgs = o.msgs ?? ['COMPRA YA', 'VENDE', 'ÚLTIMO AVISO', 'COMPRA', 'ENTRA AHORA', 'VENDE YA'];
        msgs.forEach((m, i) => { const on = P(t, .3 + i * .45, .25); if (on <= 0) return; const y = top + 40 + i * 78, side = i % 2; const mw = Math.min(iw - 30, 36 + m.length * 15);
          s += `<g opacity="${on}" transform="translate(0 ${(1 - on) * 20})"><rect x="${side ? x0 + iw - mw : x0}" y="${y}" width="${mw}" height="56" rx="18" fill="${side ? '#EDE6FC' : CI.bg}"/>${txt(side ? x0 + iw - mw / 2 : x0 + mw / 2, y + 36, m, 23, CI.ink, 800, 'middle')}</g>`; });
        break; }
      case 'guru': {
        const ph = P(t, 0, 3);
        s += `<rect x="${x0}" y="${top - 30}" width="${iw}" height="${iw * .64}" rx="18" fill="#1E2236"/>`;
        let line = `M${x0 + 24},${top + 150}`; [[.2, 120], [.35, 150], [.5, 90], [.7, 60], [.9, 10]].forEach(([a, b]) => { line += `L${x0 + a * iw},${top + b}`; });
        s += `<path d="${line}" stroke="#fff" stroke-width="6" fill="none" opacity=".35"/>`;
        s += `<g transform="translate(${x0 + iw * .66} ${top + 52}) rotate(-35)"><path d="M-70,10h110v-28l70,46l-70,46v-28h-110z" fill="${CI.dn}"/></g>`;
        s += `<circle cx="${x0 + iw / 2}" cy="${top + iw * .32 - 30}" r="34" fill="#fff" opacity=".9"/><path d="M${x0 + iw / 2 - 11},${top + iw * .32 - 46}l30,16l-30,16z" fill="${CI.ink}"/>`;
        s += `<rect x="${x0 + 16}" y="${top + 6}" width="150" height="34" rx="8" fill="${CI.dn}"/>` + txt(x0 + 91, top + 30, 'GARANTIZADO', 18, '#fff', 800, 'middle');
        s += txt(x0, top + iw * .64 + 36, o.title ?? 'El método secreto', 30, CI.ink, 800);
        s += `<rect x="${x0}" y="${top + iw * .64 + 62}" width="${iw}" height="50" rx="25" fill="${CI.ink}"/>` + txt(x0 + iw / 2, top + iw * .64 + 95, 'CURSO INCLUIDO · 997 €', 22, '#fff', 800, 'middle');
        s += `<rect x="${x0}" y="${top + iw * .64 + 130}" width="${iw * ph * .6}" height="6" rx="3" fill="${CI.dn}"/>`;
        break; }
      case 'sheet': {
        const cols = 4, rows = 9, cw = iw / cols, ch = 46;
        for (let r2 = 0; r2 < rows; r2++) for (let c2 = 0; c2 < cols; c2++) { const on = P(t, (r2 * cols + c2) * .035, .2); s += `<rect x="${x0 + c2 * cw + 2}" y="${top + r2 * ch}" width="${cw - 4}" height="${ch - 4}" rx="6" fill="${r2 === 0 ? CI.navy : CI.bg}" opacity="${on}"/>`; if (r2 && on > .9) s += `<rect x="${x0 + c2 * cw + 12}" y="${top + r2 * ch + 16}" width="${(cw - 28) * (.4 + ((r2 * 7 + c2 * 3) % 5) / 8)}" height="9" rx="4" fill="${CI.line}"/>`; }
        s += txt(x0 + iw / 2, top + rows * ch + 56, o.caption ?? 'Conclusión: ?', 30, CI.mut, 800, 'middle');
        break; }
      case 'stop': {
        const X = i => x0 + i * iw / 40, base = top + 150, yy = i => base + (i < 22 ? i * 5.2 : 22 * 5.2 - (i - 22) * 7) + Math.sin(i * 1.7) * 6;
        s += txt(x0, top + 22, 'Mi operación', 28, CI.mut, 700);
        const n = Math.floor(P(t, .2, 2.4) * 40); let pts = ''; for (let i = 0; i <= n; i++) pts += `${i ? 'L' : 'M'}${X(i)},${yy(i)}`;
        const hit = n >= 22, lineY = base + 22 * 5.2 - 8;
        s += `<path d="M${x0},${lineY}H${x0 + iw}" stroke="${CI.dn}" stroke-width="4" stroke-dasharray="14 10"/>` + txt(x0 + iw, lineY - 12, 'stop-loss', 22, CI.dn, 800, 'end');
        s += `<path d="${pts}" stroke="${CI.ink}" stroke-width="6" fill="none" stroke-linejoin="round"/>`;
        if (hit) s += `<g transform="translate(${X(22)} ${yy(22)}) scale(${eBack(P(t, 1.7, .3))})"><circle r="22" fill="${CI.dn}"/><path d="M-9,-9l18,18M9,-9l-18,18" stroke="#fff" stroke-width="5" stroke-linecap="round"/></g>`;
        if (o.pill !== false && n >= 39) s += `<g transform="translate(${X(39) - 20} ${yy(39) - 54})" opacity="${P(t, 2.7, .25)}"><rect x="-100" y="-26" width="200" height="52" rx="26" fill="${CI.up}"/>` + txt(0, 9, 'Y ahora sube', 26, '#fff', 800, 'middle') + `</g>`;
        break; }
      case 'tabs': {
        s += `<rect x="${x0 - 18}" y="${-h / 2 + 18}" width="${w}" height="62" rx="${r - 8}" fill="${CI.bg}"/>`;
        const names = ['Bolsa', 'Foro', 'Gráficos', 'Noticias', 'Opinión', 'Datos', 'Vídeo', 'Informe', 'Ranking', 'Chat', 'Cuenta', 'Otro'];
        const n = Math.min(12, Math.floor(t / .18) + 1);
        for (let i = 0; i < n; i++) { const on = eOut(P(t, i * .22, .2)), y = -h / 2 + 100 + i * 40; s += `<g opacity="${on}"><rect x="${x0 + i * 7}" y="${y}" width="${iw - i * 14}" height="34" rx="10" fill="${i % 2 ? '#EAEBF3' : '#fff'}" stroke="${CI.line}" stroke-width="2"/>${txt(x0 + 14 + i * 7, y + 24, names[i], 21, CI.mut, 700)}</g>`; }
        s += `<g transform="translate(${x0 + iw - 20} ${-h / 2 + 60})"><circle r="36" fill="${CI.dn}"/>` + txt(0, 13, String(n), 36, '#fff', 800, 'middle') + `</g>`;
        break; }
      case 'msg': {
        s += `<circle cx="${x0 + 30}" cy="${top + 18}" r="30" fill="#F2B33D"/>` + txt(x0 + 72, top + 28, 'Mamá', 30, CI.ink, 800);
        const on = eBack(P(t, .3, .35)), txm = o.text ?? '¿Qué tal van tus acciones, hijo?', lines = wrap(txm, 34, iw - 44);
        s += `<g transform="translate(${x0} ${top + 70}) scale(${Math.max(.01, on)})"><rect width="${iw}" height="${40 + lines.length * 46}" rx="24" fill="${CI.bg}"/>${lines.map((ln, i) => `<text x="22" y="${50 + i * 46}" font-family="Instrument Sans" font-weight="700" font-size="34" fill="${CI.ink}">${ln}</text>`).join('')}</g>`;
        s += `<g opacity="${P(t, 1.2, .3)}">` + [0, 1, 2].map(i => `<circle cx="${x0 + 30 + i * 22}" cy="${top + 250}" r="6" fill="${CI.mut}" opacity="${.35 + .65 * (Math.sin(t * 6 - i) > 0 ? 1 : 0)}"/>`).join('') + `</g>`;
        break; }
    }
    return `<g transform="translate(0 ${bob}) rotate(${o.rot ?? 0}) scale(${Math.max(.01, k)})">
      <rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="${r}" fill="#18161C" opacity=".06" transform="translate(0 14)"/>
      <rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="${r}" fill="#fff" stroke="#C9CCDA" stroke-width="5"/>
      <rect x="-40" y="${-h / 2 + 14}" width="80" height="10" rx="5" fill="${CI.line}"/>${s}</g>`;
  },
});
// wrap: greedy word wrap measured with the real font
function wrap(text, size, maxW) {
  const out = []; let cur = '';
  if (_mc) _mc.font = `700 ${size}px 'Instrument Sans'`;
  for (const wd of String(text).split(' ')) { const t2 = cur ? cur + ' ' + wd : wd; if (cur && _mc && _mc.measureText(t2).width > maxW) { out.push(cur); cur = wd; } else cur = t2; }
  if (cur) out.push(cur); return out;
}

// sketch: drawn stroke by stroke, with a pen nib riding the line head. Deterministic in tl.
// {strokes: [stroke..], speed (px/s), gap (s between strokes), pen (bool), wobble (px), color, w}
// stroke = one of {d} | {line:[x1,y1,x2,y2]} | {rect:[x,y,w,h]} | {circle:[cx,cy,r]} | {text:'€', x, y, size},
// each with optional {color, w, fill (fades in after the stroke ends), at, dur, seed}. Coordinates are px around (0,0).
const _sketchLen = {};
const _sketchEl = (d) => { const p = document.createElementNS('http://www.w3.org/2000/svg', 'path'); p.setAttribute('d', d); return p; };
// hand wobble: a few control points nudged by a seeded jitter, then a smooth curve through them
function _rough(pts, amp, seed, closed) {
  const r = rng(seed), q = pts.map(([x, y]) => [x + (r() - .5) * 2 * amp, y + (r() - .5) * 2 * amp]);
  let d = `M${q[0][0].toFixed(1)},${q[0][1].toFixed(1)}`;
  for (let i = 1; i < q.length; i++) {
    const [x0, y0] = q[i - 1], [x1, y1] = q[i], mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
    d += `Q${(x0 + (x1 - x0) * .5 + (r() - .5) * amp).toFixed(1)},${(y0 + (y1 - y0) * .5 + (r() - .5) * amp).toFixed(1)} ${x1.toFixed(1)},${y1.toFixed(1)}`;
  }
  return d;
}
function _sketchPath(s, amp, i) {
  const seed = (s.seed ?? 7) + i * 31;
  if (s.d) return s.d;
  if (s.line) { const [a, b, c, e] = s.line, n = Math.max(2, Math.round(Math.hypot(c - a, e - b) / 90)); return _rough(Array.from({ length: n + 1 }, (_, k) => [a + (c - a) * k / n, b + (e - b) * k / n]), amp, seed); }
  if (s.rect) { const [x, y, w, h] = s.rect; return _rough([[x, y], [x + w, y], [x + w, y + h], [x, y + h], [x - amp * 1.5, y + amp]], amp, seed); }
  if (s.circle) { const [cx, cy, r] = s.circle, n = 10, a0 = (s.from ?? -100) * Math.PI / 180; return _rough(Array.from({ length: n + 2 }, (_, k) => { const a = a0 + (k / n) * Math.PI * 2 * 1.04; return [cx + Math.cos(a) * r, cy + Math.sin(a) * r]; }), amp * .6, seed); }
  return '';
}
Object.assign(props, {
  sketch(o, tl, B) {
    const amp = o.wobble ?? 3, speed = o.speed ?? 900, gap = o.gap ?? .12, base = solid(o.color ?? 'text', B) === 'text' ? B.text : solid(o.color ?? 'text', B);
    const ink = (c) => (c == null ? base : c === 'text' ? B.text : solid(c, B));
    let t0 = o.delay ?? .1, s = '', pen = null;
    (o.strokes ?? []).forEach((st, i) => {
      if (st.text != null) {
        const dur = st.dur ?? .5, at = st.at ?? t0, k = eOut(P(tl, at, dur));
        t0 = at + dur + gap;
        if (k > 0) s += `<text x="${st.x ?? 0}" y="${st.y ?? 0}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${st.size ?? 120}" fill="${ink(st.color)}" opacity="${k}" transform="translate(0 ${(1 - k) * 18} )">${st.text}</text>`;
        return;
      }
      const d = _sketchPath(st, amp, i);
      if (!d) return;
      const len = _sketchLen[d] ??= _sketchEl(d).getTotalLength();
      const dur = st.dur ?? Math.max(.18, len / speed), at = st.at ?? t0, raw = P(tl, at, dur), k = eIO(raw);
      t0 = at + dur + gap;
      const c = ink(st.color), w = st.w ?? o.w ?? 9;
      if (st.fill && tl > at + dur) s += `<path d="${d}" fill="${solid(st.fill, B)}" opacity="${.3 * eOut(P(tl, at + dur, .35))}" stroke="none"/>`;
      if (k > 0) s += `<path d="${d}" fill="none" stroke="${c}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="${1 - k}"/>`;
      if (raw > 0 && raw < 1) { const el = _sketchEl(d), p = el.getPointAtLength(len * k), p2 = el.getPointAtLength(Math.max(0, len * k - 8)); pen = { x: p.x, y: p.y, c }; }
    });
    if (pen && o.pen !== false) s += `<g transform="translate(${pen.x} ${pen.y}) rotate(38)"><path d="M0,0 L-10,-22 L10,-22 Z" fill="${pen.c}"/><rect x="-10" y="-96" width="20" height="76" rx="6" fill="${o.penColor ?? '#2A2833'}"/><rect x="-10" y="-96" width="20" height="14" rx="6" fill="${B.accent}"/></g>`;
    return `<g>${s}</g>`;
  },
});

// appui: a phone app screen built from blocks, clipped to the screen, so nothing it animates can leave it.
// Origin = the screen's top-left corner, units = screen px. {w, h, r, bg, scroll: [[t, y]…], blocks: [{k, at, …}]}
// Blocks (all take at = seconds into the prop): status, head, tabs, card, text, chip, counter, line, range, hbars,
// checks, ring, hl, tap, toast, typed, divider. Numbers are written the Spanish way (comma decimals).
const AU = { ink: '#18161C', mut: '#6B6980', line: '#E6E4EE', card: '#FFFFFF', bg: '#F5F4F8', acc: '#7F3FE8', up: '#1F9D63', dn: '#D6453D', soft: '#EFEAFB', upS: '#E3F4EC', dnS: '#FBE7E5', chip: '#EEEDF3' };
const auNum = (v, dec = 0) => v.toFixed(dec).replace('.', ',').replace(/\B(?=(\d{3})+(?!\d))/g, '.');
const auT = (x, y, s, size, fill = AU.ink, wt = 700, anchor = 'start', op = 1) => `<text x="${x}" y="${y}" font-family="Instrument Sans" font-weight="${wt}" font-size="${size}" fill="${fill}" text-anchor="${anchor}" opacity="${op}">${s}</text>`;
Object.assign(props, {
  appui(o, tl) {
    const W = o.w ?? 848, H = o.h ?? 1700, R = o.r ?? 70, id = `Pau${o.id ?? 'a'}`;
    let sy = 0; // scroll keyframes: content moves up as the reader scrolls
    const sk = o.scroll ?? [];
    for (let i = 0; i < sk.length; i++) { const [t0, y0] = sk[i], [t1, y1] = sk[i + 1] ?? sk[i]; if (tl >= t0) sy = t1 > t0 ? lerp(y0, y1, eIO(P(tl, t0, t1 - t0))) : y0; }
    let fixed = '', body = '', top = '';
    for (const b of o.blocks ?? []) {
      const a = b.at ?? 0, k = P(tl, a, b.dur ?? .45);
      if (tl < a && b.k !== 'status' && b.k !== 'head' && b.k !== 'tabs') continue;
      const fade = b.k === 'status' || b.k === 'head' ? 1 : eOut(k), dy = (1 - eOut(k)) * 26;
      const g = (s) => `<g opacity="${fade}" transform="translate(0 ${b.k === 'card' || b.k === 'text' || b.k === 'chip' ? dy : 0})">${s}</g>`;
      let s = '';
      switch (b.k) {
        case 'status': fixed += `<rect x="0" y="0" width="${W}" height="100" fill="${o.bg ?? AU.bg}"/>` + auT(64, 62, b.time ?? '9:41', 30, AU.ink, 700) + `<rect x="${W / 2 - 70}" y="26" width="140" height="38" rx="19" fill="#1F1D2B"/><rect x="${W - 120}" y="40" width="54" height="24" rx="6" fill="none" stroke="${AU.ink}" stroke-width="3"/><rect x="${W - 116}" y="44" width="40" height="16" rx="3" fill="${AU.ink}"/>`; continue;
        case 'head': {
          const y = b.y ?? 96;
          fixed += `<rect x="0" y="${y - 6}" width="${W}" height="${b.h ?? 150}" fill="${AU.card}"/><path d="M0,${y + (b.h ?? 150) - 6}H${W}" stroke="${AU.line}" stroke-width="3"/>`;
          fixed += `<rect x="36" y="${y + 18}" width="64" height="64" rx="16" fill="${b.logo ?? '#76B900'}"/>` + auT(68, y + 62, b.mono ?? 'N', 34, '#fff', 800, 'middle');
          fixed += auT(118, y + 46, b.sym ?? '', 36, AU.ink, 800) + auT(118, y + 82, b.name ?? '', 26, AU.mut, 600);
          if (b.price != null) { const pk = b.priceTo != null ? eIO(P(tl, b.priceAt ?? 0, b.priceDur ?? 1.6)) : 1, v = b.priceTo != null ? lerp(b.price, b.priceTo, pk) : b.price;
            fixed += auT(W - 36, y + 50, `${auNum(v, 2)} <tspan font-size="24" fill="${AU.mut}">USD</tspan>`, 40, AU.ink, 800, 'end');
            if (b.chg) fixed += auT(W - 36, y + 86, b.chg, 26, b.chgUp ? AU.up : AU.dn, 700, 'end'); }
          continue; }
        case 'tabs': {
          const y = b.y ?? 250, names = b.names ?? [], act = (b.active ?? []).reduce((v, [t, i]) => (tl >= t ? i : v), 0), gap = (W - 72) / names.length;
          fixed += `<rect x="0" y="${y - 44}" width="${W}" height="70" fill="${AU.card}"/><path d="M0,${y + 26}H${W}" stroke="${AU.line}" stroke-width="2"/>`;
          names.forEach((n, i) => { fixed += auT(36 + gap * (i + .5), y, n, 26, i === act ? AU.acc : AU.mut, i === act ? 800 : 600, 'middle'); });
          fixed += `<rect x="${36 + gap * act + 14}" y="${y + 18}" width="${gap - 28}" height="6" rx="3" fill="${AU.acc}"/>`;
          continue; }
        case 'card': s = `<rect x="${b.x ?? 28}" y="${b.y}" width="${b.w ?? W - 56}" height="${b.h}" rx="${b.rr ?? 26}" fill="${b.fill ?? AU.card}" stroke="${b.stroke ?? AU.line}" stroke-width="2.5"/>` + (b.title ? auT((b.x ?? 28) + 30, b.y + 52, b.title, b.ts ?? 30, AU.ink, 800) : '') + (b.sub ? auT((b.x ?? 28) + 30, b.y + 88, b.sub, 24, AU.mut, 600) : ''); break;
        case 'divider': s = `<path d="M${b.x ?? 58},${b.y}H${(b.x ?? 58) + (b.w ?? W - 116)}" stroke="${AU.line}" stroke-width="2.5"/>`; break;
        case 'text': s = auT(b.x, b.y, b.t, b.size ?? 28, b.color ?? AU.ink, b.wt ?? 700, b.anchor ?? 'start'); break;
        case 'chip': { const fs = b.size ?? 26, w = b.w ?? fit(b.t, fs, 999, 'Instrument Sans', 700) * 0 + (b.t.length * fs * .56 + 44), x = b.anchor === 'end' ? b.x - w : b.anchor === 'middle' ? b.x - w / 2 : b.x;
          const pul = b.pulse ? 1 + .06 * Math.sin(Math.max(0, tl - a) * 6) * Math.exp(-Math.max(0, tl - a) * .8) : 1;
          s = `<g transform="translate(${x + w / 2} ${b.y}) scale(${pul}) translate(${-x - w / 2} ${-b.y})"><rect x="${x}" y="${b.y - fs - 8}" width="${w}" height="${fs + 28}" rx="${(fs + 28) / 2}" fill="${b.bg ?? AU.chip}"/>${auT(x + w / 2, b.y + 4, b.t, fs, b.color ?? AU.ink, 700, 'middle')}</g>`; break; }
        case 'counter': { const v = lerp(b.from ?? 0, b.to, eOut(P(tl, a, b.dur ?? 1.2))); s = auT(b.x, b.y, (b.pre ?? '') + auNum(v, b.dec ?? 0) + (b.unit ?? ''), b.size ?? 64, b.color ?? AU.ink, 800, b.anchor ?? 'start'); break; }
        case 'line': {
          const { x, y, w, h } = b, pts = b.pts, n = pts.length, kk = eIO(P(tl, a, b.dur ?? 1.6)), m = Math.max(1, kk * (n - 1));
          const X = i => x + (i / (n - 1)) * w, Y = v => y + h - v * h;
          let d = '', last = [X(0), Y(pts[0])];
          for (let i = 0; i <= Math.floor(m); i++) { d += `${i ? 'L' : 'M'}${X(i).toFixed(1)},${Y(pts[i]).toFixed(1)}`; last = [X(i), Y(pts[i])]; }
          const fi = Math.floor(m), fr = m - fi; if (fi < n - 1 && fr > 0) { const lx = lerp(X(fi), X(fi + 1), fr), ly = lerp(Y(pts[fi]), Y(pts[fi + 1]), fr); d += `L${lx.toFixed(1)},${ly.toFixed(1)}`; last = [lx, ly]; }
          const c = b.color ?? AU.dn;
          if (b.grid !== false) for (let i = 0; i <= 3; i++) s += `<path d="M${x},${y + h * i / 3}H${x + w}" stroke="${AU.line}" stroke-width="2" stroke-dasharray="6 8"/>`;
          for (const gl of b.levels ?? []) s += `<path d="M${x},${Y(gl.v)}H${x + w}" stroke="${gl.color ?? AU.dn}" stroke-width="3" stroke-dasharray="14 10" opacity="${P(tl, gl.at ?? a, .3)}"/>` + auT(x + 6, Y(gl.v) + 34, gl.t ?? '', 24, gl.color ?? AU.dn, 800, 'start', P(tl, gl.at ?? a, .3));
          if (b.area !== false) s += `<path d="${d}L${last[0].toFixed(1)},${y + h}L${x},${y + h}Z" fill="${c}" opacity=".10"/>`;
          s += `<path d="${d}" fill="none" stroke="${c}" stroke-width="${b.sw ?? 6}" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${last[0]}" cy="${last[1]}" r="10" fill="${c}" stroke="#fff" stroke-width="4"/>`;
          for (const mk of b.marks ?? []) { const mi = mk.i, show = P(tl, a + (b.dur ?? 1.6) * mi / (n - 1), .3); if (show <= 0) continue;
            s += `<g opacity="${show}"><circle cx="${X(mi)}" cy="${Y(pts[mi])}" r="9" fill="#fff" stroke="${mk.color ?? AU.ink}" stroke-width="4"/>${auT(X(mi) + (mk.dx ?? 0), Y(pts[mi]) + (mk.dy ?? -22), mk.t, mk.size ?? 28, mk.color ?? AU.ink, 800, mk.anchor ?? 'middle')}</g>`; }
          break; }
        case 'range': {
          const { x, y, w } = b, f = (v) => (v - b.lo) / (b.hi - b.lo), v = lerp(b.from ?? b.hi, b.val, eIO(P(tl, a, b.dur ?? 1.6)));
          s = auT(x, y - 26, b.label ?? 'Rango 52 sem.', 24, AU.mut, 600) + `<rect x="${x}" y="${y - 5}" width="${w}" height="10" rx="5" fill="${AU.chip}"/><rect x="${x}" y="${y - 5}" width="${w * f(v)}" height="10" rx="5" fill="${b.color ?? AU.dn}" opacity=".35"/>`;
          s += `<circle cx="${x + w * f(v)}" cy="${y}" r="16" fill="${b.color ?? AU.dn}" stroke="#fff" stroke-width="5"/>` + auT(x, y + 46, b.loT ?? auNum(b.lo), 24, AU.mut, 700) + auT(x + w, y + 46, b.hiT ?? auNum(b.hi), 24, AU.mut, 700, 'end');
          break; }
        case 'hbars': {
          const { x, y, w } = b, rh = b.rh ?? 96, mx = b.max ?? Math.max(...b.rows.map(r => r.v));
          b.rows.forEach((r, i) => { const kk2 = eOut(P(tl, a + i * .2, .9)), yy = y + i * rh;
            s += auT(x, yy, r.label, 28, AU.ink, r.bold ? 800 : 600) + `<rect x="${x}" y="${yy + 16}" width="${w}" height="26" rx="13" fill="${AU.chip}"/><rect x="${x}" y="${yy + 16}" width="${Math.max(26, w * (r.v / mx) * kk2)}" height="26" rx="13" fill="${r.color ?? AU.acc}"/>`;
            s += auT(x + w, yy, r.vt ?? auNum(r.v * kk2, r.dec ?? 1), 30, r.color ?? AU.ink, 800, 'end'); });
          break; }
        case 'checks': {
          const { x, y, w } = b, rh = b.rh ?? 104, st = b.step ?? .45;
          b.rows.forEach((r, i) => { const t0 = a + (r.at ?? i * st), kk2 = eOut(P(tl, t0, .35)); if (tl < t0) return; const yy = y + i * rh, c = r.ok === null ? AU.mut : r.ok ? AU.up : AU.dn;
            s += `<g opacity="${kk2}" transform="translate(${(1 - kk2) * 30} 0)"><rect x="${x}" y="${yy}" width="${w}" height="${rh - 16}" rx="20" fill="${r.ok ? AU.upS : r.ok === false ? AU.dnS : AU.chip}"/>`;
            s += `<circle cx="${x + 46}" cy="${yy + (rh - 16) / 2}" r="22" fill="${c}"/>` + (r.ok ? `<path d="M${x + 35},${yy + (rh - 16) / 2}l8,9l15,-17" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>` : `<path d="M${x + 38},${yy + (rh - 16) / 2 - 8}l16,16M${x + 54},${yy + (rh - 16) / 2 - 8}l-16,16" stroke="#fff" stroke-width="6" stroke-linecap="round"/>`);
            s += auT(x + 88, yy + (rh - 16) / 2 - 4, r.t, b.size ?? 27, AU.ink, 700) + (r.sub ? auT(x + 88, yy + (rh - 16) / 2 + 28, r.sub, 22, AU.mut, 600) : '');
            s += auT(x + w - 24, yy + (rh - 16) / 2 + 10, r.v ?? '', 30, c, 800, 'end') + '</g>'; });
          break; }
        case 'ring': {
          const { x, y } = b, r = b.r ?? 90, fr = (b.frac ?? 1) * eOut(P(tl, a, b.dur ?? 1)), L = 2 * Math.PI * r;
          s = `<circle cx="${x}" cy="${y}" r="${r}" fill="none" stroke="${AU.chip}" stroke-width="${b.sw ?? 18}"/><circle cx="${x}" cy="${y}" r="${r}" fill="none" stroke="${b.color ?? AU.up}" stroke-width="${b.sw ?? 18}" stroke-linecap="round" stroke-dasharray="${L * fr} ${L}" transform="rotate(-90 ${x} ${y})"/>`;
          s += auT(x, y + (b.size ?? 48) * .36, b.t ?? '', b.size ?? 48, AU.ink, 800, 'middle') + (b.sub ? auT(x, y + r + 50, b.sub, 24, AU.mut, 700, 'middle') : '');
          break; }
        case 'hl': { const pul = .5 + .5 * Math.sin(Math.max(0, tl - a) * 5); s = `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="${b.rr ?? 20}" fill="none" stroke="${b.color ?? AU.acc}" stroke-width="${6 + 2 * pul}" opacity="${eOut(k)}"/>`; break; }
        case 'tap': { const tt = tl - a; if (tt > 1) break; s = `<circle cx="${b.x}" cy="${b.y}" r="${20 + tt * 70}" fill="${AU.acc}" opacity="${.35 * (1 - tt)}"/><circle cx="${b.x}" cy="${b.y}" r="22" fill="${AU.acc}" opacity="${.5 * (1 - P(tt, .3, .4))}"/>`; break; }
        case 'typed': { const n = Math.floor(clamp((tl - a) * (b.cps ?? 22), 0, b.t.length)); s = auT(b.x, b.y, b.t.slice(0, n), b.size ?? 28, b.color ?? AU.ink, b.wt ?? 600) + (n < b.t.length ? `<rect x="${b.x + n * (b.size ?? 28) * .47}" y="${b.y - (b.size ?? 28)}" width="4" height="${(b.size ?? 28) + 6}" fill="${AU.acc}"/>` : ''); break; }
        case 'toast': { const kk2 = eOut(P(tl, a, .5)), y = lerp(-180, b.y ?? 120, kk2);
          top += `<g transform="translate(0 ${y})"><rect x="24" y="0" width="${W - 48}" height="140" rx="32" fill="#FFFFFF" stroke="${AU.line}" stroke-width="2" filter="url(#Psh)"/><rect x="50" y="30" width="80" height="80" rx="20" fill="${AU.acc}"/><path d="M90,48 c-14,0 -22,10 -22,24 v14 l-8,10 h60 l-8,-10 v-14 c0,-14 -8,-24 -22,-24z M82,100 a8,8 0 0 0 16,0z" fill="#fff"/>${auT(150, 62, b.title ?? '', 28, AU.ink, 800)}${auT(150, 100, b.t ?? '', 25, AU.mut, 600)}</g>`; continue; }
        default: continue;
      }
      body += g(s);
    }
    return `<defs><clipPath id="${id}"><rect x="0" y="0" width="${W}" height="${H}" rx="${R}"/></clipPath></defs>
      <g clip-path="url(#${id})"><rect x="0" y="0" width="${W}" height="${H}" fill="${o.bg ?? AU.bg}"/>
      <g transform="translate(0 ${-sy})">${body}</g>${fixed}${top}</g>`;
  },
});
