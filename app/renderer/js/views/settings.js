// Settings. Every change is saved at once, so there is no Save button.
import { $, clone, fmt, html, keys, usd } from '../core.js';
import { ago, day, setLanguage, t, tm, tx } from '../i18n.js';
import { call, chooseFile, download } from '../rpc.js';
import { S, attempt, busy, during, go, refresh, render, set, setting, takeFile, toast } from '../state.js';
import { bt, dialog, field as f, input, kv, lk, on, pick, seg, spinner, sw } from '../ui.js';
import { TOOLS, forgetTools } from './new.js';

const PANES = () => [['General', t('General')], ['AI models', t('AI models')], ['Printer', t('Printer')], ['Design tools', t('Design tools')], ['Simulation', t('Simulation')], ['GitHub', 'GitHub'], ['Storage', t('Storage')], ['Shortcuts', t('Shortcuts')], ['About', t('About')]];
export const P = { prov: '', open: '', test: {}, printers: null, slicers: null, store: null, repos: null, update: null, tools: null, tried: {}, sims: null };
const D = () => window.desktop;

export function pgSet() {
  const name = PANES().find(([k]) => k === S.pane)?.[1];
  return html`<div class="st" data-k="set"><div class="ls"><h2 style="margin-bottom:12px">${t('Settings')}</h2>${PANES().map(([k, n]) => html`<button type="button" data-a="pane|${k}" aria-pressed="${S.pane === k}">${n}</button>`)}</div><div data-k="pane-${S.pane}"><div class="wd"><h1 style="margin-bottom:14px">${name}</h1>${(BODY[S.pane] || BODY.General)()}</div></div></div>`;
}

const BODY = {
  General: () => html`${f(t('Language'), pick('lang', Object.entries(S.app.languages), setting('language'), t('Language')), t('Applies right away. Models always work in English.'))}${f(t('Theme'), seg('theme', [['light', t('Light')], ['dark', t('Dark')]], setting('theme')))}${f(t('Text size'), seg('tsize', [[100, '100%'], [110, '110%'], [125, '125%']], setting('text_size')))}${f(t('Tell me when a run ends'), sw('flag|notify', setting('notify'), t('Tell me when a run ends')), t('Or when it needs an answer, and only while this window is in the background'))}${D() && f(t('Check for updates at start'), sw('flag|check_updates', setting('check_updates'), t('Check for updates at start')), t('Asks GitHub for the newest version. Nothing about you is sent.'))}`,
  'AI models': models,
  Printer: printer,
  'Design tools': designTools,
  Simulation: simulation,
  GitHub: github,
  Storage: storage,
  Shortcuts: () => [['Ctrl K', t('Search everything')], ['Ctrl N', t('New project')], ['Ctrl Enter', t('Send or start')], [t('Space'), t('Play the motion')], ['F', t('Reset view')], ['E', t('Take apart')], ['Ctrl Z', t('Undo a change')], ['Esc', t('Close or clear the selection')]].map(([a, b]) => kv(b, keys(a))),
  About: about,
};

/* ---------- AI models ---------- */
const KEY = () => ({ saved: t('Key saved'), env: t('Key from an environment variable'), signin: t('Signed in with the Claude command line') });
function models() {
  const ps = S.app.models.providers, ms = S.app.models.models.filter((m) => m.adapter !== 'scripted'), L = setting('limits');
  const row = (p) => {
    const mine = ms.filter((m) => m.provider === p.id), open = P.open === p.id, has = p.key || p.local, T = P.test[p.id];
    return html`<div class="fd" data-k="prov-${p.id}" style="display:block"><div class="row"><div class="sp">${tx(p.title)}<small class="${has ? '' : 'dim'}" style="display:block">${p.local ? p.base_url : p.key ? KEY()[p.key] : t('No key')}${mine.some((m) => m.ready) ? `. ${mine.filter((m) => m.ready).map((m) => m.title).join(', ')}` : ''}</small></div>${bt(`prov|${p.id}`, open ? t('Close') : has && mine.length ? t('Set up') : p.local ? t('Add') : t('Add key'), 's')}</div>
    ${open && html`<div style="padding:12px 0 6px 16px">${!p.local && html`<div class="row"><input class="in" id="key-${p.id}" type="password" autocomplete="off" placeholder="${p.key === 'saved' ? t('Paste a new key to replace the saved one') : t('Paste your key here')}" aria-label="${t('Key for {}', p.title)}">${bt(`savekey|${p.id}`, t('Save'), 'p')}${p.key === 'saved' && bt(`delkey|${p.id}`, t('Delete'))}</div>${p.site && html`<p class="sm dim" style="margin-top:6px">${t('You get one at')} <a href="${p.site}" target="_blank" rel="noreferrer">${p.site.replace(/^https?:\/\//, '')}</a></p>`}`}
    ${(p.local || p.needs_url || p.adapter === 'openai_compat') && html`<div class="row" style="margin-top:10px">${input(`url-${p.id}`, p.base_url || '', t('Address'), { a: `purl|${p.id}`, ph: 'https://…/v1' })}</div>`}
    <div class="row" style="margin-top:10px">${bt(`ptest|${p.id}`, busy.has('ptest') ? html`${spinner} ${t('Asking')}` : p.local ? t('Find models') : t('Test the key'), 's', { off: busy.has('ptest') || !has })}<span class="sm ${T?.error ? 'red' : 'dim'}">${T ? T.error || t('It works. {0} {0|model|models} found.', T.list.length) : ''}</span></div>
    ${mine.map((m) => html`<div class="kv" style="align-items:center" data-k="mdl-${m.key}"><span>${m.title}<span class="sm dim" style="display:block">${m.model}${m.price ? `, $${m.price.input} / $${m.price.output}` : `, ${p.local ? t('free') : t('no price, so the cost limit cannot stop it')}`}</span></span><span class="row">${p.efforts && pick(`meffort|${m.key}`, p.efforts.map((e) => [e, tx(e)]), m.effort, t('Effort'), { c: 's' })}${!m.price && !p.local && bt(`mprice|${m.key}`, t('Set price'), 's')}${m.custom && bt(`mdrop|${m.key}`, t('Remove'), 's')}</span></div>`)}
    <div class="row" style="margin-top:10px">${T?.list?.length ? pick('mname', [['', t('Choose a model')], ...T.list.map((x) => [x, x])], P.mname || '', t('Model'), { c: 's' }) : input(`mid-${p.id}`, '', t('Name of the model'), { ph: t('Name of the model'), c: 's', style: 'flex:1' })}${bt(`madd|${p.id}`, t('Add this model'), 's', { off: !has })}</div></div>`}</div>`;
  };
  const main = ps.filter((p) => ['anthropic', 'openai', 'google', 'ollama'].includes(p.id)), rest = ps.filter((p) => !main.includes(p));
  return html`<p class="lead2">${t('Keys stay in the password store of your system. They are never synced or written to logs. Requests go straight from this computer to the provider.')}</p>${f(t('Model for new projects'), pick('defmodel', ms.filter((m) => !m.off).map((m) => [m.key, m.ready ? m.title : `${m.title} (${t('no key')})`, !m.ready]), setting('model'), t('Model for new projects')))}${main.map(row)}${P.more || rest.some((p) => p.key || P.open === p.id || ms.some((m) => m.provider === p.id)) ? rest.map(row) : html`<p style="margin:12px 0">${lk('pmore', t('More providers'))}</p>`}
  <h2 style="margin-top:30px">${t('Limits')}</h2>${f(t('Cost limit per run'), html`$ ${input('lim-usd', L.usd_per_run, t('Cost limit per run'), { a: 'lim|usd_per_run', type: 'number', step: '0.5', style: 'width:100px' })}`, t('A run stops and asks when it gets there'))}${f(t('Cost limit per month'), html`$ ${input('lim-month', L.usd_per_month, t('Cost limit per month'), { a: 'lim|usd_per_month', type: 'number', step: '1', style: 'width:100px' })}`, t('Spent this month: {}', usd(S.app.month_usd)))}${f(t('Versions per run'), input('lim-v', L.versions, t('Versions per run'), { a: 'lim|versions', type: 'number', style: 'width:100px' }))}${f(t('Turns per run'), input('lim-t', L.turns, t('Turns per run'), { a: 'lim|turns', type: 'number', style: 'width:100px' }))}${f(t('Minutes per run'), input('lim-m', L.minutes, t('Minutes per run'), { a: 'lim|minutes', type: 'number', style: 'width:100px' }))}`;
}
export const priceDialog = (o) => dialog(html`<h1>${t('Price of {}', o.title)}</h1><p class="dim" style="margin:4px 0 14px">${t('In dollars for a million tokens, from the price list of the provider. The app counts the cost with it.')}</p><div class="frm">${[['input', t('Input tokens')], ['output', t('Output tokens')], ['cache_read', t('Cached input')]].map(([k, n]) => html`<label for="pr-${k}">${n}</label>${input(`pr-${k}`, '', n, { type: 'number', step: 'any' })}`)}</div><div class="foot"><span class="sp"></span>${bt('close', t('Cancel'))}${bt('priceok', t('Save'), 'p')}</div>`, '', t('Price'));

/* ---------- design tools ---------- */
// The tools that run the part scripts of the model. Fusion is reached through the MCP server it brings itself
async function loadTools() { const d = await attempt(() => call('design_tools')); P.tools = d || { on: false }; forgetTools(); render(); }
const setTool = async (key, value) => { await attempt(() => call('modules_value', { id: 'script-design', key, value })); P.tools = null; render(); };
function designTools() {
  const d = P.tools;
  if (!d) { loadTools(); return html`<p class="dim">${spinner} ${t('Looking for Fusion')}</p>`; }
  if (!d.on) return html`<p class="lead2">${t('The module Script design is switched off.')} ${lk('modopen|script-design', t('Open the Harness'))}</p>`;
  const tried = (k) => { const r = P.tried[k]; return r && html`<p class="sm ${r.ok ? 'dim' : 'red'}" style="margin-top:6px">${r.ok ? t('It works. A test part with {0} triangles came back in {1} s.', r.triangles, fmt(r.seconds, 2)) : r.problem}</p>`; };
  const test = (k, off) => bt(`dtest|${k}`, busy.has(`dtest-${k}`) ? html`${spinner} ${t('Asking')}` : t('Test'), 's', { off: off || busy.has(`dtest-${k}`) });
  return html`<p class="lead2">${t('The model writes a short script for a part. One of these tools runs it and hands the solid back, and AutoRobot assembles, checks and simulates it.')}</p>
  ${f(t('Tool for new parts'), pick('dtool', TOOLS(), d.choice, t('Tool for new parts')), d.choice === 'auto' ? t('Fusion when it is open, otherwise the built-in kernel') : '')}
  <h2 style="margin-top:26px">Autodesk Fusion</h2><div class="fd" style="display:block"><div class="row"><span class="dot ${d.fusion ? 'ok' : ''}"></span><div class="sp">${d.fusion ? t('Connected') : t('Not connected')}<small class="${d.fusion ? 'mono' : ''}">${d.fusion ? d.url : t('In Fusion, open Preferences, then General, then API, and switch on the MCP server.')}</small></div>${bt('dlook', t('Look again'), 's')}${test('fusion', !d.fusion)}</div>${tried('fusion')}</div>
  ${f(t('Port'), input('dport', d.port, t('Port'), { a: 'dport', type: 'number', style: 'width:110px' }), t('0 finds it automatically between 27175 and 27186'))}
  <p class="sm dim" style="margin-top:10px">${t('AutoRobot talks to the MCP server of Fusion on this computer. Parts are temporary bodies: they do not show in the Fusion window, and the open document is not changed.')}</p>
  <h2 style="margin-top:26px">${t('Built-in kernel')}</h2><div class="fd" style="display:block"><div class="row"><span class="dot ok"></span><div class="sp">${t('Always ready')}<small class="mono">${d.kernel}</small></div>${test('kernel', false)}</div>${tried('kernel')}</div>`;
}

/* ---------- simulation ---------- */
async function loadSims() { const d = await attempt(() => call('simulators')); P.sims = d || { on: false, list: [] }; render(); }
function simulation() {
  const d = P.sims;
  if (!d) { loadSims(); return html`<p class="dim">${spinner} ${t('Loading')}</p>`; }
  if (!d.on) return html`<p class="lead2">${t('The module Simulation is switched off.')} ${lk('modopen|simulation', t('Open the Harness'))}</p>`;
  return html`<p class="lead2">${t('Every version is moved through its whole motion in the simulator. Tracking, torque, collisions and your goals are read from that run.')}</p>
  ${f(t('Simulator'), pick('simpick', d.list.map((x) => [x.id, x.title]), d.choice, t('Simulator')), d.list.length === 1 ? t('{} is the only simulator so far. Another one can be added in the core without changing the checks.', d.list[0].title) : '')}
  ${d.list.map((x) => { const r = P.tried[`sim-${x.id}`], work = busy.has(`simtest-${x.id}`); return html`<h2 style="margin-top:26px">${x.title}</h2><div class="fd" style="display:block"><div class="row"><span class="dot ${x.ready ? 'ok' : ''}"></span><div class="sp">${x.ready ? t('Always ready') : t('Not installed')}<small class="mono">${x.ready ? `${x.id} ${x.version}` : ''}</small></div>${bt(`simtest|${x.id}`, work ? html`${spinner} ${t('Asking')}` : t('Test'), 's', { off: !x.ready || work })}</div>${r && html`<p class="sm ${r.ok ? 'dim' : 'red'}" style="margin-top:6px">${r.ok ? t('It works. The example swing link was simulated in {0} s, {1} steps.', fmt(r.seconds, 2), r.steps) : r.problem}</p>`}</div>`; })}
  <h2 style="margin-top:26px">${t('Limits of the checks')}</h2>${d.settings.map((x) => f(tx(x.title), html`${input(`sim-${x.id}`, x.value, tx(x.title), { a: `simval|${x.id}`, type: 'number', step: 'any', style: 'width:110px' })}${x.unit ? html`<span class="dim">${tx(x.unit)}</span>` : ''}`, x.help ? tx(x.help) : ''))}`;
}

/* ---------- printer ---------- */
async function loadPrinters() { const r = await attempt(() => call('printers_list')); if (r) { P.printers = r; render(); } if (D() && !P.slicers) { P.slicers = await D().slicers().catch(() => []); render(); } }
function printer() {
  if (!P.printers) { loadPrinters(); return spinner; }
  const l = P.printers.profiles, p = l.find((x) => x.id === setting('printer')) || l[0], m = p.machine, num = (path, v, step = 'any', w = 100) => input(`pp-${path.replace('/', '-')}`, v, path, { a: `pset|${path}`, type: 'number', step, style: `width:${w}px` }), TOL = { hole_shrink_mm: [t('Hole correction'), t('How much smaller holes come out')], slide_per_side_mm: [t('Sliding gap'), t('On each side, for parts that turn')], press_interference_mm: [t('Press fit'), t('How much a pressed part is larger than its hole')] };
  return html`${f(t('Printer'), html`${pick('pprinter', l.map((x) => [x.id, x.title]), p.id, t('Printer'))}${bt('pcopy', t('Copy'), 's')}${p.mine && bt('pdel', t('Delete'), 's')}`, t('Used for new projects'))}${p.mine && html`${f(t('Name'), input('pp-title', p.title, t('Name'), { a: 'pset|title' }))}${p.process_kind === 'fdm' && f(t('Nozzle'), html`${num('machine/nozzle_mm', m.nozzle_mm)} mm`)}${f(t('Line width'), html`${num('machine/line_width_mm', m.line_width_mm)} mm`)}${f(t('Layer height'), html`${num('machine/layer_height_mm', m.layer_height_mm)} mm`)}${f(t('Build volume'), html`${[0, 1, 2].map((i) => num(`machine/build_volume_mm/${i}`, m.build_volume_mm[i], 'any', 78))} mm`)}${p.process_kind === 'fdm' && f(t('Walls and infill'), html`${num('process/walls', p.process.walls, '1', 70)} ${num('process/infill', p.process.infill, '0.05', 80)}`)}${f(t('Material'), html`${input('pp-mat', p.material.name, t('Material'), { a: 'pset|material/name', style: 'width:130px' })}${num('material/density_g_cm3', p.material.density_g_cm3)} g/cm³`)}`}
  ${!p.mine && html`${f(t('Nozzle and material'), html`<span>${m.nozzle_mm ? `${m.nozzle_mm} mm, ` : ''}${tx(p.material.name)}</span>`)}${f(t('Build volume'), html`<span>${m.build_volume_mm.join(' × ')} mm</span>`)}<p class="sm dim" style="margin:8px 0">${t('Copy this profile to change these values.')}</p>`}
  <h2 style="margin-top:26px">${t('How precisely it prints')}</h2>${Object.entries(TOL).map(([k, [n, why]]) => f(n, html`<b class="num">${fmt(p.tolerance[k], 2)} mm</b>`, html`${p.tolerance.measured ? t('Measured') : t('Not measured yet')}. ${why}`))}
  ${D() && f(t('Slicer'), html`${pick('slicer', [['', t('None')], ...(P.slicers || []).map((s) => [s.path, s.title || s.name]), ...(setting('slicer') && !(P.slicers || []).some((s) => s.path === setting('slicer')) ? [[setting('slicer'), setting('slicer').split(/[\\/]/).pop()]] : [])], setting('slicer'), t('Slicer'))}${bt('slicerpick', t('Choose the program'), 's')}`, t('Opens the 3MF file from the Make tab'))}`;
}

/* ---------- GitHub ---------- */
export async function loadSync() { const s = await call('sync_state').catch(() => null); if (s) { S.sync = s; render(); } }
function github() {
  const s = S.sync;
  if (!s) { loadSync(); return spinner; }
  const what = html`<p class="sm dim" style="margin-top:14px">${t('Goes to GitHub: settings, library, modules, projects, designs, reports. Stays here: keys, meshes, simulation data.')}</p>`;
  if (!s.signed_in) return html`<p class="lead2">${t('Keeps your workspace in a private repository of your own, so you can go on from another computer. There is no AutoRobot server in between.')}</p>${s.problem && html`<p class="err" style="margin-bottom:10px">${tm(s, 'problem')}</p>`}
    ${s.code ? html`<div class="warnbox"><p>${t('Open this page and enter the code:')} <a href="${s.code.verification_uri}" target="_blank" rel="noreferrer">${s.code.verification_uri.replace('https://', '')}</a></p><p class="num" style="font-size:26px;letter-spacing:3px;margin:8px 0">${s.code.user_code}</p><p class="sm dim">${spinner} ${t('Waiting for GitHub')}</p></div>` : ''}
    ${s.client_id && !s.code && html`<p style="margin-bottom:18px">${bt('ghlogin', t('Sign in with GitHub'), 'p')}</p>`}<h3>${t('Sign in with an access token')}</h3><ol style="padding-left:1.3em;margin:6px 0 12px"><li>${t('Create a private repository on GitHub, for example autorobot-workspace.')} <a href="https://github.com/new" target="_blank" rel="noreferrer">github.com/new</a></li><li>${t('Create a fine-grained token for only that repository, with the permission Contents: read and write.')} <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noreferrer">${t('Create a token')}</a></li><li>${t('Paste it here. It stays in the password store of your system.')}</li></ol><div class="row"><input class="in" id="ghtoken" type="password" autocomplete="off" aria-label="${t('Token')}" placeholder="github_pat_…">${bt('ghtoken', busy.has('gh') ? spinner : t('Sign in'), 'p', { off: busy.has('gh') })}</div>${what}`;
  if (!P.repos && !busy.has('repos')) loadRepos();
  const L = s.last;
  return html`${f(t('Account'), html`<span>${s.login}</span>${bt('ghout', t('Sign out'), 's')}`)}${f(t('Workspace repository'), html`${pick('ghrepo', [['', t('Choose')], ...(P.repos || []).map((r) => [r.full_name, `${r.full_name}${r.private ? '' : ` (${t('public')})`}`, !r.private || r.writable === false]), ...(s.repo && !(P.repos || []).some((r) => r.full_name === s.repo) ? [[s.repo, s.repo]] : [])], s.repo || '', t('Workspace repository'))}${bt('ghrepos', busy.has('repos') ? spinner : t('Look again'), 's')}`, t('Private ones only'))}${f(t('When to sync'), pick('ghwhen', [['auto', t('After each run and at start')], ['manual', t('Only when I ask')]], s.when, t('When to sync')))}${f(t('Include every message'), sw('ghtraces', s.traces, t('Include every message')), t('The full conversations with the models. Large, off by default'))}${f(t('Last sync'), html`<span>${s.busy ? html`${spinner} ${t('Syncing')}` : L ? t('{}, {} up, {} down', ago(L.at), L.up, L.down) : t('Not yet')}</span>${bt('ghnow', t('Sync now'), 's p', { off: s.busy || !s.repo })}`)}
  ${s.problem && html`<p class="err" style="margin-top:12px">${tm(s, 'problem')}${s.next_try ? ` ${t('It tries again by itself.')}` : ''}</p>`}
  ${s.conflicts.length > 0 && html`<h2 style="margin-top:26px">${t('Changed on both computers')}</h2><p class="dim">${t('Yours is in use until you choose.')}</p>${s.conflicts.map((c) => html`<div class="fd"><div>${tm(c, 'title')}<small>${c.path}</small></div><div class="row wrap">${bt(`ghkeep|${c.id}|mine`, t('Keep mine'), 's')}${bt(`ghkeep|${c.id}|theirs`, t('Use the other'), 's')}${bt(`ghkeep|${c.id}|both`, t('Keep both'), 's')}</div></div>`)}`}
  ${L?.modules?.length > 0 && html`<div class="warnbox sm" style="margin-top:14px"><p>${t('These modules came from the other computer and contain programs: {}. New ones stay off until you switch them on.', L.modules.join(', '))} ${lk('go|har', t('Open the Harness'))}</p></div>`}${L?.renamed?.length > 0 && html`<p class="sm" style="margin-top:14px">${t('Two different projects had the same folder, so one was renamed: {}.', L.renamed.map((x) => `${x.from} → ${x.to}`).join(', '))}</p>`}${L?.skipped?.length > 0 && html`<h3 style="margin-top:18px">${t('Not uploaded')}</h3>${L.skipped.map((x) => html`<p class="sm">${x.path} <span class="dim">${tm(x, 'why')}</span></p>`)}`}${what}`;
}
const loadRepos = () => during('repos', async () => { P.repos = await call('sync_repos').catch((e) => { toast(e.message, true); return []; }); });

/* ---------- storage ---------- */
const mb = (b) => (b > 1e9 ? `${(b / 1e9).toFixed(1)} GB` : b > 1e6 ? `${(b / 1e6).toFixed(0)} MB` : `${Math.ceil(b / 1e3)} KB`);
async function loadStorage() { const r = await attempt(() => call('storage_state')); if (r) { P.store = r; render(); } }
function storage() {
  const s = P.store;
  if (!s) { loadStorage(); return spinner; }
  const N = { projects: t('Projects'), library: t('Library'), modules: t('Modules'), printers: t('Printers'), snapshots: t('Frozen copies for runs'), trash: t('Trash'), cache: t('Temporary files') }, KIND = { project: t('Project'), run: t('Run'), module: t('Module'), printer: t('Printer'), library: t('Part'), file: t('File'), task: t('Example'), workspace: t('Workspace') };
  return html`${f(t('Workspace folder'), html`<code class="mono">${s.home}</code>${bt('stopen', t('Open'), 's')}`)}${f(t('Space used'), html`<b>${mb(s.rows.reduce((a, r) => a + r.bytes, 0))}</b>`, s.rows.filter((r) => r.bytes > 5e5).sort((a, b) => b.bytes - a.bytes).slice(0, 4).map((r) => `${N[r.id]} ${mb(r.bytes)}`).join(', '))}${f(t('Free up space'), bt('stclean', busy.has('clean') ? spinner : t('Delete files that can be rebuilt'), 's', { off: busy.has('clean') }), t('Designs and reports stay. The newest version of each project stays complete.'))}${f(t('Backup'), html`${bt('stback', busy.has('back') ? spinner : t('Save a backup'), 's', { off: busy.has('back') })}${bt('strestore', t('Restore'), 's')}`, t('One ZIP file with everything except keys'))}
  <h2 style="margin-top:28px">${t('Trash')}</h2><p class="dim">${t('Deleted things stay here for 30 days.')}</p>${s.trash.length ? html`<table><tr><th>${t('Name')}</th><th>${t('Kind')}</th><th>${t('Deleted')}</th><th></th></tr>${s.trash.map((x) => html`<tr><td>${tm(x, 'title') || x.name}</td><td class="dim">${KIND[x.kind] || tx(x.kind)}</td><td class="dim">${day(x.at ?? x.time ?? x.deleted)}</td><td class="r">${bt(`untrash|${x.id}`, t('Bring back'), 's')}</td></tr>`)}</table>` : html`<p class="dim" style="margin-top:8px">${t('It is empty.')}</p>`}`;
}
export const restoreDialog = (o) => dialog(html`<h1>${t('Restore this backup?')}</h1><p style="margin:10px 0">${[o.info.projects != null && t('{0} {0|project|projects}', o.info.projects), o.info.version && t('from version {}', o.info.version), (o.info.at || o.info.created) && day(o.info.at || o.info.created)].filter(Boolean).join(', ')}</p>${o.info.modules?.length > 0 && html`<div class="warnbox sm" style="margin-bottom:10px"><p>${t('It contains modules, which are programs: {}. Restore it only if you trust where it comes from.', o.info.modules.join(', '))}</p></div>`}<p class="dim">${t('What is in the workspace now moves to the trash, where it stays for 30 days.')}</p><div class="foot"><span class="sp"></span>${bt('close', t('Cancel'))}${bt('strestoreok', busy.has('restore') ? spinner : t('Restore'), 'p', { off: busy.has('restore') })}</div>`, '', t('Restore'));

/* ---------- about ---------- */
function about() {
  const u = P.update, v = S.app.version, state = !u || u.status === 'off' ? '' : { checking: t('Looking for updates'), none: t('This is the newest version.'), available: t('Version {} is available.', u.version), downloading: t('Downloading, {}%', Math.round(u.percent || 0)), ready: t('Version {} is ready to install.', u.version), error: u.error }[u.status] || '';
  return html`${f(t('Version'), html`<b>${v}</b>${D() && html`${u?.status === 'available' ? bt('upget', t('Download'), 's p') : u?.status === 'ready' ? bt('upinstall', t('Restart and install'), 's p') : bt('upcheck', t('Check for updates'), 's', { off: ['checking', 'downloading'].includes(u?.status) })}`}`, state)}${f(t('Checks'), html`<span class="mono">${S.app.lock.current.slice(0, 10)}</span><span class="sm ${S.app.lock.locked && !S.app.lock.ok ? 'red' : 'dim'}">${!S.app.lock.locked ? t('Not locked') : S.app.lock.ok ? t('Locked since {}', S.app.lock.date) : t('Changed since they were locked on {}', S.app.lock.date)}</span>${bt('go|har', t('Open the Harness'), 's')}`, t('Results compare only when the same checks ran'))}${f(t('Report a problem'), html`${bt('report', t('Save a report'), 's')}<a href="https://github.com/MingshanHe/AutoRobot/issues" target="_blank" rel="noreferrer">${t('Open the issue list')}</a>`, t('Without keys, designs or the names of your folders. Look at it before you send it.'))}${f(t('License'), html`<span>Apache-2.0</span>${bt('notices', t('Third-party notices'), 's')}`)}${f(t('Source code'), html`<a href="https://github.com/MingshanHe/AutoRobot" target="_blank" rel="noreferrer">github.com/MingshanHe/AutoRobot</a>`)}${f(t('First start'), bt('wiz', t('Show the setup again'), 's'))}`;
}
export const noticesDialog = (o) => dialog(html`<h1>${t('Third-party notices')}</h1><pre style="max-height:60vh;overflow:auto;margin-top:12px">${o.text}</pre><div class="foot"><span class="sp"></span>${bt('close', t('Close'))}</div>`, 'wide', t('Third-party notices'));

/* ---------- first start ---------- */
export function wizard(o) {
  const i = o.step, head = [t('Choose your language'), t('Connect a model'), t('Which printer do you use?')][i], ps = S.app.models.providers;
  const body = i === 0 ? Object.entries(S.app.languages).map(([k, n]) => html`<button type="button" class="opt" data-a="wlang|${k}" aria-pressed="${setting('language') === k}">${n}</button>`)
    : i === 1 ? (o.prov ? html`<p class="dim">${t('Paste the key of {}. It stays in the password store of your system.', ps.find((p) => p.id === o.prov).title)}</p><div class="row" style="margin-top:12px"><input class="in" id="key-${o.prov}" type="password" autocomplete="off" aria-label="${t('Paste your key here')}" placeholder="${t('Paste your key here')}">${bt(`wkey|${o.prov}`, busy.has('ptest') ? spinner : t('Save and test'), 'p', { off: busy.has('ptest') })}</div>${P.test[o.prov] && html`<p class="sm ${P.test[o.prov].error ? 'red' : ''}" style="margin-top:8px">${P.test[o.prov].error || `✓ ${t('It works.')}`}</p>`}<p class="sm dim" style="margin-top:10px">${t('You get one at')} <a href="${ps.find((p) => p.id === o.prov).site}" target="_blank" rel="noreferrer">${ps.find((p) => p.id === o.prov).site.replace('https://', '')}</a></p>` : html`${['anthropic', 'openai', 'google'].map((id) => { const p = ps.find((x) => x.id === id); return html`<button type="button" class="opt" data-a="wprov|${id}">${p.title}<small>${p.key ? KEY()[p.key] : t('Needs an API key')}</small></button>`; })}<button type="button" class="opt" data-a="wother">${t('Another provider, or a model on this computer')}<small>DeepSeek, Qwen, OpenRouter, Ollama, vLLM</small></button><button type="button" class="opt" data-a="wn">${t('Not now')}<small>${t('The examples run without a model')}</small></button>`)
    : html`${S.app.printers.map((p) => html`<button type="button" class="opt" data-a="wprinter|${p.id}" aria-pressed="${setting('printer') === p.id}">${p.title}</button>`)}<p class="sm dim" style="margin-top:10px">${t('Yours is not in the list? Take the closest one and change it later in Settings.')}</p>`;
  return dialog(html`<div class="row" style="margin-bottom:14px"><span class="sm dim">${i + 1} / 3</span><span class="sp"></span>${lk('wend', t('Skip'), 'sm')}</div><h1>${head}</h1><div style="margin:8px 0 18px">${body}</div><div class="row">${i > 0 && bt('wb', t('Back'))}<span class="sp"></span>${bt('wn', i === 2 ? t('Finish') : t('Next'), 'p')}</div>`, '', head);
}

/* ---------- what the buttons do ---------- */
const models_ = async () => { S.app.models = await call('models_list'); render(); };
const test = (id) => during('ptest', async () => { try { P.test[id] = { list: await call('models_test', { provider: id }) }; } catch (e) { P.test[id] = { error: e.message, list: [] }; } });
async function saveKey(id) { const el = $(`#key-${id}`), key = el.value.trim(); if (!key) { el.focus(); return false; } const r = await attempt(async () => { await call('models_key', { provider: id, key }); return true; }); if (!r) return false; el.value = ''; await models_(); return true; }
const ended = async () => { S.over = null; await set('first_start_done', true); };
on({
  pane: (p) => { if (p === 'Design tools') { P.tools = null; P.tried = {}; } if (p === 'Simulation') { P.sims = null; P.tried = {}; } if (p === 'Storage') P.store = null; if (p === 'Printer') P.printers = null; go('set', { pane: p }); if (p === 'GitHub') loadSync(); if (p === 'About') loadUpdate(); },
  lang: async (v) => { if (await set('language', v)) { await setLanguage(v); render(); } },
  theme: async (v) => { if (await set('theme', v)) document.dispatchEvent(new Event('theme')); },
  tsize: async (v) => { if (await set('text_size', +v)) dispatchEvent(new Event('resize')); },
  flag: (k) => set(k, !setting(k)),
  defmodel: (v) => set('model', v),
  lim: (v, el, k) => set(`limits/${k}`, +v),
  prov: (id) => { P.open = P.open === id ? '' : id; P.mname = ''; render(); },
  pmore: () => { P.more = true; render(); },
  savekey: async (id) => { if (await saveKey(id)) test(id); },
  delkey: (id) => attempt(async () => { await call('models_key_delete', { provider: id }); delete P.test[id]; models_(); }),
  ptest: test,
  purl: (v, el, id) => attempt(async () => { await call('models_provider', { provider: id, base_url: v }); models_(); }),
  mname: (v) => { P.mname = v; render(); },
  madd: (id) => attempt(async () => { const name = (P.test[id]?.list?.length ? P.mname : $(`#mid-${id}`)?.value || '').trim(); if (!name) { toast(t('Enter the name of the model')); return; } await call('models_add', { provider: id, model: name }); P.mname = ''; models_(); }),
  mdrop: (key) => attempt(async () => { await call('models_remove', { key }); models_(); }),
  meffort: (v, el, key) => attempt(async () => { await call('models_change', { key, effort: v }); models_(); }),
  mprice: (key) => { S.over = { kind: 'price', key, title: S.app.models.models.find((m) => m.key === key).title }; render(); },
  priceok: () => attempt(async () => { await call('models_change', { key: S.over.key, price: { input: $('#pr-input').value, output: $('#pr-output').value, cache_read: $('#pr-cache_read').value } }); S.over = null; models_(); }),

  pprinter: async (v) => { await set('printer', v); render(); },
  pcopy: () => attempt(async () => { const p = P.printers.profiles.find((x) => x.id === setting('printer')), id = await call('printers_save', { id: `${p.id}-mine`, data: { ...p, title: t('{} copy', p.title) } }); await set('printer', id); await loadPrinters(); refresh(); }),
  pdel: () => attempt(async () => { await call('printers_delete', { id: setting('printer') }); await refresh(); loadPrinters(); }),
  pset: (v, el, path) => attempt(async () => { const p = clone(P.printers.profiles.find((x) => x.id === setting('printer'))), ks = path.split('/'), last = ks.pop(); let x = p; for (const k of ks) x = x[k]; x[last] = el.type === 'number' ? +v : v; await call('printers_save', { id: p.id, data: p }); await loadPrinters(); refresh(); }),
  slicer: (v) => set('slicer', v),
  slicerpick: async () => { const r = await D().pickFile({ title: t('Choose your slicer'), extensions: { win32: ['exe'], darwin: ['app'] }[D().platform] || [] }); if (r) set('slicer', r.path); },

  ghlogin: () => attempt(async () => { S.sync = await call('sync_login'); render(); }),
  ghtoken: () => during('gh', async () => { const el = $('#ghtoken'), v = el.value.trim(); if (!v) { el.focus(); return; } S.sync = await call('sync_token', { token: v }); el.value = ''; P.repos = null; }),
  ghout: () => attempt(async () => { S.sync = await call('sync_logout'); P.repos = null; render(); }),
  ghrepos: loadRepos,
  ghrepo: (v) => attempt(async () => { if (v) S.sync = await call('sync_choose', { repo: v }); render(); }),
  ghwhen: (v) => attempt(async () => { S.sync = await call('sync_when', { value: v }); render(); }),
  ghtraces: () => attempt(async () => { S.sync = await call('sync_traces', { on: !S.sync.traces }); render(); }),
  ghnow: () => { S.sync.busy = true; render(); attempt(async () => { S.sync = await call('sync_now'); }).then(() => { loadSync(); refresh(); }); },
  ghkeep: (id, keep) => attempt(async () => { S.sync = await call('sync_resolve', { id, keep }); render(); }),

  stopen: () => attempt(() => call('storage_open', {})),
  stclean: () => during('clean', async () => { const b = await call('storage_clean'); toast(t('{} freed', mb(b))); loadStorage(); }),
  stback: () => during('back', async () => { const b = await call('storage_backup', { conversations: true }); await download(b); if (b.skipped.length) toast(t('Left out, because they seem to hold a key: {}', b.skipped.map((x) => x.path || x).join(', ')), true); }),
  strestore: () => attempt(async () => { const file = await chooseFile('.zip'); if (!file) return; const x = await takeFile(file), info = await call('storage_inspect', { upload: x.id }); S.over = { kind: 'restore', upload: x.id, info }; render(); }),
  strestoreok: () => during('restore', async () => { await call('storage_restore', { upload: S.over.upload }); location.reload(); }),
  untrash: (id) => attempt(async () => { await call('storage_untrash', { id }); loadStorage(); refresh(); toast(t('It is back.')); }),

  report: () => attempt(async () => download(await call('about_report'))),
  notices: () => attempt(async () => { S.over = { kind: 'notices', text: await call('about_notices') }; render(); }),
  upcheck: () => attempt(() => D().updates.check()),
  upget: () => attempt(() => D().updates.download()),
  upinstall: () => attempt(() => D().updates.install()),

  wiz: () => { S.over = { kind: 'wiz', step: 0 }; render(); },
  wlang: async (v) => { if (await set('language', v)) { await setLanguage(v); render(); } },
  wprov: (id) => { S.over.prov = id; render(); setTimeout(() => $(`#key-${id}`)?.focus(), 30); },
  wkey: async (id) => { if (await saveKey(id)) { await test(id); render(); } },
  wother: async () => { await ended(); P.more = true; go('set', { pane: 'AI models' }); },
  wprinter: (id) => set('printer', id),
  wb: () => { if (S.over.prov) S.over.prov = ''; else S.over.step--; render(); },
  wn: async () => { if (S.over.step < 2) { S.over.step++; S.over.prov = ''; render(); } else { await ended(); go('new'); } },
  wend: ended,
});
export async function loadUpdate() { if (!D()) return; P.update = await D().updates.get().catch(() => null); render(); }
export function watchUpdates() { if (D()) { loadUpdate(); D().updates.on((u) => { const was = P.update?.status; P.update = u; render(); if (u.status === 'available' && was !== 'available') toast(t('Version {} is available. You find it in Settings, About.', u.version)); }); } }
on({
  dtool: (v) => setTool('tool', v),
  simpick: () => render(),
  simtest: (k) => during(`simtest-${k}`, async () => { delete P.tried[`sim-${k}`]; P.tried[`sim-${k}`] = await call('simulators_test', { id: k }); }),
  simval: async (v, el, key) => { await attempt(() => call('modules_value', { id: 'simulation', key, value: v === '' ? null : +v })); P.sims = null; render(); },
  dport: (v) => setTool('port', Math.max(0, Math.round(+v) || 0)),
  dlook: () => { P.tools = null; render(); },
  dtest: (k) => during(`dtest-${k}`, async () => { delete P.tried[k]; P.tried[k] = await call('design_tools_test', { tool: k }); }),
});
