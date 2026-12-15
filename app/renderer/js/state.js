// What the app knows, and how it gets to know it. Pages read S and call functions from here or the core directly.
import { clone, debounce } from './core.js';
import { t, tm } from './i18n.js';
import { call, upload } from './rpc.js';

export const S = {
  pg: 'new', step: 'design', pane: 'General', over: null, link: true, slim: false,
  app: null,                  // answer of `state`: settings, projects, examples, models, printers, ...
  p: null,                    // the open project: {project, runs, versions, draft, events, files, made}
  v: null,                    // {run, n} of the version on screen
  d: null,                    // its details from version_get
  edit: null,                 // the user's change: {design, base, note, preview, busy, problem, stack}
  sel: '', insp: '', curve: 'torque', chat: true, take: false, ghost: false, hand: null, msg: '',
  live: {}, check: null, fixes: null, open: 0, asm: 0, have: {}, said: {},
};
let draw = () => {}, queued = false;
export const onDraw = (f) => { draw = f; };
export function render() {
  if (queued) return;
  queued = true;
  setTimeout(() => { queued = false; draw(); }, 0);
}

let hide;
export function toast(text, bad = false) {
  const x = document.getElementById('toast');
  x.textContent = text;
  x.className = `on${bad ? ' bad' : ''}`;
  clearTimeout(hide);
  hide = setTimeout(() => { x.className = bad ? 'bad' : ''; }, bad ? 7000 : 3600);
}
// Run something and show what went wrong. Every command a button starts goes through here
export async function attempt(f) {
  try { return await f(); } catch (e) { toast(e.message || String(e), true); return undefined; }
}
export const busy = new Set();
export async function during(key, f) {
  if (busy.has(key)) return undefined;
  busy.add(key);
  render();
  try { return await attempt(f); } finally { busy.delete(key); render(); }
}

/* ---------- the app ---------- */
export const setting = (k) => S.app?.settings?.[k];
export async function set(key, value) {
  const r = await attempt(() => call('settings_set', { key, value }));
  if (r) S.app.settings = r;
  render();
  return !!r;
}
export async function refresh() { S.app = await call('state'); render(); }
export const refreshSoon = debounce(() => refresh().catch(() => {}), 250);
export const model = (key) => S.app?.models.models.find((m) => m.key === key);
export const modelTitle = (key) => model(key)?.title || key || '';
export const anyModel = () => S.app?.models.models.some((m) => m.ready && m.adapter !== 'scripted');

export function go(pg, more = {}) {
  Object.assign(S, { pg, over: null, ...more });
  try { localStorage.setItem('page', JSON.stringify({ pg, id: S.p?.project.id })); } catch { /* private mode */ }
  render();
}

/* ---------- the project ---------- */
export const vkey = (v) => (v ? `${v.run}/${v.n}` : '');
export const liveRun = () => S.p?.runs.filter((r) => r.kind === 'model' && ['running', 'waiting', 'paused'].includes(r.status)).at(-1) || null;
export const checking = () => S.p?.runs.some((r) => r.kind === 'check' && r.status === 'running');
export const version = (v = S.v) => S.p?.versions.find((x) => vkey(x) === vkey(v)) || null;
export const newest = () => S.p?.versions.at(-1) || null;
export const design = () => S.edit?.design || S.d?.design || null;
const details = new Map();

export async function openProject(id, more = {}) {
  const same = S.p?.project.id === id;
  if (!same) {
    const p = await attempt(() => call('project_get', { id }));
    if (!p) { go('new'); return; }
    Object.assign(S, { p, v: null, d: null, edit: null, sel: '', insp: '', hand: null, fixes: null, live: {}, check: null, asm: 0, open: 0, step: 'design', ghost: false, take: false, msg: '', compare: null });
    try { S.have = JSON.parse(localStorage.getItem('have-' + id) || '{}'); } catch { S.have = {}; }
    if (p.draft?.design) S.edit = { design: p.draft.design, base: p.draft.base, note: p.draft.note || '', stack: [] };
  }
  go('proj', more);
  const n = S.edit?.base && version(S.edit.base) ? S.edit.base : newest();
  if (!same && n) await select(n, { keepEdit: true });
  if (S.edit) preview();
}
export async function reloadProject() {
  if (!S.p) return;
  const p = await attempt(() => call('project_get', { id: S.p.project.id }));
  if (p) { S.p = p; render(); }
}

export async function select(v, { keepEdit = false } = {}) {
  if (!v) return;
  S.v = { run: v.run, n: v.n };
  S.hand = null;
  S.fixes = null;
  if (!keepEdit && S.edit) dropEdit();
  render();
  const k = vkey(v);
  const old = details.get(S.p.project.id + k);
  if (old && old.version.status === version(v)?.status) S.d = old;
  else {
    const d = await attempt(() => call('version_get', { project: S.p.project.id, run: v.run, n: v.n }));
    if (!d || vkey(S.v) !== k) return;
    S.d = d;
    if (d.version.status !== 'running') details.set(S.p.project.id + k, d);
    if (details.size > 40) details.delete(details.keys().next().value);
  }
  render();
  findFixes();
}
export const forget = (v) => details.delete(S.p?.project.id + vkey(v));

/* ---------- suggestions ---------- */
async function findFixes() {
  const v = version(), k = vkey(v);
  if (!v || v.status !== 'fail' || S.edit || liveRun()?.status === 'running' || S.fixes?.key === k) return;
  S.fixes = { key: k, list: [], busy: true };
  render();
  try {
    const list = await call('edit_fixes', { project: S.p.project.id, design: S.d.design, tag: k });
    if (S.fixes?.key === k) S.fixes = { key: k, list, busy: false };
  } catch { if (S.fixes?.key === k) S.fixes.busy = false; }
  render();
}

/* ---------- changing a design by hand ---------- */
export const dirty = () => !!S.edit;
export function change(fn, note) {
  if (liveRun()?.status === 'running' || !S.d) { toast(t('Wait until this run ends, or stop it first')); return; }
  const before = S.edit?.design || S.d.design, d = clone(before);
  fn(d);
  const e = S.edit || { base: S.v, stack: [] };
  e.stack = [...e.stack, { design: before, note: e.note }].slice(-60);
  S.edit = { ...e, design: d, note: note || e.note || t('Your change') };
  S.hand = null;
  render();
  previewSoon();
}
export function undo() {
  const e = S.edit;
  if (!e) return;
  const last = e.stack.pop();
  if (!last || !e.stack.length) { dropEdit(); render(); return; }
  Object.assign(e, { design: last.design, note: last.note });
  previewSoon();
  render();
}
export function dropEdit() {
  S.edit = null;
  call('project_draft', { id: S.p.project.id, draft: null }).catch(() => {});
}
async function preview() {
  const e = S.edit;
  if (!e) return;
  const d = e.design;
  e.busy = true;
  render();
  try {
    const r = await call('edit_preview', { project: S.p.project.id, design: d });
    if (S.edit !== e || e.design !== d) return;
    if (r) { e.preview = r; e.problem = r.problem ? tm(r, 'problem') : ''; if (r.design) e.solved = r.design; }
  } catch (x) { if (S.edit === e) e.problem = x.message; }
  if (S.edit === e && e.design === d) e.busy = false;
  render();
  call('project_draft', { id: S.p.project.id, draft: { design: d, base: e.base, note: e.note } }).catch(() => {});
}
export const previewSoon = debounce(preview, 140);
export async function checkEdit() {
  const e = S.edit;
  if (!e) return;
  await during('check', async () => {
    const v = await call('version_check', { project: S.p.project.id, design: e.solved && !e.busy ? e.solved : e.design, summary: e.note, parent: e.base, by: e.by || 'you' });
    dropEdit();
    addVersion({ ...v, funnel: [] });
    await select(v);
  });
}

/* ---------- runs ---------- */
export async function startRun(feedback, opts = {}) {
  const p = S.p.project;
  return during('start', async () => {
    const r = await call('run_start', { project: p.id, feedback, parent: S.v && S.p.versions.length ? S.v : null, use_draft: dirty(), ...opts });
    if (S.edit) S.edit = null;
    addRun(r);
    S.fixes = null;
    return r;
  });
}
export const addRun = (r) => {
  const l = S.p.runs, i = l.findIndex((x) => x.id === r.id);
  if (i < 0) l.push(r); else l[i] = { ...l[i], ...r };
  S.p.events[r.id] ||= [];
};
export const addVersion = (v) => {
  const l = S.p.versions, i = l.findIndex((x) => vkey(x) === vkey(v));
  if (i < 0) l.push(v); else l[i] = { ...l[i], ...v };
};

/* ---------- events from the core ---------- */
const jump = () => S.pg === 'proj' && !S.edit;
export const handlers = {
  link(up) { S.link = up; if (up && S.app) { refresh().then(() => reloadProject()).catch(() => {}); } render(); },
  run(r) {
    if (S.p?.project.id === r.project) {
      const was = S.p.runs.find((x) => x.id === r.id)?.status;
      addRun(r);
      if (r.status !== 'running') delete S.live[r.id];
      if (was === 'running' && ['passed', 'stopped', 'done'].includes(r.status) && jump()) findFixes();
    }
    refreshSoon();
    render();
  },
  event(e) {
    if (S.p?.project.id !== e.project) return;
    (S.p.events[e.run] ||= []).push(e);
    if (e.kind === 'assistant') S.live[e.run] = { text: '', tool: '' };
    render();
  },
  delta(d) {
    if (S.p?.project.id !== d.project) return;
    const l = S.live[d.run] ||= { text: '', tool: '' };
    if (d.kind === 'text') l.text += d.text;
    else if (d.kind === 'tool') l.tool = d.text;
    else l.thinking = true;
    soon();
  },
  usage(u) { const r = S.p?.runs.find((x) => x.id === u.run); if (r) { r.usage = u.usage; r.limits = u.limits || r.limits; soon(); } },
  version(v) {
    if (S.p?.project.id !== v.project) return;
    const isNew = !version(v);
    addVersion(v);
    forget(v);
    S.check = null;
    if ((isNew && jump()) || vkey(S.v) === vkey(v)) { S.fixes = null; select(v, { keepEdit: true }); }
    refreshSoon();
    render();
  },
  check(c) { if (S.p?.project.id === c.project) { const k = vkey(c); if (S.check?.key !== k) S.check = { key: k, done: {}, title: '' }; if (c.report) S.check.done[c.report.check] = c.report; else S.check.title = c.title || c.running; S.check.stage = c.stage || c.report?.stage; soon(); } },
  fix(f) { if (S.fixes && S.fixes.key === f.tag) { S.fixes.list.push(f.fix); render(); } },
  action(a) { S.said[a.action] = tm(a, 'text'); soon(); },
};
const soon = (() => { let id = 0; return () => { if (!id) id = setTimeout(() => { id = 0; render(); }, 90); }; })();

/* ---------- files ---------- */
export async function takeFile(file) { return { id: await upload(file), name: file.name }; }
