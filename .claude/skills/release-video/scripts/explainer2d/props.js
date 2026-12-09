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
    const D = o.days ?? 35; // days in the month shown (cells past it are not drawn)
    for (let i = 0; i < D; i++) {
      const x = (i % 7) * cell + cell / 2 - W / 2, y = Math.floor(i / 7) * cell + 20, k = eBack(P(tl, (o.delay ?? .5) + i * .09, .35)), on = i < n;
      g += `<circle cx="${x}" cy="${y}" r="${cell * .36}" fill="${on ? B.accent : 'none'}" opacity="${on ? clamp(k) : .5}" stroke="${on ? 'none' : B.border}" stroke-width="2" transform="translate(${x} ${y}) scale(${on ? Math.max(.01, k) : 1}) translate(${-x} ${-y})"/>
      <text x="${x}" y="${y + 9}" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="26" fill="${on && k > .5 ? '#fff' : B.muted}">${i + 1}</text>`;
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
    const k = eBack(P(tl, d, .6));
    const bob = Math.sin(tl * 1.1) * 9;                      // gentle float, never still
    const push = 1 + .035 * eOut(P(tl, d, 7));                // slow push-in over the shot
    const gx = lerp(-w * .8, w * .8, eIO(P(tl, d + .7, 1.4))); // one glint crossing the card
    const gop = Math.sin(Math.PI * P(tl, d + .7, 1.4)) * .55;
    const iw = o.iw ?? 1920, ih = o.ih ?? 1280, sc = Math.max(w / iw, h / ih), dw = iw * sc, dh = ih * sc, ox = -dw / 2, oy = -dh / 2;
    const slide = (1 - eOut(P(tl, d, .7))) * 140;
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
      <rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="${r}" fill="#000" opacity=".45" filter="url(#Psh)"/>
      <g clip-path="url(#${id})">
        <g transform="scale(${push})"><image href="${o.href}" x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" preserveAspectRatio="xMidYMid slice"${ms.length ? ` mask="url(#${id}m)"` : ''}/>${caret}</g>
        <rect x="${gx - 110}" y="${-h / 2}" width="220" height="${h}" fill="url(#${id}g)" opacity="${gop}" transform="skewX(-14)"/>
      </g>
    </g>`;
  },

  // juan: big expressive character. {pose: hi|shrug|meh|shock|facepalm|happy|think, shirt, from: left|right|none, flip}
  juan(o, tl) {
    const shirt = o.shirt ?? '#F2B33D', skin = '#F6C7A1', hair = '#3A2A22', pose = o.pose ?? 'hi', INK = '#1D2233';
    const enter = o.from === 'none' ? 1 : eSpring(P(tl, 0, .8)), dx = (o.from === 'right' ? 1 : -1) * (1 - enter) * 520;
    const bob = Math.sin(tl * 3.2) * 6, wave = Math.sin(tl * 9), shake = pose === 'shock' ? Math.sin(tl * 40) * 5 * Math.exp(-tl * 1.2) : 0;
    const sq = pose === 'shock' ? 1 + .05 * Math.exp(-tl * 5) * Math.sin(tl * 22) : 1;
    const blink = pose === 'meh' || pose === 'facepalm' ? 1 : ((tl % 3.1) > 2.95 ? .1 : 1);
    const arm = (x0, x1, y1, ex) => `<path d="M${x0},80 Q${ex ?? (x0 + x1) / 2},${(80 + y1) / 2 + 30} ${x1},${y1}" stroke="${shirt}" stroke-width="58" stroke-linecap="round" fill="none"/><circle cx="${x1}" cy="${y1}" r="38" fill="${skin}" stroke="#E0A67C" stroke-width="3"/>`;
    let arms, brows, mouth, eyes, extra = '';
    const eyeY = -118;
    eyes = pose === 'meh'
      ? `<path d="M-72,${eyeY}h52M20,${eyeY}h52" stroke="${INK}" stroke-width="10" stroke-linecap="round"/>`
      : pose === 'facepalm' ? `<path d="M-70,${eyeY + 4}q25,18 50,0M20,${eyeY + 4}q25,18 50,0" stroke="${INK}" stroke-width="9" fill="none" stroke-linecap="round"/>`
      : `<g transform="scale(1 ${blink})" style="transform-origin:0 ${eyeY}px"><circle cx="-46" cy="${eyeY}" r="${pose === 'shock' ? 20 : 15}" fill="${pose === 'shock' ? '#fff' : INK}" stroke="${INK}" stroke-width="5"/><circle cx="46" cy="${eyeY}" r="${pose === 'shock' ? 20 : 15}" fill="${pose === 'shock' ? '#fff' : INK}" stroke="${INK}" stroke-width="5"/>${pose === 'shock' ? `<circle cx="-46" cy="${eyeY}" r="6" fill="${INK}"/><circle cx="46" cy="${eyeY}" r="6" fill="${INK}"/>` : `<circle cx="-41" cy="${eyeY - 5}" r="5" fill="#fff"/><circle cx="51" cy="${eyeY - 5}" r="5" fill="#fff"/>`}</g>`;
    switch (pose) {
      case 'shrug': arms = arm(-112, -250, 60 + wave * 5, -210) + arm(112, 250, 60 - wave * 5, 210); brows = [[-1, -6], [1, 6]]; mouth = `<path d="M-30,-52 Q0,-34 30,-52" stroke="#7A1F2B" stroke-width="9" fill="none" stroke-linecap="round"/>`; break;
      case 'meh': arms = arm(-112, -130, 230) + arm(112, 130, 230); brows = [[0, 0], [0, 0]]; mouth = `<path d="M-30,-50h60" stroke="#7A1F2B" stroke-width="9" stroke-linecap="round"/>`; break;
      case 'shock': arms = arm(-112, -190, -180 + wave * 4, -230) + arm(112, 190, -180 - wave * 4, 230); brows = [[-1, -12], [1, 12]]; mouth = `<ellipse cx="0" cy="-48" rx="30" ry="${38 + Math.sin(tl * 10) * 2}" fill="#7A1F2B"/><ellipse cx="0" cy="-34" rx="18" ry="10" fill="#FF7A8A"/>`; extra = `<g opacity="${.9}"><path d="M150,-190q14,26 0,40q-14,-14 0,-40z" fill="#7CC6FF"/><path d="M-170,-170q12,22 0,34q-12,-12 0,-34z" fill="#7CC6FF"/></g>`; break;
      case 'facepalm': arms = arm(-112, -110, 240) + `<path d="M112,80 Q250,0 60,-130" stroke="${shirt}" stroke-width="58" stroke-linecap="round" fill="none"/><ellipse cx="40" cy="-120" rx="70" ry="62" fill="${skin}" stroke="#E0A67C" stroke-width="3"/>`; brows = [[1, 8], [0, 0]]; mouth = `<path d="M-40,-44 Q-10,-30 20,-46" stroke="#7A1F2B" stroke-width="9" fill="none" stroke-linecap="round"/>`; break;
      case 'happy': arms = arm(-112, -230, -200 + wave * 14, -220) + arm(112, 230, -200 - wave * 14, 220); brows = [[0, -4], [0, 4]]; mouth = `<path d="M-52,-72 Q0,-10 52,-72Z" fill="#7A1F2B"/><path d="M-30,-60 Q0,-40 30,-60" fill="#fff"/>`; break;
      case 'think': arms = arm(-112, -120, 120) + arm(112, 120, -30 + wave * 3, 190); brows = [[0, -8], [0, 8]]; mouth = `<path d="M-26,-52 Q0,-60 34,-46" stroke="#7A1F2B" stroke-width="9" fill="none" stroke-linecap="round"/>`; break;
      default: arms = arm(-112, -140, 200) + arm(112, 250, -190 + wave * 26, 260); brows = [[0, 0], [0, 0]]; mouth = `<path d="M-40,-72 Q0,-26 40,-72" stroke="#7A1F2B" stroke-width="9" fill="none" stroke-linecap="round"/>`;
    }
    const br = (x, [mv, rot]) => `<path d="M${x - 30},${-160 + mv * 8} L${x + 30},${-160 + mv * 8}" stroke="${hair}" stroke-width="10" stroke-linecap="round" transform="rotate(${rot} ${x} ${-160 + mv * 8})"/>`;
    const sc = (o.flip ? -1 : 1);
    return `<g transform="translate(${dx + shake} 0) scale(${sc} ${sq})">
      <ellipse cx="0" cy="318" rx="160" ry="24" fill="#000" opacity=".2"/>
      <g transform="translate(0 ${bob})">
        <rect x="-96" y="240" width="80" height="70" rx="28" fill="#2D3A6A"/><rect x="16" y="240" width="80" height="70" rx="28" fill="#2D3A6A"/>
        <ellipse cx="-60" cy="312" rx="52" ry="22" fill="#1D2233"/><ellipse cx="60" cy="312" rx="52" ry="22" fill="#1D2233"/>
        <rect x="-122" y="52" width="244" height="210" rx="72" fill="${shirt}" stroke="#C48A1A" stroke-width="4"/>
        <path d="M-30,52 L0,92 L30,52" fill="#fff"/>
        ${arms}
        <circle cx="0" cy="-110" r="136" fill="${skin}" stroke="#E0A67C" stroke-width="4"/>
        <path d="M-138,-110 Q-152,-256 0,-258 Q152,-256 138,-110 Q112,-190 40,-198 Q-40,-182 -138,-110Z" fill="${hair}"/>
        <ellipse cx="-84" cy="-62" rx="26" ry="16" fill="#FF7A8A" opacity=".65"/><ellipse cx="84" cy="-62" rx="26" ry="16" fill="#FF7A8A" opacity=".65"/>
        ${eyes}${brows.map((b, i) => br(i ? 46 : -46, b)).join('')}${pose === 'facepalm' ? '' : mouth}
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
      <g transform="translate(0 ${30 + flick * 0})"><text y="${50 + (flick > .5 ? (flick - .5) * -6 : 0)}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${n >= 10 ? 190 : 230}" fill="#1D2233" style="font-variant-numeric:tabular-nums">${n}</text></g>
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
      if (bh > 4) s += `<text x="${x + bw / 2}" y="${-bh - 20}" text-anchor="middle" font-family="Epilogue" font-weight="800" font-size="${fit(fmt(b.v), b.size ?? 58, slot - 10)}" fill="${INK}" style="font-variant-numeric:tabular-nums">${fmt(v)}</text>`;
      if (b.label) s += `<text x="${x + bw / 2}" y="64" text-anchor="middle" font-family="Instrument Sans" font-weight="700" font-size="${fit(b.label, 36, slot - 10, "Instrument Sans", 700)}" fill="${INK}">${b.label}</text>`;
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
  // bubble: speech bubble. {text, side: l|r, w, size, at}
  bubble(o, tl) {
    const k = eBack(P(tl, o.at ?? 0, .35)), w = o.w ?? 420, h = o.h ?? 120, sd = o.side === 'r' ? 1 : -1, r = 40;
    const x1 = sd * (w / 2 - 90), x2 = sd * (w / 2 - 170), tip = sd * (w / 2 - 10), hi = Math.max(x1, x2), lo = Math.min(x1, x2);
    const mid = (a, b) => a + (b - a) / 2;
    return `<g transform="scale(${k})"><path d="M${-w / 2 + r},${-h / 2} H${w / 2 - r} a${r},${r} 0 0 1 ${r},${r} V${h / 2 - r} a${r},${r} 0 0 1 ${-r},${r} H${hi} L${tip},${h / 2 + 64} L${lo},${h / 2} H${-w / 2 + r} a${r},${r} 0 0 1 ${-r},${-r} V${-h / 2 + r} a${r},${r} 0 0 1 ${r},${-r}z" fill="#fff" stroke="#1D2233" stroke-width="6" stroke-linejoin="round"/>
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
};

function glassBox(b, B, t) {
  const { x, y, w, h } = b, r = 54;
  return `<g transform="translate(${x} ${y})"><rect width="${w}" height="${h}" rx="${r}" fill="#0d0b17" opacity=".55" filter="url(#Psh)"/>
  <rect width="${w}" height="${h}" rx="${r}" fill="url(#Pglass)" stroke="url(#Pedge)" stroke-width="4"/>
  <path d="M${r},6H${w - r}" stroke="#fff" stroke-opacity=".5" stroke-width="3" stroke-linecap="round"/>
  <path d="M${w * .08},${h}L${w * .34},0H${w * .46}L${w * .2},${h}Z" fill="#fff" opacity=".045"/>
  <ellipse cx="${w / 2}" cy="${h - 6}" rx="${w * .42}" ry="26" fill="${B.accent}" opacity="${.16 + .05 * Math.sin(t * 2)}" filter="url(#Pglow)"/></g>`;
}
