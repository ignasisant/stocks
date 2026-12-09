import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';

const spec = await (await fetch('./spec.json')).json();
const W = spec.width, H = spec.height;
document.documentElement.style.setProperty('--u', (W / 1080) + 'px');
// Brand tokens come from the spec (config `brand:`); defaults are the MyBrainStock dark palette.
const BR = Object.assign({ accent: '#A98EF7', cta: '#7F3FE8', info: '#4C8DFF', soft: '#DED7FD', up: '#2AC77E', background: '#18161C', text: '#F9F9FA', muted: '#B3AFBD', border: '#3B3942' }, spec.brand || {});
for (const [k, v] of Object.entries(BR)) document.documentElement.style.setProperty('--br-' + k, v);
const stage = document.getElementById('stage');
stage.style.width = W + 'px'; stage.style.height = H + 'px';
const canvas = document.getElementById('c');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(1); renderer.setSize(W, H, false);
renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
// Realismo: color sRGB, tone mapping ACES y luz ambiental de entorno (IBL) para sombras y brillos creíbles.
renderer.outputColorSpace = THREE.SRGBColorSpace; renderer.toneMapping = THREE.NeutralToneMapping; renderer.toneMappingExposure = 1.0;

const scene3 = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(42, W / H, 0.1, 100);
scene3.environment = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(), 0.04).texture; scene3.environmentIntensity = 0.55;
const hemi = new THREE.HemisphereLight(0xffffff, 0x8f9db0, 0.6); scene3.add(hemi);
const sun = new THREE.DirectionalLight(0xffffff, 1.8);
sun.position.set(3, 7, 6); sun.castShadow = true; sun.shadow.mapSize.set(4096, 4096);
Object.assign(sun.shadow.camera, { left: -9, right: 9, top: 9, bottom: -9, near: 1, far: 30 });
sun.shadow.bias = -0.0004;
scene3.add(sun);

// ---------- helpers ----------
const matCache = {};
// Texturas procedurales (sin descargas): madera de tablas, yeso con grano y tela de sofá.
let seedR = 7; const rnd = () => (seedR = (seedR * 16807) % 2147483647) / 2147483647;
const texCache = {};
function canvasTex(name, w, h, draw, rep) {
  if (texCache[name]) return texCache[name];
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  draw(c.getContext('2d'), w, h);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(...rep); t.anisotropy = 8;
  return (texCache[name] = t);
}
const woodTex = () => canvasTex('wood', 512, 512, (x, w, h) => {
  const n = 6;
  for (let i = 0; i < n; i++) {
    const b = 150 + rnd() * 22, y0 = (i * h) / n;
    x.fillStyle = `rgb(${b | 0},${(b * 0.66) | 0},${(b * 0.42) | 0})`; x.fillRect(0, y0, w, h / n);
    for (let k = 0; k < 70; k++) { x.fillStyle = `rgba(70,40,18,${rnd() * 0.12})`; x.fillRect(rnd() * w, y0 + rnd() * h / n, 40 + rnd() * 160, 1 + rnd() * 2); }
    x.fillStyle = 'rgba(40,20,8,0.55)'; x.fillRect(0, y0, w, 2);
  }
}, [9, 9]);
const plasterTex = () => canvasTex('plaster', 256, 256, (x, w, h) => {
  x.fillStyle = '#ffffff'; x.fillRect(0, 0, w, h);
  for (let k = 0; k < 3000; k++) { const v = (232 + rnd() * 23) | 0; x.fillStyle = `rgba(${v},${v},${v},0.5)`; x.fillRect(rnd() * w, rnd() * h, 2, 2); }
}, [3, 3]);
const fabricTex = () => canvasTex('fabric', 256, 256, (x, w, h) => {
  x.fillStyle = '#ffffff'; x.fillRect(0, 0, w, h);
  for (let i = 0; i < w; i += 2) for (let j = 0; j < h; j += 2) { const v = (215 + rnd() * 40) | 0; x.fillStyle = `rgb(${v},${v},${v})`; x.fillRect(i, j, 2, 2); }
}, [2, 2]);
const mat = (c, r = 0.75) => matCache[c + r] ||= new THREE.MeshPhysicalMaterial({ color: c, roughness: r, clearcoat: 0.35, clearcoatRoughness: 0.35 });
function mesh(geo, color, pos = [0, 0, 0], shadow = true) {
  const m = new THREE.Mesh(geo, mat(color)); m.position.set(...pos); m.castShadow = shadow; m.receiveShadow = true; return m;
}
const box = (g, s, p, c) => { const m = mesh(new THREE.BoxGeometry(...s), c, p); g.add(m); return m; };
const rbox = (g, s, p, c) => box(g, s, p, c);
function plane(g, w, h, p, c, rotX = 0) {
  const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), mat(c, 0.95));
  m.position.set(...p); m.rotation.x = rotX; m.receiveShadow = true; g.add(m); return m;
}
const floor = (g, c) => plane(g, 60, 60, [0, 0, 0], c, -Math.PI / 2);
const wall = (g, c, z = -3.5) => plane(g, 60, 20, [0, 9, z], c);
const stdMat = (o) => new THREE.MeshStandardMaterial(o);

// ---------- escenarios ----------
const SETS = {
  // Brand set: dark page colour, a slightly lighter floor, no props.
  // MBS brand night: the `oscuro` look (radial glow, star dust) tinted with the brand violet instead of navy.
  mbs: (g, s) => {
    s.bg = BR.background; s.dark = true;
    const back = new THREE.Mesh(new THREE.PlaneGeometry(40, 40), new THREE.MeshBasicMaterial({ map: tex2d('bgmbs', 256, 256, (x, w) => { const q = x.createRadialGradient(w / 2, w * 0.45, 0, w / 2, w * 0.45, w * 0.62); q.addColorStop(0, '#2b2250'); q.addColorStop(1, BR.background); x.fillStyle = q; x.fillRect(0, 0, w, w); }), depthWrite: false }));
    back.position.set(0, 3, -8); g.add(back);
    const pts = []; for (let i = 0; i < 160; i++) pts.push((hash(i * 1.3) - 0.5) * 14, hash(i * 2.9) * 8 - 2, -6 + hash(i * 4.7) * 8);
    const geo = new THREE.BufferGeometry(); geo.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3));
    g.add(new THREE.Points(geo, new THREE.PointsMaterial({ color: 0xc9bdf5, size: 0.035, transparent: true, opacity: 0.45, depthWrite: false })));
  },
  neutro: (g, s) => { s.bg = s.bg || '#8fd3ff'; floor(g, '#9ad17a'); },
  salon: (g, s) => {
    // Salón-cocina de piso: pared de yeso, suelo de tablas, ventana con cielo, sofá de tela y encimera.
    s.bg = '#e9dccb';
    floor(g, '#ffffff').material = stdMat({ map: woodTex(), color: '#e2b98f', roughness: 0.55 });
    wall(g, '#ffffff').material = stdMat({ map: plasterTex(), color: '#efe4d4', roughness: 0.95 });
    // Ventana: marco de madera y cristal con cielo luminoso
    box(g, [2.0, 1.7, 0.14], [-2.6, 2.8, -3.42], '#f4efe6');
    const sky = new THREE.Mesh(new THREE.PlaneGeometry(1.7, 1.4), stdMat({ color: '#bfe3ff', emissive: '#8fcfff', emissiveIntensity: 0.55, roughness: 0.2 }));
    sky.position.set(-2.6, 2.8, -3.34); g.add(sky);
    box(g, [0.06, 1.4, 0.1], [-2.6, 2.8, -3.3], '#f4efe6'); box(g, [1.7, 0.06, 0.1], [-2.6, 2.8, -3.3], '#f4efe6');
    // Sofá: asiento y respaldo redondeados con tela
    const sofaM = stdMat({ map: fabricTex(), color: '#a8553f', roughness: 0.92 });
    const rb = (sz, p, m) => { const q = new THREE.Mesh(new RoundedBoxGeometry(...sz, 4, 0.12), m); q.position.set(...p); q.castShadow = q.receiveShadow = true; g.add(q); return q; };
    rb([2.4, 0.5, 1.05], [2.2, 0.3, -2.3], sofaM);
    rb([2.4, 0.75, 0.3], [2.2, 0.8, -2.8], sofaM);
    rb([0.3, 0.7, 1.05], [0.95, 0.6, -2.3], sofaM); rb([0.3, 0.7, 1.05], [3.45, 0.6, -2.3], sofaM);
    // Alfombra de lana
    const rug = new THREE.Mesh(new THREE.CylinderGeometry(1.5, 1.5, 0.02, 48), stdMat({ map: fabricTex(), color: '#8c3b32', roughness: 1 }));
    rug.position.set(0.2, 0.012, -1.2); rug.receiveShadow = true; g.add(rug);
    // Encimera de cocina con frente de armario blanco y tablero de piedra
    rb([2.3, 0.9, 1.25], [0.8, 0.45, -0.6], stdMat({ map: woodTex(), color: '#b98a5e', roughness: 0.6 }));
    rb([2.4, 0.07, 1.36], [0.8, 0.93, -0.6], stdMat({ color: '#cfc9bf', roughness: 0.22, metalness: 0.05 }));
  },
  jardin: (g, s) => {
    s.bg = '#9bd7ff'; floor(g, '#79c44f');
    for (let i = -6; i <= 6; i++) box(g, [0.18, 1.1, 0.12], [i * 0.9, 0.55, -3], '#ffffff');
    box(g, [12, 0.14, 0.1], [0, 0.8, -3], '#ffffff'); box(g, [12, 0.14, 0.1], [0, 0.35, -3], '#ffffff');
    box(g, [4, 3, 2], [-4.5, 1.5, -6], '#e9a96b'); box(g, [4.4, 0.4, 2.4], [-4.5, 3.2, -6], '#b5543c');
    const sunM = mesh(new THREE.SphereGeometry(1, 24, 16), '#fff3a0', [5, 8, -10], false); g.add(sunM);
  },
  aula: (g, s) => {
    s.bg = '#dfe8d0'; floor(g, '#b98b5e'); wall(g, '#e8efdb');
    box(g, [5, 2.2, 0.15], [0, 3.2, -3.4], '#2f5d46'); box(g, [5.3, 2.5, 0.1], [0, 3.2, -3.45], '#8b5a2b');
    box(g, [1.6, 0.1, 1], [-2.4, 0.8, -1.6], '#c58b4e'); box(g, [0.1, 0.8, 0.1], [-3.1, 0.4, -1.3], '#6b4a2f'); box(g, [0.1, 0.8, 0.1], [-1.7, 0.4, -1.3], '#6b4a2f');
  },
  aeropuerto: (g, s) => {
    s.bg = '#a9d8ff'; floor(g, '#8c8f96');
    box(g, [60, 0.02, 0.4], [0, 0.02, -2], '#f5d44b');
    const f = new THREE.Mesh(new THREE.CapsuleGeometry(1.1, 6, 8, 20), mat('#f4f6f8')); f.rotation.z = Math.PI / 2; f.position.set(2.5, 1.8, -6); f.castShadow = true; g.add(f);
    box(g, [0.15, 2.2, 3.5], [3.5, 2, -6], '#e0574f');
  },
  mar: (g, s) => {
    s.bg = '#1f7fbf'; floor(g, '#e7d29a');
    for (const [x, z, c] of [[-3, -3, '#ff7a90'], [3.2, -3.5, '#ffb347'], [-1.5, -5, '#b57cf0'], [1.5, -6, '#ff7a90']]) {
      const k = mesh(new THREE.ConeGeometry(0.5, 1.8, 10), c, [x, 0.9, z]); g.add(k);
    }
    for (const [x, z] of [[-4, -1], [4.2, -1.5], [0.4, -4]]) g.add(mesh(new THREE.SphereGeometry(0.4, 12, 8), '#9aa7b0', [x, 0.25, z]));
  },
  tormenta: (g, s) => {
    s.bg = '#2a2f4d'; floor(g, '#4a4f5c');
    box(g, [60, 0.02, 0.5], [0, 0.02, -1.6], '#d8d8d8');
    for (const [x, y, z, r] of [[-5, 8, -9, 2.6], [-1, 9, -10, 3.2], [4, 8.5, -9, 2.8], [8, 9, -10, 2.4]]) { g.add(mesh(new THREE.SphereGeometry(r, 16, 12), '#5b6078', [x, y, z], false)); g.add(mesh(new THREE.SphereGeometry(r * 0.8, 16, 12), '#4b5068', [x + r * 0.8, y - 0.3, z], false)); }
  },
  oscuro: (g, s) => {
    // Fondo de laboratorio oscuro: la luz la ponen los propios objetos (filamento, halos).
    s.bg = '#04060d'; s.dark = true;
    const back = new THREE.Mesh(new THREE.PlaneGeometry(40, 40), new THREE.MeshBasicMaterial({ map: tex2d('bgdark', 256, 256, (x, w) => { const q = x.createRadialGradient(w / 2, w * 0.45, 0, w / 2, w * 0.45, w * 0.62); q.addColorStop(0, '#14264a'); q.addColorStop(1, '#04060d'); x.fillStyle = q; x.fillRect(0, 0, w, w); }), depthWrite: false }));
    back.position.set(0, 3, -8); g.add(back);
    const pts = []; for (let i = 0; i < 140; i++) pts.push((hash(i * 1.3) - 0.5) * 14, hash(i * 2.9) * 8 - 2, -6 + hash(i * 4.7) * 8);
    const geo = new THREE.BufferGeometry(); geo.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3));
    g.add(new THREE.Points(geo, new THREE.PointsMaterial({ color: 0x9ab4d8, size: 0.035, transparent: true, opacity: 0.45, depthWrite: false })));
  },
  espacio: (g, s) => {
    s.bg = '#0b0d2a';
    const pts = []; for (let i = 0; i < 400; i++) pts.push((Math.random() - .5) * 60, Math.random() * 25, -10 - Math.random() * 20);
    const geo = new THREE.BufferGeometry(); geo.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3));
    g.add(new THREE.Points(geo, new THREE.PointsMaterial({ color: 0xffffff, size: 0.12 })));
    g.add(mesh(new THREE.SphereGeometry(2.5, 32, 24), '#4f86c6', [-5, 4, -12], false));
    floor(g, '#6c6f85');
  },
};

// ---------- personajes ----------
// canal loads a CC0 humanoid glTF here; MBS does not ship it, so `person` is always the toy figure.
const HUMAN_HEIGHT = 2.4;
let humanTpl = null;
async function loadHuman() {
  return null; // MBS ships no people models (canal loads a CC0 glTF here)
}
// Hueso del rig que mueve cada parte de animate(). Las rotaciones se aplican sobre el reposo del hueso.
const RIG_BONES = { armL: 'upperarm_l', armR: 'upperarm_r', legL: 'thigh_l', legR: 'thigh_r', head: 'Head', torso: 'spine_01' };
function human(o) {
  const root = humanTpl.clone(true);
  root.traverse(x => { if (x.isMesh) { x.castShadow = true; x.receiveShadow = true; } });
  const wrap = new THREE.Group(); wrap.add(root);
  wrap.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(root);
  root.scale.setScalar(HUMAN_HEIGHT / (box.max.y - box.min.y));
  wrap.updateMatrixWorld(true);
  root.position.y -= new THREE.Box3().setFromObject(root).min.y; // pies en y = 0
  // Ropa y pelo: geometría unida a los huesos (bone.attach) para que siga las animaciones.
  const wpos = n => root.getObjectByName(n)?.getWorldPosition(new THREE.Vector3());
  const seg = (a, b, col, frac, hostName) => {
    const A = root.getObjectByName(a), B = root.getObjectByName(b);
    if (!A || !B) return;
    const pa = wpos(a), pb = wpos(b), d = pa.distanceTo(pb), r = d * frac;
    const m = new THREE.Mesh(new THREE.CylinderGeometry(r * 0.85, r, d, 18), mat(col, 0.8));
    m.position.copy(pa).lerp(pb, 0.5);
    m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), pb.clone().sub(pa).normalize());
    m.castShadow = true; m.receiveShadow = true;
    (root.getObjectByName(hostName || a)).attach(m);
  };
  const W = wpos('upperarm_l').distanceTo(wpos('upperarm_r'));
  const sh = wpos('spine_01'), hT = wpos('neck_01').y - wpos('pelvis').y, kT = hT / 0.74, kR = (W * 0.5) / 0.36;
  const tpts = [[0.0, -0.32], [0.26, -0.3], [0.33, -0.12], [0.36, 0.1], [0.34, 0.26], [0.3, 0.34], [0.2, 0.4], [0.0, 0.42]].map(([r, y]) => new THREE.Vector2(r * kR, y * kT));
  const torso = new THREE.Mesh(new THREE.LatheGeometry(tpts, 36), mat(o.shirt || '#3b82f6', 0.8));
  torso.scale.set(1, 1, 0.7); torso.position.copy(sh);
  torso.castShadow = true; root.getObjectByName('spine_01').attach(torso);
  const hips = new THREE.Mesh(new THREE.SphereGeometry(1, 24, 16), mat(o.pants || '#3a3f5c', 0.85));
  hips.scale.set(W * 0.55, W * 0.45, W * 0.4); hips.position.copy(wpos('pelvis')); hips.castShadow = true; root.getObjectByName('pelvis').attach(hips);
  seg('upperarm_l', 'lowerarm_l', o.shirt || '#3b82f6', 0.2); seg('upperarm_r', 'lowerarm_r', o.shirt || '#3b82f6', 0.2);
  seg('thigh_l', 'calf_l', o.pants || '#3a3f5c', 0.2); seg('thigh_r', 'calf_r', o.pants || '#3a3f5c', 0.2);
  seg('calf_l', 'foot_l', o.pants || '#3a3f5c', 0.16); seg('calf_r', 'foot_r', o.pants || '#3a3f5c', 0.16);
  // Pelo: casquete sobre la cabeza
  const hp = wpos('Head'), hr = wpos('Head').distanceTo(wpos('neck_01')) * 0.95;
  const cap = new THREE.Mesh(new THREE.SphereGeometry(1, 28, 18, 0, Math.PI * 2, 0, Math.PI * 0.55), mat(o.hair || '#2a2220', 0.55));
  cap.scale.setScalar(hr * 1.02); cap.position.copy(hp).add(new THREE.Vector3(0, hr * 0.35, -hr * 0.05)); cap.castShadow = true;
  root.getObjectByName('Head').attach(cap);
  const p = {}, pairs = [];
  for (const [key, bone] of Object.entries(RIG_BONES)) {
    p[key] = new THREE.Object3D();
    const b = root.getObjectByName(bone);
    if (b) pairs.push({ key, proxy: p[key], bone: b, rest: b.quaternion.clone() });
  }
  for (const key of ['eyeL', 'eyeR', 'mouth', 'tail']) p[key] = new THREE.Object3D(); // sin equivalente en el modelo
  // Reposo: el modelo sale en T; los brazos se bajan a los lados para que rotation 0 = brazo colgando.
  const REST_OFFSET = { armL: new THREE.Euler(0, 0, Math.PI / 2), armR: new THREE.Euler(0, 0, -Math.PI / 2) };
  p.sync = () => {
    for (const { key, proxy, bone, rest } of pairs) {
      const off = REST_OFFSET[key] ? new THREE.Quaternion().setFromEuler(REST_OFFSET[key]) : new THREE.Quaternion();
      bone.quaternion.copy(rest).premultiply(off).premultiply(new THREE.Quaternion().setFromEuler(proxy.rotation));
    }
  };
  wrap.userData = p;
  return wrap;
}

function person(o) {
  if (humanTpl && !o.toy) return human(o);
  const g = new THREE.Group(), p = {};
  const skin = o.skin || '#e8b08a', shirt = o.shirt || '#3b82f6', pants = o.pants || '#3a3f5c', hair = o.hair || '#2a2220';
  // Piel y tela con acabado mate y brillo suave (sin barniz de juguete).
  const skinM = new THREE.MeshPhysicalMaterial({ color: skin, roughness: 0.5, sheen: 0.35, sheenColor: new THREE.Color('#ffd7c2'), sheenRoughness: 0.6 });
  const clothM = new THREE.MeshPhysicalMaterial({ color: shirt, roughness: 0.82, sheen: 0.5, sheenColor: new THREE.Color('#ffffff'), sheenRoughness: 0.5 });
  const pantsM = new THREE.MeshPhysicalMaterial({ color: pants, roughness: 0.85, sheen: 0.3 });
  const hairM = new THREE.MeshPhysicalMaterial({ color: hair, roughness: 0.55, clearcoat: 0.2 });
  const add = (geo, m, pos, parent, rot) => { const x = new THREE.Mesh(geo, m); x.position.set(...pos); if (rot) x.rotation.set(...rot); x.castShadow = true; x.receiveShadow = true; parent.add(x); return x; };
  // Torso: perfil de lathe (hombros anchos, cintura)
  const tp = [[0.0, -0.32], [0.26, -0.3], [0.33, -0.12], [0.36, 0.1], [0.34, 0.26], [0.3, 0.34], [0.2, 0.4], [0.0, 0.42]].map(([r, y]) => new THREE.Vector2(r, y));
  const torso = add(new THREE.LatheGeometry(tp, 32), clothM, [0, 1.2, 0], g); p.torso = torso;
  add(new THREE.CylinderGeometry(0.11, 0.13, 0.22, 20), skinM, [0, 1.6, 0], g); // cuello
  // Piernas: muslo + pantorrilla + zapato
  p.legL = new THREE.Group(); p.legR = new THREE.Group();
  for (const [leg, x] of [[p.legL, -0.17], [p.legR, 0.17]]) {
    leg.position.set(x, 0.8, 0); g.add(leg);
    add(new THREE.CapsuleGeometry(0.13, 0.42, 6, 16), pantsM, [0, -0.28, 0], leg);
    add(new THREE.CapsuleGeometry(0.105, 0.14, 6, 16), pantsM, [0, -0.52, 0], leg);
    add(new THREE.SphereGeometry(0.125, 14, 10), pantsM, [0, -0.0, 0.02], leg).scale.set(1, 0.7, 1); // rodilla/cadera suave
    add(new THREE.CapsuleGeometry(0.105, 0.2, 8, 16), new THREE.MeshPhysicalMaterial({ color: '#f7f7f7', roughness: 0.4, clearcoat: 0.4 }), [0, -0.69, 0.07], leg, [Math.PI / 2, 0, 0]).scale.set(1, 1, 0.85); // zapatilla
    add(new THREE.CapsuleGeometry(0.108, 0.2, 8, 16), mat('#2f2f38', 0.8), [0, -0.775, 0.07], leg, [Math.PI / 2, 0, 0]).scale.set(1.02, 1.02, 0.25); // suela
    add(new THREE.CapsuleGeometry(0.02, 0.1, 4, 8), mat('#d33', 0.5), [0, -0.6, 0.15], leg, [0.6, 0, Math.PI / 2]); // cordones
    add(new THREE.TorusGeometry(0.095, 0.016, 6, 16), mat('#d33', 0.5), [0, -0.5, 0], leg, [Math.PI / 2, 0, 0]); // vivo del bajo
  }
  // Brazos: hombro (pivote), antebrazo, codo y mano redondeada
  p.armL = new THREE.Group(); p.armR = new THREE.Group();
  for (const [arm, x] of [[p.armL, -0.44], [p.armR, 0.44]]) {
    arm.position.set(x, 1.5, 0); g.add(arm);
    add(new THREE.SphereGeometry(0.135, 16, 12), clothM, [x < 0 ? 0.04 : -0.04, 0.0, 0], arm); // hombro
    add(new THREE.CapsuleGeometry(0.1, 0.26, 6, 14), clothM, [0, -0.2, 0], arm);
    add(new THREE.SphereGeometry(0.095, 16, 12), clothM, [0, -0.4, 0], arm);
    add(new THREE.CapsuleGeometry(0.085, 0.22, 6, 14), skinM, [0, -0.6, 0], arm);
    add(new THREE.SphereGeometry(0.1, 16, 12), skinM, [0, -0.78, 0], arm).scale.set(0.9, 1.25, 0.6);
    for (const fx of [-0.045, 0, 0.045]) add(new THREE.CapsuleGeometry(0.02, 0.06, 4, 8), skinM, [fx, -0.9, 0.01], arm); // dedos
    add(new THREE.TorusGeometry(0.088, 0.03, 8, 18), clothM, [0, -0.5, 0], arm, [Math.PI / 2, 0, 0]); // puño
    add(new THREE.CapsuleGeometry(0.03, 0.07, 4, 8), skinM, [x < 0 ? 0.08 : -0.08, -0.74, 0.05], arm, [0, 0, x < 0 ? -0.5 : 0.5]); // pulgar
  }
  add(new THREE.TorusGeometry(0.28, 0.035, 8, 28), mat('#5a3a22', 0.7), [0, 0.88, 0], g, [Math.PI / 2, 0, 0]).scale.set(1, 0.72, 1); // cinturón
  add(new THREE.BoxGeometry(0.1, 0.07, 0.03), mat('#e5c14a', 0.3), [0, 0.88, 0.2], g); // hebilla
  add(new THREE.CircleGeometry(0.075, 24), mat('#ffffff', 0.6), [0.17, 1.38, 0.255], g, [0, 0.45, 0]); // emblema en el pecho
  // Cabeza
  p.head = new THREE.Group(); p.head.position.set(0, 1.95, 0); g.add(p.head);
  add(new THREE.SphereGeometry(0.46, 40, 30), skinM, [0, 0, 0], p.head).scale.set(0.92, 1.05, 0.98);
  add(new THREE.SphereGeometry(0.06, 16, 12), skinM, [0, -0.07, 0.455], p.head).scale.set(0.95, 0.85, 0.8); // nariz pequeña y baja
  for (const x of [-0.425, 0.425]) { // orejas con interior
    add(new THREE.SphereGeometry(0.09, 14, 10), skinM, [x, -0.02, 0], p.head).scale.set(0.45, 1, 0.9);
    add(new THREE.SphereGeometry(0.05, 10, 8), new THREE.MeshPhysicalMaterial({ color: '#d98d6e', roughness: 0.6 }), [x * 1.025, -0.02, 0.01], p.head).scale.set(0.3, 1, 0.8);
  }
  // Cuello ancho + cuello de camisa
  const colM = new THREE.MeshPhysicalMaterial({ color: '#fff4e0', roughness: 0.6 });
  add(new THREE.TorusGeometry(0.15, 0.05, 10, 28), colM, [0, 1.6, -0.01], g, [Math.PI / 2 + 0.1, 0, 0]);
  for (const x of [-0.1, 0.1]) { const fl = add(new THREE.SphereGeometry(0.09, 12, 10), colM, [x, 1.58, 0.15], g); fl.scale.set(1.1, 0.35, 0.9); fl.rotation.set(0.5, 0, x < 0 ? 0.5 : -0.5); } // solapas de polo
  add(new THREE.BoxGeometry(0.014, 0.3, 0.01), mat('#c9561a', 0.6), [0, 1.37, 0.345], g); // tapeta
  for (const y of [1.5, 1.38, 1.26]) add(new THREE.SphereGeometry(0.018, 8, 6), colM, [0, y, 0.35], g);
  // Pelo: volumen alto y hacia atrás; la frente y la cara quedan libres
  const hairTop = add(new THREE.SphereGeometry(0.5, 40, 24, 0, Math.PI * 2, 0, Math.PI * 0.46), hairM, [0, 0.06, -0.05], p.head); hairTop.rotation.x = -0.36; hairTop.scale.set(1.0, 1.0, 1.0);
  add(new THREE.SphereGeometry(0.485, 36, 22, Math.PI, Math.PI, Math.PI * 0.22, Math.PI * 0.5), hairM, [0, 0.0, -0.04], p.head); // nuca (mitad trasera)
  for (const ph of [-0.28 * Math.PI, 0.72 * Math.PI]) add(new THREE.SphereGeometry(0.49, 24, 16, ph, Math.PI * 0.56, Math.PI * 0.22, Math.PI * 0.3), hairM, [0, 0.0, -0.04], p.head); // patillas/laterales
  // Flequillo: tres mechones aplanados sobre la frente, por encima de las cejas
  for (const [x, y, r, rz] of [[-0.2, 0.3, 0.17, 0.5], [0.0, 0.33, 0.19, 0.0], [0.2, 0.3, 0.17, -0.5]]) { const m = add(new THREE.SphereGeometry(r, 18, 12), hairM, [x, y, 0.36], p.head); m.scale.set(1.15, 0.55, 0.7); m.rotation.set(-0.5, 0, rz); }
  // Ojos: esclerótica + iris color avellana + pupila + brillos + párpado y ceja arqueada
  const eyeM = new THREE.MeshPhysicalMaterial({ color: '#ffffff', roughness: 0.2, clearcoat: 0.6 });
  const irisM = new THREE.MeshPhysicalMaterial({ color: '#6b4426', roughness: 0.25, clearcoat: 0.8 });
  const pupM = new THREE.MeshPhysicalMaterial({ color: '#150d08', roughness: 0.2 });
  const hiM = new THREE.MeshBasicMaterial({ color: '#ffffff' });
  for (const [k, x] of [['eyeL', -0.165], ['eyeR', 0.165]]) {
    const e = new THREE.Group(); e.position.set(x, 0.04, 0.395); p.head.add(e); p[k] = e;
    add(new THREE.SphereGeometry(0.09, 22, 16), eyeM, [0, 0, 0], e).scale.set(1, 1.05, 0.5);
    add(new THREE.SphereGeometry(0.058, 18, 14), irisM, [0, -0.003, 0.03], e).scale.set(1, 1, 0.5);
    add(new THREE.SphereGeometry(0.03, 14, 10), pupM, [0, -0.003, 0.055], e).scale.set(1, 1, 0.4);
    add(new THREE.SphereGeometry(0.016, 8, 6), hiM, [0.022, 0.025, 0.075], e);
    add(new THREE.SphereGeometry(0.008, 8, 6), hiM, [-0.018, -0.02, 0.07], e);
    const brow = add(new THREE.CapsuleGeometry(0.014, 0.1, 4, 8), hairM, [x, 0.04 + 0.145, 0.425], p.head, [0, 0, Math.PI / 2 + (x < 0 ? -0.18 : 0.18)]); brow.scale.set(1, 1, 0.8);
    add(new THREE.TorusGeometry(0.075, 0.009, 6, 16, Math.PI), new THREE.MeshPhysicalMaterial({ color: '#7a4b38', roughness: 0.6 }), [0, 0.0, 0.04], e); // línea del párpado superior
  }
  for (const x of [-0.235, 0.235]) { const c = add(new THREE.SphereGeometry(0.07, 12, 10), new THREE.MeshPhysicalMaterial({ color: '#ff8f9a', roughness: 0.6, transparent: true, opacity: 0.5 }), [x, -0.13, 0.37], p.head); c.scale.z = 0.3; }
  // Boca: interior oscuro con lengua + labios curvos de sonrisa
  p.mouth = add(new THREE.SphereGeometry(0.09, 18, 12), new THREE.MeshPhysicalMaterial({ color: '#7a2228', roughness: 0.4 }), [0, -0.21, 0.405], p.head); p.mouth.scale.set(1.15, 0.3, 0.4);
  add(new THREE.BoxGeometry(0.1, 0.035, 0.03), new THREE.MeshPhysicalMaterial({ color: '#ffffff', roughness: 0.3 }), [0, 0.055, 0.07], p.mouth); // dientes
  add(new THREE.SphereGeometry(0.05, 12, 8), new THREE.MeshPhysicalMaterial({ color: '#e0707a', roughness: 0.5 }), [0, -0.035, 0.025], p.mouth).scale.set(1.1, 0.7, 0.8); // lengua
  const smile = add(new THREE.TorusGeometry(0.13, 0.012, 8, 20, Math.PI * 0.55), new THREE.MeshPhysicalMaterial({ color: '#b8584f', roughness: 0.5 }), [0, -0.12, 0.4], p.head); smile.rotation.z = Math.PI * 1.5 - Math.PI * 0.275; smile.scale.set(1, 0.8, 0.5);
  if (o.glasses) for (const x of [-0.16, 0.16]) { const r = new THREE.Mesh(new THREE.TorusGeometry(0.1, 0.016, 8, 24), mat('#222')); r.position.set(x, 0.05, 0.44); p.head.add(r); }
  g.userData = p; g.scale.setScalar(o.scale || 1);
  return g;
}

function dog(o) {
  const g = new THREE.Group(), p = {}, c = o.color || '#d99a4e', c2 = o.color2 || '#a8672b';
  g.add(mesh(new THREE.CapsuleGeometry(0.3, 0.6, 6, 14), c, [0, 0.55, 0])).rotation.z = Math.PI / 2;
  p.head = new THREE.Group(); p.head.position.set(0.62, 0.95, 0); g.add(p.head);
  p.head.add(mesh(new THREE.SphereGeometry(0.3, 20, 14), c));
  p.head.add(mesh(new THREE.BoxGeometry(0.28, 0.18, 0.24), '#f1d6b0', [0.28, -0.08, 0]));
  p.head.add(mesh(new THREE.SphereGeometry(0.06, 8, 8), '#111', [0.43, 0.0, 0], false));
  for (const z of [-0.12, 0.12]) { p.head.add(mesh(new THREE.SphereGeometry(0.045, 8, 8), '#111', [0.22, 0.1, z], false)); p.head.add(mesh(new THREE.BoxGeometry(0.1, 0.3, 0.1), c2, [-0.05, 0.1, z * 2.1])); }
  p.mouth = mesh(new THREE.BoxGeometry(0.22, 0.05, 0.16), '#5a1f1f', [0.3, -0.19, 0], false); p.head.add(p.mouth);
  p.tail = new THREE.Group(); p.tail.position.set(-0.68, 0.75, 0); p.tail.add(mesh(new THREE.CapsuleGeometry(0.06, 0.4, 4, 8), c2, [-0.1, 0.18, 0])); p.tail.children[0].rotation.z = 0.5; g.add(p.tail);
  for (const [x, z] of [[-0.35, -0.18], [-0.35, 0.18], [0.35, -0.18], [0.35, 0.18]]) g.add(mesh(new THREE.CylinderGeometry(0.08, 0.08, 0.4, 8), c2, [x, 0.2, z]));
  g.userData = p; g.scale.setScalar(o.scale || 1);
  return g;
}

function octopus(o) {
  const g = new THREE.Group(), p = {}, c = o.color || '#ff6f8f';
  p.head = new THREE.Group(); p.head.position.y = 1.0; g.add(p.head);
  const m = mesh(new THREE.SphereGeometry(0.6, 24, 18), c); m.scale.y = 1.15; p.head.add(m);
  for (const x of [-0.22, 0.22]) { p.head.add(mesh(new THREE.SphereGeometry(0.13, 12, 10), '#fff', [x, 0.0, 0.5], false)); p.head.add(mesh(new THREE.SphereGeometry(0.06, 10, 8), '#111', [x, 0.0, 0.62], false)); }
  p.mouth = mesh(new THREE.SphereGeometry(0.07, 10, 8), '#7a2040', [0, -0.22, 0.58], false); p.head.add(p.mouth);
  p.legs = [];
  for (let i = 0; i < 8; i++) {
    const a = i / 8 * Math.PI * 2, leg = new THREE.Group(); leg.position.set(Math.cos(a) * 0.4, 0.5, Math.sin(a) * 0.4); leg.rotation.y = -a;
    const seg = mesh(new THREE.CapsuleGeometry(0.1, 0.55, 4, 8), c, [0.2, -0.1, 0]); seg.rotation.z = -1.0; leg.add(seg); g.add(leg); p.legs.push(leg);
  }
  // corazones
  p.hearts = [];
  if (o.hearts) for (const [x, y] of [[-0.35, 2.0], [0.35, 2.0], [0, 2.3]]) { const h = mesh(new THREE.SphereGeometry(0.11, 12, 10), '#ff2a4d', [x, y, 0.1], false); g.add(h); p.hearts.push(h); }
  g.userData = p; g.scale.setScalar(o.scale || 1);
  return g;
}

function prop(o) {
  const s = o.size || [1, 1, 1], c = o.color || '#ffcc33';
  let geo;
  switch (o.shape) {
    case 'sphere': geo = new THREE.SphereGeometry(s[0] / 2, 24, 18); break;
    case 'cone': geo = new THREE.ConeGeometry(s[0] / 2, s[1], 16); break;
    case 'cylinder': geo = new THREE.CylinderGeometry(s[0] / 2, s[0] / 2, s[1], 20); break;
    case 'heart': geo = new THREE.SphereGeometry(s[0] / 2, 16, 12); break;
    default: geo = new THREE.BoxGeometry(...s);
  }
  const g = new THREE.Group(); const pm = mesh(geo, c, [0, s[1] ? s[1] / 2 : 0.5, 0]); pm.material = pm.material.clone(); /* material propio: mat() comparte caché por color */ g.add(pm); g.userData = { m: pm }; return g;
}

function car(o) {
  const g = new THREE.Group(), c = o.color || '#e0574f';
  g.add(mesh(new THREE.BoxGeometry(2.8, 0.7, 1.4), c, [0, 0.65, 0]));
  g.add(mesh(new THREE.BoxGeometry(1.5, 0.65, 1.3), c, [-0.15, 1.3, 0]));
  g.add(mesh(new THREE.BoxGeometry(1.2, 0.42, 1.32), '#bfe6ff', [-0.15, 1.32, 0]));
  g.add(mesh(new THREE.BoxGeometry(0.1, 0.25, 0.3), '#fff6a0', [1.4, 0.7, 0.45], false));
  g.add(mesh(new THREE.BoxGeometry(0.1, 0.25, 0.3), '#fff6a0', [1.4, 0.7, -0.45], false));
  for (const x of [-0.9, 0.9]) for (const z of [-0.72, 0.72]) { const w = mesh(new THREE.CylinderGeometry(0.33, 0.33, 0.22, 18), '#222', [x, 0.33, z]); w.rotation.x = Math.PI / 2; g.add(w); }
  g.userData = {}; g.scale.setScalar(o.scale || 1); return g;
}
function bolt(o) {
  const g = new THREE.Group(), pts = [[0, 7], [0.5, 5.6], [-0.3, 4.6], [0.4, 3.4], [-0.2, 2.4], [0.2, 1.6]];
  for (let i = 0; i < pts.length - 1; i++) {
    const [x0, y0] = pts[i], [x1, y1] = pts[i + 1], len = Math.hypot(x1 - x0, y1 - y0);
    const m = new THREE.Mesh(new THREE.BoxGeometry(0.22, len + 0.1, 0.22), new THREE.MeshBasicMaterial({ color: '#fff36b' }));
    m.position.set((x0 + x1) / 2, (y0 + y1) / 2, 0); m.rotation.z = Math.atan2(x1 - x0, y1 - y0) * -1; g.add(m);
  }
  g.add(new THREE.PointLight('#fff2a0', 30, 15)); g.userData = {}; return g;
}
// Microondas reconocible: caja metálica, puerta con ventana oscura, panel con display y botones,
// plato de fondo y tres anillos de ondas (anim 'cook') que salen de la puerta.
function microwave(o) {
  const g = new THREE.Group(), p = {}, c = o.color || '#d9dce1';
  const steel = new THREE.MeshPhysicalMaterial({ color: c, metalness: 0.75, roughness: 0.3, clearcoat: 0.2 });
  const body = new THREE.Mesh(new RoundedBoxGeometry(2.0, 1.2, 1.3, 4, 0.05), steel);
  body.position.y = 0.6; body.castShadow = body.receiveShadow = true; g.add(body);
  for (const [x, z] of [[-0.8, -0.5], [0.8, -0.5], [-0.8, 0.5], [0.8, 0.5]]) g.add(mesh(new THREE.CylinderGeometry(0.06, 0.07, 0.05, 12), '#1f2937', [x, 0.025, z]));
  // Puerta: marco metálico y cristal oscuro con brillo
  g.add(mesh(new THREE.BoxGeometry(1.36, 0.92, 0.03), new THREE.MeshPhysicalMaterial({ color: '#7d828a', metalness: 0.6, roughness: 0.45 }), [-0.2, 0.6, 0.665]));
  const glass = new THREE.MeshPhysicalMaterial({ color: '#0d1116', roughness: 0.04, metalness: 0.2, clearcoat: 1, clearcoatRoughness: 0.03, emissive: '#ffb366', emissiveIntensity: 0 });
  p.glass = new THREE.Mesh(new THREE.BoxGeometry(1.2, 0.78, 0.03), glass); p.glass.position.set(-0.2, 0.6, 0.69); g.add(p.glass);
  // Plato giratorio
  const plate = new THREE.Mesh(new THREE.CylinderGeometry(0.4, 0.4, 0.03, 40), mat('#f3f4f6', 0.25)); plate.position.set(-0.2, 0.22, 0.2); g.add(plate);
  // Panel de mandos oscuro con display
  g.add(mesh(new THREE.BoxGeometry(0.5, 1.0, 0.04), '#1c1f24', [0.75, 0.6, 0.675]));
  const disp = new THREE.MeshStandardMaterial({ color: '#052e16', emissive: '#22c55e', emissiveIntensity: 0.9 });
  p.display = new THREE.Mesh(new THREE.BoxGeometry(0.34, 0.18, 0.03), disp); p.display.position.set(0.75, 0.92, 0.7); g.add(p.display);
  for (const y of [0.62, 0.45, 0.28]) g.add(mesh(new THREE.BoxGeometry(0.3, 0.1, 0.04), '#4b5563', [0.75, y, 0.7]));
  // Rejilla de ventilación superior
  for (let i = 0; i < 9; i++) g.add(mesh(new THREE.BoxGeometry(0.9, 0.012, 0.05), '#2b2f36', [-0.2, 1.205, -0.45 + i * 0.11]));
  p.rings = [0, 1, 2].map(() => {
    const m = new THREE.Mesh(new THREE.TorusGeometry(0.5, 0.035, 8, 40), new THREE.MeshBasicMaterial({ color: '#ff9a2e', transparent: true, opacity: 0 }));
    m.position.set(-0.2, 0.6, 0.8); g.add(m); return m;
  });
  g.userData = p; return g;
}

// Molécula de agua: O (δ−, rojo) con dos H (δ+, azul) en V, ángulo de 104,5º.
function molecule(o) {
  const g = new THREE.Group(), p = {};
  g.add(mesh(new THREE.SphereGeometry(0.3, 24, 18), '#ef4444', [0, 0, 0]));
  const half = 52.25 * Math.PI / 180, L = 0.55;
  for (const d of [new THREE.Vector3(-Math.sin(half), Math.cos(half), 0), new THREE.Vector3(Math.sin(half), Math.cos(half), 0)]) {
    g.add(mesh(new THREE.SphereGeometry(0.17, 20, 14), '#93c5fd', d.clone().multiplyScalar(L).toArray()));
    const b = mesh(new THREE.CylinderGeometry(0.05, 0.05, L, 10), '#e5e7eb', d.clone().multiplyScalar(L / 2).toArray());
    b.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), d.clone().normalize()); g.add(b);
  }
  g.userData = p; return g;
}
// Cuenco (sopa o tupper de plástico). Con anim 'hot' la sopa se calienta (color) y suelta vapor.
function bowl(o) {
  const g = new THREE.Group(), p = {};
  const pts = [[0, 0], [0.35, 0], [0.55, 0.1], [0.7, 0.45], [0.72, 0.5], [0.66, 0.5], [0.52, 0.42], [0.3, 0.08], [0, 0.08]].map(([r, y]) => new THREE.Vector2(r, y));
  const bm = new THREE.Mesh(new THREE.LatheGeometry(pts, 40), new THREE.MeshPhysicalMaterial({ color: o.color || '#f4f1ea', roughness: o.plastic ? 0.35 : 0.2, clearcoat: 0.6, side: THREE.DoubleSide }));
  bm.castShadow = bm.receiveShadow = true; g.add(bm);
  if (!o.plastic) {
    p.soup = new THREE.Mesh(new THREE.CylinderGeometry(0.62, 0.56, 0.05, 40), new THREE.MeshPhysicalMaterial({ color: '#c9a27a', roughness: 0.3, clearcoat: 0.8 }));
    p.soup.position.y = 0.38; g.add(p.soup);
    for (const [x, z] of [[-0.2, 0.1], [0.15, -0.2], [0.25, 0.2]]) g.add(mesh(new THREE.SphereGeometry(0.07, 12, 10), '#6dbb4a', [x, 0.42, z], false));
  }
  p.steam = [0, 1, 2, 3, 4, 5].map(i => { const m = new THREE.Mesh(new THREE.SphereGeometry(0.11, 12, 10), new THREE.MeshBasicMaterial({ color: '#ffffff', transparent: true, opacity: 0 })); m.userData.i = i; g.add(m); return m; });
  g.userData = p; g.scale.setScalar(o.scale || 1); return g;
}

// Magnetrón: cuerpo oscuro, aletas de cobre, imanes a los lados y antena que emite ondas.
function magnetron(o) {
  const g = new THREE.Group(), p = {};
  g.add(mesh(new THREE.CylinderGeometry(0.5, 0.5, 1.0, 32), '#374151', [0, 0.5, 0]));
  for (let i = 0; i < 9; i++) g.add(mesh(new THREE.CylinderGeometry(0.72, 0.72, 0.035, 32), '#c8782d', [0, 0.08 + i * 0.11, 0]));
  g.add(mesh(new THREE.BoxGeometry(0.35, 0.9, 0.7), '#ef4444', [-0.95, 0.5, 0]));
  g.add(mesh(new THREE.BoxGeometry(0.35, 0.9, 0.7), '#3b82f6', [0.95, 0.5, 0]));
  g.add(mesh(new THREE.CylinderGeometry(0.2, 0.2, 0.25, 20), '#9ca3af', [0, 1.1, 0]));
  g.add(mesh(new THREE.CylinderGeometry(0.06, 0.06, 0.6, 12), '#e5e7eb', [0, 1.5, 0]));
  p.rings = [0, 1, 2, 3].map(() => { const m = new THREE.Mesh(new THREE.TorusGeometry(0.5, 0.04, 8, 40), new THREE.MeshBasicMaterial({ color: '#ff9a2e', transparent: true, opacity: 0 })); m.rotation.x = Math.PI / 2; m.position.y = 1.6; g.add(m); return m; });
  g.userData = p; g.scale.setScalar(o.scale || 1); return g;
}

// Corte de un alimento: cáscara que se calienta rápido y centro que tarda (conducción).
function corte(o) {
  const g = new THREE.Group(), p = {};
  p.shell = mesh(new THREE.BoxGeometry(2.4, 1.3, 0.6), '#ffffff', [0, 0.65, 0]); p.shell.material = p.shell.material.clone(); p.shell.material.color.set('#ef6a1a'); g.add(p.shell);
  p.core = mesh(new THREE.BoxGeometry(1.4, 0.6, 0.62), '#ffffff', [0, 0.65, 0.01]); p.core.material = p.core.material.clone(); p.core.material.color.set('#f3e3b0'); g.add(p.core);
  p.waves = [];
  for (const side of [-1, 1]) for (let i = 0; i < 3; i++) {
    const w = new THREE.Mesh(new THREE.SphereGeometry(0.2, 12, 10), new THREE.MeshBasicMaterial({ color: '#ff9a2e', transparent: true, opacity: 0 }));
    w.userData = { side, i }; g.add(w); p.waves.push(w);
  }
  g.userData = p; g.scale.setScalar(o.scale || 1); return g;
}
// ---------- física: bombilla, red de átomos, energía ----------
const hash = n => { const s = Math.sin(n * 127.1 + 311.7) * 43758.5453; return s - Math.floor(s); };
const smooth = x => { x = Math.max(0, Math.min(1, x)); return x * x * (3 - 2 * x); };
const tmpC = new THREE.Color(), tmpC2 = new THREE.Color();
const HEAT = [[0, '#2b2d36'], [0.22, '#6a0e06'], [0.45, '#e0390d'], [0.7, '#ff9a2a'], [0.88, '#ffd27a'], [1, '#fff3d6']].map(([k, c]) => [k, new THREE.Color(c)]);
function heatColor(h, out) { // rampa de color de un metal al calentarse: gris, rojo, naranja, amarillo, blanco cálido
  h = Math.max(0, Math.min(1, h));
  for (let i = 1; i < HEAT.length; i++) if (h <= HEAT[i][0]) return out.copy(HEAT[i - 1][1]).lerp(HEAT[i][1], (h - HEAT[i - 1][0]) / (HEAT[i][0] - HEAT[i - 1][0]));
  return out.copy(HEAT[HEAT.length - 1][1]);
}
const heatOf = (a, t) => { const h = a.spec.heat; if (h == null) return 0; if (typeof h === 'number') return h; const t0 = h.t0 ?? 0, t1 = h.t1 ?? a.dur; return h.from + (h.to - h.from) * smooth((t - t0) / Math.max(0.01, t1 - t0)); };
const tex2d = (name, w, h, draw) => { if (texCache[name]) return texCache[name]; const c = document.createElement('canvas'); c.width = w; c.height = h; draw(c.getContext('2d'), w, h); const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return (texCache[name] = t); };
const glowTex = () => tex2d('glow', 128, 128, (x, w) => { const g = x.createRadialGradient(w / 2, w / 2, 0, w / 2, w / 2, w / 2); g.addColorStop(0, 'rgba(255,255,255,1)'); g.addColorStop(0.25, 'rgba(255,255,255,0.55)'); g.addColorStop(1, 'rgba(255,255,255,0)'); x.fillStyle = g; x.fillRect(0, 0, w, w); });
const ringTex = () => tex2d('ring', 256, 256, (x, w) => { const g = x.createRadialGradient(w / 2, w / 2, w * 0.30, w / 2, w / 2, w / 2); g.addColorStop(0, 'rgba(255,255,255,0)'); g.addColorStop(0.7, 'rgba(255,255,255,0.9)'); g.addColorStop(1, 'rgba(255,255,255,0)'); x.fillStyle = g; x.fillRect(0, 0, w, w); });
const labelTex = (text, color) => tex2d('lbl' + text + color, 512, 128, (x, w, h) => { x.font = '900 84px Epilogue, Instrument Sans, sans-serif'; x.textAlign = 'center'; x.textBaseline = 'middle'; x.lineWidth = 16; x.strokeStyle = '#000'; x.lineJoin = 'round'; x.strokeText(text, w / 2, h / 2 + 4); x.fillStyle = color; x.fillText(text, w / 2, h / 2 + 4); });
const spr = (map, color, scale, op = 1) => { const s = new THREE.Sprite(new THREE.SpriteMaterial({ map, color, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, opacity: op, toneMapped: false })); s.scale.setScalar(scale); return s; };
const glow = (color, scale, op) => spr(glowTex(), color, scale, op);
function cylBetween(A, B, r, material) {
  const d = B.clone().sub(A), m = new THREE.Mesh(new THREE.CylinderGeometry(r, r, d.length(), 10), material);
  m.position.copy(A).lerp(B, 0.5); m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), d.normalize()); return m;
}
const metalM = (c, r = 0.3) => new THREE.MeshStandardMaterial({ color: c, metalness: 0.9, roughness: r });

// Bombilla de filamento: vidrio, casquillo roscado, soporte con dos hilos y filamento en espiral (centro del filamento = origen).
const FIL = { xL: -0.6, xR: 0.6, y: 1.1, R: 0.1, N: 10, tube: 0.03 };
const filPoint = (s, out) => out.set(FIL.xL + (FIL.xR - FIL.xL) * s, FIL.y + FIL.R * Math.cos(2 * Math.PI * FIL.N * s), FIL.R * Math.sin(2 * Math.PI * FIL.N * s));
function bulb(o) {
  const g = new THREE.Group(), p = {}, inner = new THREE.Group(); inner.position.y = -FIL.y; g.add(inner);
  const V = (x, y, z = 0) => new THREE.Vector3(x, y, z);
  // vidrio
  const prof = [[0.40, -0.9], [0.42, -0.6], [0.5, -0.3], [0.68, -0.05], [0.88, 0.2], [1.02, 0.45], [1.09, 0.75], [1.08, 1.05], [0.98, 1.4], [0.78, 1.75], [0.5, 1.95], [0.2, 2.02], [0.0, 2.04]].map(([r, y]) => new THREE.Vector2(r, y));
  const glassM = new THREE.MeshPhysicalMaterial({ color: '#d6e9ff', roughness: 0.04, transparent: true, opacity: 0.17, clearcoat: 1, clearcoatRoughness: 0.03, side: THREE.DoubleSide, depthWrite: false, envMapIntensity: 1.7 });
  const glass = new THREE.Mesh(new THREE.LatheGeometry(new THREE.SplineCurve(prof).getPoints(64), 64), glassM); glass.renderOrder = 5; inner.add(glass);
  // casquillo
  const alu = metalM('#c9ced6', 0.3);
  const base = new THREE.Mesh(new THREE.CylinderGeometry(0.43, 0.43, 0.62, 48), alu); base.position.y = -1.2; inner.add(base);
  for (const y of [-0.98, -1.12, -1.26, -1.4]) { const r = new THREE.Mesh(new THREE.TorusGeometry(0.435, 0.05, 10, 48), alu); r.rotation.x = Math.PI / 2; r.position.y = y; inner.add(r); }
  const cer = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.34, 0.12, 32), new THREE.MeshStandardMaterial({ color: '#23242a', roughness: 0.6 })); cer.position.y = -1.57; inner.add(cer);
  const tip = new THREE.Mesh(new THREE.CylinderGeometry(0.13, 0.15, 0.1, 24), alu); tip.position.y = -1.67; inner.add(tip);
  // soporte de vidrio y hilos conductores
  const stemM = glassM.clone(); stemM.opacity = 0.4; stemM.side = THREE.FrontSide;
  const stem = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.09, 1.3, 24), stemM); stem.position.y = -0.25; inner.add(stem);
  const flare = new THREE.Mesh(new THREE.CylinderGeometry(0.17, 0.09, 0.3, 24), stemM); flare.position.y = 0.55; inner.add(flare);
  const cu = metalM('#c9884a', 0.35);
  for (const sx of [-1, 1]) {
    inner.add(cylBetween(V(sx * 0.05, -1.15), V(sx * 0.06, 0.4), 0.022, cu));
    inner.add(cylBetween(V(sx * 0.06, 0.4), V(sx * 0.6, FIL.y), 0.022, cu));
    const knob = new THREE.Mesh(new THREE.SphereGeometry(0.045, 14, 10), cu); knob.position.set(sx * 0.6, FIL.y, 0); inner.add(knob);
  }
  // filamento: dos mitades (cada una gira desde su extremo si se rompe)
  p.fm = new THREE.MeshStandardMaterial({ color: '#4a4b55', metalness: 0.85, roughness: 0.35, emissive: '#000000', emissiveIntensity: 0 });
  const tmp = new THREE.Vector3();
  const half = (s0, s1, pivotX) => {
    const pts = []; for (let i = 0; i <= 140; i++) { filPoint(s0 + (s1 - s0) * i / 140, tmp); pts.push(V(tmp.x - pivotX, tmp.y - FIL.y, tmp.z)); }
    const grp = new THREE.Group(); grp.position.set(pivotX, FIL.y, 0);
    grp.add(new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 280, FIL.tube, 10), p.fm)); inner.add(grp); return grp;
  };
  p.halfL = half(0, 0.5, FIL.xL); p.halfR = half(0.5, 1, FIL.xR);
  // halos y luz
  p.halo = glow('#ff8a30', 3, 0); p.halo.position.set(0, FIL.y, 0); inner.add(p.halo);
  p.halo2 = glow('#ff8a30', 8, 0); p.halo2.position.set(0, FIL.y, -0.3); inner.add(p.halo2);
  p.light = new THREE.PointLight('#ffb870', 0, 12, 1.5); p.light.position.set(0, FIL.y, 0.15); inner.add(p.light);
  // gas
  const nGas = o.gas === 'argon' ? 44 : o.gas === 'aire' ? 26 : 0; p.gas = [];
  for (let i = 0; i < nGas; i++) {
    let obj;
    if (o.gas === 'argon') obj = new THREE.Mesh(new THREE.SphereGeometry(0.065, 16, 12), new THREE.MeshStandardMaterial({ color: '#a79bff', emissive: '#6c5cff', emissiveIntensity: 0.9, roughness: 0.3 }));
    else { obj = new THREE.Group(); const m = new THREE.MeshStandardMaterial({ color: '#ff7a63', emissive: '#ff3b20', emissiveIntensity: 0.5, roughness: 0.4 }); for (const sx of [-1, 1]) { const q = new THREE.Mesh(new THREE.SphereGeometry(0.045, 14, 10), m); q.position.x = sx * 0.05; obj.add(q); } }
    inner.add(obj); p.gas.push({ obj, sp: 1.1 + hash(i * 1.7) * 1.3, a: hash(i * 3.1) * 6.28, b: hash(i * 5.3) * 6.28, c: hash(i * 7.9) * 6.28 });
  }
  // electrones circulando por los hilos y el filamento
  if (o.flow) {
    p.path = [[V(-0.05, -0.9), V(-0.06, 0.4)], [V(-0.06, 0.4), V(FIL.xL, FIL.y)], 'fil', [V(FIL.xR, FIL.y), V(0.06, 0.4)], [V(0.06, 0.4), V(0.05, -0.9)]];
    const hl = Math.hypot(FIL.xR - FIL.xL, 2 * Math.PI * FIL.R * FIL.N);
    p.segLen = p.path.map(s => s === 'fil' ? hl : s[0].distanceTo(s[1])); p.total = p.segLen.reduce((a, b) => a + b, 0);
    p.el = []; for (let i = 0; i < 16; i++) { const e = glow('#5ee7ff', 0.3, 1); inner.add(e); p.el.push(e); }
  }
  // ondas de calor y fotones
  p.rings = []; for (let i = 0; i < (o.waves || 0); i++) { const r = spr(ringTex(), '#ff7a2a', 1, 0); r.position.set(0, FIL.y, 0.2); inner.add(r); p.rings.push(r); }
  p.photons = []; for (let i = 0; i < (o.photons || 0); i++) { const f = glow('#fff0b0', 0.34, 0); f.position.set(0, FIL.y, 0.2); inner.add(f); p.photons.push(f); }
  p.sparks = []; if (o.fail != null) for (let i = 0; i < 18; i++) { const f = glow('#ffb347', 0.22, 0); inner.add(f); p.sparks.push(f); }
  g.userData = p; return g;
}
function animBulb(a, t) {
  const p = a.parts, s = a.spec;
  let h = heatOf(a, t), boost = 1, charK = 0, k = -1;
  if (s.fail != null) {
    if (t >= s.fail) { k = t - s.fail; h = Math.max(0, 1 - k / 0.7); charK = smooth(k / 0.6); }
    else if (t >= s.fail - 0.5) { h = 1; boost = 1.7 + 0.6 * Math.sin(t * 70); }
  }
  heatColor(h, tmpC);
  p.fm.emissive.copy(tmpC); p.fm.emissiveIntensity = h < 0.04 ? 0 : (0.5 + 1.8 * h) * boost;
  p.fm.color.set('#4a4b55').lerp(tmpC, Math.min(1, h * 1.2)); if (charK) p.fm.color.lerp(tmpC2.set('#141416'), charK);
  const showHalo = s.halo !== false;
  p.halo.material.color.copy(tmpC); p.halo.scale.setScalar(1.6 + 3.4 * h); p.halo.material.opacity = showHalo ? Math.min(1, h * h * 1.1) * (boost > 1 ? 1.2 : 1) : 0;
  p.halo2.material.opacity = showHalo ? h * h * 0.42 : 0; p.halo2.material.color.copy(tmpC).lerp(tmpC2.set('#ff8a30'), 0.5);
  p.light.intensity = 7 * h * boost; p.light.color.copy(tmpC).lerp(tmpC2.set('#ffb870'), 0.4);
  // filamento roto: las dos mitades cuelgan de sus extremos
  const th = k >= 0 ? smooth(k / 0.5) * 1.25 : 0; p.halfL.rotation.z = -th; p.halfR.rotation.z = th;
  // gas
  p.gas.forEach((q, i) => {
    const T = t * q.sp; let x = Math.sin(T + q.a), y = Math.sin(T * 1.31 + q.b), z = Math.sin(T * 0.77 + q.c); const L = Math.hypot(x, y, z) / 0.95; if (L > 1) { x /= L; y /= L; z /= L; }
    q.obj.position.set(0.8 * x, 1.15 + 0.78 * y, 0.62 * z); if (q.obj.isGroup) q.obj.rotation.set(T, T * 0.7, 0);
  });
  // electrones por el circuito
  if (p.el) p.el.forEach((e, i) => {
    let d = ((i / p.el.length) + t * 0.2) % 1 * p.total, j = 0; while (j < p.segLen.length - 1 && d > p.segLen[j]) { d -= p.segLen[j]; j++; }
    const f = d / p.segLen[j], sg = p.path[j];
    if (sg === 'fil') filPoint(f, e.position); else e.position.copy(sg[0]).lerp(sg[1], f);
  });
  // ondas de calor (muchas) y fotones (pocos)
  p.rings.forEach((r, i) => { const ph = (t * 0.55 + i / p.rings.length) % 1; r.scale.setScalar(1.6 + ph * 6.5); r.material.opacity = h * (1 - ph) * 0.55; });
  p.photons.forEach((f, i) => { const ph = (t * 0.7 + i / p.photons.length) % 1, ang = hash(i * 2.3) * 6.28 + i; f.position.set(FIL.xR * 0.2 + Math.cos(ang) * (0.5 + ph * 3.2), FIL.y + Math.sin(ang) * (0.5 + ph * 3.2), 0.4); f.material.opacity = h * Math.sin(ph * Math.PI); });
  // chispas al romperse
  p.sparks.forEach((f, i) => {
    if (k < 0) { f.material.opacity = 0; return; }
    const ang = hash(i * 4.1) * 6.28, sp = 1.0 + 2.2 * hash(i * 6.7);
    f.position.set(Math.cos(ang) * sp * k * 0.55, FIL.y + Math.sin(ang) * sp * k * 0.55 - 2.4 * k * k, hash(i) * 0.3); f.material.opacity = Math.max(0, 1 - k / 0.9);
  });
}

// Trozo de hilo de wolframio por dentro: red de átomos que vibran, electrones que chocan y fotones que salen.
const LAT = { NX: 7, NY: 4, NZ: 1, SP: 0.78 };
function filamento(o) {
  const g = new THREE.Group(), p = {};
  const { NX, NY, NZ, SP } = LAT;
  const geo = new THREE.SphereGeometry(0.22, 28, 18); p.atoms = [];
  for (let ix = 0; ix < NX; ix++) for (let iy = 0; iy < NY; iy++) for (let iz = 0; iz < NZ; iz++) {
    const m = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: '#8e9ab8', metalness: 0.65, roughness: 0.35, emissive: '#000', emissiveIntensity: 0 }));
    const home = V3((ix - (NX - 1) / 2) * SP, (iy - (NY - 1) / 2) * SP, (iz - (NZ - 1) / 2) * SP);
    m.position.copy(home); g.add(m); p.atoms.push({ m, home, ix, iy, iz, ph: [hash(ix * 7 + iy * 3 + iz) * 6.28, hash(ix * 5 + iy * 11 + iz * 2) * 6.28, hash(ix + iy * 13 + iz * 5) * 6.28] });
  }
  const tube = new THREE.Mesh(new RoundedBoxGeometry(NX * SP + 0.7, NY * SP + 0.5, NZ * SP + 0.6, 4, 0.35), new THREE.MeshPhysicalMaterial({ color: '#9fd4ff', transparent: true, opacity: 0.07, roughness: 0.1, clearcoat: 1, side: THREE.DoubleSide, depthWrite: false }));
  tube.renderOrder = 4; g.add(tube);
  p.n = o.electrons ?? 10; p.el = [];
  for (let e = 0; e < p.n; e++) {
    const core = new THREE.Mesh(new THREE.SphereGeometry(0.1, 16, 12), new THREE.MeshBasicMaterial({ color: '#7df0ff' }));
    const halo = glow('#4de1ff', 0.55, 0.9); core.add(halo); g.add(core);
    const flash = glow('#ffffff', 1.0, 0); g.add(flash);
    p.el.push({ core, flash, iy: Math.floor(hash(e * 3.1) * NY), iz: Math.floor(hash(e * 5.7) * NZ), ph: hash(e * 9.3) });
  }
  p.glowBack = glow('#ff8a30', 9, 0); p.glowBack.position.z = -1; g.add(p.glowBack);
  p.photons = []; for (let i = 0; i < (o.photons || 0); i++) { const f = glow('#fff0b0', 0.3, 0); g.add(f); p.photons.push(f); }
  g.userData = p; return g;
}
function V3(x, y, z) { return new THREE.Vector3(x, y, z); }
function animFil(a, t) {
  const p = a.parts, { NX, NY, NZ, SP } = LAT, h = heatOf(a, t), CYC = NX + 1, VC = 1.7; // columnas por segundo
  const hit = new Map(); // átomo -> segundos desde el último choque
  p.el.forEach((e, i) => {
    const P = (e.ph * CYC + t * VC) % CYC, c = P - 0.5, k0 = Math.max(0, Math.min(NX - 1, Math.floor(c + 0.5)));
    const side = k => (hash(i * 13.3 + k * 2.7) > 0.5 ? 1 : -1) * 0.34;
    const wp = k => V3((k - (NX - 1) / 2) * SP, (e.iy - (NY - 1) / 2) * SP + side(k), (e.iz - (NZ - 1) / 2) * SP);
    let pos;
    if (c < 0) pos = wp(0).add(V3(-(0 - c) * SP, 0, 0));
    else if (c > NX - 1) pos = wp(NX - 1).add(V3((c - (NX - 1)) * SP, 0, 0));
    else { const k = Math.floor(c), f = c - k; pos = wp(k).lerp(wp(Math.min(NX - 1, k + 1)), f); }
    e.core.position.copy(pos);
    const kc = Math.round(c), dist = Math.abs(c - kc), near = kc >= 0 && kc < NX && dist < 0.22;
    e.flash.position.copy(pos); e.flash.material.opacity = near ? (1 - dist / 0.22) * 0.95 : 0; e.flash.scale.setScalar(0.6 + 0.9 * (near ? 1 - dist / 0.22 : 0));
    const ends = c < -0.35 || c > NX - 0.65; e.core.visible = !ends; e.core.children[0].material.opacity = 1;
    for (let k = 0; k < NX; k++) { const dt = ((c - k + CYC) % CYC) / VC; if (c >= k - 0.0 && dt < 1.5) { const id = ((k * NY + e.iy) * NZ + e.iz); hit.set(id, Math.min(hit.get(id) ?? 9, dt)); } }
  });
  heatColor(h, tmpC);
  p.atoms.forEach(A => {
    const id = (A.ix * NY + A.iy) * NZ + A.iz, dt = hit.get(id) ?? 9, kick = 0.2 * Math.exp(-dt / 0.45);
    const amp = 0.012 + 0.11 * h + kick, w = 7 + 14 * h;
    A.m.position.set(A.home.x + amp * Math.sin(w * t + A.ph[0]), A.home.y + amp * Math.sin(w * 1.13 * t + A.ph[1]), A.home.z + amp * Math.sin(w * 0.91 * t + A.ph[2]));
    const mat = A.m.material; mat.color.set('#8e9ab8').lerp(tmpC, Math.min(1, h * 1.3));
    mat.emissive.copy(tmpC); mat.emissiveIntensity = (h < 0.1 ? 0 : 0.25 + 1.5 * h) + kick * 5;
  });
  p.glowBack.material.opacity = h * h * 0.5; p.glowBack.material.color.copy(tmpC);
  p.photons.forEach((f, i) => {
    const A = p.atoms[Math.floor(hash(i * 3.7) * p.atoms.length)], ph = (t * 1.0 + hash(i) ) % 1;
    const d = V3((hash(i * 1.9) - 0.5) * 1.6, (hash(i * 8.3) - 0.5) * 1.6, 0.5 + hash(i * 4.4)).normalize();
    f.position.copy(A.home).addScaledVector(d, 0.3 + ph * 4.2); f.material.opacity = h * Math.sin(ph * Math.PI);
  });
}

// Reparto de la energía: barra pequeña (luz) y barra grande (calor).
function energia(o) {
  const g = new THREE.Group(), p = {}, Wd = 3.0, Ht = 0.5, D = 0.5, fl = 0.1;
  const mk = (w, col, em) => { const grp = new THREE.Group(); const m = new THREE.Mesh(new RoundedBoxGeometry(w, Ht, D, 3, 0.1), new THREE.MeshStandardMaterial({ color: col, emissive: em, emissiveIntensity: 1.1, roughness: 0.45 })); m.position.x = w / 2; grp.add(m); g.add(grp); return grp; };
  p.luz = mk(Wd * fl - 0.04, '#ffe27a', '#ffc93c'); p.luz.position.x = -Wd / 2;
  p.calor = mk(Wd * (1 - fl) - 0.04, '#ff6a2a', '#e0390d'); p.calor.position.x = -Wd / 2 + Wd * fl + 0.04;
  const lab = (txt, col, x) => { const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: labelTex(txt, col), transparent: true, depthWrite: false })); s.scale.set(1.9, 0.475, 1); s.position.set(x, 0.62, 0.3); g.add(s); return s; };
  p.labL = lab('LUZ', '#ffe27a', -Wd / 2 + 0.2); p.labC = lab('CALOR', '#ff8a4a', Wd * 0.2);
  p.labL.position.y = 0.72; p.labL.scale.set(1.5, 0.375, 1);
  g.userData = p; return g;
}
function animEnergia(a, t) {
  const p = a.parts, lt = a.spec.luzT || [-9, -8], ct = a.spec.calorT || [-9, -8];
  const kl = smooth((t - lt[0]) / (lt[1] - lt[0])), kc = smooth((t - ct[0]) / (ct[1] - ct[0]));
  p.luz.scale.x = Math.max(0.001, kl); p.calor.scale.x = Math.max(0.001, kc);
  p.luz.visible = kl > 0.01; p.calor.visible = kc > 0.01; p.labL.material.opacity = kl; p.labC.material.opacity = kc; p.labL.visible = kl > 0.05; p.labC.visible = kc > 0.05;
}

// ---------- física: microondas por dentro ----------
const lab2 = (text, color, fs = 70) => tex2d('l2' + text + color + fs, 512, 128, (x, w, h) => { x.font = `900 ${fs}px Epilogue, Instrument Sans, sans-serif`; x.textAlign = 'center'; x.textBaseline = 'middle'; x.lineWidth = 14; x.strokeStyle = '#000'; x.lineJoin = 'round'; x.strokeText(text, w / 2, h / 2 + 4); x.fillStyle = color; x.fillText(text, w / 2, h / 2 + 4); });
const labelSprite = (text, color, w = 1.9, fs = 70) => { const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: lab2(text, color, fs), transparent: true, depthWrite: false })); s.scale.set(w, w / 4, 1); return s; };
const HW = { W: 3.6, H: 2.4, D: 2.0, MY: 1.6 };
// Interior del microondas (corte frontal): paredes de acero translúcidas, magnetrón en la pared derecha, plato giratorio con cuenco de sopa y ondas.
function horno(o) {
  const g = new THREE.Group(), p = {}, { W, H, D, MY } = HW;
  const wallM = new THREE.MeshPhysicalMaterial({ color: '#9aa6ba', metalness: 0.5, roughness: 0.35, transparent: true, opacity: 0.14, side: THREE.DoubleSide, depthWrite: false });
  const addWall = (w, h, d, x, y, z) => { const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), wallM); m.position.set(x, y, z); m.renderOrder = 4; g.add(m); };
  addWall(W, H, 0.04, 0, H / 2, -D / 2); addWall(0.04, H, D, -W / 2, H / 2, 0); addWall(0.04, H, D, W / 2, H / 2, 0); addWall(W, 0.04, D, 0, H, 0);
  const floor = new THREE.Mesh(new THREE.BoxGeometry(W, 0.06, D), new THREE.MeshStandardMaterial({ color: '#1e2431', metalness: 0.6, roughness: 0.5 })); floor.position.y = -0.03; g.add(floor);
  const edge = metalM('#d5dbe6', 0.3), E = [];
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) E.push([V3(sx * W / 2, 0, sz * D / 2), V3(sx * W / 2, H, sz * D / 2)]);
  for (const sy of [0, H]) for (const sz of [-1, 1]) E.push([V3(-W / 2, sy, sz * D / 2), V3(W / 2, sy, sz * D / 2)]);
  for (const sy of [0, H]) for (const sx of [-1, 1]) E.push([V3(sx * W / 2, sy, -D / 2), V3(sx * W / 2, sy, D / 2)]);
  for (const [A, B] of E) g.add(cylBetween(A, B, 0.025, edge));
  // magnetrón (cilindro horizontal con aletas de cobre y antena hacia el interior)
  const mg = new THREE.Group(); mg.position.set(W / 2 - 0.05, MY, 0); g.add(mg);
  const dark = new THREE.MeshStandardMaterial({ color: '#3a4352', metalness: 0.7, roughness: 0.4 }), cu = metalM('#d08a3e', 0.3);
  const body = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.3, 0.55, 32), dark); body.rotation.z = Math.PI / 2; body.position.x = -0.3; mg.add(body);
  for (let i = 0; i < 6; i++) { const f = new THREE.Mesh(new THREE.CylinderGeometry(0.46, 0.46, 0.035, 32), cu); f.rotation.z = Math.PI / 2; f.position.x = -0.08 - i * 0.075; mg.add(f); }
  const ant = new THREE.Mesh(new THREE.CylinderGeometry(0.07, 0.07, 0.25, 16), cu); ant.rotation.z = Math.PI / 2; ant.position.x = -0.68; mg.add(ant);
  p.mouth = glow('#ffb02e', 1.5, 0.9); p.mouth.position.set(-0.8, 0, 0); mg.add(p.mouth);
  // plato giratorio, cuenco, sopa
  const bx = o.bowlX ?? -0.2, bz = -0.1;
  const tt = new THREE.Mesh(new THREE.CylinderGeometry(1.0, 1.0, 0.05, 48), new THREE.MeshPhysicalMaterial({ color: '#bfe6ff', transparent: true, opacity: 0.3, roughness: 0.1, clearcoat: 1 })); tt.position.set(bx, 0.1, bz); g.add(tt);
  p.turn = new THREE.Group(); p.turn.position.set(bx, 0.125, bz); g.add(p.turn);
  const pts = [[0, 0], [0.32, 0], [0.5, 0.08], [0.66, 0.4], [0.68, 0.46], [0.62, 0.46], [0.48, 0.38], [0.28, 0.07], [0, 0.07]].map(([r, y]) => new THREE.Vector2(r, y));
  p.turn.add(new THREE.Mesh(new THREE.LatheGeometry(pts, 40), new THREE.MeshPhysicalMaterial({ color: '#f1efe8', roughness: 0.25, clearcoat: 0.6, side: THREE.DoubleSide })));
  p.soup = new THREE.Mesh(new THREE.CircleGeometry(0.58, 40), new THREE.MeshStandardMaterial({ color: '#c9a27a', roughness: 0.4, emissive: '#000', emissiveIntensity: 0 })); p.soup.rotation.x = -Math.PI / 2; p.soup.position.y = 0.34; p.turn.add(p.soup);
  p.soupGlow = glow('#ff6a2a', 2.2, 0); p.soupGlow.position.set(bx, 0.7, bz + 0.2); g.add(p.soupGlow);
  p.steam = []; for (let i = 0; i < 9; i++) { const s = glow('#dfe9ff', 0.6, 0); g.add(s); p.steam.push(s); }
  p.bx = bx; p.bz = bz;
  // bandeja de plástico (las ondas la atraviesan y no se calienta)
  if (o.plastic) { const tr = new THREE.Mesh(new THREE.CylinderGeometry(0.42, 0.42, 0.05, 32), new THREE.MeshStandardMaterial({ color: '#4aa8ff', roughness: 0.35 })); tr.position.set(-1.3, 0.15, 0.55); g.add(tr); const rim = new THREE.Mesh(new THREE.TorusGeometry(0.42, 0.035, 10, 32), new THREE.MeshStandardMaterial({ color: '#4aa8ff', roughness: 0.35 })); rim.rotation.x = Math.PI / 2; rim.position.set(-1.3, 0.2, 0.55); g.add(rim); p.tray = V3(-1.3, 0.2, 0.55); }
  // ondas: tres líneas de puntos con una senoide que viaja
  p.lines = []; const NL = o.waves ? (o.plastic ? 3 : 3) : 0;
  for (let l = 0; l < NL; l++) {
    const through = o.plastic && l === 2;
    const aim = through ? V3(-W / 2 + 0.05, 0.3, 0).sub(V3(W / 2 - 0.85, MY - 0.3, 0)) : V3(bx + 0.62, 0.55, bz).sub(V3(W / 2 - 0.85, MY, 0));
    const dir = aim.clone(), L = dir.length(); dir.normalize();
    const perp = V3(-dir.y, dir.x, 0).normalize();
    const S = through ? V3(W / 2 - 0.85, MY - 0.3, 0) : V3(W / 2 - 0.85, MY, 0).addScaledVector(perp, (l - 0.5) * 0.34);
    const dots = []; for (let i = 0; i < 26; i++) { const d = glow(l === 1 ? '#ffd24a' : '#ffb02e', 0.2, 0); g.add(d); dots.push(d); }
    p.lines.push({ S, dir, perp, L, dots, through });
  }
  // salpicaduras y tapa
  if (o.splash != null) { p.drops = []; for (let i = 0; i < 16; i++) { const d = new THREE.Mesh(new THREE.SphereGeometry(0.05, 10, 8), new THREE.MeshStandardMaterial({ color: '#e2501f', emissive: '#a02808', emissiveIntensity: 0.6 })); g.add(d); p.drops.push(d); } }
  if (o.lid != null) { p.lid = new THREE.Group(); const disc = new THREE.Mesh(new THREE.CylinderGeometry(0.74, 0.74, 0.04, 40), new THREE.MeshPhysicalMaterial({ color: '#dfe7f1', transparent: true, opacity: 0.55, roughness: 0.1, clearcoat: 1 })); p.lid.add(disc); const kn = new THREE.Mesh(new THREE.SphereGeometry(0.09, 16, 12), new THREE.MeshStandardMaterial({ color: '#f1efe8' })); kn.position.y = 0.08; p.lid.add(kn); g.add(p.lid); }
  g.userData = p; return g;
}
function animHorno(a, t) {
  const p = a.parts, s = a.spec, h = heatOf(a, t), { W, MY } = HW;
  p.turn.rotation.y = t * 0.9;
  heatColor(0, tmpC); const cold = tmpC2.set('#c9a27a'), hot = new THREE.Color('#e2401f');
  p.soup.material.color.copy(cold).lerp(hot, h); p.soup.material.emissive.set('#ff3a10'); p.soup.material.emissiveIntensity = 0.5 * h;
  p.soupGlow.material.opacity = 0.5 * h * h;
  const on = !!s.waves;
  p.mouth.material.opacity = on ? 0.5 + 0.5 * Math.sin(t * 9) ** 2 : 0.25; p.mouth.scale.setScalar(on ? 1.5 + 0.3 * Math.sin(t * 9) : 1.0);
  p.steam.forEach((m, i) => { const ph = (t * 0.55 + i / p.steam.length) % 1; m.position.set(p.bx + Math.sin(ph * 6 + i * 2) * 0.25, 0.55 + ph * 1.2, p.bz + Math.cos(i * 2.3) * 0.2); m.scale.setScalar(0.5 + ph * 1.1); m.material.opacity = Math.max(0, h - 0.25) * 0.8 * Math.sin(ph * Math.PI) * 0.6; });
  const lam = 0.75, om = 7;
  p.lines.forEach((ln, li) => ln.dots.forEach((d, i) => {
    const f = i / (ln.dots.length - 1), s0 = f * ln.L, y = 0.15 * Math.sin(2 * Math.PI * s0 / lam - om * t);
    d.position.copy(ln.S).addScaledVector(ln.dir, s0).addScaledVector(ln.perp, y);
    const env = Math.min(1, f * 8) * (ln.through ? 1 : 1 - smooth((f - 0.82) / 0.18)); d.material.opacity = env * 0.85;
    d.scale.setScalar(0.1 + 0.07 * Math.abs(Math.sin(2 * Math.PI * s0 / lam - om * t)));
  }));
  if (p.drops) {
    const lidT = s.lid ?? 99, T = s.splash;
    p.drops.forEach((d, i) => {
      const per = 0.9 + 0.5 * hash(i * 3.3), ph = ((t - T) / per + hash(i)) % 1, ang = hash(i * 7.7) * 6.28, v = 0.6 + 1.2 * hash(i * 2.2);
      const ok = t >= T && t < lidT - 0.05 + 0.05 * 0; const k = Math.max(0, ph);
      d.visible = ok; d.position.set(p.bx + Math.cos(ang) * 0.35 * k * v * 1.2, 0.5 + 3.2 * v * k * (1 - k) * 0.55, p.bz + Math.sin(ang) * 0.35 * k * v * 1.2);
    });
  }
  if (p.lid) { const lt = s.lid, k = smooth((t - lt) / 0.45); p.lid.visible = t >= lt - 0.01; p.lid.position.set(p.bx, 0.125 + 0.56 + 1.6 * (1 - k), p.bz); }
}

// Sección de un alimento: celdas de 1 cm; las ondas calientan solo la capa de fuera y el calor va entrando por conducción.
const BL = { NX: 10, NY: 8, S: 0.32 };
function bloque(o) {
  const g = new THREE.Group(), p = {}, { NX, NY, S } = BL; p.cells = [];
  const geo = new RoundedBoxGeometry(S * 0.93, S * 0.93, S * 0.6, 2, 0.05);
  for (let ix = 0; ix < NX; ix++) for (let iy = 0; iy < NY; iy++) {
    const m = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: '#3b6cff', roughness: 0.45, emissive: '#000', emissiveIntensity: 0.4 }));
    m.position.set((ix - (NX - 1) / 2) * S, (iy - (NY - 1) / 2) * S, 0); g.add(m);
    const d = Math.min(ix + 0.5, NX - ix - 0.5, iy + 0.5, NY - iy - 0.5); p.cells.push({ m, d });
  }
  p.dots = []; for (let i = 0; i < 56; i++) { const d = glow('#ffb02e', 0.22, 0); g.add(d); p.dots.push(d); }
  p.br = new THREE.Group(); const w = new THREE.MeshBasicMaterial({ color: '#ffffff' });
  const x0 = -(NX * S) / 2 - 0.22, yT = (NY * S) / 2, yB = yT - 2.4 * S;
  p.br.add(cylBetween(V3(x0, yT, 0.2), V3(x0, yB, 0.2), 0.02, w)); p.br.add(cylBetween(V3(x0 - 0.08, yT, 0.2), V3(x0 + 0.08, yT, 0.2), 0.02, w)); p.br.add(cylBetween(V3(x0 - 0.08, yB, 0.2), V3(x0 + 0.08, yB, 0.2), 0.02, w));
  p.lab1 = labelSprite('unos cm', '#ffffff', 1.3, 74); p.lab1.position.set(x0 + 0.12, yT - 1.2 * S - 0.55, 0.2); p.br.add(p.lab1);
  g.add(p.br);
  p.lab2 = labelSprite('CONDUCCIÓN', '#ffb347', 2.6, 66); p.lab2.position.set(0, 0, 0.5); g.add(p.lab2);
  g.userData = p; return g;
}
function animBloque(a, t) {
  const p = a.parts, { NX, NY, S } = BL, dur = a.dur, tn = Math.min(1, t / dur);
  const e = smooth(t / 1.0), cs = smooth((t - dur * 0.3) / (dur * 0.65));
  const cols = [new THREE.Color('#2f5bff'), new THREE.Color('#d9403f'), new THREE.Color('#ff9a2a'), new THREE.Color('#ffe27a')];
  p.cells.forEach(c => {
    const tau = Math.min(1, e * Math.exp(-c.d / 1.15) + cs * 0.62 * Math.exp(-Math.max(0, c.d - 1.0) / (1.6 + 5 * tn)));
    const k = tau * 3, i0 = Math.min(2, Math.floor(k)); tmpC.copy(cols[i0]).lerp(cols[i0 + 1], k - i0);
    c.m.material.color.copy(tmpC); c.m.material.emissive.copy(tmpC); c.m.material.emissiveIntensity = 0.15 + 0.9 * tau;
  });
  const lim = 2.4 * S;
  p.dots.forEach((d, i) => {
    const side = i % 4, ph = (t * 0.9 + hash(i * 1.7)) % 1, depth = ph * 3.2 * S * 1.0, u = (hash(i * 5.3) - 0.5) * 0.9;
    let x, y; const W2 = NX * S / 2, H2 = NY * S / 2;
    if (side < 2) { x = u * NX * S; y = (side === 0 ? 1 : -1) * (H2 + 0.6 - depth - 0.6 * (1 - ph) * 0.0); }
    else { y = u * NY * S; x = (side === 2 ? 1 : -1) * (W2 + 0.6 - depth); }
    if (side < 2) y = (side === 0 ? 1 : -1) * (H2 + 0.7 - ph * (0.7 + 2.4 * S)); else x = (side === 2 ? 1 : -1) * (W2 + 0.7 - ph * (0.7 + 2.4 * S));
    d.position.set(x, y, 0.35); const f = ph; d.material.opacity = 0.9 * Math.min(1, f * 6) * (1 - smooth((f - 0.62) / 0.38)) * (e > 0.01 ? 1 : 0); d.scale.setScalar(0.26);
  });
  p.br.visible = true; p.lab1.material.opacity = smooth((t - 0.4) / 0.4);
  p.lab2.visible = cs > 0.08; p.lab2.material.opacity = Math.min(1, cs * 3); p.lab2.position.set(0, 0, 0.45); p.lab2.scale.set(2.6, 0.65, 1);
}
// Moléculas de agua en un campo eléctrico (placas ± a los lados): se orientan, se dan la vuelta al cambiar el campo y al rozarse se calientan.
const AG = { SX: 0.95, SY: 1.0 };
function agua(o) {
  const g = new THREE.Group(), p = {}, nc = o.cols || 3, nr = o.rows || 5, { SX, SY } = AG;
  p.nc = nc; p.nr = nr; const XP = nc * SX / 2 + 0.55, YP = nr * SY / 2 + 0.05; p.XP = XP;
  p.plates = [];
  for (const sx of [-1, 1]) {
    const m = new THREE.Mesh(new RoundedBoxGeometry(0.22, nr * SY + 0.1, 0.5, 3, 0.07), new THREE.MeshStandardMaterial({ color: '#888', emissive: '#888', emissiveIntensity: 0.7, roughness: 0.4 })); m.position.set(sx * XP, 0, 0); g.add(m);
    const sp = labelSprite('+', '#ff6a5e', 0.9, 110), sm = labelSprite('−', '#6ea8ff', 0.9, 110);
    for (const q of [sp, sm]) { q.position.set(sx * XP, YP + 0.45, 0.3); g.add(q); }
    p.plates.push({ sx, m, sp, sm });
  }
  p.mols = [];
  const O = new THREE.SphereGeometry(0.2, 22, 16), H = new THREE.SphereGeometry(0.115, 18, 14);
  for (let ix = 0; ix < nc; ix++) for (let iy = 0; iy < nr; iy++) {
    const m = new THREE.Group(), mo = new THREE.MeshStandardMaterial({ color: '#ef4444', roughness: 0.3, emissive: '#000', emissiveIntensity: 0 }), mh = new THREE.MeshStandardMaterial({ color: '#9fc4ff', roughness: 0.3, emissive: '#000', emissiveIntensity: 0 });
    m.add(new THREE.Mesh(O, mo));
    const half = 52.25 * Math.PI / 180, L = 0.32;
    for (const sx of [-1, 1]) { const h = new THREE.Mesh(H, mh); h.position.set(sx * Math.sin(half) * L, Math.cos(half) * L, 0); m.add(h); }
    const home = V3((ix - (nc - 1) / 2) * SX + (iy % 2 ? 0.25 : -0.25), (iy - (nr - 1) / 2) * SY, 0);
    m.position.copy(home); g.add(m);
    const gl = glow('#ff7a2a', 1.3, 0); m.add(gl);
    p.mols.push({ m, mo, mh, gl, home, lag: hash(ix * 5 + iy * 3) * 0.22, th0: (hash(ix * 9 + iy * 4) - 0.5) * 6, ph: hash(ix + iy * 7) * 6.28 });
  }
  g.userData = p; return g;
}
function animAgua(a, t) {
  const p = a.parts, s = a.spec, mode = s.field || 'fast', h = heatOf(a, t);
  const w = mode === 'fast' ? 2 * Math.PI / 0.5 : 2 * Math.PI / 2.0;
  const sig = (tt, lag) => mode === 'static' ? 1 : Math.tanh(5 * Math.sin(w * (tt - lag)));
  const c = sig(t, 0);
  for (const pl of p.plates) {
    const q = pl.sx * c, k = (q + 1) / 2; pl.m.material.color.set('#4a7dff').lerp(tmpC.set('#ff4a3c'), k); pl.m.material.emissive.copy(pl.m.material.color);
    const plus = pl.sx * c > 0; pl.sp.material.opacity = plus ? Math.min(1, Math.abs(c) * 2) : 0; pl.sm.material.opacity = plus ? 0 : Math.min(1, Math.abs(c) * 2);
  }
  const ang = (tt, M) => mode === 'static' ? (M.th0 + (Math.PI / 2 - M.th0) * smooth(tt / 1.6)) : (Math.PI / 2) * sig(tt, M.lag);
  p.mols.forEach(M => {
    const th = ang(t, M), th2 = ang(t - 0.025, M), rate = Math.abs(th - th2) / 0.025;
    const fr = Math.min(1, rate / (mode === 'fast' ? 14 : 5)) * (mode === 'static' ? 0.6 * (1 - smooth(t / 1.8)) : 1);
    const amp = 0.015 + 0.05 * h + 0.03 * fr;
    M.m.position.set(M.home.x + amp * Math.sin(17 * t + M.ph), M.home.y + amp * Math.sin(15 * t + M.ph * 1.7), 0);
    M.m.rotation.z = th + (mode === 'static' ? 0.1 * Math.sin(3 * t + M.ph) * smooth(t / 1.6) : 0.05 * Math.sin(9 * t + M.ph));
    const hot = Math.min(1, h * 0.8 + fr * 0.6);
    M.mo.color.set('#ef4444').lerp(tmpC2.set('#ffb020'), hot); M.mo.emissive.copy(tmpC2.set('#ff6a10')); M.mo.emissiveIntensity = 0.1 + 1.4 * fr + 1.0 * h;
    M.mh.emissive.set('#ff9a50'); M.mh.emissiveIntensity = 0.9 * fr + 0.5 * h;
    M.gl.material.opacity = Math.min(0.55, 0.5 * fr + 0.3 * h); M.gl.scale.setScalar(0.8 + 0.6 * fr + 0.5 * h);
  });
}

const BUILD = { horno, bloque, agua, person, dog, octopus, prop, car, bolt, microwave, molecule, bowl, magnetron, corte, bulb, filamento, energia };

// ---------- animación ----------
// Campo eléctrico alterno: la polaridad cambia de signo (periodo lento o rápido).
const fieldW = anim => 2 * Math.PI / (anim.endsWith('fast') ? 0.6 : 2.4);
const fieldSgn = (t, anim) => Math.sign(Math.sin(t * fieldW(anim))) || 1;

function animate(a, t, speaking) {
  const p = a.parts, kind = a.spec.type, anim = a.spec.anim || 'idle', base = a.base;
  const pos = a.spec.move ? a.spec.move.from.map((v, i) => v + (a.spec.move.to[i] - v) * Math.min(1, t / a.dur)) : base;
  a.obj.position.set(pos[0], pos[1], pos[2]);
  a.obj.rotation.y = a.spec.face || 0;
  const bob = Math.sin(t * 2.4) * 0.02;
  a.obj.position.y += bob;
  const mouthOpen = speaking ? 0.35 + 0.65 * Math.abs(Math.sin(t * 17)) : (anim === 'scared' || anim === 'shout' ? 1 : 0.12);
  if (p.mouth) p.mouth.scale.y = 0.15 + mouthOpen * (kind === 'dog' ? 1.2 : 1.1);

  if (kind === 'person') {
    p.head.rotation.z = Math.sin(t * 1.4) * 0.05; p.head.rotation.x = Math.sin(t * 1.9) * 0.03;
    const blink = (t % 3.3) < 0.12 ? 0.1 : 1; p.eyeL.scale.y = p.eyeR.scale.y = blink;
    p.armL.rotation.set(0, 0, -0.14 + Math.sin(t * 2) * 0.03); p.armR.rotation.set(0, 0, 0.14 - Math.sin(t * 2) * 0.03);
    p.legL.rotation.x = p.legR.rotation.x = 0;
    const talkArms = speaking && anim === 'idle';
    if (talkArms) { p.armR.rotation.z = 0.7 + Math.sin(t * 5) * 0.35; p.armR.rotation.x = -0.3; p.armL.rotation.z = -0.3 - Math.sin(t * 4 + 1) * 0.15; }
    switch (anim) {
      case 'wave': p.armR.rotation.z = 2.7 + Math.sin(t * 9) * 0.35; break;
      case 'think': p.armR.rotation.z = 0.5; p.armR.rotation.x = -2.0; p.head.rotation.z = 0.15; break;
      case 'jump': a.obj.position.y += Math.abs(Math.sin(t * 5)) * 0.55; p.armL.rotation.z = -2.6; p.armR.rotation.z = 2.6; break;
      case 'scared': a.obj.position.x += Math.sin(t * 45) * 0.025; p.armL.rotation.z = -2.1; p.armR.rotation.z = 2.1; break;
      case 'shout': p.armL.rotation.z = -2.4; p.armR.rotation.z = 2.4; p.head.rotation.x = -0.15; break;
      case 'walk': p.legL.rotation.x = Math.sin(t * 8) * 0.7; p.legR.rotation.x = -Math.sin(t * 8) * 0.7; p.armL.rotation.x = -Math.sin(t * 8) * 0.6; p.armR.rotation.x = Math.sin(t * 8) * 0.6; a.obj.position.y += Math.abs(Math.sin(t * 8)) * 0.05; break;
      case 'point': p.armR.rotation.z = 1.5; p.armR.rotation.x = -0.4; break;
      case 'dance': a.obj.rotation.z = Math.sin(t * 6) * 0.1; a.obj.position.y += Math.abs(Math.sin(t * 6)) * 0.12; p.armL.rotation.z = -2.2 + Math.sin(t * 6) * 0.5; p.armR.rotation.z = 2.2 - Math.sin(t * 6) * 0.5; break;
      case 'spin': a.obj.rotation.y += t * 3.2; break;
    }
  } else if (kind === 'dog') {
    p.tail.rotation.x = Math.sin(t * 14) * 0.5; p.head.rotation.z = Math.sin(t * 2) * 0.06;
    if (anim === 'jump') a.obj.position.y += Math.abs(Math.sin(t * 6)) * 0.4;
  } else if (kind === 'octopus') {
    p.legs.forEach((l, i) => { l.rotation.z = Math.sin(t * 3 + i) * 0.18; });
    p.head.position.y = 1.0 + Math.sin(t * 2.2) * 0.05;
    p.hearts.forEach((h, i) => { const s = 1 + 0.25 * Math.abs(Math.sin(t * (anim === 'swim' && i === 0 ? 0 : 6) + i)); h.scale.setScalar(s); });
    if (anim === 'swim') a.obj.position.y += 0.4 + Math.sin(t * 3) * 0.2;
  } else if (kind === 'bolt') {
    a.obj.visible = (Math.floor(t * 9) % 3) !== 2;
  } else if (kind === 'car') {
    if (anim === 'shake') a.obj.position.x += Math.sin(t * 50) * 0.02;
  } else if (kind === 'prop') {
    if (anim === 'swap' || anim === 'swap_fast') { // placa: rojo (+) / azul (−) según el campo del momento
      const q = fieldSgn(t, anim) * (a.spec.pole === '-' ? -1 : 1);
      p.m.material.color.set(q > 0 ? '#ef4444' : '#3b82f6');
    }
    if (anim === 'spin') a.obj.rotation.y = t * 2; if (anim === 'bounce') a.obj.position.y += Math.abs(Math.sin(t * 4)) * 0.4;
    // grow: rises from the floor between `delay` and `delay + 0.6` s of the scene (scale about the base).
    if (anim === 'grow') { const k = Math.min(1, Math.max(0.001, (t - (a.spec.delay || 0)) / 0.6)); a.obj.scale.y = (a.spec.scale || 1) * (1 - Math.pow(1 - k, 3)); }
  } else if (kind === 'microwave') {
    const cook = anim === 'cook';
    p.glass.material.emissiveIntensity = cook ? 0.04 + 0.05 * Math.sin(t * 8) ** 2 : 0;
    p.display.material.emissiveIntensity = cook ? (Math.floor(t * 2) % 2 ? 1.4 : 0.5) : 0.9;
    p.rings.forEach((r, i) => { const ph = (t * 0.7 + i / 3) % 1; r.scale.setScalar(0.5 + ph * 1.6); r.material.opacity = cook ? (1 - ph) * 0.85 : 0; });
  } else if (kind === 'bowl') {
    const hot = anim === 'hot';
    if (p.soup) p.soup.material.color.set(hot ? '#e2401f' : '#c9a27a');
    p.steam.forEach(m => { const ph = (t * 0.6 + m.userData.i / 6) % 1; m.position.set(Math.sin(ph * 6 + m.userData.i) * 0.2, 0.5 + ph * 1.1, Math.cos(m.userData.i) * 0.15); m.scale.setScalar(0.6 + ph * 1.4); m.material.opacity = hot ? Math.sin(ph * Math.PI) * 0.55 : 0; });
  } else if (kind === 'magnetron') {
    p.rings.forEach((r, i) => { const ph = (t * 0.9 + i / 4) % 1; r.scale.setScalar(0.6 + ph * 2.4); r.position.y = 1.6 + ph * 0.3; r.material.opacity = anim === 'cook' ? (1 - ph) * 0.9 : 0; });
  } else if (kind === 'corte') {
    const k = Math.min(1, t / a.dur);
    p.core.material.color.set('#f3e3b0').lerp(new THREE.Color('#ff5a00'), anim === 'heat' ? Math.pow(k, 0.7) : 0);
    p.shell.material.color.set('#ef6a1a').lerp(new THREE.Color('#ff3b1a'), 0.5 + 0.5 * Math.sin(t * 6));
    p.waves.forEach(w => { const { side, i } = w.userData, ph = (t * 0.8 + i / 3) % 1; w.position.set(side * (2.4 - ph * 1.45), 0.35 + i * 0.3, 0.6); w.material.opacity = (anim === 'waves' || anim === 'heat') ? Math.min(1, (1 - ph) * 2.5) : 0; });
  } else if (kind === 'molecule') {
    if (anim === 'spin') { a.obj.rotation.y = t * 2; a.obj.rotation.x = 0.5; } // gira inclinada: la V nunca queda de canto
    if (anim === 'align' || anim === 'align_fast') { // el O (δ−) se orienta hacia la placa + y se da la vuelta al cambiar el campo
      a.obj.rotation.z = -(Math.PI / 2) * Math.tanh(4 * Math.sin(t * fieldW(anim)));
    }
    if (anim === 'flip') a.obj.rotation.z = Math.sin(t * 5) * 1.1; // oscila siguiendo el campo que cambia
  }
  if (kind === 'bulb') animBulb(a, t); else if (kind === 'filamento') animFil(a, t); else if (kind === 'energia') animEnergia(a, t); else if (kind === 'horno') animHorno(a, t); else if (kind === 'bloque') animBloque(a, t); else if (kind === 'agua') animAgua(a, t);
  if (a.spec.scaleAnim) a.obj.scale.setScalar((a.spec.scale || 1) * (1 + 0.08 * Math.sin(t * 6)));
}

// ---------- cámara ----------
const CAMS = {
  close: { p: [0, 2.2, 8.0], t: [0, 2.2, 0] },
  medium: { p: [0, 2.4, 9.0], t: [0, 2.35, 0] },
  wide: { p: [0, 3.2, 13], t: [0, 2.6, 0] },
};

// ---------- overlay ----------
const $ = id => document.getElementById(id);
const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;');
const markup = s => esc(s).replace(/\*(.+?)\*/g, '<span class="hl">$1</span>').replace(/~(.+?)~/g, '<span class="gr">$1</span>').replace(/\^(.+?)\^/g, '<span class="rd">$1</span>').replace(/\n/g, '<br>');
$('wm').textContent = spec.handle || '';
$('pill').textContent = spec.series || '';
$('pill').style.display = spec.series ? '' : 'none';

const words = spec.words || [];
const easeBack = x => { const c1 = 1.70158, c3 = c1 + 1; return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2); };

let cur = null, curIdx = -1, lastTitle = null, titleT0 = 0;
function buildScene(i) {
  if (cur) { scene3.remove(cur.group); }
  const sc = spec.scenes[i], group = new THREE.Group(), st = { bg: sc.bg };
  (SETS[sc.set] || SETS.neutro)(group, st);
  scene3.background = new THREE.Color(sc.bg || st.bg || BR.background);
  const dk = !!st.dark; hemi.intensity = dk ? 0.22 : 0.6; sun.intensity = dk ? 1.1 : 1.8; sun.color.set(dk ? '#cfe0ff' : '#ffffff'); sun.castShadow = !dk; scene3.environmentIntensity = dk ? 0.5 : 0.55;
  const actors = [];
  for (const as of sc.actors || []) {
    const obj = BUILD[as.type](as); const base = as.pos || [0, 0, 0];
    obj.scale.setScalar(as.scale || 1); obj.position.set(...base);
    group.add(obj); actors.push({ id: as.id, spec: as, obj, parts: obj.userData, base, dur: Math.max(0.1, sc.end - sc.start) });
  }
  scene3.add(group);
  cur = { group, actors, sc };
  curIdx = i;
  const [a, b] = [$('title'), $('sub')];
  if ((sc.title || '') !== lastTitle) { lastTitle = sc.title || ''; titleT0 = sc.start; }
  a.innerHTML = markup(sc.title || ''); b.innerHTML = markup(sc.subtitle || ''); b.style.display = sc.subtitle ? 'inline-block' : 'none';
  $('pill').style.display = (spec.series && sc.pill !== false) ? '' : 'none';
}

window.renderAt = (t) => {
  let idx = spec.scenes.findIndex(s => t >= s.start && t < s.end);
  if (idx < 0) idx = t < spec.scenes[0].start ? 0 : spec.scenes.length - 1;
  if (idx !== curIdx) buildScene(idx);
  const sc = cur.sc, lt = t - sc.start, dur = Math.max(0.1, sc.end - sc.start);
  const speaking = words.some(w => t >= w.t0 - 0.02 && t <= w.t1 + 0.04);
  for (const a of cur.actors) { animate(a, lt, speaking && (sc.speaker ? a.id === sc.speaker : a.spec.speaks)); if (a.parts.sync) a.parts.sync(); }
  const cam = typeof sc.cam === 'object' ? sc.cam : (CAMS[sc.cam || 'medium']);
  // Cámara: empuje del 7 % por defecto; con p2/t2 viaja de p,t a p2,t2 (suavizado).
  const ce = cam.p2 ? smooth(lt / dur) : 0, mixv = (A, B) => B ? A.map((v, i) => v + (B[i] - v) * ce) : A;
  const P = mixv(cam.p, cam.p2), T = mixv(cam.t, cam.t2), k = cam.p2 ? 1 : 1 - 0.07 * (lt / dur);
  camera.position.set(T[0] + (P[0] - T[0]) * k, T[1] + (P[1] - T[1]) * k, T[2] + (P[2] - T[2]) * k);
  camera.lookAt(T[0], T[1], T[2]);
  // contador (p. ej. temperatura)
  const bd = $('badge');
  if (sc.badge) {
    const b = sc.badge, b0 = b.t0 ?? 0, b1 = b.t1 ?? dur, v = b.from + (b.to - b.from) * smooth((lt - b0) / Math.max(0.01, b1 - b0));
    const dec = b.decimals || 0, [ip, fp] = v.toFixed(dec).split('.');
    bd.style.display = 'block';
    bd.textContent = (b.prefix || '') + ip.replace(/\B(?=(\d{3})+(?!\d))/g, '.') + (fp ? ',' + fp : '') + (b.unit ? (b.tight ? '' : ' ') + b.unit : '');
    if (b.color) bd.style.color = BR[b.color] || b.color;
    else if (b.unit === '°C') { heatColor(Math.max(0.3, (v - 20) / 2480), tmpC); bd.style.color = '#' + tmpC.getHexString(); }
    else bd.style.color = BR.accent;
  } else bd.style.display = 'none';
  // título con pop-in
  const tl = t - titleT0, pop = easeBack(Math.min(1, tl / 0.3)); $('tw').style.transform = `scale(${0.6 + 0.4 * pop})`; $('tw').style.opacity = Math.min(1, tl / 0.12);
  // subtítulos de palabra
  const capEl = $('cap');
  if (spec.captions) {
    const wi = words.findIndex(w => t >= w.t0 && t <= w.t1 + 0.15);
    if (wi >= 0) {
      const s0 = wi - (wi % 3), chunk = words.slice(s0, s0 + 3);
      capEl.innerHTML = chunk.map((w, j) => (s0 + j === wi) ? `<b>${esc(w.text)}</b>` : esc(w.text)).join(' ');
    } else capEl.innerHTML = '';
  } else capEl.innerHTML = '';
  renderer.render(scene3, camera);
  return true;
};
// Comprobación de zonas seguras 9:16 (ver comentario de index.html). Medidas en px de diseño 1080x1920.
const SAFE = { top: 240, bottom: 1440, rightX: 950, rightY: [900, 1500] };
window.safeReport = () => {
  const k = 1080 / W, bad = [];
  for (const id of ['pill', 'title', 'sub', 'cap', 'wm', 'badge']) {
    const el = $(id); if (!el || !el.textContent.trim() || getComputedStyle(el).display === 'none') continue;
    const r = el.getBoundingClientRect(), box = { x0: r.left * k, x1: r.right * k, y0: r.top * k, y1: r.bottom * k };
    if (box.y0 < SAFE.top) bad.push(`${id} invade las pestañas superiores (y0=${Math.round(box.y0)} < ${SAFE.top})`);
    if (box.y1 > SAFE.bottom) bad.push(`${id} invade la zona de descripción (y1=${Math.round(box.y1)} > ${SAFE.bottom})`);
    if (box.x1 > SAFE.rightX && box.y1 > SAFE.rightY[0] && box.y0 < SAFE.rightY[1]) bad.push(`${id} bajo los iconos de la derecha (x1=${Math.round(box.x1)})`);
    if (box.x0 < 0 || box.x1 > 1080) bad.push(`${id} se sale del lienzo (x ${Math.round(box.x0)}..${Math.round(box.x1)})`);
  }
  return bad;
};
for (const w of [700, 800]) await document.fonts.load(w + ' 100px "Instrument Sans"'); await document.fonts.load('800 100px Epilogue');
humanTpl = null; // MBS: no people models; `person` actors are the toy figure
window.ready = true;
