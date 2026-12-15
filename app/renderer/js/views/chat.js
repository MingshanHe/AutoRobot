// The conversation on the left of the Design tab: what you asked, what the model did, and one card per version.
import { html } from '../core.js';
import { span, t, tm, tx } from '../i18n.js';
import { call } from '../rpc.js';
import { A, bt, on, spinner } from '../ui.js';
import { S, anyModel, attempt, busy, checkEdit, go, liveRun, model, openProject, render, set, startRun, toast, vkey } from '../state.js';
import { name } from '../stage.js';

const words = (v) => (typeof v === 'object' && v ? JSON.stringify(v) : String(v));
// One plain sentence per tool call
const DID = {
  library_search: (a) => t('Searched the library for {}', a.query || a.category || a.kind || t('parts')),
  library_get: (a) => t('Looked up {}', a.id),
  library_insert: (a) => t('Added {} from the library', a.id),
  get_design: () => t('Read the draft'),
  set_params: (a) => t('Changed {}', Object.entries(a.params || a).map(([k, v]) => `${k} = ${words(v)}`).slice(0, 3).join(', ')),
  put_part: (a) => t('Drew {}', a.part?.title || a.id),
  put_instance: (a) => t('Placed {}', a.id),
  put_connection: (a) => t('Connected {} and {}', String(a.connection?.a || '').split('.')[0], String(a.connection?.b || '').split('.')[0]),
  remove: (a) => t('Removed {}', (a.ids || []).join(', ')),
  set_motion: () => t('Set the motion'),
  plan_motion: () => t('Planned the motion along the path'),
  simulate_draft: () => t('Tested the motion in simulation'),
  measure: () => t('Measured the draft'),
  estimate_print: () => t('Estimated the print'),
  submit_design: () => t('Submitted. Running the checks'),
  ask_user: () => t('Asked you a question'),
};
export const did = (c) => { try { return (DID[c.name] || (() => t('Used the tool {}', c.name)))(c.args || {}); } catch { return c.name; } };

// Very small text format: paragraphs, `code` and **bold**
export function prose(s) {
  return String(s || '').trim().split(/\n{2,}/).map((p) => html`<p class="say">${p.split(/(`[^`]+`|\*\*[^*]+\*\*)/).map((x) => (/^`.+`$/.test(x) ? html`<code>${x.slice(1, -1)}</code>` : /^\*\*.+\*\*$/.test(x) ? html`<b>${x.slice(2, -2)}</b>` : x))}</p>`);
}

const stageTitle = (v) => { const s = (v.funnel || []).find((f) => ['fail', 'error'].includes(f.status)); return s ? tx(s.title) : ''; };
export function verdict(v) {
  if (v.status === 'running') return ['dim', t('Checking')];
  if (v.status === 'pass') return ['dim', `✓ ${t('Passed all checks')}`];
  if (v.status === 'unchecked') return ['dim', t('Not checked')];
  if (v.status === 'error') return ['red', t('The check program failed')];
  return ['red', `✕ ${t('Stopped at {}', stageTitle(v) || tx(v.metrics?.failed || ''))}`];
}
export const by = (v) => (v.by === 'model' ? (S.p.runs.find((r) => r.id === v.run)?.title || t('Model')) : v.by === 'fix' ? t('Suggested fix') : t('You'));

function card(v) {
  const [c, s] = verdict(v), k = vkey(v);
  return html`<button type="button" class="vc" data-a="ver|${v.run}|${v.n}" data-k="card-${k}" ${vkey(S.v) === k && html`aria-current="true"`}><b>v${v.n}</b> ${tm(v, 'summary')}<div class="sm ${c}">${s}</div></button>`;
}
const steps = (run, n, sec) => html`<button type="button" class="lk sm dim" data-a="trace|${run.id}" style="text-align:left;align-self:flex-start">${t('{0} {0|step|steps}, {1}', n, span(sec))}</button>`;

function thread(run) {
  const ev = S.p.events[run.id] || [], mine = S.p.versions.filter((v) => v.run === run.id), shown = new Set(), out = [], open = run.status === 'running';
  if (run.fork) out.push(html`<p class="note">${t('Continued from turn {}', run.fork.turn)}</p>`);
  let n = 0, t0 = run.created, calls = [], said = '';
  const flush = (at) => { if (said) { out.push(prose(said)); said = ''; } if (n) out.push(steps(run, n, at - t0)); n = 0; t0 = at; calls = []; };
  for (const e of ev) {
    if (e.kind === 'user') {
      const s = e.first ? run.feedback || (run === S.p.runs.find((r) => r.kind === 'model') ? S.p.project.prompt : '') : e.text;
      if (!e.first) flush(e.t);
      if (s) out.push(html`<div class="me">${s}</div>`);
    } else if (e.kind === 'assistant') { if (e.text) { if (said && !n) out.push(prose(said)); said = n ? said || e.text : e.text; } } else if (e.kind === 'tool_call') { n++; calls.push({ ...e, t0: e.t }); } else if (e.kind === 'tool_result') {
      const c = calls.find((x) => x.id === e.id);
      if (c) Object.assign(c, { ms: e.ms, error: e.error });
      if (e.name === 'submit_design' && !e.error) {
        const v = mine.find((x) => !shown.has(x.n) && x.status !== 'running');
        if (v) { flush(e.t); shown.add(v.n); out.push(card(v)); }
      }
    } else if (e.kind === 'ask') { flush(e.t); out.push(prose(tm(e, 'text'))); } else if (e.kind === 'answer') out.push(html`<div class="me">${e.text}</div>`);
    else if (e.kind === 'pause') { flush(e.t); out.push(html`<p class="note">${tm(e, 'text')}</p>`); } else if (e.kind === 'restart' || e.kind === 'bug') out.push(html`<p class="note ${e.kind === 'bug' ? 'red' : ''}">${tm(e, 'text')}</p>`);
    else if (e.kind === 'action') out.push(html`<p class="note">v${e.n}: ${tm(e, 'title')}. ${tm(e, 'message')}</p>`);
    else if (e.kind === 'finish') { flush(e.t); out.push(end(run, e)); }
  }
  if (open) {
    if (said) out.push(prose(said));
    const last = calls.slice(-6), l = S.live[run.id], rows = last.map((c, i) => html`<li class="${c.error ? 'bad' : i === last.length - 1 && c.ms == null ? 'now' : ''}"><span class="dot ${c.ms == null ? 'run' : 'ok'}" style="margin:6px 2px"></span><span>${did(c)}</span><span class="num">${c.ms > 100 ? span(c.ms / 1000) : ''}</span></li>`);
    if (!last.length || last.at(-1).ms != null) rows.push(html`<li class="now"><span class="dot run" style="margin:6px 2px"></span><span>${l?.tool ? t('Writing the next step') : l?.text ? l.text.slice(-120) : t('Thinking')}</span><span></span></li>`);
    out.push(html`<ul class="act" data-k="act-${run.id}">${rows}</ul>`);
  }
  for (const v of mine) if (!shown.has(v.n)) out.push(card(v));
  if (run.status === 'waiting') out.push(html`<div class="row wrap">${(run.options || []).map((o, i) => bt(`answer|${run.id}|${i}`, tx(o), i ? 's' : 's p'))}</div>`);
  return out;
}

function end(run, e) {
  if (run !== S.p.runs.filter((r) => r.kind === 'model').at(-1)) return e.outcome === 'passed' ? '' : html`<p class="note">${tm(e, 'detail')}</p>`;
  if (e.outcome === 'passed') {
    return html`<p>${t('Everything passes.')}</p><div class="row wrap">${bt('step|make', t('Go to Make'), 'p s')}</div>`;
  }
  const again = ['stopped', 'closed', 'crash', 'app_error', 'evaluator_error', 'service'].includes(e.outcome);
  return html`<p class="note ${again ? '' : 'red'}">${tm(e, 'detail')}</p><div class="row wrap">${bt('continue', t('Continue'), 's')}${again ? bt('report', t('Save an error report'), 's') : ''}</div>`;
}

export function chat() {
  const run = liveRun(), working = run?.status === 'running', sel = S.sel && name(S.sel), steps = modes(), out = [];
  for (const r of S.p.runs) {
    if (r.kind === 'model') out.push(thread(r));
    else for (const v of S.p.versions.filter((x) => x.run === r.id)) out.push(card(v));
    if (r.kind !== 'model' && r.outcome === 'evaluator_error') out.push(html`<p class="note red">${tm(r, 'detail')}</p>`);
  }
  if (!S.p.runs.length) out.push(html`<div class="me">${S.p.project.prompt}</div>`, html`<p class="dim">${t('Nothing has been made yet.')}</p>`, html`<div>${bt('begin', t('Start'), 'p', { off: busy.has('start') })}</div>`);
  return html`<div class="chat" ${!S.chat && html`hidden`}><div class="log" id="log">${out}</div><form class="cmp" data-s="send"><div class="bx">${sel && html`<span class="chip">${sel}<button type="button" data-a="pick|" aria-label="${t('Remove')}">×</button></span>`}<textarea id="msg" data-i="msg" aria-label="${t('Message')}" placeholder="${working ? t('Add a note. The model reads it at its next step.') : run ? t('Write your answer') : t('Say what to change')}">${S.msg}</textarea>
  <div class="row"><button type="button" class="lk sm dim" data-a="mode" style="text-align:left">${steps ? t('Asks after each version') : t('Runs until it passes')}</button><span class="sp"></span>${run && bt(`stoprun|${run.id}`, t('Stop'), 's')}<button class="bt p s" type="submit" ${busy.has('start') && html`disabled`}>${busy.has('start') ? spinner : ''}${t('Send')}</button></div></div></form></div>`;
}
const modes = () => S.setupModes?.[S.p.project.setup]?.ask || false;
export async function loadModes() {
  const s = S.p?.project.setup;
  if (!s || S.setupModes?.[s]) return;
  const m = await attempt(() => call('modules_list', { setup: s }));
  if (m) { (S.setupModes ||= {})[s] = { ask: !!m.modules.find((x) => x.id === 'ask-each-version')?.active }; render(); }
}

/* ---------- what the buttons do ---------- */
function ready() {
  const p = S.p.project, m = model(p.model);
  if (m?.ready && (m.adapter !== 'scripted' || p.example)) return true;
  if (anyModel()) toast(t('Choose a model at the top right first'), true);
  else { toast(t('Connect a model first. You can also try an example without AI.')); go('set', { pane: 'AI models' }); }
  return false;
}
on({
  ver: (run, n) => { A.select({ run, n: +n }); },
  msg: (v) => { S.msg = v; },
  send: async () => {
    const text = S.msg.trim(), run = liveRun(), p = S.p.project;
    if (!text) { toast(t('Write what to change first.')); return; }
    const full = S.sel && !run ? `About ${S.sel}: ${text}` : text;
    if (run) {
      S.msg = '';
      render();
      if (run.status === 'waiting') await attempt(() => call('run_answer', { project: p.id, run: run.id, text }));
      else { await attempt(() => call('run_say', { project: p.id, run: run.id, text })); if (run.status === 'running') toast(t('Added. The model reads it at its next step.')); }
      return;
    }
    if (!ready()) return;
    if (await startRun(full)) { S.msg = ''; S.sel = ''; render(); }
  },
  begin: () => ready() && startRun(''),
  continue: () => ready() && startRun(''),
  answer: (id, i) => { const r = S.p.runs.find((x) => x.id === id); attempt(() => call('run_answer', { project: S.p.project.id, run: id, text: r.options[+i] })); },
  stoprun: (id) => attempt(() => call('run_stop', { project: S.p.project.id, run: id })).then(() => toast(t('Stopped. Finished versions are kept.'))),
  resume: (id) => attempt(() => call('run_resume', { project: S.p.project.id, run: id })),
  mode: async () => {
    const s = S.p.project.setup, ask = !modes();
    await attempt(async () => {
      await call('modules_switch', { id: 'ask-each-version', on: ask, setup: s });
      await call('modules_switch', { id: 'until-passes', on: !ask, setup: s });
      S.setupModes[s] = { ask };
      toast(t('Changed for all projects that use the setup {}. It counts from the next run.', tx(s)));
    });
    render();
  },
  ai: (what) => { if (ready()) startRun(what || ''); },
  check: () => checkEdit(),
  proj: (id) => openProject(id),
  modelpick: async (v) => { if (v === '+') { go('set', { pane: 'AI models' }); return; } const p = await attempt(() => call('project_update', { id: S.p.project.id, model: v })); if (p) { S.p.project = { ...S.p.project, ...p }; set('model', v); } render(); },
});
