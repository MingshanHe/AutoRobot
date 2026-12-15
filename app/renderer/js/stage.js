// Connects the 3D figure with the version, the draft, the assembly steps and the live simulation.
import { cursor } from './chart.js';
import { $, esc } from './core.js';
import { Figure } from './figure.js';
import { t, tm } from './i18n.js';
import { S, dirty, render, toast, version, vkey } from './state.js';
import { A } from './ui.js';

export const fig = new Figure({
  onPick: (id, at) => { if (S.pg !== 'proj') return; if (S.step === 'design') { S.spot = id ? { id, at } : null; A.pick(id); } else if (S.step === 'make' && S.open === 3 && S.fit === 'broke' && id) { S.broke = id; render(); } },
  onTime: (x) => tick(x),
});
export function tick(x) {
  const r = $('#time'), c = $('#clk'), T = fig.length;
  if (r) r.value = x;
  if (c) c.textContent = `${x.toFixed(1)} / ${T.toFixed(1)} s`;
  cursor('curve', x);
}

/* ---------- files of a version ---------- */
const files = new Map();
export const fileUrl = (v, f) => `/files/${S.p.project.id}/${v.run}/v${v.n}/${f}`;
export function assets(v) {
  const k = S.p.project.id + '/' + vkey(v);
  if (!files.has(k)) {
    const get = async (f) => { const r = await fetch(fileUrl(v, f)); return r.ok ? r.json() : null; };
    const job = Promise.all(['scene.json', 'replay.json', 'making.json'].map(get)).then(([scene, replay, making]) => ({ scene, replay, making, run: v.run, n: v.n }));
    files.set(k, job);
    job.then((x) => { if (!x.scene) files.delete(k); }, () => files.delete(k));
    if (files.size > 12) files.delete(files.keys().next().value);
  }
  return files.get(k);
}
export const dropAssets = (v) => files.delete(S.p.project.id + '/' + vkey(v));

// Everything the picture is made from right now: the preview of a change, or the version
export const now = { key: '', scene: null, replay: null, making: null };
async function source() {
  const e = S.edit;
  if (e?.preview?.scene) {
    const p = e.preview;
    return { key: p, scene: p.scene, replay: p.replay || null, making: null, url: (m) => `/preview/${m}`, broken: !!p.problem };
  }
  if (!S.d || S.d.version.status === 'running' || !S.d.files.includes('scene.json')) return null;
  const a = await assets(S.d.version);
  return a.scene && { key: a, ...a, url: (m) => fileUrl(S.d.version, m) };
}

let wanted = null, ghostOf = '';
const list = (src) => src.scene.instances.map((i) => ({ ...i, url: src.url(i.mesh), body: i.group }));
export async function syncStage() {
  const slot = $('[data-slot]');
  if (!slot) { if (fig.playing) fig.play(false); return; }
  if (fig.el.parentNode !== slot) { slot.prepend(fig.el); fig.kick(); }
  const tok = wanted = Symbol('stage'), src = await source();
  if (tok !== wanted) return;
  if (!src) { if (now.key) { Object.assign(now, { key: '', scene: null, replay: null, making: null }); fig.clear(); render(); } return; }
  if (now.key !== src.key) {
    const keep = now.project === S.p.project.id;
    let ok;
    try { ok = await fig.show(list(src), { joints: src.scene.joints, making: src.making, keep }); } catch (x) { toast(x.message, true); return; }
    if (!ok || tok !== wanted) return;
    Object.assign(now, { key: src.key, scene: src.scene, replay: src.replay, making: src.making, project: S.p.project.id });
    fig.setMotion(src.replay, { tip: tipOf(src.scene), circle: circleOf(src.scene) });
    if (!keep) fig.seek(0);
    render();
    return;
  }
  const design = S.step === 'design';
  fig.sel = design ? S.sel : S.broke || '';
  fig.bad = design ? badParts() : new Set();
  fig.explodeTo = design ? +S.take : S.step === 'make' && S.open !== 2 ? 0.6 : 0;
  fig.setLabels(design && !S.take ? callouts() : []);
  fig.assemble(S.step === 'make' ? (now.making?.steps || []).map((s) => s.instance) : [], S.step === 'make' && S.open === 2 && now.making ? S.asm : -1);
  fig.hand(S.hand?.poses || null);
  if (!design && fig.playing) fig.play(false);
  await ghost();
  fig.kick();
}

async function ghost() {
  const a = S.ghost && S.step === 'design' ? before() : null, k = a ? vkey(a) : '';
  if (k === ghostOf) return;
  ghostOf = k;
  if (!a) { fig.ghost(null); return; }
  const x = await assets(a);
  if (x.scene && ghostOf === k) fig.ghost(x.scene.instances.map((i) => ({ ...i, url: fileUrl(a, i.mesh) })), x.replay);
}
// The version to compare with: for a change the version it starts from, otherwise the one before
export function before() {
  if (dirty()) return version(S.edit.base);
  const v = version();
  return v?.parent ? version(v.parent) : null;
}

/* ---------- what the picture says ---------- */
const role = (name) => { const r = S.p.project.contract?.[name]; return r ? r.split('.') : ['*', name]; };
export function tipOf(scene) {
  const [inst, face] = role('tip');
  const i = scene.instances.find((x) => (inst === '*' || x.id === inst) && x.frames?.[face]);
  return i ? { id: i.id, at: i.frames[face] } : null;
}
function circleOf(scene) {
  const g = (S.p.project.goals || []).find((x) => x.kind === 'path' && x.path?.shape === 'circle'), tip = tipOf(scene);
  if (!g) return null;
  let depth = 0;
  if (tip && now.replay !== undefined) {
    const p = scene.instances.find((x) => x.id === tip.id).pose, [w, x, y, z] = p.slice(3), [a, b, c] = tip.at;
    const tx = 2 * (y * c - z * b), ty = 2 * (z * a - x * c), tz = 2 * (x * b - y * a), q = [p[0] + a + w * tx + y * tz - z * ty, p[1] + b + w * ty + z * tx - x * tz, p[2] + c + w * tz + x * ty - y * tx];
    depth = q[{ xz: 1, xy: 2, yz: 0 }[g.plane]];
  }
  return { center: g.path.center, r: g.path.r, plane: g.plane, depth };
}

export const reports = () => (dirty() || !S.d || S.d.version.status === 'running' ? [] : S.d.reports || []);
export const failure = () => { for (const r of reports()) if (['fail', 'error'].includes(r.status)) { const i = (r.items || []).find((x) => x.level === 'fail') || null; return { r, i, all: (r.items || []).filter((x) => x.level === 'fail') }; } return null; };
export const instances = () => now.scene?.instances || [];
export const instance = (id) => instances().find((i) => i.id === id);
export const name = (id) => { const i = instance(id), d = S.edit?.design || S.d?.design; if (!i) return id; const same = instances().filter((x) => (x.part || x.lib) === (i.part || i.lib)).length > 1; const own = id.replace(/[_-]+/g, ' ').replace(/([a-z])(\d)/, '$1 $2'), title = i.part ? d?.parts?.[i.part]?.title || i.title || id : own[0].toUpperCase() + own.slice(1); return same && i.part ? `${title}, ${id}` : title; };

// The instance an item of a report points at
export function where(i) {
  const w = i?.where || {}, has = (x) => instances().some((q) => q.id === x);
  if (w.instance && has(w.instance)) return w.instance;
  if (w.servo && has(w.servo)) return w.servo;
  if (w.part) return instances().find((q) => q.part === w.part)?.id || '';
  if (w.instances?.length) return w.instances.find(has) || '';
  if (w.ref) return String(w.ref).split(/[ /]/)[0].split('.')[0];
  if (w.connection) return now.scene?.joints.find((j) => j.id === w.connection)?.b || '';
  if (w.lib) return instances().find((q) => q.lib === w.lib)?.id || '';
  return '';
}
const badParts = () => { const f = failure(); const s = new Set((f?.all || []).map(where).filter(Boolean)); for (const x of loads()) if (x.share > 1) s.add(x.servo); return s; };

// Continuous torque of every servo as a share of what it can give
export function loads() {
  const s = dirty() ? S.edit.preview?.servos : S.d?.servos;
  return Object.entries(s || {}).map(([joint, x]) => ({ joint, ...x, share: x.rms_torque / x.budget })).sort((a, b) => b.share - a.share);
}

function callouts() {
  const out = [], f = failure(), l = loads()[0], tip = now.scene && tipOf(now.scene), v = version();
  if (S.hand?.joints) {
    for (const [j, x] of Object.entries(S.hand.joints).slice(0, 2)) {
      const b = loads().find((q) => q.joint === j), share = b ? Math.abs(x.tau) / b.budget : 0, id = b?.servo;
      if (id) out.push({ id, side: out.length ? 'l' : 'r', y: 0.14, w: 196, red: share > 1, html: esc(t('{} at {}% here', name(id), Math.round(share * 100))), sub: esc(t('{} N·m to hold still', Math.abs(x.tau).toFixed(3))) });
    }
    return out;
  }
  const fid = f?.i && where(f.i);
  if (fid) out.push({ id: fid, side: 'r', y: 0.16, w: 220, red: true, html: esc(tm(f.i)), sub: esc(name(fid)) });
  else if (l && instance(l.servo)) out.push({ id: l.servo, side: 'r', y: 0.14, w: 200, red: l.share > 1, html: esc(t('{} at {}% of its limit', name(l.servo), Math.round(l.share * 100))), sub: esc(t('Continuous torque {} N·m', +l.budget.toFixed(3))) });
  if (tip) {
    const goal = reports().filter((r) => r.check.endsWith('.goals')).flatMap((r) => r.items || []).find((i) => i.where?.ref?.startsWith(tip.id + '.') && i.level !== 'fail'), load = (S.p.project.goals || []).find((g) => g.kind === 'payload');
    const carries = load ? t('Carries {} g', load.mass_g) : '', said = goal ? tm(goal) : '';
    if ((said || carries) && (!fid || fid !== tip.id)) out.push({ id: tip.id, at: tip.at, side: 'r', y: 0.76, w: 190, html: esc(said || carries), sub: esc(said ? carries : dirty() || v?.status === 'running' ? t('Not checked yet') : '') });
  }
  return out;
}

/* ---------- moving it by hand ---------- */
let worker = null;
export function endHand() { worker?.terminate(); worker = null; S.hand = null; fig.hand(null); }
export async function startHand() {
  const v = S.d.version, sc = now.scene;
  endHand();
  const meshes = {}, [xml] = await Promise.all([fetch(fileUrl(v, 'model.xml')).then((r) => r.text()), ...[...new Set(sc.instances.map((i) => i.mesh))].map(async (m) => { meshes[m.split('/').pop()] = await (await fetch(fileUrl(v, m))).arrayBuffer(); })]);
  if (vkey(S.v) !== vkey(v)) return;
  const driven = sc.joints.filter((j) => j.actuator), angle = Object.fromEntries(driven.map((j) => [j.id, Math.round(j.home ?? 0)]));
  S.hand = { angle, driven, starting: true };
  fig.play(false);
  render();
  const w = worker = new Worker('/js/sim-worker.js', { type: 'module' });
  w.onmessage = ({ data: m }) => {
    if (worker !== w || !S.hand) return;
    if (m.error) { endHand(); render(); toast(t('The live simulation stopped: {}', m.error), true); return; }
    if (m.ready) { S.hand.starting = false; render(); return; }
    Object.assign(S.hand, { poses: m.poses, joints: m.joints });
    fig.hand(m.poses);
    const at = performance.now();
    if (at - (S.hand.drawn || 0) > 160) { S.hand.drawn = at; fig.setLabels(callouts()); }
  };
  w.onerror = (e) => { endHand(); render(); toast(t('The live simulation stopped: {}', e.message || ''), true); };
  w.postMessage({ load: { xml, meshes, home: Object.fromEntries(sc.joints.map((j) => [j.id, j.home])) } }, Object.values(meshes));
}
export function turn(joint, deg) { if (S.hand) { S.hand.angle[joint] = deg; worker?.postMessage({ target: { id: joint, deg } }); } }
export const canHand = () => !dirty() && S.d?.files.includes('model.xml') && now.scene?.joints.some((j) => j.actuator) && vkey(S.v) === vkey(S.d.version);
