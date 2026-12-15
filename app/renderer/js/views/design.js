// The Design tab: picture, checks, curves, and the inspector on the right.
import { chart, meter, range } from '../chart.js';
import { $, fmt, html, usd } from '../core.js';
import { minutes, t, tm, tx } from '../i18n.js';
import { call } from '../rpc.js';
import { canHand, dropAssets, endHand, failure, fig, instance, instances, loads, name, now, before, startHand, turn, where } from '../stage.js';
import { S, attempt, busy, change, design, dirty, dropEdit, during, forget, go, liveRun, model, previewSoon, render, select, toast, undo, version, vkey } from '../state.js';
import { bt, dialog, kv, lk, on, pick, spinner } from '../ui.js';
import { chat, loadModes } from './chat.js';
import { panels } from './panel.js';

/* ---------- header ---------- */
export function head() {
  const p = S.p.project, run = S.p.runs.filter((r) => r.kind === 'model').at(-1), v = S.p.versions.at(-1), needs = ['waiting', 'paused'].includes(run?.status) || (v && ['fail', 'error'].includes(v.status) && run?.status !== 'running');
  const tab = (k, l, b = '') => html`<button type="button" role="tab" aria-selected="${S.step === k}" data-a="step|${k}">${l}${b}</button>`;
  const spent = S.p.runs.reduce((a, r) => a + (r.usage?.usd || 0), 0), cap = run?.limits?.usd_per_run ?? p.limits?.usd_per_run, ms = S.app.models.models;
  return html`<header class="ph"><h1>${p.title}</h1><div class="tabs" role="tablist">${tab('design', t('Design'), needs && html`<span class="bdg red">1</span>`)}${tab('make', t('Make'))}${tab('hist', t('History'))}</div><span class="sp"></span>
  <span class="sm dim num" title="${t('Spent in this project, and the limit for one run')}">${spent || run?.usage?.usd != null ? t('{} spent, stops at {}', usd(spent), usd(cap)) : ''}</span>${pick('modelpick', [...ms.filter((m) => !m.off && (m.adapter !== 'scripted' || p.example)).map((m) => [m.key, m.ready ? m.title : `${m.title} (${t('no key')})`, !m.ready]), ['+', t('Add a model…')]], p.model, t('Model'), { c: 's model', off: !!liveRun() })}</header>`;
}
export function banner() {
  const r = liveRun();
  if (r?.status !== 'paused') return '';
  const left = r.until ? Math.max(0, r.until - Date.now() / 1000) : null;
  return html`<div class="ban"><span class="dot red"></span><div class="sp"><b>${t('Paused')}</b><div class="sm dim">${tm(r, 'detail')} ${t('Nothing is lost.')} ${left != null ? t('It tries again by itself in {} s.', Math.ceil(left)) : ''}</div></div>${bt(`resume|${r.id}`, t('Try now'))}${bt('pane|AI models', t('Model settings'))}</div>`;
}

/* ---------- picture, checks, curve ---------- */
export const stages = () => S.app.stages.filter(([id]) => id !== 'made');
function checkBar() {
  const v = version(), d = dirty(), live = S.check?.key === vkey(v) ? S.check : null;
  return stages().map(([id, title]) => {
    const f = v?.funnel?.find((x) => x.stage === id)?.status || 'off', s = d || !v ? 'off' : v.status === 'running' ? (live?.stage === id ? 'now' : Object.values(live?.done || {}).some((r) => r.stage === id) ? 'pass' : 'off') : f;
    const m = { pass: '✓ ', warn: '✓ ', fail: '✕ ', error: '! ' }[s] || '', on_ = S.insp === 'checks';
    return html`<button type="button" data-a="insp|checks" aria-pressed="${on_}" class="${s === 'fail' || s === 'error' ? 'no' : s === 'off' || s === 'skip' ? 'off' : ''}">${s === 'now' ? spinner : m}${s === 'now' ? ' ' : ''}${tx(title)}</button>`;
  });
}
function caption() {
  const v = version(), run = v && S.p.runs.find((r) => r.id === v.run);
  if (!v) return '';
  const f = failure(), s = dirty() ? `${S.edit.note}. ${S.edit.problem || t('Not checked yet.')}` : v.status === 'running' ? (S.check?.title ? t('Checking: {}', tx(S.check.title)) : t('Checking'))
    : v.status === 'pass' ? t('{} Every check passes. Drag to turn it, click a part to change it.', dot(tm(v, 'summary'))) : v.status === 'unchecked' ? t('{} Not checked, because no check is switched on.', dot(tm(v, 'summary')))
    : v.status === 'error' ? t('The check program itself failed. This says nothing about the design.') + ' ' + tm(v, 'problem') : `${dot(tm(v, 'summary'))} ${f?.i ? dot(tm(f.i)) : ''}`;
  return html`<b>${t('Fig')} ${v.n}.</b> ${s}${run?.custom_checks ? ` ${t('Checked with changed checks.')}` : ''}`;
}
const dot = (s) => (/[.!?。！？]$/.test(s) ? s : `${s}.`);

const CURVES = () => [['torque', t('Torque')], ['angle', t('Angles')], ['error', t('Tracking error')], ['', t('No curve')]];
function curve() {
  const r = now.replay, l = loads();
  if (!S.curve || !r || !l.length) return '';
  const key = `${S.curve}|${document.documentElement.lang}`;
  if (curve.of !== r || curve.key !== key) {
    const js = l.map((x) => x.joint).slice(0, 4), pts = (f) => r.t.map((x, i) => [x, f(i)]), T = [0, r.t.at(-1)], label = (j) => (js.length > 1 ? j : '');
    let s;
    if (S.curve === 'torque') { const v = js.map((j) => pts((i) => (Math.abs(r.tau[j][i]) / l.find((x) => x.joint === j).budget) * 100)); s = { title: t('Torque of every joint over time, as a share of the continuous limit'), unit: '%', y: [0, Math.max(115, ...v.flat().map((p) => p[1] * 1.08))], limit: { value: 100, name: t('Limit') }, series: v.map((p, k) => ({ name: label(js[k]) || t('Torque'), pts: p, dash: k % 2 === 1 })) }; } else {
      const v = js.map((j) => pts((i) => (S.curve === 'angle' ? r.q[j][i] : r.q[j][i] - r.q_ref[j][i])));
      s = { title: S.curve === 'angle' ? t('Joint angles over time') : t('Difference between the commanded and the simulated angle'), unit: '°', y: range(v.flat().map((p) => p[1])), series: v.map((p, k) => ({ name: js[k], pts: p, dash: k % 2 === 1 })) };
    }
    curve.of = r;
    curve.key = key;
    curve.spec = { ...s, x: T, xUnit: 's' };
  }
  curve.spec.now = fig.t;
  return html`<div class="crv">${chart('curve', curve.spec, 112)}</div>`;
}
function transport() {
  const r = now.replay, h = S.hand;
  if (h) return html`<div class="tl" style="grid-template-columns:auto minmax(0,1fr)">${bt('hand', t('Back to the motion'), 's')}<div class="row" style="gap:18px">${h.starting ? html`<span class="dim sm">${spinner} ${t('Starting the live simulation')}</span>` : h.driven.map((j) => { const [a, b] = j.limits || [-180, 180]; return html`<label class="row sp"><span class="sm">${j.id}</span><input type="range" min="${a}" max="${b}" step="0.5" value="${h.angle[j.id]}" data-i="turn|${j.id}" aria-label="${j.id}"><b class="num sm" style="width:48px;text-align:right">${Math.round(h.angle[j.id])}°</b></label>`; })}</div></div>`;
  if (!r) return '';
  return html`<div class="tl" style="grid-template-columns:auto minmax(0,1fr) auto auto">${bt('play', fig.playing ? t('Pause') : t('Play'), 's', { id: 'play' })}<input type="range" id="time" data-i="seek" min="0" max="${r.t.at(-1)}" step="0.01" value="${fig.t}" aria-label="${t('Time')}"><span class="sm num dim" id="clk" style="width:74px;text-align:right">${fig.t.toFixed(1)} / ${r.t.at(-1).toFixed(1)} s</span>${pick('curve', CURVES(), S.curve, t('Curve'), { c: 's' })}</div>${curve()}`;
}
function empty() {
  const v = version(), run = liveRun();
  if (v && S.d && vkey(S.d.version) === vkey(v) && v.status !== 'running' && S.d.version.status !== 'running' && !S.d.rebuilt && !dirty()) return html`<div class="empty"><p>${v.status === 'fail' ? t('The shape could not be built. The reason is on the right.') : t('The files of this version were deleted to free up space.')}</p>${v.status !== 'fail' && bt('rebuild', busy.has('rebuild') ? t('Building') : t('Rebuild'), '', { off: busy.has('rebuild') })}</div>`;
  if (v || now.scene) return '';
  return html`<div class="empty"><h2>${run ? t('The first version is on its way') : t('No design yet')}</h2><p>${run ? t('You can follow every step on the left.') : t('Press Start on the left, and the model begins.')}</p></div>`;
}

export function pgDesign() {
  loadModes();
  const vs = S.p.versions, hasOld = before();
  return html`${banner()}<div class="dz ${S.chat ? '' : 'nochat'}">${chat()}<div class="mid"><div class="bar">${bt('chat', t('Chat'), 's', { on: S.chat })}<div class="vs" id="vs">${vs.map((v, i) => html`${i > 0 && html`<u></u>`}<button type="button" data-a="ver|${v.run}|${v.n}" class="${['fail', 'error'].includes(v.status) ? 'bad' : ''}" aria-pressed="${vkey(S.v) === vkey(v)}">v${v.n}</button>`)}</div><span class="sp"></span>
  ${hasOld && bt('ghost', t('Show previous'), 's', { on: S.ghost })}${bt('take', t('Take apart'), 's', { on: S.take, off: !now.scene })}${bt('hand', t('Move by hand'), 's', { on: !!S.hand, off: !canHand() })}</div>
  <div class="slot" data-slot>${empty()}<button type="button" class="lk sm dim rst" data-a="fit">${t('Reset view')}</button></div><p class="cap" id="cap">${caption()}</p><div class="chk" id="chk">${checkBar()}</div>${transport()}</div><aside class="insp" id="insp">${inspector()}</aside></div>`;
}

/* ---------- inspector ---------- */
function allChecks() {
  const v = version(), reps = S.check?.key === vkey(v) && v.status === 'running' ? Object.values(S.check.done) : S.d?.reports || [];
  return html`<section><div class="row"><h3 class="sp">${t('All checks')}</h3>${lk('insp|', t('Close'), 'sm')}</div>${dirty() && html`<p class="sm dim">${t('These are the results of v{}, before your change.', S.edit.base?.n)}</p>`}${S.app.stages.map(([id, title]) => {
    const rs = reps.filter((r) => r.stage === id);
    if (!rs.length) return '';
    return html`<p class="sm dim" style="margin-top:12px">${tx(title)}</p>${rs.map((r) => html`<div class="it ${['fail', 'error'].includes(r.status) ? 'fail' : r.status === 'warn' ? 'warn' : ''}" data-k="${r.check}"><div class="row"><span class="sp">${tm(r, 'title')}</span><b class="${r.status === 'fail' || r.status === 'error' ? 'red' : 'dim'}">${{ pass: '✓', warn: t('note'), fail: '✕', error: '!', skip: t('not run') }[r.status]}</b></div>${r.summary && html`<p class="sm dim">${tm(r, 'summary')}</p>`}${(r.items || []).filter((i) => i.level !== 'info').slice(0, 8).map((i) => html`<p class="sm">${tm(i)}${limit(i)}</p>${i.suggest && html`<p class="sm dim">${tm(i, 'suggest')}</p>`}`)}</div>`)}`;
  })}<p class="sm dim" style="margin-top:12px">${t('A stage runs only after the one before it passes.')}</p>${bt('recheck', t('Check again'), 's w', { off: busy.has('check') || !!liveRun() })}</section>`;
}
const limit = (i) => (i.measured != null && i.limit != null ? html` <span class="num dim">(${fmt(i.measured, 3)} / ${fmt(i.limit, 3)} ${i.unit || ''})</span>` : '');

function why() {
  const f = failure();
  if (!f) return '';
  const i = f.i, share = i?.measured != null && i?.limit ? Math.abs(i.measured / i.limit) : null, fx = S.fixes?.key === vkey(S.v) ? S.fixes : null, m = model(S.p.project.model);
  return html`<section><h3 class="red">${f.r.status === 'error' ? t('The check program failed') : t('Why it stopped')}</h3><p>${i ? tm(i) : tm(f.r, 'summary')}</p>${share > 1 && share < 20 && html`<div style="margin-top:12px">${meter(share)}</div><p class="sm dim num">${t('{} of at most {} {}', fmt(i.measured, 3), fmt(i.limit, 3), i.unit || '')}</p>`}${i?.suggest && html`<p class="sm dim" style="margin-top:8px">${tm(i, 'suggest')}</p>`}${f.all.length > 1 && html`<p class="sm" style="margin-top:6px">${lk('insp|checks', t('{0} more {0|problem|problems}', f.all.length - 1))}</p>`}</section>
  <section><h3>${t('Ways to fix it')}</h3>${(fx?.list || []).map((x, k) => html`<button type="button" class="opt" data-a="fix|${k}" data-k="fix-${k}">${tm(x, 'title')}<small>${x.after != null ? t('{} instead of {} {}', fmt(x.after, 3), fmt(x.before, 3), x.unit) : x.passes ? t('Passes every check') : t('Solves this, then stops at: {}', tm(x, 'next'))}${x.mass_g ? `, ${x.mass_g > 0 ? '+' : ''}${fmt(x.mass_g)} g` : ''}</small></button>`)}
  ${fx?.busy ? html`<p class="sm dim" style="margin:8px 0">${spinner} ${t('Trying small changes')}</p>` : fx && !fx.list.length ? html`<p class="sm dim">${t('No single small change solves this.')}</p>` : ''}${m?.adapter === 'scripted' ? html`<p class="sm dim" style="margin-top:8px">${t('This example replays a recorded answer. Choose a model above to let it fix the design.')}</p>` : html`<button type="button" class="opt" data-a="ai|">${t('Let the model fix it')}<small>${m?.title || t('No model connected')}</small></button>`}</section>`;
}

function limits(run) {
  const u = run.usage || {}, l = run.limits || {}, rows = [[t('Versions'), u.versions, l.versions], [t('Turns'), u.turns, l.turns], [t('Minutes'), (u.seconds || 0) / 60, l.minutes], ...(u.usd != null ? [[t('Cost'), u.usd, l.usd_per_run, '$']] : [])];
  return html`<section><h3>${t('Limits for this run')}</h3>${rows.map(([n, a, b, c = '']) => html`<div class="kv" style="border:0;padding-bottom:0"><span>${n}</span><b class="num">${c}${c ? (a || 0).toFixed(2) : Math.floor(a || 0)} / ${c}${fmt(b, 2)}</b></div>${meter((a || 0) / b, false)}`)}<p style="margin-top:10px">${bt(`trace|${run.id}`, t('See every step'), 'w')}</p></section>`;
}

function edited() {
  const e = S.edit, l = loads()[0], p = e.preview;
  return html`<section><h3>${t('Your change')}</h3><p class="sm">${e.note}</p>${e.problem ? html`<p class="err" style="margin:8px 0">${e.problem}</p>` : l ? html`${kv(t('{}, torque', name(l.servo)), `${Math.round(l.share * 100)}%`, l.share > 1 ? 'red' : '')}` : ''}${p?.print_g != null && kv(t('Printed weight'), `${fmt(p.print_g)} g`)}${p?.minutes != null && kv(t('Print time'), minutes(p.minutes))}
  <p class="sm dim" style="margin:6px 0 10px">${e.busy ? html`${spinner} ${t('Calculating')}` : t('A quick estimate. The checks decide.')}</p>${bt('check', t('Check and save as v{}', Math.max(...S.p.versions.map((v) => v.n)) + 1), 'p w', { off: busy.has('check') })}<div style="height:8px"></div><div class="row">${bt('undo', t('Undo'), 'sp')}${bt('reset', t('Discard'), 'sp')}</div></section>`;
}

function passed() {
  const l = loads()[0], goal = (S.d?.reports || []).filter((r) => r.check.endsWith('.goals')).flatMap((r) => r.items || []).filter((i) => i.measured != null && i.limit);
  const rows = [...(l ? [[t('{}, torque', name(l.servo)), l.share]] : []), ...goal.filter((i) => i.measured <= i.limit).slice(0, 3).map((i) => [tm(i), i.measured / i.limit])];
  return html`<section><h3>${t('Ready to make')}</h3>${rows.map(([n, a]) => html`<div class="kv" style="border:0;padding-bottom:0"><span>${n}</span><b class="num">${t('{}% of limit', Math.round(a * 100))}</b></div>${meter(a)}`)}<div style="margin-top:10px">${bt('step|make', t('Make it'), 'p w')}</div></section>`;
}

// Numbers that the part on screen depends on, directly or through another formula
export function usedParams(partId, d = design()) {
  const P = d.params || {}, text = JSON.stringify(d.parts?.[partId] || {}), seen = new Set(), queue = Object.keys(P).filter((k) => new RegExp(`\\b${k}\\b`).test(text));
  while (queue.length) { const k = queue.shift(); if (seen.has(k)) continue; seen.add(k); if (typeof P[k] === 'string') queue.push(...Object.keys(P).filter((q) => new RegExp(`\\b${q}\\b`).test(P[k]))); }
  return [...seen];
}
// Names of dimensions come from the model, often short: link_t becomes "Link thickness"
const WORDS = { len: 'length', l: 'length', t: 'thickness', th: 'thickness', thk: 'thickness', w: 'width', h: 'height', d: 'diameter', dia: 'diameter', r: 'radius', deg: 'angle', ang: 'angle', mm: '' };
export const pretty = (k) => { const s = k.split(/[_-]+/).map((x, i) => (i ? WORDS[x] ?? x : x.length === 1 ? x : WORDS[x] || x)).filter(Boolean).join(' '); return s[0].toUpperCase() + s.slice(1); };

function selected() {
  const i = instance(S.sel);
  if (!i) return '';
  const d = design(), locked = liveRun()?.status === 'running' || version()?.status === 'running', est = dirty() ? S.edit.preview?.parts?.[i.part] : now.making?.printed.find((x) => x.part === i.part);
  const sh = i.part ? d.parts?.[i.part]?.shape : null;
  let body = '';
  if (sh) body = html`${kv(t('Made in'), toolName(sh.tool))}<p class="sm dim" style="margin:8px 0 6px">${t('This part comes from a script. Ask the model to change it.')}</p>`;
  else if (i.part) {
    const ps = usedParams(i.part, d), base = S.d?.design?.params || {}, own = ps.filter((k) => typeof d.params[k] === 'number');
    body = html`${own.slice(0, 6).map((k) => { const v = d.params[k], b = typeof base[k] === 'number' && base[k] ? base[k] : v || 10, lo = b > 0 ? b * 0.4 : b * 1.8, hi = b > 0 ? b * 1.8 : b * 0.4, st = Math.abs(b) < 12 ? 0.1 : Math.abs(b) < 60 ? 0.5 : 1; return html`<div data-k="p-${k}"><label class="row" for="p-${k}"><span class="sp">${pretty(k)}</span><b class="num">${fmt(v, 2)}</b></label><input type="range" id="p-${k}" min="${fmt(Math.min(lo, v), 1)}" max="${fmt(Math.max(hi, v), 1)}" step="${st}" value="${v}" data-i="param|${k}" ${locked && html`disabled`}></div>`; })}${own.length > 6 && html`<p class="sm dim">${t('{} more in All dimensions', own.length - 6)}</p>`}${!own.length && html`<p class="sm dim">${t('This part has no adjustable dimensions. Ask the model to change it.')}</p>`}`;
  } else if (i.lib) {
    const l = loads().find((x) => x.servo === i.id), list = S.swaps?.lib === i.lib ? S.swaps.list : null;
    if (!S.swaps || S.swaps.lib !== i.lib) loadSwaps(i.lib);
    body = html`${i.kind === 'servo' || i.kind === 'motor' ? html`<label for="swap" class="sm dim">${t('Servo model')}</label>${pick('swap', [[i.lib, i.title], ...(list || []).map((x) => [x.id, `${x.title}${x.mass_g ? `, ${fmt(x.mass_g)} g` : ''}${x.stall ? `, ${fmt(x.stall, 2)} N·m` : ''}`])], i.lib, t('Servo model'), { off: locked || !list?.length, id: 'swap' })}${l && html`<div style="margin-top:8px">${kv(t('Torque'), `${Math.round(l.share * 100)}%`, l.share > 1 ? 'red' : '')}${kv(t('Fastest'), `${fmt(l.peak_rpm)} / ${fmt(l.no_load_rpm, 0)} rpm`)}</div>`}${l && !l.calibrated && html`<p class="sm dim" style="margin-top:8px">${t('Its values are estimates.')}</p>`}` : ''}`;
  }
  return html`<section data-k="sel"><div class="row"><h3 class="sp">${name(i.id)}</h3>${lk('pick|', t('Clear'), 'sm')}</div>${body}${i.part && est ? html`${kv(t('Weight'), `${fmt(est.mass_g)} g`)}${kv(t('Print time'), minutes(est.minutes))}` : i.size ? kv(t('Size'), `${i.size.map((x) => fmt(x)).join(' × ')} mm`) : ''}<div class="row wrap" style="margin-top:10px">${sh ? bt(`script|${i.part}`, t('See the script'), 's') : i.part ? html`${bt('params', t('All dimensions'), 's')}${bt(`keep|${i.part}`, t('Save to library'), 's')}` : bt(`libopen|${i.lib}`, t('Open in library'), 's')}</div></section>`;
}
const toolName = (k) => ({ fusion: 'Autodesk Fusion', kernel: t('Built-in kernel') }[k] || k);
export function scriptDialog(o) {
  const p = design().parts?.[o.part], sh = p?.shape;
  return dialog(html`<h1>${p?.title || o.part}</h1><p class="dim" style="margin:4px 0 12px">${t('The model wrote this script, and {} ran it to make the part.', toolName(sh?.tool))}</p><pre class="code" id="scripttext">${sh?.script || ''}</pre><div class="foot"><span class="sp"></span>${bt('copyscript', t('Copy'))}${bt('close', t('Close'), 'p')}</div>`, 'wide', t('Script'));
}
async function loadSwaps(lib) {
  S.swaps = { lib, list: null };
  const l = await attempt(() => call('edit_swaps', { design: design(), old: lib }));
  if (S.swaps.lib === lib) { S.swaps.list = l || []; render(); }
}

function parts() {
  const l = Object.fromEntries(loads().map((x) => [x.servo, x.share])), bad = new Set((failure()?.all || []).map(where));
  return html`<section><h3>${t('Parts')}</h3>${instances().map((i) => html`<button type="button" class="prt" data-a="pick|${i.id}" aria-pressed="${S.sel === i.id}" data-k="prt-${i.id}"><span class="sp">${name(i.id)}</span><span class="sm ${bad.has(i.id) || l[i.id] > 1 ? 'red' : 'dim'}">${l[i.id] != null ? `${Math.round(l[i.id] * 100)}%` : i.part ? t('print') : t('buy')}</span></button>`)}</section>`;
}

export function inspector() {
  const v = version(), run = liveRun();
  if (S.insp === 'checks') return allChecks();
  const out = [];
  if (dirty()) out.push(edited());
  else if (run?.status === 'running') out.push(limits(run));
  else if (!v) out.push(html`<section><h3>${t('Goals')}</h3>${goalList()}</section>`);
  else if (v.status === 'running') out.push(html`<section><h3>${t('Checking')}</h3><p class="dim">${spinner} ${S.check?.title ? tx(S.check.title) : ''}</p></section>`);
  else if (['fail', 'error'].includes(v.status)) out.push(why());
  else if (v.status === 'pass') out.push(passed());
  else out.push(html`<section><h3>${t('Not checked')}</h3><p>${t('No check is switched on in this setup.')}</p><p style="margin-top:8px">${bt('go|har', t('Open the Harness'), 'w')}</p></section>`);
  if (S.sel) out.push(selected());
  if (now.scene) out.push(parts());
  if (v) out.push(html`<section><h3>${t('Goals')}</h3>${goalList()}</section>`);
  if (v || dirty()) out.push(panels());
  return out;
}
// The number of servos and the load are conditions of the checks. They have no result line and hold once the version passes.
function goalList() {
  const p = S.p.project, g = p.goal_texts || [], passed = !dirty() && version()?.status === 'pass', items = dirty() || version()?.status === 'running' ? [] : (S.d?.reports || []).filter((r) => r.check.endsWith('.goals')).flatMap((r) => r.items || []);
  return html`${g.map((s, n) => { const mine = items.filter((i) => i.goal === n), bad = mine.some((i) => i.level === 'fail'); return html`<div class="kv"><span>${tm(s, 'text')}</span><b class="num ${bad ? 'red' : 'dim'}">${bad ? '✕' : mine.length || passed ? '✓' : ''}</b></div>`; })}${!g.length && html`<p class="sm dim">${t('No goals set. Only the general checks run.')}</p>`}<p style="margin-top:8px">${lk('goals', t('Change the goals'), 'sm')}</p>`;
}

/* ---------- what the buttons do ---------- */
on({
  step: (s) => { go('proj', { step: s }); },
  chat: () => { S.chat = !S.chat; render(); },
  select: (v) => { endHand(); S.step = 'design'; S.pg = 'proj'; return select(v); },
  pick: (id) => { S.sel = S.sel === id ? '' : id || ''; if (!id) S.spot = null; if (id) S.insp = ''; render(); },
  insp: (k) => { S.insp = S.insp === k ? '' : k; render(); },
  ghost: () => { S.ghost = !S.ghost; render(); },
  take: () => { S.take = !S.take; render(); },
  fit: () => fig.frame(),
  play: () => { fig.play(!fig.playing); const b = $('#play'); if (b) b.textContent = fig.playing ? t('Pause') : t('Play'); },
  seek: (v) => { if (fig.playing) { fig.play(false); $('#play').textContent = t('Play'); } fig.seek(+v); fig.onTime(+v); },
  curve: (v) => { S.curve = v; render(); },
  hand: () => { if (S.hand) endHand(); else if (canHand()) attempt(startHand); render(); },
  turn: (v, el, j) => { turn(j, +v); render(); },
  param: (v, el, k) => { const x = +v; change((d) => { d.params[k] = x; }, t('{} set to {}', pretty(k), fmt(x, 2))); },
  undo: () => { undo(); },
  reset: () => { dropEdit(); render(); },
  swap: async (v) => {
    const i = instance(S.sel);
    const d = await attempt(() => call('edit_swap', { project: S.p.project.id, design: design(), old: i.lib, new: v }));
    if (d) change((x) => { for (const k of Object.keys(x)) delete x[k]; Object.assign(x, d); }, t('{} replaced', i.title));
    else render();
  },
  fix: (k) => { const f = S.fixes?.list[+k]; if (!f) return; change((x) => { for (const q of Object.keys(x)) delete x[q]; Object.assign(x, structuredClone(f.design)); }, tm(f, 'title')); S.edit.by = 'fix'; previewSoon(); },
  recheck: () => during('check', async () => { const v = await call('version_recheck', { project: S.p.project.id }); S.insp = ''; await select(v); }),
  rebuild: () => during('rebuild', async () => { const v = S.v; await call('version_rebuild', { project: S.p.project.id, run: v.run, n: v.n }); forget(v); dropAssets(v); S.d = null; await select(v); }),
});
on({
  script: (part) => { S.over = { kind: 'script', part }; render(); },
  copyscript: () => attempt(async () => { await navigator.clipboard.writeText(document.getElementById('scripttext').textContent); toast(t('Copied')); }),
});
