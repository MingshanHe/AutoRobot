// A new project: describe it, look at the goals, start. Also the goal editor that projects use later.
import { drawing } from '../art.js';
import { $, clone, debounce, html, keys } from '../core.js';
import { t, tm, tx } from '../i18n.js';
import { call, chooseFile } from '../rpc.js';
import { S, anyModel, attempt, busy, during, go, model, openProject, render, setting, startRun, takeFile, toast } from '../state.js';
import { bt, dialog, input, lk, on, pick, spinner } from '../ui.js';

export const N = { text: '', goals: [], texts: [], notes: [], files: [], part: '', model: null, printer: null, setup: null, limit: null, missing: [], drafted: '', more: false };
const val = (k) => N[k] ?? setting(k);

export const modelOptions = (example) => [...S.app.models.models.filter((m) => !m.off && (m.adapter !== 'scripted' || example)).map((m) => [m.key, m.ready ? m.title : `${m.title} (${t('no key')})`, !m.ready])];
export const printerOptions = () => S.app.printers.map((p) => [p.id, p.title]);

/* ---------- the page ---------- */
const WAY = () => [[t('Describe'), t('One text, with a sketch if you have one')], [t('Design'), t('Parts from the library, from features or from scripts')], [t('Simulate'), t('Fit, printing, torque and collisions are checked')], [t('Print'), t('STL, 3MF, a parts list and assembly steps')]];
export const TOOLS = () => [['auto', t('Automatic')], ['fusion', 'Autodesk Fusion'], ['kernel', t('Built-in kernel')]];
// Which tool makes the parts that come from scripts. Asked once per Harness, because looking for Fusion takes a moment
const D = { of: null, d: null };
function tools() {
  const s = val('setup');
  if (D.of !== s) { D.of = s; D.d = null; call('design_tools', { setup: s }).then((d) => { if (D.of === s) { D.d = d; render(); } }, () => { if (D.of === s) { D.d = { on: false }; render(); } }); }
  return D.d;
}
function toolNote(d) {
  if (!d) return html`${spinner} ${t('Looking for Fusion')}`;
  if (d.choice === 'kernel') return t('Runs on this computer and needs no other program.');
  if (d.fusion) return t('Fusion is open. Parts are made there.');
  return html`<span class="${d.choice === 'fusion' ? 'red' : ''}">${d.choice === 'fusion' ? t('Fusion is not open. Open it and switch on its MCP server.') : t('Fusion is not open. The built-in kernel makes the parts.')}</span> ${lk('nlook', t('Look again'))} ${lk('pane|Design tools', t('Connection'))}`;
}
export const forgetTools = () => { D.of = null; };

export function pgNew() {
  const off = busy.has('start') || busy.has('goals'), d = tools(), m = model(val('model')), n = N.goals.length + N.notes.length;
  const col = (label, body, note = '') => html`<div><span class="sm dim">${label}</span>${body}<div class="sm dim nt">${note}</div></div>`;
  return html`<div class="pg" data-k="new"><div class="wd one"><h1>${t('What should your robot do?')}</h1><p class="lead2">${t('One text is enough. AutoRobot designs the robot, checks it in simulation and gives you the files to print.')}</p>
  <div class="ask"><textarea id="brief" data-i="brief" aria-label="${t('Description')}" placeholder="${t('For example: a small arm on a table that moves a 180 g camera around a 50 mm circle in 8 seconds')}">${N.text}</textarea>${N.files.length > 0 && html`<div class="row wrap" style="margin-bottom:8px">${N.files.map((f, i) => html`<span class="chip">${f.name}<button type="button" data-a="unattach|${i}" aria-label="${t('Remove')}">×</button></span>`)}</div>`}<div class="row">${lk('attach', t('Attach a sketch or photo'), 'sm')}<span class="sp"></span><span class="sm dim">${keys('Ctrl Enter')}</span>${bt('start', busy.has('start') ? spinner : t('Start'), 'p', { off })}</div></div>
  <ol class="way">${WAY().map(([a, b], i) => html`<li><span class="no">${i + 1}</span><b>${a}</b><span class="sm dim">${b}</span></li>`)}</ol>
  <div class="set3">${col(t('Model'), pick('nset|model', modelOptions(false), val('model'), t('Model')), m?.ready && m.adapter !== 'scripted' ? '' : html`<span class="red">${t('This model has no key yet.')}</span> ${lk('pane|AI models', t('Add a key'))}`)}
  ${d?.on === false ? '' : col(t('Design tool'), pick('ntool', TOOLS(), d?.choice || 'auto', t('Design tool'), { off: !d }), toolNote(d))}${col(t('Printer'), pick('nset|printer', printerOptions(), val('printer') || S.app.printers[0]?.id, t('Printer')))}</div>
  <p style="margin-top:20px">${lk('nmore', N.more ? t('Fewer options') : t('More options'))}${n > 0 && !N.more ? html` <span class="sm dim">${t('{0} {0|goal|goals}', n)}</span>` : ''}</p>
  ${N.more && html`<div class="nw" style="margin-top:6px"><div><div class="row" style="margin:8px 0 2px"><h3 class="sp">${t('Goals it will be checked against')}</h3>${bt('draftgoals', busy.has('goals') ? html`${spinner} ${t('Reading your text')}` : t('Write them from my text'), 's', { off: off || !anyModel() || !N.text.trim() })}</div><p class="sm dim" style="margin-bottom:6px">${N.goals.length ? t('Click a goal to change it.') : t('Goals are measured in the simulation. Without any, only the general checks run.')}</p>
  ${N.texts.map((g, i) => html`<div class="gl" data-k="g-${i}"><span>✓</span><button type="button" class="tx" data-a="goal|${i}">${tm(g, 'text')}</button><button type="button" class="x" data-a="ungoal|${i}" aria-label="${t('Remove')}">×</button></div>`)}
  ${N.notes.map((x, i) => html`<div class="gl"><span class="dim">·</span><span>${x} <span class="sm dim">${t('a wish, not measured')}</span></span><button type="button" class="x" data-a="unnote|${i}" aria-label="${t('Remove')}">×</button></div>`)}
  <p style="margin-top:8px">${lk('goal', t('Add a goal'))}</p>${N.missing.length > 0 && html`<div class="warnbox sm" style="margin-top:12px"><p>${t('Your text did not give these numbers, so the model chose them:')}</p>${N.missing.map((x) => html`<p class="dim">${x}</p>`)}</div>`}</div>
  <div style="padding-top:8px">${[[t('Use this servo'), pick('nset|part', [['', t('Let the model choose')], ...servos().map((x) => [x.id, x.title])], N.part, t('Use this servo'))], [t('Harness'), pick('nset|setup', S.app.setups.map((x) => [x, tx(x)]), val('setup'), t('Harness'))]].map(([x, y]) => html`<label style="display:block;margin-bottom:11px"><span class="sm dim">${x}</span>${y}</label>`)}
  <label style="display:block;margin-bottom:11px"><span class="sm dim">${t('Stop at')}</span><span class="row">$${input('n-limit', N.limit ?? setting('limits').usd_per_run, t('Cost limit'), { a: 'nset|limit', type: 'number', step: '0.5', style: 'width:100px' })}</span></label></div></div>`}
  <h2 style="margin-top:38px">${t('Or start from an example')}</h2><p class="sm dim">${t('Examples run without AI from a recorded answer, so you can see the whole way first. All checks are real.')}</p><div class="ex">${S.app.examples.filter((x) => x.status !== 'planned').map((x) => html`<button type="button" data-a="example|${x.id}">${drawing(Math.floor(x.order))}<b>${tx(x.title)}</b><div class="sm dim">${x.status === 'draft' ? t('Needs a model. Not solved yet') : tx(x.summary || '')}</div></button>`)}</div></div></div>`;
}
let lib = null;
const servos = () => { if (!lib) { lib = []; call('library_list').then((l) => { lib = l.entries.filter((e) => e.is_actuator); render(); }, () => { lib = null; }); } return lib; };
export const forgetServos = () => { lib = null; };

async function describe(goals) { const r = await attempt(() => call('goals_describe', { goals })); return r; }
const choices = () => ({ model: val('model'), printer: val('printer') || undefined, setup: val('setup'), limits: N.limit ? { usd_per_run: +N.limit } : undefined });

async function create() {
  const text = N.text.trim();
  if (!text) { toast(t('Describe what it should do first')); $('#brief')?.focus(); return; }
  const m = model(val('model'));
  if (!m?.ready || m.adapter === 'scripted') { toast(t('Connect a model first. You can also try an example without AI.')); go('set', { pane: 'AI models' }); return; }
  await during('start', async () => {
    const p = await call('project_new', { title: N.title || text.split(/[.,;:!?。，；：！？\n]/)[0].slice(0, 42), prompt: text, goals: N.goals, notes: N.notes, use: N.part ? [N.part] : [], files: N.files, ...choices() });
    Object.assign(N, { text: '', goals: [], texts: [], notes: [], files: [], missing: [], title: '', part: '' });
    await openProject(p.id);
  });
  await startRun('');
}

/* ---------- goal editor ---------- */
// S.over = {kind: 'goal', goal, at, save(list entry)}
const get = (g, path) => path.split('.').reduce((x, k) => x?.[k], g);
function put(g, path, v) { const ks = path.split('.'), last = ks.pop(); let x = g; for (const k of ks) x = x[k] ||= {}; x[last] = v; }
export function goalDialog(o) {
  const f = S.app.forms[o.goal.kind], wide = { pair: 2, triple: 3 };
  return dialog(html`<h1>${o.at == null ? t('Add a goal') : t('Change the goal')}</h1><p class="dim" style="margin:4px 0 14px">${t('A goal is a number the simulation can check.')}</p><div class="frm"><label for="gk">${t('Kind')}</label>${pick('gkind', Object.entries(S.app.forms).map(([k, x]) => [k, tx(x.title)]), o.goal.kind, t('Kind'), { id: 'gk' })}
  ${f.fields.filter((x) => !x.when || (get(o.goal, x.when[0]) ?? f.fields.find((q) => q.id === x.when[0])?.default) === x.when[1]).map((x) => {
    const v = get(o.goal, x.id) ?? x.default, label = `${tx(x.title)}${x.unit ? ` (${x.unit})` : ''}`, id = `gf-${x.id.replace('.', '-')}`;
    const body = x.type === 'choice' ? pick(`gval|${x.id}`, x.options.map((q) => [q, tx(q)]), v, label, { id }) : x.type === 'role' ? input(id, v, label, { i: `gval|${x.id}` })
      : wide[x.type] ? html`<div class="pair">${[...Array(wide[x.type]).keys()].map((n) => input(`${id}-${n}`, v?.[n], `${label} ${n + 1}`, { i: `gval|${x.id}|${n}`, type: 'number', step: 'any' }))}</div>`
      : x.type === 'points' ? html`<textarea class="in" id="${id}" rows="4" data-i="gval|${x.id}|pts" aria-label="${label}">${(v || []).map((p) => p.join(', ')).join('\n')}</textarea>` : input(id, v, label, { i: `gval|${x.id}`, type: x.type === 'number' ? 'number' : 'text', step: 'any' });
    return html`<label for="${id}">${label}</label>${body}`;
  })}</div>${o.goal.kind === 'formula' && html`<p class="sm dim" style="margin-top:10px">${t('Known names: duration, mass, size_x, size_y, size_z, and for every interface and joint the ending _min or _max, such as tip_x_max.')}</p>`}<p style="margin-top:14px" class="${o.error ? 'err' : ''}">${o.error || (o.text ? tm(o.text, 'text') : '')}</p><div class="foot"><span class="sp"></span>${bt('close', t('Cancel'))}${bt('goalok', o.at == null ? t('Add') : t('Save'), 'p', { off: !!o.error })}</div>`, '', t('Goal'));
}
const recheck = debounce(async () => {
  const o = S.over;
  if (o?.kind !== 'goal') return;
  const g = clone(o.goal);
  try { const [r] = await call('goals_describe', { goals: [g] }); Object.assign(o, { error: '', text: r, clean: r.goal }); } catch (e) { o.error = e.message; }
  render();
}, 160);
export function editGoal(goal, at, save) { S.over = { kind: 'goal', goal: clone(goal) || { kind: 'path' }, at, save }; recheck(); render(); }

/* ---------- all goals of a project ---------- */
export function goalsDialog(o) {
  return dialog(html`<h1>${t('Goals')}</h1><p class="dim" style="margin:4px 0 12px">${t('New versions are checked against these. Earlier results keep the goals they were made with.')}</p>${o.list.map((g, i) => html`<div class="gl"><span>✓</span><button type="button" class="tx" data-a="pgoal|${i}">${tm(g, 'text')}</button><button type="button" class="x" data-a="unpgoal|${i}" aria-label="${t('Remove')}">×</button></div>`)}<p style="margin-top:8px">${lk('pgoal', t('Add a goal'))}</p><label style="display:block;margin-top:18px"><span class="sm dim">${t('Wishes that cannot be measured, one per line')}</span><textarea class="in" id="wishes" rows="3" data-i="wishes">${o.notes}</textarea></label><div class="foot"><span class="sp"></span>${bt('close', t('Cancel'))}${bt('goalsave', t('Save'), 'p')}</div>`, '', t('Goals'));
}

on({
  brief: (v) => { const was = !!N.text.trim(); N.text = v; if (was !== !!v.trim()) render(); },
  start: create,
  nset: (v, el, k) => { N[k] = v; render(); },
  nmore: () => { N.more = !N.more; render(); },
  nlook: () => { D.of = null; render(); },
  ntool: async (v) => { if (await attempt(() => call('modules_value', { id: 'script-design', key: 'tool', value: v, setup: val('setup') }).then(() => true))) D.d = { ...D.d, choice: v }; render(); },
  attach: async () => { const f = await chooseFile('.png,.jpg,.jpeg,.webp,.pdf'); if (!f) return; const x = await attempt(() => takeFile(f)); if (x) { N.files.push(x); render(); } },
  unattach: (i) => { N.files.splice(+i, 1); render(); },
  draftgoals: () => during('goals', async () => {
    const r = await call('goals_draft', { text: N.text, model: val('model'), files: N.files });
    Object.assign(N, { goals: r.goals, texts: r.texts, notes: r.wishes, missing: r.missing, title: r.title });
  }),
  goal: (i) => editGoal(i == null ? { kind: 'path' } : N.goals[+i], i == null ? null : +i, (g, txt, at) => { if (at == null) { N.goals.push(g); N.texts.push(txt); } else { N.goals[at] = g; N.texts[at] = txt; } }),
  ungoal: (i) => { N.goals.splice(+i, 1); N.texts.splice(+i, 1); render(); },
  unnote: (i) => { N.notes.splice(+i, 1); render(); },
  gkind: (v) => { S.over.goal = { kind: v }; S.over.error = ''; recheck(); render(); },
  gval: (v, el, path, n) => {
    const g = S.over.goal, f = S.app.forms[g.kind].fields.find((x) => x.id === path);
    if (n === 'pts') put(g, path, v.split('\n').map((l) => l.split(/[ ,;]+/).filter(Boolean).map(Number)).filter((p) => p.length === 2));
    else if (n !== undefined) { const a = [...(get(g, path) ?? f.default)]; a[+n] = v === '' ? null : +v; put(g, path, a); } else put(g, path, f.type === 'number' ? (v === '' ? null : +v) : v);
    recheck();
    if (f.type === 'choice') render();
  },
  goalok: () => { const o = S.over; if (!o.clean) return; S.over = o.back || null; o.save(o.clean, { text: o.text.text, tr: o.text.tr }, o.at); render(); },
  example: async (id) => {
    const x = S.app.examples.find((e) => e.id === id), real = x.status !== 'ready';
    if (real && !anyModel()) { toast(t('This example needs a model. Connect one first.')); go('set', { pane: 'AI models' }); return; }
    await during('start', async () => { const p = await call('project_example', { id, model: real ? val('model') : 'scripted' }); await openProject(p.id); });
    await startRun('');
  },
  goals: async () => { const p = S.p.project; const list = p.goals?.length ? await describe(p.goals) : []; if (list) { S.over = { kind: 'goals', list, notes: (p.notes || []).join('\n') }; render(); } },
  pgoal: (i) => { const back = S.over, at = i == null ? null : +i; editGoal(at == null ? { kind: 'path' } : back.list[at].goal, at, (g, x) => { const row = { goal: g, ...x }; if (at == null) back.list.push(row); else back.list[at] = row; }); S.over.back = back; },
  unpgoal: (i) => { S.over.list.splice(+i, 1); render(); },
  wishes: (v) => { S.over.notes = v; },
  goalsave: async () => { const o = S.over, p = await attempt(() => call('project_update', { id: S.p.project.id, goals: o.list.map((g) => g.goal), notes: o.notes.split('\n') })); if (!p) return; S.p.project = { ...S.p.project, ...p, goal_texts: o.list.map((g) => ({ text: g.text, tr: g.tr })) }; S.over = null; render(); },
});
