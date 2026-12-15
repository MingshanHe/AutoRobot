// The robot as an ink drawing: white printed parts, gray bought parts, black outlines, call-outs with leader lines.
// World coordinates in mm with z up, the same as in the core. Draws only when something changes.
import * as THREE from '../vendor/three/three.module.js';
import { OrbitControls } from '../vendor/three/addons/controls/OrbitControls.js';
import { STLLoader } from '../vendor/three/addons/loaders/STLLoader.js';
import { mergeVertices, toCreasedNormals } from '../vendor/three/addons/utils/BufferGeometryUtils.js';
import { calm, clamp } from './core.js';
import { t } from './i18n.js';

THREE.Object3D.DEFAULT_UP.set(0, 0, 1);
const V = (a) => new THREE.Vector3(a[0], a[1], a[2]), Q = (p) => new THREE.Quaternion(p[4], p[5], p[6], p[3]);
const M = (p) => new THREE.Matrix4().compose(V(p), Q(p), new THREE.Vector3(1, 1, 1));
const FRONT = [Math.sin(0.5) * Math.cos(0.3), -Math.cos(0.5) * Math.cos(0.3), Math.sin(0.3)];
const TONES = { printed: 'paper', standard: 'metal', mechanical: 'metal', bearing: 'metal', pin: 'metal', screw: 'metal', nut: 'metal' };
const loader = new STLLoader(), shapes = new Map();          // url -> geometry, shared by all views

async function shape(url, scale) {
  const id = url + '|' + scale;
  if (!shapes.has(id)) {
    const job = (async () => {
      const r = await fetch(url);
      if (!r.ok) throw new Error(t('The shape of a part could not be loaded'));
      const raw = loader.parse(await r.arrayBuffer());
      raw.scale(scale, scale, scale);
      raw.deleteAttribute('normal');
      const hull = mergeVertices(raw.clone(), 1e-3);
      hull.computeVertexNormals();
      const solid = toCreasedNormals(raw, 0.5);
      return { solid, hull, edge: new THREE.EdgesGeometry(solid, 28) };
    })();
    shapes.set(id, job);
    job.catch(() => shapes.delete(id));
    if (shapes.size > 160) shapes.delete(shapes.keys().next().value);
  }
  return shapes.get(id);
}

export class Figure {
  constructor({ onPick = () => {}, onTime = () => {}, onStep = () => {} } = {}) {
    Object.assign(this, { onPick, onTime, onStep });
    this.el = document.createElement('div');
    this.el.className = 'fig';
    this.el.setAttribute('data-own', '');
    this.items = new Map();
    this.labels = [];
    this.t = 0;
    this.playing = false;
    this.explode = 0;
    this.explodeTo = 0;
    this.sel = '';
    this.bad = new Set();
    this.asm = -1;
    try {
      this.gl = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    } catch {
      this.dead = true;
      this.el.innerHTML = `<p class="nogl">${t('The 3D view needs WebGL. Everything else still works.')}</p>`;
      return;
    }
    const gl = this.gl;
    gl.setPixelRatio(Math.min(2, devicePixelRatio || 1));
    gl.shadowMap.enabled = true;
    gl.shadowMap.type = THREE.PCFShadowMap;
    gl.domElement.setAttribute('aria-label', t('3D view. Drag to turn, scroll to zoom'));
    this.lead = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    this.lead.setAttribute('class', 'lead');
    this.lead.setAttribute('aria-hidden', 'true');
    this.lab = document.createElement('div');
    this.lab.className = 'lab';
    this.el.append(gl.domElement, this.lead, this.lab);
    this.scene = new THREE.Scene();
    this.cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, 5000);
    this.ctl = new OrbitControls(this.cam, gl.domElement);
    this.ctl.addEventListener('change', () => this.kick());
    const solid = () => new THREE.MeshLambertMaterial({ polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
    this.mat = { paper: solid(), servo: solid(), metal: solid(), red: solid(), pick: solid(), line: new THREE.LineBasicMaterial(), ghost: new THREE.LineBasicMaterial(), grid: new THREE.LineBasicMaterial({ transparent: true, opacity: 0.55 }),
      path: new THREE.LineDashedMaterial({ dashSize: 3, gapSize: 2.5 }), trail: new THREE.LineBasicMaterial(), shadow: new THREE.ShadowMaterial({ opacity: 0.1 }), mark: new THREE.MeshBasicMaterial({ depthTest: false, transparent: true }) };
    this.mat.hull = new THREE.ShaderMaterial({ side: THREE.BackSide, uniforms: { c: { value: new THREE.Color() }, w: { value: 0.5 } },
      vertexShader: 'uniform float w;void main(){gl_Position=projectionMatrix*modelViewMatrix*vec4(position+normal*w,1.);}', fragmentShader: 'uniform vec3 c;void main(){gl_FragColor=vec4(c,1.);}' });
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0xd9d6cf, 2.6));
    this.sun = new THREE.DirectionalLight(0xffffff, 1.35);
    this.sun.castShadow = true;
    this.sun.shadow.mapSize.set(2048, 2048);
    this.sun.shadow.radius = 5;
    this.scene.add(this.sun, this.sun.target);
    this.floor = new THREE.Group();
    this.root = new THREE.Group();
    this.old = new THREE.Group();
    this.lines = new THREE.Group();
    this.scene.add(this.floor, this.root, this.old, this.lines);
    this.ro = new ResizeObserver(() => this.kick());
    this.ro.observe(this.el);
    this.theme();
    this.pointer();
  }

  theme() {
    if (this.dead) return;
    const p = document.createElement('i');
    document.body.append(p);
    const c = (v) => { p.style.color = `var(${v})`; return new THREE.Color(getComputedStyle(p).color); };
    const m = this.mat;
    for (const [k, v] of Object.entries({ paper: '--paper', servo: '--servo', metal: '--metal', red: '--red', pick: '--pick', line: '--ink', ghost: '--base', grid: '--line', path: '--base', trail: '--ink', mark: '--red' })) m[k].color.copy(c(v));
    m.hull.uniforms.c.value = c('--ink');
    p.remove();
    this.kick();
  }

  pointer() {
    const d = this.gl.domElement, ray = new THREE.Raycaster();
    const hit = (e) => {
      const r = d.getBoundingClientRect();
      ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, 1 - ((e.clientY - r.top) / r.height) * 2), this.cam);
      return ray.intersectObjects([...this.items.values()].filter((i) => i.group.visible).map((i) => i.mesh), false)[0];
    };
    let at = null;
    d.addEventListener('pointerdown', (e) => { at = [e.clientX, e.clientY]; });
    d.addEventListener('pointermove', (e) => { if (!e.buttons) d.style.cursor = hit(e) ? 'pointer' : 'grab'; });
    d.addEventListener('pointerup', (e) => {
      if (!at || Math.hypot(e.clientX - at[0], e.clientY - at[1]) > 4 || e.button) return;
      const h = hit(e);
      if (!h) { this.onPick('', null); return; }
      const i = this.items.get(h.object.userData.id);
      this.onPick(i.id, i.group.worldToLocal(h.point.clone()).toArray());
    });
  }

  /* ---------- content ---------- */
  // list: scene.instances with `url`. Returns false when something newer was asked for in the meantime
  async show(list, { joints = [], making = null, scale = 1000, keep = false } = {}) {
    if (this.dead) return true;
    const token = this.token = Symbol('show');
    const geo = await Promise.all(list.map((i) => shape(i.url, scale)));
    if (token !== this.token) return false;
    for (const i of this.items.values()) i.group.removeFromParent();
    this.items = new Map();
    list.forEach((i, n) => {
      const g = new THREE.Group(), tone = i.part ? 'paper' : TONES[i.kind] || 'servo', mesh = new THREE.Mesh(geo[n].solid, this.mat[tone]);
      mesh.castShadow = mesh.receiveShadow = true;
      mesh.userData.id = i.id;
      g.add(mesh, new THREE.Mesh(geo[n].hull, this.mat.hull), new THREE.LineSegments(geo[n].edge, this.mat.line));
      this.root.add(g);
      this.items.set(i.id, { ...i, group: g, mesh, tone, shift: new THREE.Vector3(), near: 0 });
      this.put(g, i.pose);
    });
    this.joints = joints;
    this.pulls(making);
    this.motion = null;
    this.lines.clear();
    this.trail = null;
    this.bounds();
    if (!keep || !this.framed) this.frame();
    this.kick();
    return true;
  }

  clear() {
    this.token = Symbol('clear');
    for (const i of this.items.values()) i.group.removeFromParent();
    this.items.clear();
    this.labels = [];
    this.motion = null;
    this.lines?.clear();
    this.trail = null;
    this.ghost(null);
    this.framed = false;
    this.kick();
  }

  put(g, p) { g.position.set(p[0], p[1], p[2]); g.quaternion.set(p[4], p[5], p[6], p[3]); }

  // Which way every part comes off. From the assembly steps when they are known, otherwise away from the middle
  pulls(making) {
    const mid = new THREE.Vector3(), n = this.items.size || 1;
    for (const i of this.items.values()) mid.add(V(i.pose).divideScalar(n));
    if (making?.steps?.length) {
      for (const s of making.steps) {
        const i = this.items.get(s.instance), j = this.joints.find((x) => x.id === s.joint), up = j && this.items.get(j.a === s.instance ? j.b : j.a);
        if (!i) continue;
        const d = Math.max(22, 0.55 * Math.min(...(i.size || [60])) + 22);
        i.shift.copy(up?.shift || new THREE.Vector3()).addScaledVector(V(s.pull || [0, 0, 0]), d);
        i.pull = V(s.pull || [0, 0, 0]).multiplyScalar(60);
      }
    } else for (const i of this.items.values()) i.shift.copy(V(i.pose).sub(mid)).multiplyScalar(0.7);
  }

  // replay: { t, poses: {id: [[x, y, z, qw, qx, qy, qz]]} }
  setMotion(replay, { tip = null, circle = null } = {}) {
    if (this.dead) return;
    this.motion = replay;
    this.lines.clear();
    this.trail = null;
    if (circle) {
      const p = [];
      for (let k = 0; k <= 96; k++) { const a = (k / 96) * 2 * Math.PI, u = circle.center[0] + circle.r * Math.cos(a), v = circle.center[1] + circle.r * Math.sin(a); p.push(circle.plane === 'xy' ? new THREE.Vector3(u, v, circle.depth || 0) : circle.plane === 'yz' ? new THREE.Vector3(circle.depth || 0, u, v) : new THREE.Vector3(u, circle.depth || 0, v)); }
      const l = new THREE.Line(new THREE.BufferGeometry().setFromPoints(p), this.mat.path);
      l.computeLineDistances();
      this.lines.add(l);
    }
    if (replay && tip && replay.poses[tip.id]) {
      this.track = replay.poses[tip.id].map((p) => V(tip.at).applyMatrix4(M(p)));
      this.trail = new THREE.Line(new THREE.BufferGeometry().setFromPoints(this.track), this.mat.trail);
      this.lines.add(this.trail);
    }
    this.bounds();
    this.seek(this.t);
  }
  get length() { return this.motion?.t.at(-1) || 0; }

  seek(s) {
    this.t = clamp(s, 0, this.length || 0);
    this.kick();
  }
  play(on) {
    this.playing = on && !!this.motion;
    if (this.playing && this.t >= this.length - 0.02) this.t = 0;
    this.last = performance.now();
    this.kick();
  }
  static at(m, s) {
    const T = m.t;
    let a = 0, b = T.length - 1;
    while (b - a > 1) { const c = (a + b) >> 1; if (T[c] <= s) a = c; else b = c; }
    return [a, b, clamp((s - T[a]) / (T[b] - T[a] || 1), 0, 1)];
  }
  static mix(p, q, k) {
    const x = Q(p).slerp(Q(q), k);
    return [p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k, p[2] + (q[2] - p[2]) * k, x.w, x.x, x.y, x.z];
  }

  // The version before, as gray lines. items as in show(), with their own motion
  async ghost(list, replay = null, scale = 1000) {
    if (this.dead) return;
    const token = this.gtoken = Symbol('ghost');
    const geo = list ? await Promise.all(list.map((i) => shape(i.url, scale))) : [];
    if (token !== this.gtoken) return;
    this.old.clear();
    this.was = list ? { list, replay } : null;
    (list || []).forEach((i, n) => { const l = new THREE.LineSegments(geo[n].edge, this.mat.ghost); l.userData.id = i.id; this.put(l, i.pose); this.old.add(l); });
    this.kick();
  }

  // Poses from the live simulation. Each entry is the pose of a body, parts in the same body keep their place in it
  hand(poses) {
    this.byHand = poses;
    if (poses && !this.rel) {
      this.rel = new Map();
      const home = new Map([...this.items.values()].map((i) => [i.id, M(i.pose)]));
      for (const i of this.items.values()) if (home.has(i.body)) this.rel.set(i.id, home.get(i.body).clone().invert().multiply(home.get(i.id)));
    }
    if (!poses) this.rel = null;
    this.kick();
  }

  /* ---------- camera ---------- */
  bounds() {
    const box = new THREE.Box3(), one = new THREE.Box3(), m = this.motion, n = m ? Math.min(9, m.t.length) : 1;
    for (const i of this.items.values()) {
      i.mesh.geometry.computeBoundingBox();
      for (let k = 0; k < n; k++) {
        const p = m?.poses[i.id]?.[Math.round((k / Math.max(1, n - 1)) * (m.t.length - 1))] || i.pose;
        box.union(one.copy(i.mesh.geometry.boundingBox).applyMatrix4(M(p)));
      }
    }
    this.box = box.isEmpty() ? new THREE.Box3(new THREE.Vector3(-50, -50, 0), new THREE.Vector3(50, 50, 100)) : box;
    this.ground();
  }
  ground() {
    for (const c of [...this.floor.children]) { c.geometry.dispose(); c.removeFromParent(); }
    const b = this.box, pad = 40, x0 = Math.floor((b.min.x - pad) / 20) * 20, x1 = Math.ceil((b.max.x + pad) / 20) * 20, y0 = Math.floor((b.min.y - pad) / 20) * 20, y1 = Math.ceil((b.max.y + pad) / 20) * 20, z = Math.min(0, b.min.z) - 0.1, p = [];
    for (let x = x0; x <= x1; x += 20) p.push(x, y0, z, x, y1, z);
    for (let y = y0; y <= y1; y += 20) p.push(x0, y, z, x1, y, z);
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3));
    const sh = new THREE.Mesh(new THREE.PlaneGeometry(x1 - x0 + 400, y1 - y0 + 400), this.mat.shadow);
    sh.position.set((x0 + x1) / 2, (y0 + y1) / 2, z - 0.1);
    sh.receiveShadow = true;
    this.floor.add(new THREE.LineSegments(g, this.mat.grid), sh);
  }
  frame() {
    if (this.dead) return;
    const c = this.box.getCenter(new THREE.Vector3()), r = this.box.getSize(new THREE.Vector3()).length() / 2;
    this.size = r;
    this.framed = true;
    this.cam.position.copy(c).addScaledVector(V(FRONT), r * 8);
    this.cam.near = r;
    this.cam.far = r * 20;
    this.cam.zoom = 1;
    this.ctl.target.copy(c);
    this.ctl.minZoom = 0.4;
    this.ctl.maxZoom = 12;
    this.sun.position.set(c.x - r * 1.2, c.y - r * 2.4, c.z + r * 3.2);
    this.sun.target.position.copy(c);
    const s = this.sun.shadow.camera;
    Object.assign(s, { left: -2 * r, right: 2 * r, top: 2 * r, bottom: -2 * r, near: 1, far: r * 10 });
    s.updateProjectionMatrix();
    this.fit();
    this.ctl.update();
    this.kick();
  }
  fit() {
    const W = this.el.clientWidth, H = this.el.clientHeight;
    if (!W || !H || !this.size) return;
    // the widest and highest extent of the box as seen from the front, with room for the call-outs on the right
    const c = this.box.getCenter(new THREE.Vector3()), f = V(FRONT).normalize(), rt = new THREE.Vector3(0, 0, 1).cross(f).normalize(), up = f.clone().cross(rt);
    let hw = 0, hh = 0;
    for (const x of [this.box.min.x, this.box.max.x]) for (const y of [this.box.min.y, this.box.max.y]) for (const z of [this.box.min.z, this.box.max.z]) { const d = new THREE.Vector3(x, y, z).sub(c); hw = Math.max(hw, Math.abs(d.dot(rt))); hh = Math.max(hh, Math.abs(d.dot(up))); }
    const side = this.labels.length ? 0.6 : 0.8, h = Math.max((hh * 2) / 0.8, ((hw * 2) / side) * (H / W)), w = (h * W) / H, off = this.labels.length ? w * 0.06 : 0;
    Object.assign(this.cam, { left: -w / 2 + off, right: w / 2 + off, top: h / 2, bottom: -h / 2 });
    this.span = h;
    this.cam.updateProjectionMatrix();
  }

  /* ---------- drawing ---------- */
  kick() { if (!this.raf && !this.dead) this.raf = requestAnimationFrame((n) => this.loop(n)); }

  loop(now) {
    this.raf = 0;
    const dt = Math.min(0.1, (now - (this.last || now)) / 1000);
    this.last = now;
    let more = false;
    if (this.playing && this.motion) {
      this.t += dt;
      if (this.t >= this.length) this.t = 0;
      this.onTime(this.t);
      more = true;
    }
    const k = calm() ? 1 : 1 - Math.exp(-Math.max(dt, 0.016) * 7);
    if (Math.abs(this.explode - this.explodeTo) > 0.002) { this.explode += (this.explodeTo - this.explode) * k; more = true; } else this.explode = this.explodeTo;
    for (const i of this.items.values()) if (i.near > 0.002) { i.near -= i.near * k; more = true; } else i.near = 0;
    this.draw();
    if (more) this.kick();
  }

  draw() {
    const W = this.el.clientWidth, H = this.el.clientHeight;
    if (!W || !H || !this.el.isConnected) return;
    const s = this.gl.getSize(new THREE.Vector2());
    if (s.x !== W || s.y !== H) { this.gl.setSize(W, H); this.fit(); }
    const m = this.motion, f = m && Figure.at(m, this.t), still = this.asm >= 0;
    for (const i of this.items.values()) {
      const p = !still && m?.poses[i.id];
      if (this.byHand && this.rel?.has(i.id) && this.byHand[i.body]) M(this.byHand[i.body]).multiply(this.rel.get(i.id)).decompose(i.group.position, i.group.quaternion, i.group.scale);
      else this.put(i.group, p ? Figure.mix(p[f[0]], p[f[1]], f[2]) : i.pose);
      if (this.explode) i.group.position.addScaledVector(i.shift, this.explode);
      if (i.near && i.pull) i.group.position.addScaledVector(i.pull, i.near);
      i.group.visible = !still || (this.order || []).indexOf(i.id) <= this.asm;
      i.mesh.material = this.bad.has(i.id) ? this.mat.red : this.sel === i.id ? (i.tone === 'paper' ? this.mat.pick : this.mat.servo) : this.mat[i.tone];
    }
    this.old.visible = !still && !this.explode && !this.byHand;
    if (this.was?.replay) { const g = Figure.at(this.was.replay, Math.min(this.t, this.was.replay.t.at(-1))); for (const l of this.old.children) { const p = this.was.replay.poses[l.userData.id]; if (p) this.put(l, Figure.mix(p[g[0]], p[g[1]], g[2])); } }
    this.lines.visible = !still && this.explode < 0.02 && !this.byHand;
    if (this.trail) this.trail.geometry.setDrawRange(0, Math.max(2, f ? f[0] + 2 : 0));
    this.mat.hull.uniforms.w.value = ((this.span || 200) / this.cam.zoom / H) * 1.15;
    this.gl.render(this.scene, this.cam);
    this.callouts(W, H);
  }

  // labels: [{ id, at: local point, side: 'l'|'r', y: 0..1, w, red, html, sub }]
  callouts(W, H) {
    let lines = '', text = '';
    if (this.explode < 0.05 && this.asm < 0) for (const l of this.labels) {
      const i = this.items.get(l.id);
      if (!i) continue;
      i.group.updateMatrixWorld();
      const q = (l.at ? V(l.at) : i.mesh.geometry.boundingBox.getCenter(new THREE.Vector3())).applyMatrix4(i.group.matrixWorld).project(this.cam);
      const x = ((q.x + 1) / 2) * W, y = ((1 - q.y) / 2) * H, w = Math.min(l.w || 200, W * 0.42), ly = l.y * H, left = l.side === 'l', x0 = left ? 18 : W - w - 18, x1 = left ? x0 + w : x0, c = l.red ? 'class="rd"' : '';
      lines += `<path d="M${left ? x0 : x0 + w} ${ly}H${x1}L${x.toFixed(1)} ${y.toFixed(1)}" ${c}/><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3" ${c}/>`;
      text += `<div style="left:${x0}px;width:${w}px;bottom:${H - ly + 4}px" ${c}>${l.html}</div>${l.sub ? `<div style="left:${x0}px;width:${w}px;top:${ly + 4}px" class="sub">${l.sub}</div>` : ''}`;
    }
    this.lead.setAttribute('viewBox', `0 0 ${W} ${H}`);
    if (this.lead._s !== lines) { this.lead._s = lines; this.lead.innerHTML = lines; }
    if (this.lab._s !== text) { this.lab._s = text; this.lab.innerHTML = text; }
  }

  setLabels(l) {
    const had = this.labels.length;
    this.labels = l;
    if (!!had !== !!l.length) this.fit();
    this.kick();
  }

  // Show the parts up to one step of the assembly, the newest one sliding in
  assemble(order, n) {
    const fresh = n !== this.asm;
    this.order = order;
    this.asm = n;
    if (fresh && n >= 0 && !calm()) { const i = this.items.get(order[n]); if (i) i.near = 1; }
    this.last = performance.now();
    this.kick();
  }
  picture() { this.draw(); return this.gl.domElement.toDataURL('image/png'); }
}

// One part on its own, for the library. frames: {name: {at, z}} are drawn as arrows
export class PartView extends Figure {
  async part(url, frames = {}, pick = '') {
    if (this.dead) return;
    const ok = await this.show([{ id: 'part', url, part: 'x', pose: [0, 0, 0, 1, 0, 0, 0], body: 'part' }], { keep: this.url === url });
    if (!ok) return;
    this.url = url;
    for (const c of [...this.floor.children]) c.visible = false;
    this.lines.clear();
    const L = this.box.getSize(new THREE.Vector3()).length() * 0.2;
    for (const [name, f] of Object.entries(frames)) {
      const c = !pick || pick === name ? this.mat.mark.color : this.mat.ghost.color;
      this.lines.add(new THREE.ArrowHelper(V(f.z), V(f.at), L, c, L * 0.24, L * 0.12));
    }
    this.labels = [];
    this.kick();
  }
}
