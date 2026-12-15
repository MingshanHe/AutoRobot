// What opens above a page: the steps of a run, search, all dimensions. Dialogs that belong to one page are in that page's file.
import { $, html, usd } from '../core.js';
import { count, span, t, tx } from '../i18n.js';
import { call, download } from '../rpc.js';
import { instances, name } from '../stage.js';
import { S, addRun, attempt, change, design, go, render } from '../state.js';
import { A, bt, dialog, on, seg, spinner } from '../ui.js';
import { deleteDialog, renameDialog } from './after.js';
import { did } from './chat.js';
import { scriptDialog } from './design.js';
import { H, addDialog, promptDrawer, setupDialog } from './harness.js';
import { L, partDialog } from './library.js';
import { goalDialog, goalsDialog } from './new.js';
import { noticesDialog, priceDialog, restoreDialog, wizard } from './settings.js';

const KINDS = { trace, pal, params, script: scriptDialog, goal: goalDialog, goals: goalsDialog, part: partDialog, addm: addDialog, mkset: setupDialog, prompt: promptDrawer, del: deleteDialog, rename: renameDialog, price: priceDialog, restore: restoreDialog, notices: noticesDialog, wiz: wizard, fork: forkDialog };
export const over = () => (S.over ? KINDS[S.over.kind](S.over) : '');

/* ---------- the steps of a run ---------- */
const json = (x) => JSON.stringify(x, null, 2);
// A message as it went out, in whatever form the provider uses
function words(m) {
  if (m == null) return '';
  if (typeof m === 'string') return m;
  if (Array.isArray(m)) return m.map(words).filter(Boolean).join('\n\n');
  if (typeof m.text === 'string') return m.text;
  if (m.content !== undefined) return (m.tool_use_id || m.tool_call_id ? `[${m.tool_use_id || m.tool_call_id}]\n` : '') + words(m.content);
  if (m.parts) return words(m.parts);
  if (m.output !== undefined) return words(m.output);
  if (m.type === 'image' || m.inline_data || m.source?.data) return `[${t('Picture')}]`;
  return json(m);
}
function trace(o) {
  const d = o.data, x = o.turn;
  return html`<div class="dw" role="dialog" aria-modal="true" aria-label="${t('Steps')}"><header class="ph"><h1>${t('Every step of this run')}</h1><span class="sp"></span>${bt('texport', t('Export'), 's')}${bt('close', t('Close'), 's')}</header><div class="tr">${!d ? html`<p style="padding:20px">${spinner}</p>` : html`<div class="ls">${d.turns.map((q) => html`<button type="button" data-a="tr|${q.n}" aria-pressed="${o.n === q.n}" data-k="tr-${q.n}">${t('Turn {}', q.n)}${q.errors > 0 && html` <span class="red">!</span>`}<span class="sm" style="display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${q.tools.length ? q.tools.map((n) => did({ name: n, args: {} }).split('\n')[0].trim()).slice(0, 2).join(', ') : q.text}</span><span class="sm dim num">${[q.seconds != null && span(q.seconds), q.usd != null && usd(q.usd)].filter(Boolean).join(', ')}</span></button>`)}${!d.turns.length && html`<p class="dim" style="padding:10px">${t('Nothing yet')}</p>`}</div>
  <div>${!x ? spinner : html`<div class="row wrap" style="margin-bottom:12px">${seg('trt', [['got', t('What it got')], ['said', t('What it said')], ['did', t('What it did')]], o.tab)}<span class="sp"></span><span class="sm dim num">${[!d.scripted && x.usage && t('{} tokens', count(['input', 'cache_read', 'cache_write', 'output'].reduce((a, k) => a + (x.usage[k] || 0), 0))), x.seconds != null && span(x.seconds), x.usd != null && usd(x.usd)].filter(Boolean).join(', ')}</span></div>
  ${o.tab === 'got' ? html`${x.first && html`<details style="margin-bottom:10px"><summary>${t('Instructions and {0} {0|tool|tools}', x.first.tools.length)}</summary><pre style="margin-top:8px">${x.first.system}\n\n${x.first.tools.map((q) => `${q.name}: ${q.description}`).join('\n\n')}</pre></details>`}<pre>${words(x.sent) || t('Nothing new was sent.')}</pre>` : o.tab === 'said' ? html`${x.thinking && html`<p class="sm dim" style="margin-bottom:4px">${t('Thinking')}</p><pre style="margin-bottom:12px">${x.thinking}</pre>`}<pre>${x.text || t('No text in this turn.')}</pre>` : html`${x.calls.map((c) => { const r = x.results.find((q) => q.id === c.id); return html`<p style="margin:0 0 6px"><b>${c.name}</b> ${r?.error ? html`<span class="red sm">${t('failed')}</span>` : ''}</p><pre style="margin-bottom:6px;max-height:300px;overflow:auto">${json(c.args)}</pre><pre style="margin-bottom:18px;max-height:300px;overflow:auto" class="${r?.error ? 'red' : 'dim'}">${r ? words(r.content) : t('No answer yet')}</pre>`; })}${!x.calls.length && html`<p class="dim">${t('It used no tool in this turn.')}</p>`}`}
  ${!d.scripted && html`<p class="sm dim" style="margin:12px 0">${t('This is exactly what was sent and received. Models always work in English.')}</p>`}${d.turns.find((q) => q.n === o.n)?.done && !d.scripted && bt(`fork|${o.n}`, t('Continue from this step'))}`}</div>`}</div></div>`;
}
async function showTurn(n) {
  const o = S.over;
  o.n = n;
  o.turn = null;
  render();
  const x = await attempt(() => call('run_turn', { project: S.p.project.id, run: o.run, n }));
  if (S.over === o && o.n === n) { o.turn = x; render(); }
}
function forkDialog(o) {
  return dialog(html`<h1>${t('Continue from turn {}', o.n)}</h1><p class="dim" style="margin:6px 0 12px">${t('Everything up to this turn stays the same, also the modules and the checks. What came later stays in the old run.')}</p><textarea class="in" id="forktext" rows="4" aria-label="${t('Message')}" placeholder="${t('What should it do differently? You can leave this empty.')}"></textarea><div class="foot"><span class="sp"></span>${bt('close', t('Cancel'))}${bt('forkok', t('Continue'), 'p')}</div>`, '', t('Continue'));
}

/* ---------- search ---------- */
function pal(o) {
  const q = o.q.toLowerCase(), rows = [...S.app.projects.map((p) => [p.title, t('Project'), `proj|${p.id}`]), ...(S.p ? instances().map((i) => [name(i.id), t('Part of {}', S.p.project.title), `palpick|${i.id}`]) : []),
    ...(L.list?.entries || []).map((e) => [tx(e.title), t('Library'), `libopen|${e.id}`]), ...(H.d?.modules || []).map((m) => [tx(m.title), t('Module'), `modopen|${m.id}`]),
    [t('New project'), t('Page'), 'go|new'], [t('Library'), t('Page'), 'go|lib'], [t('Harness'), t('Page'), 'go|har'],
    [t('Add an API key'), t('Settings'), 'pane|AI models'], [t('Change language'), t('Settings'), 'pane|General'], [t('Printer'), t('Settings'), 'pane|Printer'], [t('Design tools'), t('Settings'), 'pane|Design tools'], [t('Simulation'), t('Settings'), 'pane|Simulation'], ['GitHub', t('Settings'), 'pane|GitHub'], [t('Backup'), t('Settings'), 'pane|Storage'], [t('Shortcuts'), t('Settings'), 'pane|Shortcuts'], [t('Add a part'), t('Library'), 'paladd'], [t('Add a module'), t('Harness'), 'palmod']];
  const hit = rows.filter((r) => `${r[0]} ${r[1]}`.toLowerCase().includes(q)).slice(0, q ? 40 : 9);
  o.hits = hit;
  o.at = Math.max(0, Math.min(o.at, hit.length - 1));
  return dialog(html`<input class="in" id="pq" data-i="pq" value="${o.q}" autocomplete="off" placeholder="${t('Search projects, parts, modules and commands')}" aria-label="${t('Search')}"><ul id="pl" role="listbox">${hit.map((r, i) => html`<li><button type="button" data-a="${r[2]}" role="option" aria-selected="${i === o.at}"><span class="sp">${r[0]}</span><span class="dim sm">${r[1]}</span></button></li>`)}${!hit.length && html`<li class="dim" style="padding:10px 12px">${t('Nothing found')}</li>`}</ul>`, 'pal', t('Search'));
}

/* ---------- all dimensions ---------- */
function params(o) {
  const v = S.edit?.preview?.params || S.d?.params || {};
  return dialog(html`<h1>${t('All dimensions')}</h1><p class="dim" style="margin:4px 0 10px">${t('Type a number, or a formula with other names such as {}.', Object.keys(o.values)[0] ? `${Object.keys(o.values)[0]} / 2 + 3` : 'a / 2 + 3')}</p><div style="max-height:54vh;overflow:auto"><table>${Object.entries(o.values).map(([k, x]) => html`<tr><td class="mono">${k}</td><td style="width:210px"><input class="in" id="pa-${k}" data-i="pa|${k}" value="${x}" aria-label="${k}"></td><td class="r num dim" style="width:90px">${typeof design().params[k] === 'string' && v[k] != null ? +(+v[k]).toFixed(2) : ''}</td></tr>`)}</table></div><div class="foot"><span class="sp"></span>${bt('close', t('Cancel'))}${bt('paramok', t('Preview'), 'p')}</div>`, '', t('All dimensions'));
}

on({
  close: () => { S.over = null; render(); },
  trace: async (run) => {
    const o = S.over = { kind: 'trace', run, tab: 'got', n: 0 };
    render();
    const d = await attempt(() => call('run_turns', { project: S.p.project.id, run }));
    if (!d || S.over !== o) { if (!d) A.close(); return; }
    o.data = d;
    if (d.scripted) o.tab = 'did';
    if (d.turns.length) showTurn(d.turns.at(-1).n); else render();
  },
  tr: (n) => showTurn(+n),
  trt: (k) => { S.over.tab = k; render(); },
  texport: () => attempt(async () => download(await call('run_export', { project: S.p.project.id, run: S.over.run }))),
  fork: (n) => { S.over = { kind: 'fork', run: S.over.run, n: +n }; render(); setTimeout(() => $('#forktext')?.focus(), 30); },
  forkok: () => attempt(async () => { const o = S.over, r = await call('run_fork', { project: S.p.project.id, run: o.run, turn: o.n, feedback: $('#forktext').value.trim() }); S.over = null; addRun(r); go('proj', { step: 'design' }); }),
  pal: async () => { S.over = { kind: 'pal', q: '', at: 0 }; render(); setTimeout(() => $('#pq')?.focus(), 0); if (!L.list) { L.list = await call('library_list').catch(() => null); render(); } if (!H.d) { H.d = await call('modules_list', {}).catch(() => null); render(); } },
  pq: (v) => { S.over.q = v; S.over.at = 0; render(); },
  palpick: (id) => { go('proj', { step: 'design', sel: id, insp: '' }); },
  paladd: async () => { go('lib'); const { loadLibrary } = await import('./library.js'); if (!L.list) await loadLibrary(); A.addp(); },
  palmod: async () => { go('har'); A.addm(); },
  params: () => { S.over = { kind: 'params', values: { ...design().params } }; render(); },
  pa: (v, el, k) => { S.over.values[k] = v; },
  paramok: () => { const v = S.over.values, old = design().params, out = Object.fromEntries(Object.entries(v).map(([k, x]) => [k, typeof x === 'string' && x.trim() !== '' && Number.isFinite(+x) ? +x : x])), n = Object.keys(out).filter((k) => out[k] !== old[k]); S.over = null; if (n.length) change((d) => { Object.assign(d.params, out); }, n.length === 1 ? t('{} set to {}', n[0], String(out[n[0]])) : t('{} dimensions changed', n.length)); render(); },
});
