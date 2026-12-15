// Starts the page, draws it, and passes clicks and keys on to the actions.
import { drawCharts } from './chart.js';
import { $, $$, html, morph } from './core.js';
import { setLanguage, t, tm } from './i18n.js';
import { connect, subscribe } from './rpc.js';
import { fig, syncStage } from './stage.js';
import { S, dirty, handlers, onDraw, openProject, refresh, reloadProject, render, setting, toast } from './state.js';
import { A, on } from './ui.js';
import { pgHist } from './views/after.js';
import { head, pgDesign } from './views/design.js';
import { loadHarness, pgHar } from './views/harness.js';
import { loadLibrary, pgLib, syncPart, themePart } from './views/library.js';
import { pgMake } from './views/make.js';
import { pgNew } from './views/new.js';
import { over } from './views/over.js';
import { loadSync, pgSet, watchUpdates } from './views/settings.js';
import { side } from './views/side.js';
import { tellPanels } from './views/panel.js';

const desktop = window.desktop;
document.documentElement.classList.toggle('mac', desktop?.platform === 'darwin');       // the window of macOS has no title bar

/* ---------- drawing ---------- */
const PAGES = { new: pgNew, lib: pgLib, har: pgHar, set: pgSet }, STEPS = { design: pgDesign, make: pgMake, hist: pgHist };
const SCROLLS = '.log,.insp,.pg,.lb>div,.two>div';
let place = '', focused = null;
function draw() {
  if (!S.app) return;
  const at = [S.pg, S.pg === 'proj' ? S.p?.project.id + S.step : '', S.pg === 'set' ? S.pane : ''].join(), moved = at !== place, log = $('#log'), bottom = !log || log.scrollHeight - log.scrollTop - log.clientHeight < 60;
  place = at;
  side();
  if (S.pg === 'proj' && !S.p) S.pg = 'new';
  morph($('#main'), S.pg === 'proj' ? html`${head()}${STEPS[S.step]()}` : (PAGES[S.pg] || pgNew)());
  if (moved) for (const x of $$(SCROLLS)) x.scrollTop = 0;
  if (bottom || moved) { const l = $('#log'); if (l) l.scrollTop = l.scrollHeight; }
  const o = $('#over'), was = o.childElementCount > 0;
  morph(o, over());
  if (S.over && !was) { focused = document.activeElement; setTimeout(() => { const d = $('#over [role=dialog]'); if (d && !d.contains(document.activeElement)) ($('input,textarea,select,button', d) || d).focus(); }, 0); }
  if (!S.over && was) { focused?.isConnected && focused.focus({ preventScroll: true }); focused = null; }
  morph($('#offline'), S.link ? '' : html`<div class="off-line"><h2>${t('The core has stopped')}</h2><p class="dim">${t('Trying to reach it again. Nothing that was saved is lost.')}</p>${desktop ? '' : html`<p class="sm dim">python -m autorobot serve</p>`}</div>`);
  document.title = S.pg === 'proj' && S.p ? `${S.p.project.title} · AutoRobot` : 'AutoRobot';
  drawCharts();
  syncStage().then(() => tellPanels()).catch((e) => console.error(e));
  syncPart();
  desktop?.setBusy(S.app.projects.filter((p) => p.state === 'working').length);
}
onDraw(draw);

/* ---------- size, theme ---------- */
// A narrow window shows the whole app smaller. The text size from the settings works the same way
function size() {
  const big = (setting('text_size') || 100) / 100, z = Math.min(big, innerWidth / 1240);
  document.body.style.zoom = z;
  document.documentElement.style.setProperty('--z', z);       // the window buttons of macOS do not shrink with the page, see .mac in app.css
  document.documentElement.style.setProperty('--h', `${innerHeight / z}px`);
  drawCharts();
  fig.kick();
}
function theme() {
  const dark = setting('theme') === 'dark';
  document.documentElement.toggleAttribute('data-dark', dark);
  desktop?.setTheme(dark ? 'dark' : 'light');
  fig.theme();
  themePart();
  render();
}
addEventListener('resize', size);
document.addEventListener('theme', theme);

/* ---------- clicks, fields, keys ---------- */
on({ go: (p) => { S.over = null; S.pg = p; if (p === 'har') loadHarness(); if (p === 'lib') loadLibrary(); try { localStorage.setItem('page', JSON.stringify({ pg: p })); } catch { /* private mode */ } render(); } });
function act(s, ...more) {
  const [n, ...a] = s.split('|');
  if (S.over?.kind === 'pal' && n !== 'pal' && n !== 'pq') S.over = null;
  if (!A[n]) { console.error(`There is no action ${n}`); return undefined; }
  return A[n](...more, ...a);
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-a]');
  if (b && !b.disabled) { if (b.tagName !== 'A') e.preventDefault(); act(b.dataset.a); } else if (e.target.id === 'over' && S.over?.kind !== 'wiz') A.close();
});
const value = (x) => (x.type === 'checkbox' ? x.checked : x.value);
document.addEventListener('input', (e) => { if (e.target.dataset.i) act(e.target.dataset.i, value(e.target), e.target); });
document.addEventListener('change', (e) => { if (e.target.dataset.c) { e.target._shown = e.target.value; act(e.target.dataset.c, value(e.target), e.target); } });
document.addEventListener('submit', (e) => { e.preventDefault(); if (e.target.dataset.s) act(e.target.dataset.s); });
document.addEventListener('keydown', (e) => {
  const x = e.target, typing = (/^(INPUT|TEXTAREA|SELECT)$/.test(x.tagName) && !['range', 'checkbox'].includes(x.type)) || x.isContentEditable, ctrl = e.ctrlKey || e.metaKey;
  if (ctrl && e.key === 'k') { e.preventDefault(); A.pal(); return; }
  if (e.key === 'Escape') { if (S.over) A.close(); else if (S.sel) A.pick(''); return; }
  if (S.over) {
    if (S.over.kind === 'pal') { if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); S.over.at += e.key === 'ArrowDown' ? 1 : -1; render(); setTimeout(() => $('#pl [aria-selected=true]')?.scrollIntoView({ block: 'nearest' }), 20); } else if (e.key === 'Enter') { e.preventDefault(); const h = S.over.hits?.[S.over.at]; if (h) act(h[2]); } } else if (e.key === 'Tab') trap(e);
    return;
  }
  if (ctrl && e.key === 'n') { e.preventDefault(); A.go('new'); return; }
  if (ctrl && e.key === 'Enter') { if (S.pg === 'new') A.start(); else $('.cmp')?.requestSubmit(); return; }
  if (ctrl && e.key === 'z' && !typing && dirty()) { e.preventDefault(); A.undo(); return; }
  if (e.key === 'Enter' && x.matches?.('tr[data-a]')) { act(x.dataset.a); return; }
  if (typing || ctrl || e.altKey || S.pg !== 'proj' || S.step !== 'design') return;
  if (e.code === 'Space' && x.tagName !== 'BUTTON' && !S.hand) { e.preventDefault(); A.play(); } else if (e.key === 'f') A.fit(); else if (e.key === 'e') A.take();
});
function trap(e) {
  const l = $$('button:not([disabled]),input,textarea,select,a[href]', $('#over')).filter((x) => x.offsetParent), a = document.activeElement;
  if (!l.length) return;
  if (e.shiftKey && a === l[0]) { e.preventDefault(); l.at(-1).focus(); } else if (!e.shiftKey && a === l.at(-1)) { e.preventDefault(); l[0].focus(); }
}

/* ---------- notifications of the system ---------- */
const told = new Map();
function notify(r) {
  const was = told.get(r.id), title = S.app?.projects.find((p) => p.id === r.project)?.title;
  told.set(r.id, r.status);
  if (!title || !setting('notify') || !['running', undefined].includes(was) || was === undefined || document.hasFocus()) return;
  const body = { passed: t('It passed all checks.'), waiting: t('It has a question for you.'), paused: t('It is paused.'), stopped: tm(r, 'detail'), done: tm(r, 'detail') }[r.status];
  if (body && r.kind === 'model') desktop?.notify({ title, body, key: r.project });
}
desktop?.onNotify?.((key) => { if (key) openProject(typeof key === 'string' ? key : key.key); });

// A sync that brought something changes everything that is on the screen
let lastSync = 0;
async function synced(s) {
  S.sync = s;
  render();
  if (s.busy || !s.last || s.last.at === lastSync) return;
  lastSync = s.last.at;
  if (!s.last.down) return;
  await refresh();
  await setLanguage(setting('language'));
  theme();
  size();
  await reloadProject();
  if (S.pg === 'lib') loadLibrary(); else if (S.pg === 'har') loadHarness();
}
subscribe((event, data) => {
  if (event === 'sync') synced(data); else handlers[event]?.(data);
  if (event === 'run') notify(data);
  if (event === 'link' && data) loadSync();
});

(async () => {
  try { S.slim = !!localStorage.getItem('slim'); } catch { /* private mode */ }
  await connect();
  await refresh();
  await setLanguage(setting('language'));
  theme();
  size();
  for (const p of S.app.projects) if (p.state === 'working' && p.run) told.set(p.run, 'running');
  let last = {};
  try { last = JSON.parse(localStorage.getItem('page') || '{}'); } catch { /* starts on the first page */ }
  const first = S.app.projects.find((p) => p.id === last.id) || (last.pg ? null : S.app.projects[0]);
  if (first && (!last.pg || last.pg === 'proj')) await openProject(first.id); else A.go(PAGES[last.pg] ? last.pg : 'new');
  if (!setting('first_start_done')) A.wiz();
  if (S.app.problem) { toast(t('The settings file was damaged. It was set aside, and the app uses its defaults.'), true); }
  const old = S.app.moved;
  if (old?.problem) toast(tm(old, 'problem'), true); else if (old?.projects) toast(t('{0} {0|project|projects} of version 0.1 {0|is|are} here now. The old data was not changed.', old.projects));
  watchUpdates();
  document.documentElement.dataset.ready = '1';
})();
