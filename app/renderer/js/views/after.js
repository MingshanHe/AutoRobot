// The History tab, and the dialogs to rename, duplicate and delete a project.
import { fmt, html, raw, usd } from '../core.js';
import { minutes, t, tm, when } from '../i18n.js';
import { call, download } from '../rpc.js';
import { S, attempt, busy, during, go, openProject, refresh, render, toast, vkey } from '../state.js';
import { bt, dialog, input, lk, on, spinner } from '../ui.js';
import { by, verdict } from './chat.js';

/* ---------- History ---------- */
export function pgHist() {
  const vs = S.p.versions, h = (S.compare || [vs.at(-2), vs.at(-1)].filter(Boolean).map(vkey)).filter((k) => vs.some((v) => vkey(v) === k)), [a, b] = h.map((k) => vs.find((v) => vkey(v) === k));
  const cost = (v) => { const r = S.p.runs.find((x) => x.id === v.run); return v.by !== 'model' || r?.usage?.usd == null ? '' : usd(r.usage.usd / Math.max(1, r.usage.versions)); }, H = 47;
  const at = (v) => vs.findIndex((x) => vkey(x) === vkey(v)), y = (i) => 26 + i * H, links = vs.map((v, i) => { const p = v.parent ? at(v.parent) : -1; return p < 0 ? '' : p === i - 1 ? `<path d="M20 ${y(p)}V${y(i)}"/>` : `<path d="M20 ${y(p)}C42 ${y(p) + 12} 42 ${y(i) - 12} 20 ${y(i)}"/>`; }).join('');
  if (a && b) diff(a, b);
  return html`<div class="pg" data-k="hist"><div class="wd"><h1>${t('Every version is kept')}</h1><p class="lead2">${t('Open any version, continue from it, or tick two to compare them.')}</p>${vs.length ? html`<div style="display:grid;grid-template-columns:46px minmax(0,1fr);align-items:start"><svg class="ln hist-g" width="46" height="${36 + vs.length * H}" style="margin-top:30px" aria-hidden="true">${raw(links)}${vs.map((v, i) => raw(`<circle cx="20" cy="${y(i)}" r="6" class="${v.status === 'pass' ? 'k' : ['fail', 'error'].includes(v.status) ? 'rf' : 'f'}"/>`))}</svg><table><tr><th></th><th>${t('Version')}</th><th>${t('Change')}</th><th>${t('Made by')}</th><th>${t('Result')}</th><th class="r">${t('Cost')}</th><th></th></tr>${vs.map((v) => { const [c, s] = verdict(v), k = vkey(v); return html`<tr style="height:${H}px" data-k="h-${k}"><td style="width:26px;padding:0"><input type="checkbox" data-c="cmpv|${k}" ${h.includes(k) && html`checked`} aria-label="v${v.n}"></td><td style="padding:0">${lk(`ver|${v.run}|${v.n}`, `v${v.n}`)}</td><td style="padding:0 14px 0 0">${tm(v, 'summary')}<span class="sm dim" style="display:block">${when(v.created)}</span></td><td class="dim" style="padding:0 14px 0 0">${by(v)}</td><td style="padding:0 14px 0 0" class="${c}">${s}</td><td class="r num" style="padding:0 14px 0 0">${cost(v)}</td><td class="r" style="padding:0">${S.p.runs.find((r) => r.id === v.run)?.kind === 'model' && bt(`trace|${v.run}`, t('Steps'), 's')}</td></tr>`; })}</table></div>` : html`<p class="dim">${t('There is no version yet.')}</p>`}
  ${a && b && html`<h2 style="margin:34px 0 8px">${t('What changed from v{} to v{}', a.n, b.n)}</h2>${S.diff?.key === vkey(a) + vkey(b) ? html`<table style="max-width:720px"><tr><th></th><th class="r">v${a.n}</th><th class="r">v${b.n}</th></tr>${S.diff.rows.map(([l, x, z]) => html`<tr><td>${l}</td><td class="r num dim">${x}</td><td class="r num ${x !== z ? 'b' : ''}">${z}</td></tr>`)}</table>${!S.diff.changed && html`<p class="sm dim" style="margin-top:8px">${t('The design is the same.')}</p>`}` : spinner}`}
  <div class="row wrap" style="margin-top:26px">${bt('export', busy.has('export') ? spinner : t('Export project'), '', { off: busy.has('export') })}${bt('rename', t('Rename'))}${bt('dup', t('Duplicate project'))}${bt('del', t('Delete project…'))}</div></div></div>`;
}
async function diff(a, b) {
  const key = vkey(a) + vkey(b);
  if (S.diff?.key === key || diff.busy === key) return;
  diff.busy = key;
  const get = (v) => call('version_get', { project: S.p.project.id, run: v.run, n: v.n }), r = await attempt(() => Promise.all([get(a), get(b)]));
  diff.busy = '';
  if (!r) return;
  const [x, y] = r, out = [], P = new Set([...Object.keys(x.design.params || {}), ...Object.keys(y.design.params || {})]), show = (v) => (v == null ? t('none') : typeof v === 'number' ? fmt(v, 2) : String(v));
  for (const k of P) if (JSON.stringify(x.design.params?.[k]) !== JSON.stringify(y.design.params?.[k])) out.push([k, show(x.design.params?.[k]), show(y.design.params?.[k])]);
  for (const [f, title] of [['parts', t('Part {}')], ['instances', t('Placed {}')], ['connections', t('Connection {}')]]) for (const k of new Set([...Object.keys(x.design[f] || {}), ...Object.keys(y.design[f] || {})])) {
    const p = x.design[f]?.[k], q = y.design[f]?.[k];
    if (JSON.stringify(p) === JSON.stringify(q)) continue;
    out.push([title.replace('{}', k), !p ? t('none') : p.lib || t('as before'), !q ? t('removed') : q.lib && q.lib !== p?.lib ? q.lib : p ? t('changed') : t('new')]);
  }
  if (JSON.stringify(x.design.motion) !== JSON.stringify(y.design.motion)) out.push([t('Motion'), `${fmt(x.design.motion?.duration)} s`, x.design.motion?.duration === y.design.motion?.duration ? t('changed') : `${fmt(y.design.motion?.duration)} s`]);
  const changed = out.length > 0, top = (d) => { const l = Object.values(d.servos || {}).map((s) => s.rms_torque / s.budget); return l.length ? `${Math.round(Math.max(...l) * 100)}%` : t('not run'); }, mass = (d) => (d.making ? `${fmt(d.making.mass_g)} g` : t('not run')), time = (d) => (d.making ? minutes(d.making.minutes) : t('not run'));
  out.push([t('Highest torque'), top(x), top(y)], [t('Printed weight'), mass(x), mass(y)], [t('Print time'), time(x), time(y)]);
  S.diff = { key, rows: out, changed };
  render();
}

/* ---------- dialogs ---------- */
export const deleteDialog = () => dialog(html`<h1>${t('Delete {}?', S.p.project.title)}</h1><p style="margin:10px 0 20px">${t('This removes {0} {0|version|versions} and their files. You can bring them back from Storage for 30 days.', S.p.versions.length)}</p><div class="row"><span class="sp"></span>${bt('close', t('Cancel'))}${bt('delok', t('Delete'), 'p')}</div>`, '', t('Delete'));
export const renameDialog = (o) => dialog(html`<h1>${o.copy ? t('Duplicate project') : t('Rename')}</h1><div style="margin:14px 0 20px">${input('newname', o.title, t('Name'))}</div><div class="row"><span class="sp"></span>${bt('close', t('Cancel'))}${bt(o.copy ? 'dupok' : 'renameok', o.copy ? t('Duplicate') : t('Save'), 'p')}</div>`, '', t('Name'));

on({
  cmpv: (v, el, k) => { const cur = S.compare || S.p.versions.slice(-2).map(vkey), order = S.p.versions.map(vkey); S.compare = (el.checked ? [...cur.filter((x) => x !== k).slice(-1), k] : cur.filter((x) => x !== k)).sort((a, b) => order.indexOf(a) - order.indexOf(b)); render(); },
  export: () => during('export', async () => download(await call('project_export', { id: S.p.project.id }))),
  rename: () => { S.over = { kind: 'rename', title: S.p.project.title }; render(); },
  dup: () => { S.over = { kind: 'rename', copy: true, title: t('{} copy', S.p.project.title) }; render(); },
  renameok: async () => { const title = document.getElementById('newname').value, p = await attempt(() => call('project_update', { id: S.p.project.id, title })); if (p) { S.p.project = { ...S.p.project, ...p }; S.over = null; refresh(); } },
  dupok: async () => { const p = await attempt(() => call('project_copy', { id: S.p.project.id, title: document.getElementById('newname').value })); if (p) { S.over = null; await refresh(); openProject(p.id); } },
  del: () => { S.over = { kind: 'del' }; render(); },
  delok: async () => { const id = S.p.project.id, done = await attempt(async () => { await call('project_delete', { id }); return true; }); S.over = null; if (done) { S.p = null; S.v = null; S.d = null; go('new'); await refresh(); toast(t('Deleted. You can bring it back from Settings, Storage.')); } else render(); },
});
