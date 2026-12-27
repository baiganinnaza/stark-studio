// 3D-вид: модель, подсветка шага, анимация установки, выбор деталей.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { $, api, calmMotion } from './util.js';
import { S, on, hover, partPath, stepOfPart, where } from './state.js';

const BENCH = 0x3b3e43;                                                    // --bench в style.css
const CURRENT = new THREE.Color(0x22c3ee), FAST = new THREE.Color(0xff8a1f); // те же цвета, что на очках
const WHITE = new THREE.Color(0xffffff), BLACK = new THREE.Color(0x000000);
const GHOST = 0.14;                                                        // непрозрачность ещё не установленных
const CYCLE = 2400, MOVE = 0.6;                                            // деталь летит 60% цикла, потом стоит

export const view = { explode: 0, autoFocus: true, hideFuture: false, isolate: false, asGlasses: false };

const box = $('#viewer');
let renderer = null;
try { renderer = new THREE.WebGLRenderer({ antialias: true }); }
catch { box.innerHTML = '<div class="no-webgl"><p>WebGL 2 недоступен. Показана заранее рассчитанная из CAD иллюстрация исходного шага, не учитывающая ваши изменения траектории или состава.</p><img id="fallbackDiagram" alt="Исходная CAD-проекция детали" hidden></div>'; }
if (renderer) { renderer.setPixelRatio(Math.min(devicePixelRatio, 2)); box.appendChild(renderer.domElement); }
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(34, 1, 0.001, 100);
const controls = new OrbitControls(camera, renderer?.domElement || box);
controls.enableDamping = !calmMotion.matches;
scene.add(new THREE.HemisphereLight(0xffffff, 0x55585e, 2.1));
const sun = new THREE.DirectionalLight(0xffffff, 2.2); sun.position.set(1, 2, 1.4); scene.add(sun);
const rim = new THREE.DirectionalLight(0xffffff, 0.9); rim.position.set(-2, 0.6, -1.5); scene.add(rim);
const grid = new THREE.GridHelper(1, 40, 0x565a60, 0x494c52); scene.add(grid);

let root = null, radius = 1;
const center = new THREE.Vector3();
const parts = new Map(); // partId → {obj, pos, inv, box, mats}

// Кадр рисуется, только когда что-то меняется: на больших сборках это бережёт батарею и вентилятор.
let dirty = true, look = true, cycleStart = 0;
export const redraw = () => { dirty = true; };
const restyle = () => { look = dirty = true; };
const restart = () => { cycleStart = performance.now(); restyle(); };

function resize() {
  const w = box.clientWidth, h = box.clientHeight;
  if (!renderer || !w || !h) return;
  renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix(); redraw();
}
new ResizeObserver(resize).observe(box);
controls.addEventListener('change', redraw);

/** Цвет CAD почти без насыщенности: цветом на сцене говорят только текущий шаг и крепёж. */
function calm(c) {
  const l = c.r * 0.3 + c.g * 0.59 + c.b * 0.11;
  return new THREE.Color(l, l, l).lerp(c, 0.14).multiplyScalar(0.8);
}

export async function loadModel(pid, metadata = S.project.parts) {
  if (!renderer) return;

  const gltf = await new GLTFLoader().loadAsync(`./data/${encodeURIComponent(pid)}.glb`);
  unload();
  root = gltf.scene; scene.add(root); root.updateMatrixWorld(true);
  for (const p of metadata) {
    const obj = root.getObjectByName(p.id);
    if (!obj) continue;
    const mats = [];
    obj.traverse((m) => {
      if (!m.isMesh) return;
      m.material = m.material.clone(); m.userData.pid = p.id;
      mats.push({ m: m.material, cad: m.material.color.clone(), calm: calm(m.material.color) });
    });
    parts.set(p.id, {
      obj, mats, pos: obj.position.clone(), box: new THREE.Box3().setFromObject(obj),
      inv: new THREE.Matrix3().setFromMatrix4(new THREE.Matrix4().copy(obj.parent.matrixWorld).invert()), // путь задан в сцене, а двигаем узел
    });
  }
  const b = new THREE.Box3().setFromObject(root);
  b.getCenter(center); radius = Math.max(b.getSize(new THREE.Vector3()).length() / 2, 1e-4);
  grid.scale.setScalar(radius * 10); grid.position.y = b.min.y - radius * 0.002;
  camera.near = radius / 100; camera.far = radius * 60; camera.updateProjectionMatrix();
  resize();
  camera.position.copy(center).add(VIEWS.iso.clone().multiplyScalar(distFor(radius)));
  controls.target.copy(center); fly = null;
  restart();
}

function unload() {
  if (!root) return;
  for (const x of xray) x.removeFromParent(); // у них общий материал, его не освобождаем
  xray = [];
  root.traverse((m) => { if (m.isMesh) { m.geometry.dispose(); m.material.dispose(); } });
  scene.remove(root); root = null; parts.clear();
}

// ---------- камера ----------
const VIEWS = {
  iso: new THREE.Vector3(1, 0.75, 1.25).normalize(), front: new THREE.Vector3(0, 0.1, 1).normalize(),
  top: new THREE.Vector3(0, 1, 0.001).normalize(), side: new THREE.Vector3(1, 0.1, 0).normalize(),
};
let fly = null; // {target, pos}
function distFor(r) {
  const v = THREE.MathUtils.degToRad(camera.fov / 2), h = Math.atan(Math.tan(v) * camera.aspect);
  return (r / Math.sin(Math.min(v, h))) * 1.04;
}
function flyTo(target, r, dir) {
  const d = dir || camera.position.clone().sub(controls.target).normalize();
  fly = { target: target.clone(), pos: target.clone().add(d.clone().multiplyScalar(distFor(r))) };
  if (calmMotion.matches) { controls.target.copy(fly.target); camera.position.copy(fly.pos); fly = null; }
  redraw();
}
export function setView(name) { if (root) flyTo(center, radius, VIEWS[name]); }

/** Навести камеру на уже собранное вместе с текущим шагом, не меняя направления взгляда. */
export function focusStep() {
  if (!root || !view.autoFocus) return;
  const b = new THREE.Box3(), w = where();
  for (const [pid, p] of parts) { const i = w.get(pid)?.[0] ?? -1; if (view.isolate ? i === S.sel : i <= S.sel) b.union(p.box); }
  if (b.isEmpty()) return;
  flyTo(b.getCenter(new THREE.Vector3()), Math.max(b.getSize(new THREE.Vector3()).length() / 2, radius * 0.12));
}

// ---------- кадр ----------
const tmp = new THREE.Vector3();
function offset(p, v, k) { return tmp.set(v[0], v[1], v[2]).multiplyScalar(k).applyMatrix3(p.inv); }

function paint() {
  const w = where();
  const faded = view.hideFuture || view.asGlasses; // на очках будущих деталей не видно
  for (const [pid, p] of parts) {
    const [i, fast] = w.get(pid) || [-1, false];
    const now = i === S.sel, future = i > S.sel, hot = S.hover === pid, picked = S.picked.has(pid);
    p.step = i;
    p.obj.visible = view.isolate ? now : !(future && faded);
    const c = fast ? FAST : CURRENT, ghost = future && !hot && !picked;
    for (const x of p.mats) {
      const { m } = x;
      if (now) m.color.copy(c);
      else if (view.asGlasses) m.color.copy(x.cad).multiplyScalar(0.55); // как DONE в ModelRenderer.java
      else m.color.copy(x.calm);
      if (picked) m.color.lerp(WHITE, 0.45);
      m.emissive?.copy(hot || picked ? WHITE : now ? c : BLACK).multiplyScalar(hot ? 0.3 : picked ? 0.2 : 0.2);
      if (m.transparent !== ghost) { m.transparent = ghost; m.needsUpdate = true; } // от прозрачности зависит шейдер
      m.opacity = ghost ? GHOST : 1; m.depthWrite = !ghost;
    }
  }
  renderer.setClearColor(view.asGlasses ? 0x000000 : BENCH);
  grid.visible = !view.asGlasses;
}

// Детали шага, закрытые другими деталями, просвечивают: иначе винт внутри корпуса не найти.
const XRAY = [CURRENT, FAST].map((color) => new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.32, depthFunc: THREE.GreaterDepth, depthWrite: false }));
let xray = [];
function paintXray() {
  for (const x of xray) x.removeFromParent();
  xray = [];
  if (view.asGlasses || view.isolate) return; // на очках такого нет
  for (const [pid, p] of parts) {
    if (p.step !== S.sel) continue;
    const mat = XRAY[where().get(pid)?.[1] ? 1 : 0], meshes = [];
    p.obj.traverse((m) => { if (m.isMesh) meshes.push(m); });
    for (const m of meshes) { const x = new THREE.Mesh(m.geometry, mat); x.raycast = () => {}; x.renderOrder = 5; m.add(x); xray.push(x); }
  }
}

// точка пути при прогрессе e (0 = начало, 1 = на месте) по длине отрезков, как ModelRenderer.along на очках
function along(path, e) {
  const len = path.slice(1).map((q, i) => Math.hypot(q[0] - path[i][0], q[1] - path[i][1], q[2] - path[i][2]));
  let d = e * len.reduce((a, b) => a + b, 0);
  for (let i = 0; i < len.length; i++) {
    if (d <= len[i] || i === len.length - 1) {
      const k = len[i] ? Math.min(1, d / len[i]) : 1;
      return path[i].map((x, j) => x + (path[i + 1][j] - x) * k);
    }
    d -= len[i];
  }
  return path[path.length - 1];
}

function place(ease) {
  for (const [pid, p] of parts) {
    const i = p.step, s = S.steps[i];
    p.obj.position.copy(p.pos);
    const v = s && partPath(s, pid)?.[0];
    if (!v) continue;
    // разлёт по направлениям установки: чем позже шаг, тем дальше деталь
    if (view.explode && i > 0) p.obj.position.add(offset(p, v, (view.explode * radius * 2.2 * (i / S.steps.length)) / (Math.hypot(...v) || 1)));
    if (i === S.sel && ease < 1) p.obj.position.add(offset(p, along(partPath(s, pid), ease), 1));
  }
}

let wasMoving = true;
function frame(t) {
  requestAnimationFrame(frame);
  if (!root || document.hidden || !box.clientWidth) return;
  if (fly) {
    camera.position.lerp(fly.pos, 0.14); controls.target.lerp(fly.target, 0.14);
    if (camera.position.distanceTo(fly.pos) < radius * 2e-3) fly = null;
    dirty = true;
  }
  controls.update();
  const phase = Math.max(0, (t - cycleStart) % CYCLE) / CYCLE;
  const ease = calmMotion.matches || document.querySelector('dialog[open]') || phase >= MOVE ? 1 : 1 - (1 - phase / MOVE) ** 3;
  const moving = ease < 1;
  if (!(dirty || look || moving || wasMoving)) return;
  if (look) { paint(); paintXray(); }
  place(ease);
  dirty = look = false; wasMoving = moving;
  renderer.render(scene, camera);
}
requestAnimationFrame(frame);

// ---------- мышь ----------
const ray = new THREE.Raycaster();
function partAt(e) {
  if (!root) return null;
  const r = renderer.domElement.getBoundingClientRect();
  ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, 1 - ((e.clientY - r.top) / r.height) * 2), camera);
  const solid = (h) => { let o = h.object; if (o.material.opacity < 0.5) return false; while (o && o !== root) { if (!o.visible) return false; o = o.parent; } return true; };
  return ray.intersectObject(root, true).find(solid)?.object.userData.pid || null;
}

/** onPick(partId, {add}) — щелчок по детали; onPoint(partId, x, y) — деталь под курсором. */
export function onParts({ onPick, onPoint }) {
  if (!renderer) return;
  const cv = renderer.domElement;
  let down = null, last = null;
  cv.addEventListener('pointerdown', (e) => { down = [e.clientX, e.clientY]; fly = null; last = null; hover(null); onPoint(null); });
  cv.addEventListener('pointerup', (e) => {
    const still = down && Math.hypot(e.clientX - down[0], e.clientY - down[1]) < 5; down = null;
    if (still && e.button === 0) onPick(partAt(e), { add: e.ctrlKey || e.metaKey || e.shiftKey });
  });
  cv.addEventListener('pointermove', (e) => {
    if (e.buttons || e.pointerType === 'touch') return;
    if (!last) requestAnimationFrame(() => { // не чаще раза за кадр: луч по 400 деталям не бесплатный
      if (!last) return;
      const ev = last, pid = partAt(ev), r = cv.getBoundingClientRect(); last = null;
      hover(pid); onPoint(pid, ev.clientX - r.left, ev.clientY - r.top);
    });
    last = e;
  });
  cv.addEventListener('pointerleave', () => { last = null; hover(null); onPoint(null); });
  cv.addEventListener('wheel', () => { fly = null; }, { passive: true });
}

// ---------- миниатюра ----------
/** Снимок всей сборки в цветах CAD для списка проектов. */
export async function saveThumb() {
  if (!root || !S.project || S.project.thumbDone) return;
  const id = S.project.id, W = 400, H = 232;
  S.project.thumbDone = true;
  for (const x of xray) x.removeFromParent();
  for (const p of parts.values()) {
    p.obj.visible = true; p.obj.position.copy(p.pos);
    for (const { m, cad } of p.mats) { m.color.copy(cad); m.emissive?.copy(BLACK); m.opacity = 1; m.depthWrite = true; if (m.transparent) { m.transparent = false; m.needsUpdate = true; } }
  }
  const cam = camera.clone(), ratio = renderer.getPixelRatio();
  cam.aspect = W / H; cam.position.copy(center).add(VIEWS.iso.clone().multiplyScalar((radius / Math.sin(THREE.MathUtils.degToRad(cam.fov / 2))) * 0.74));
  cam.lookAt(center); cam.updateProjectionMatrix();
  renderer.setPixelRatio(1); renderer.setSize(W, H, false); renderer.setClearColor(BENCH); grid.visible = false;
  renderer.render(scene, cam);
  const url = renderer.domElement.toDataURL('image/png');
  renderer.setPixelRatio(ratio); resize(); restyle();
  const png = await (await fetch(url)).blob();
  await api(`/api/projects/${id}/thumb.png`, { method: 'PUT', headers: { 'content-type': 'image/png' }, body: png }).catch(() => {});
}

function fallbackDiagram() {
  if (renderer) return;
  const img=$('#fallbackDiagram'), s=S.steps[S.sel];
  if (!img || !S.project || !s) return;
  img.hidden=false; img.onerror=()=>{img.hidden=true;};
  img.src='./data/'+encodeURIComponent(S.project.id)+'-'+encodeURIComponent(s.hintKey)+'.png';
  for(const b of document.querySelectorAll('[data-view], #explode, #autoFocus, #hideFuture, #isolate, #asGlasses')) b.disabled=true;
}
on('project steps select', fallbackDiagram);
on('steps select', () => { restart(); focusStep(); });
on('pick hover', restyle);
export function setMode(changes) { Object.assign(view, changes); restyle(); if ('isolate' in changes || changes.autoFocus) focusStep(); }
export { stepOfPart };
