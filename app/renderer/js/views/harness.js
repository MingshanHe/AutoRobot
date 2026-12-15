// The Harness page: the modules in the order of a run, what the model is given, and the source of every module.
import { $, html } from '../core.js';
import { count, t, tm, tx } from '../i18n.js';
import { call } from '../rpc.js';
import { S, attempt, busy, during, go, render, setting, toast } from '../state.js';
import { bt, dialog, form, input, lk, on, pick, spinner, sw } from '../ui.js';

export const H = { d: null, setup: '', id: 'cost-limit', files: null, file: '', mine: {}, test: null, prompt: null, diff: false };
const mod = (id = H.id) => H.d?.modules.find((m) => m.id === id);
export async function loadHarness() {
  H.setup ||= setting('setup');
  const d = await attempt(() => call('modules_list', { setup: H.setup }));
  if (!d) return;
  H.d = d;
  S.app.panels = d.panels;
  if (!mod()) H.id = d.modules[0]?.id;
  render();
  if (H.files?.id !== H.id) openModule(H.id);
  const p = await call('modules_prompt', { setup: H.setup, project: null }).catch((e) => ({ problem: e.message, pieces: [], tokens: 0 }));
  H.prompt = p;
  render();
}
async function openModule(id) {
  if (Object.keys(H.mine).length && H.files?.id !== id && !confirm(t('Throw away your unsaved changes in {}?', tx(mod(H.files.id)?.title || H.files.id)))) return;
  H.id = id;
  H.test = null;
  H.mine = {};
  H.diff = false;
  render();
  const r = await attempt(() => call('modules_files', { id }));
  if (r && H.id === id) { H.files = { id, ...r }; H.file = r.files.find((f) => f.name === H.file)?.name || r.files[0]?.name || ''; render(); }
}

export function pgHar() {
  if (!H.d) { loadHarness(); return html`<div class="pg"><p class="dim">${spinner} ${t('Loading')}</p></div>`; }
  const d = H.d, m = mod(), W = d.warnings, total = H.prompt?.tokens || 0, own = !d.factory.includes(H.setup) || d.changed.includes(H.setup);
  const parts = Object.values((H.prompt?.pieces || []).reduce((a, p) => { const k = p.where === 'tools' ? 'tools' : p.module || 'you', n = p.where === 'tools' ? t('Tools') : tx(mod(p.module)?.title || p.title); (a[k] ||= { n, v: 0 }).v += p.tokens; return a; }, {})).sort((a, b) => b.v - a.v);
  return html`<div class="pg" data-k="har"><div class="wd"><div class="row wrap"><h1 class="sp">${t('How a run works')}</h1>${pick('hsetup', d.setups.map((s) => [s, tx(s)]), H.setup, t('Setup'), { style: 'width:160px' })}${bt('mkset', t('Save as a setup'))}${own && bt('resetset', d.factory.includes(H.setup) ? t('Reset this setup') : t('Delete this setup'))}${bt('addm', t('Add a module'), 'p')}</div>
  <p class="lead2" style="margin-bottom:0">${W.design ? html`<span class="red">${t('Choose a design format before you start a run.')}</span>` : html`${t('It reads left to right. Turn anything off, swap it, or open it and edit the source.')} ${H.setup !== setting('setup') ? html`${t('New projects use {}.', tx(setting('setup')))} ${lk('usesetup', t('Use this one instead'))}` : t('New projects use this setup.')}`}</p>
  ${d.problems.length > 0 && html`<div class="warnbox sm" style="margin-top:10px">${d.problems.map((p) => html`<p>${tm(typeof p === 'string' ? { message: p } : p)}</p>`)}</div>`}
  <div class="flw">${d.places.map((p) => html`<div data-k="pl-${p.id}"><h3>${tx(p.title)}</h3>${d.modules.filter((x) => x.place === p.id).map((x) => html`<div class="md ${x.active ? '' : 'o'}" data-k="md-${x.id}"><button type="button" class="nm" data-a="hid|${x.id}" aria-pressed="${H.id === x.id}">${tx(x.title)}<small>${x.status === 'planned' ? t('planned') : x.why ? html`<span class="red">${tm(x, 'why')}</span>` : x.edited ? t('edited by you') : x.mine ? t('yours') : tx(x.summary)}</small></button>${sw(`tog|${x.id}`, x.on, tx(x.title), { off: x.status === 'planned' })}</div>`)}${W[p.id] && html`<p class="sm red" style="margin-top:8px">${tx(W[p.id])}</p>`}</div>`)}</div>
  <h2 style="margin-top:24px">${t('What the model gets at the start')}</h2>${H.prompt?.problem ? html`<p class="dim">${H.prompt.problem}</p>` : html`<div class="shr" aria-hidden="true">${parts.map((c) => html`<i style="width:${((c.v / (total || 1)) * 100).toFixed(1)}%"></i>`)}</div><div class="row wrap sm" style="gap:4px 22px">${parts.map((c) => html`<span>${c.n} <span class="dim num">${count(c.v)}</span></span>`)}<span class="b num">${t('about {} tokens', count(total))}</span>${lk('prompt', t('Read the full text'))}</div>`}
  ${m && module(m)}
  <h2 style="margin-top:34px">${t('Checks')}</h2><p class="dim" style="max-width:46em">${t('Results can only be compared when the same checks ran. Lock them, and the app tells you when one has changed.')}</p><div class="row" style="margin-top:8px"><span class="mono">${d.lock.current.slice(0, 10)}</span><span class="sm ${d.lock.locked && !d.lock.ok ? 'red' : 'dim'}">${!d.lock.locked ? t('Not locked') : d.lock.ok ? t('Locked since {}', d.lock.date) : t('Changed since they were locked on {}', d.lock.date)}</span>${bt(`lock|${d.lock.ok ? '' : 1}`, d.lock.ok ? t('Unlock') : t('Lock these checks'), 's')}</div></div></div>`;
}

function module(m) {
  const F = H.files?.id === m.id ? H.files : null, f = F?.files.find((x) => x.name === H.file), changed = Object.keys(H.mine).length, T = H.test, o = m.offers;
  const offers = [[t('Tools'), o.tools], [t('Checks'), o.checks.map((c) => tx(c.title))], [t('Context'), o.context.map(tx)], [t('Loop rules'), o.hooks.map((x) => x)], [t('Actions'), o.actions.map(tx)]].filter((x) => x[1].length);
  return html`<div data-k="m-${m.id}"><div class="row" style="margin-top:30px"><h2 class="sp">${tx(m.title)} <span class="sm dim num" style="font-family:var(--sans)">${m.version}</span></h2>${m.mine && !m.edited ? bt('moddel', t('Delete'), 's') : ''}</div><p class="dim" style="max-width:52em">${tx(m.summary)} ${m.caveat && tx(m.caveat)}</p>${offers.length > 0 && html`<p class="sm dim" style="margin-top:4px">${offers.map(([a, b]) => `${a}: ${b.join(', ')}`).join('. ')}</p>`}${m.needs.length > 0 && html`<p class="sm dim">${t('Needs')}: ${m.needs.join(', ')}</p>`}
  ${m.settings.length > 0 && html`<div style="max-width:560px;margin-top:14px">${form(`ms-${m.id}`, m.settings, Object.fromEntries(m.settings.map((s) => [s.id, s.value])), 'mval')}</div>`}
  <div class="ed"><div class="fs">${(F?.files || []).map((x) => html`<button type="button" data-a="hf|${x.name}" aria-pressed="${!H.diff && H.file === x.name}">${x.name}${H.mine[x.name] != null ? ' •' : ''}</button>`)}${m.edited && html`<button type="button" data-a="hdiff" aria-pressed="${H.diff}">${t('What you changed')}</button>`}</div>
  ${H.diff ? html`<pre class="diff" style="overflow:auto">${(F?.diff || '').split('\n').map((l) => html`<span class="${l[0] === '+' ? 'p' : l[0] === '-' ? 'm' : ''}">${l}</span>\n`)}</pre>` : html`<textarea id="code-${m.id}-${H.file.replace(/\W/g, '_')}" data-i="code" spellcheck="false" aria-label="${H.file}">${f ? H.mine[f.name] ?? f.text : ''}</textarea>`}
  <div class="sd col" style="gap:8px"><p class="sm dim">${m.edited ? t('Your copy. Updates will not overwrite it.') : m.mine ? t('Your own module.') : t('Original. Editing makes your own copy.')}</p>${bt('hsave', busy.has('hsave') ? html`${spinner} ${t('Testing')}` : t('Save and test'), 'p', { off: !changed || busy.has('hsave') })}${changed > 0 && bt('hdrop', t('Discard changes'))}${m.edited && bt('hback', t('Restore original'))}${bt('vsc', t('Open in an editor'))}
  ${T && (T.ok ? html`<p class="sm">✓ ${T.tests.length ? t('{0} {0|test|tests} passed.', T.tests.length) : t('It loads. It has no tests.')} ${t('Used from the next run.')}</p>` : html`<div><p class="sm red">${t('Not saved')}${T.file ? `: ${T.file}${T.line ? `, ${t('line {}', T.line)}` : ''}` : ''}</p>${T.error && html`<pre style="margin-top:6px">${tm(T, 'error')}</pre>`}${T.tests.filter((x) => x.error || x.ok === false).map((x) => html`<pre style="margin-top:6px">${x.name}\n${tm(x, 'error')}</pre>`)}</div>`)}</div></div></div>`;
}

/* ---------- dialogs ---------- */
export const addDialog = (o) => dialog(html`<h1>${o.tpl ? t('Name your module') : t('What should it add?')}</h1>${o.tpl ? html`<p class="dim" style="margin:4px 0 14px">${t('You get a folder with a working example and its tests.')}</p>${input('mname', '', t('Name'), { ph: t('For example: Minimum weight') })}<div class="foot">${bt('addm', t('Back'))}<span class="sp"></span>${bt('close', t('Cancel'))}${bt('mkm', t('Create'), 'p')}</div>` : html`${H.d.templates.map((x) => html`<button type="button" class="opt" data-a="mtpl|${x.id}">${tx(x.title)}<small>${tx(x.summary)}</small></button>`)}<h3 style="margin-top:20px">${t('Or install one')}</h3><p class="sm dim">${t('A module is a program and can do anything on this computer. Install only what you trust. It stays off until you switch it on.')}</p><div class="row" style="margin-top:8px">${input('msrc', o.src || '', t('Folder or GitHub address'), { ph: 'github.com/name/repository' })}${window.desktop && bt('mfolder', t('Choose a folder'))}${bt('minstall', busy.has('minstall') ? spinner : t('Install'), '', { off: busy.has('minstall') })}</div><div class="foot"><span class="sp"></span>${bt('close', t('Close'))}</div>`}`, '', t('Add a module'));
export const setupDialog = () => dialog(html`<h1>${t('Save as a setup')}</h1><p class="dim" style="margin:4px 0 14px">${t('Keeps which modules are on and all their settings under a name of your own.')}</p>${input('sname', '', t('Name'), { ph: t('For example: My checks') })}<div class="foot"><span class="sp"></span>${bt('close', t('Cancel'))}${bt('setok', t('Save'), 'p')}</div>`, '', t('Setup'));

on({
  hsetup: (v) => { H.setup = v; loadHarness(); },
  usesetup: async () => { await attempt(async () => { S.app.settings = await call('settings_set', { key: 'setup', value: H.setup }); }); render(); },
  tog: async (id) => { const m = mod(id); await attempt(() => call('modules_switch', { id, on: !m.on, setup: H.setup })); S.setupModes = {}; loadHarness(); },
  hid: (id) => openModule(id),
  modopen: (id) => { go('har'); if (H.d) openModule(id); else H.id = id; },
  hf: (f) => { H.file = f; H.diff = false; render(); },
  hdiff: () => { H.diff = !H.diff; render(); },
  code: (v) => { const f = H.files.files.find((x) => x.name === H.file), had = Object.keys(H.mine).length; if (v === f.text) delete H.mine[f.name]; else H.mine[f.name] = v; H.test = null; if (!!had !== !!Object.keys(H.mine).length) render(); },
  hsave: () => during('hsave', async () => { const id = H.id, r = await call('modules_save', { id, files: H.mine }); H.test = r; if (r.ok) { H.mine = {}; H.files = null; await loadHarness(); H.test = r; } }),
  hdrop: () => { H.mine = {}; H.test = null; for (const x of document.querySelectorAll('.ed textarea')) x._shown = null; render(); },
  hback: () => attempt(async () => { await call('modules_restore', { id: H.id }); H.files = null; H.mine = {}; H.diff = false; await loadHarness(); toast(t('The original is back. Your copy is in the trash.')); }),
  moddel: () => attempt(async () => { await call('modules_restore', { id: H.id }); H.files = null; H.mine = {}; H.id = 'cost-limit'; await loadHarness(); toast(t('Deleted. You can bring it back from Settings, Storage.')); }),
  vsc: () => attempt(async () => { const r = await call('modules_open', { id: H.id }); H.files = null; await loadHarness(); toast(r === 'code' ? t('Opened in VS Code') : t('The folder is open. Changes count as soon as you save a file.')); }),
  mval: async (v, el, key) => { const s = mod().settings.find((x) => x.id === key); const x = s.type === 'bool' ? el.checked : s.type === 'number' ? (v === '' ? null : +v) : v; await attempt(() => call('modules_value', { id: H.id, key, value: x, setup: H.setup })); loadHarness(); },
  addm: async () => { if (!H.d) await loadHarness(); S.over = { kind: 'addm' }; render(); },
  mtpl: (id) => { S.over = { kind: 'addm', tpl: id }; render(); setTimeout(() => $('#mname')?.focus(), 30); },
  mkm: () => attempt(async () => { const title = $('#mname').value.trim(); if (!title) { $('#mname').focus(); return; } const id = await call('modules_create', { template: S.over.tpl, title }); S.over = null; H.id = id; H.files = null; go('har'); await loadHarness(); toast(t('Created. It stays off until you switch it on.')); }),
  mfolder: async () => { const f = await window.desktop.pickFolder(); if (f) { S.over.src = f; render(); } },
  minstall: () => during('minstall', async () => { const id = await call('modules_install', { source: $('#msrc').value.trim() }); S.over = null; H.id = id; H.files = null; await loadHarness(); toast(t('Installed. Read its source, then switch it on.')); }),
  mkset: () => { S.over = { kind: 'mkset' }; render(); setTimeout(() => $('#sname')?.focus(), 30); },
  setok: () => attempt(async () => { const name = $('#sname').value.trim(); await call('modules_setup_copy', { source: H.setup, name }); H.setup = name; S.over = null; S.app.setups = [...new Set([...S.app.setups, name])]; loadHarness(); }),
  resetset: () => attempt(async () => { const n = H.setup; await call('modules_setup_reset', { name: n }); if (!H.d.factory.includes(n)) { H.setup = 'Standard'; S.app.setups = S.app.setups.filter((x) => x !== n); } loadHarness(); }),
  lock: (v) => attempt(async () => { H.d.lock = await call('checks_lock', { on: !!v }); render(); }),
  prompt: () => { S.over = { kind: 'prompt', at: 0 }; render(); },
  pat: (i) => { S.over.at = +i; render(); },
});
export function promptDrawer(o) {
  const P = H.prompt.pieces, x = P[o.at] || P[0], where = { system: t('instructions'), first: t('first message'), tools: t('tool') };
  return html`<div class="dw" role="dialog" aria-modal="true" aria-label="${t('What the model gets at the start')}"><header class="ph"><h1>${t('What the model gets at the start')}</h1><span class="sp"></span>${bt('close', t('Close'), 's')}</header><div class="tr"><div class="ls">${P.map((p, i) => html`<button type="button" data-a="pat|${i}" aria-pressed="${o.at === i}">${tx(p.title)}<span class="sm dim num" style="display:block">${where[p.where]}, ${count(p.tokens)}</span></button>`)}</div><div><p class="sm dim" style="margin-bottom:10px">${t('Shown for the project {}. Models always work in English.', H.prompt.project)}${x.module && html` ${t('From the module {}.', tx(mod(x.module)?.title || x.module))}`}</p><pre>${x.text}${x.schema ? `\n\n${JSON.stringify(x.schema, null, 2)}` : ''}</pre></div></div></div>`;
}
