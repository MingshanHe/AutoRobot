// The Make tab: print, gather, assemble, and say how it went.
import { fmt, html } from '../core.js';
import { minutes, t, tm, tx } from '../i18n.js';
import { call, download } from '../rpc.js';
import { fileUrl, instance, name, now } from '../stage.js';
import { S, attempt, during, busy, dirty, go, render, setting, toast, version, vkey } from '../state.js';
import { A, bt, form, lk, on, readForm, spinner } from '../ui.js';

const KNOWN = ['print-files.export', 'print-files.record'];
const action = (key) => S.d?.actions.find((a) => a.key === key);
const fusion = () => S.d?.actions.filter((a) => a.module.startsWith('fusion')) || [];
const face = (up) => ({ '+z': t('As drawn'), '-z': t('Upside down'), '+x': t('On its left end'), '-x': t('On its right end'), '+y': t('On its front side'), '-y': t('On its back side') }[up] || up);

let made = '';                                       // the version whose print files were asked for, so it happens once
export function pgMake() {
  const v = version(), mk = now.making, ok = v?.status === 'pass' && !dirty(), a = S.asm, have = S.have;
  if (!v) return html`<div class="pg"><div class="wd"><h1>${t('Nothing to make yet')}</h1><p class="lead2">${t('A version has to pass its checks first.')}</p>${bt('step|design', t('Back to Design'))}</div></div>`;
  const acc = (i, n, sub, b) => html`<section class="acc" data-k="acc-${i}"><button type="button" data-a="open|${i}" aria-expanded="${S.open === i}"><h3>${n}</h3><span class="sm dim">${sub}</span></button>${S.open === i && html`<div class="in2">${b}</div>`}</section>`;
  const printed = mk?.printed || [], buy = mk?.buy || [], steps = mk?.steps || [], got = buy.filter((b) => have[b.id]).length, exp = action('print-files.export'), files = S.d?.files || [], plate = files.includes('print/plate.3mf'), work = busy.has('act'), prints = files.filter((x) => x.startsWith('print/'));
  if (ok && exp && S.d && !plate && !work && made !== vkey(v)) { made = vkey(v); setTimeout(() => act('print-files.export'), 0); }
  const prof = S.app.printers.find((p) => p.id === (S.p.project.printer || setting('printer'))) || S.app.printers[0], sum = (k) => printed.reduce((x, p) => x + p[k] * p.count, 0), more = (S.d?.actions || []).filter((x) => !KNOWN.includes(x.key) && !fusion().includes(x));
  return html`${!ok && html`<div class="ban"><span class="dot red"></span><div class="sp">${dirty() ? t('You are looking at v{} with a change that was not checked yet.', v.n) : t('Version {} has not passed its checks. You can look around, but print files are locked.', v.n)}</div>${bt('step|design', t('Back to Design'))}</div>`}
  <div class="two"><div class="mid"><div class="slot" data-slot></div><p class="cap" style="font-size:15px;min-height:54px">${S.open === 2 && steps[a] ? html`<b>${t('Step {}.', a + 1)}</b> ${tm(steps[a], 'text')}.${steps[a].screw?.note && html` <span class="sm">${tm(steps[a].screw, 'note')}</span>`}` : S.open === 3 && S.fit === 'broke' ? html`<b>${t('Fig')} ${v.n}.</b> ${S.broke ? t('Broken part: {}. Click another one to change that.', name(S.broke)) : t('Click the part that broke.')}` : html`<b>${t('Fig')} ${v.n}.</b> ${t('{0} printed {0|part|parts} in white, bought parts in gray.', printed.reduce((x, p) => x + p.count, 0))}`}</p>
  ${S.open === 2 && steps.length > 0 && html`<div class="tl" style="grid-template-columns:auto 1fr auto;padding:10px 16px">${bt('asm|-1', t('Back'), 's', { off: !a })}<div class="row" style="justify-content:center;gap:6px">${steps.map((_, i) => html`<span class="dot ${i < a ? 'ok' : i === a ? 'red' : ''}" style="margin:0"></span>`)}</div>${bt('asm|1', a === steps.length - 1 ? t('Done') : t('Next'), 'p s')}</div>`}</div><div>
  ${acc(0, t('Print'), mk ? `${minutes(sum('minutes'))}, ${fmt(sum('mass_g'), 0)} g` : '', html`<table><tr><th>${t('Part')}</th><th class="r">${t('Time')}</th><th class="r">${t('Material')}</th></tr>${printed.map((p) => html`<tr><td>${p.title || p.part}${p.count > 1 ? ` × ${p.count}` : ''}<div class="sm dim">${face(p.up)}, ${p.support_mm2 > 5 ? t('needs some support') : t('no supports')}</div></td><td class="r num">${minutes(p.minutes * p.count)}</td><td class="r num">${fmt(p.mass_g * p.count)} g</td></tr>`)}</table><p class="sm dim" style="margin:8px 0">${t('Estimated from the volume. Your slicer gives exact values.')}</p>
    <div class="row wrap">${bt('get|print/plate.3mf', work ? spinner : t('Save 3MF'), 'p', { off: !ok || !exp || work })}${bt('slice', t('Open in slicer'), '', { off: !ok || !exp || work })}${plate ? bt('folder', t('Open the folder'), '', {}) : ''}${fusion().map((x) => bt(`act|${x.key}`, tx(x.title), '', { off: !ok || work }))}</div>${!exp && html`<p class="sm dim" style="margin-top:8px">${t('The module Print files is switched off.')} ${lk('modopen|print-files', t('Open the Harness'))}</p>`}${S.said[fusion()[0]?.key] && html`<p class="sm dim" style="margin-top:8px">${S.said[fusion()[0].key]}</p>`}${work && !plate ? html`<p class="sm dim" style="margin-top:12px">${spinner} ${t('Writing the print files')}</p>` : prints.length > 0 && html`<div class="fl"><span class="sm dim">${t('Files')}</span>${prints.map((x) => lk(`getfile|${x}`, x.slice(6), 'sm'))}</div>`}
    <p class="sm" style="margin-top:14px">${prof?.measured ? t('The hole correction you measured for this printer is applied.') : t('This printer has not been measured, so holes may come out small.')}</p>`)}
  ${acc(1, t('Gather parts'), buy.length ? `${got} / ${buy.length}` : '', html`${buy.map((b) => html`<label class="ck"><input type="checkbox" data-c="have|${b.id}" ${have[b.id] && html`checked`}><span class="sp">${tm(b, 'title')}${b.estimate && html` <span class="sm red">${t('sizes not confirmed')}</span>`}</span><span class="num dim">× ${b.count}</span></label>`)}${!buy.length && html`<p class="dim">${t('No bought parts.')}</p>`}<p style="margin-top:8px">${bt('partscsv', t('Save parts list'), 's', { off: !mk })}</p>`)}
  ${acc(2, t('Assemble'), steps.length ? t('{0} {0|step|steps}', steps.length) : '', html`<ol style="padding-left:1.3em">${steps.map((s, i) => html`<li style="padding:4px 0;cursor:pointer" data-a="asmto|${i}" class="${i === a ? 'b' : i > a ? 'dim' : ''}">${tm(s, 'text')}</li>`)}</ol>`)}
  ${acc(3, t('How did it go?'), S.p.made.length ? t('Recorded') : '', went())}
  ${more.length > 0 && acc(4, t('More from your modules'), String(more.length), more.map((x) => html`<div style="margin-bottom:16px"><p class="b">${tx(x.title)}</p><p class="sm dim" style="margin-bottom:8px">${tx(x.description)}</p>${x.fields.length > 0 && form(`a-${x.key}`, x.fields, {})}<p style="margin-top:8px">${bt(`act|${x.key}`, t('Run it'), 's', { off: !!x.blocked || work })} ${x.blocked && html`<span class="sm dim">${tm(x, 'blocked')}</span>`}</p></div>`))}</div></div>`;
}
function went() {
  const row = (k, l, d) => html`<button type="button" class="opt" data-a="fit3|${k}" aria-pressed="${S.fit === k}">${l}<small>${d}</small></button>`;
  return html`<p class="dim" style="margin-bottom:4px">${t('Your answer stays with the project, and the model reads it next time.')}</p>${row('ok', t('It fits and moves'), '')}${row('tight', t('Holes are too tight'), '')}${row('loose', t('Something is loose'), '')}${row('broke', t('A part broke'), t('Click the broken part in the picture'))}
  ${S.fit === 'broke' && html`<div style="margin-top:12px"><p class="sm">${S.broke ? name(S.broke) : html`<span class="dim">${t('Click the part that broke.')}</span>`}</p><textarea class="in" id="brokenote" rows="3" style="margin:8px 0" placeholder="${t('Where did it break, and what happened?')}"></textarea>${bt('broke', t('Record it'), 'p', { off: !S.broke })} ${bt('brokefix', t('Record and ask the model'), '', { off: !S.broke })}</div>`}
  ${S.p.made.length > 0 && html`<h3 style="margin:18px 0 4px">${t('So far')}</h3>${S.p.made.map((m) => html`<p class="sm dim">${m.sentence}</p>`)}`}`;
}
const record = (result, part = '', note = '') => attempt(async () => { const v = version(), r = await call('project_made', { id: S.p.project.id, run: v.run, n: v.n, result, part, note }); S.p.made.push(r); return r; });
async function act(k, values = {}) {
  return during('act', async () => {
    const v = version(), r = await call('version_act', { project: S.p.project.id, run: v.run, n: v.n, action: k, values });
    for (const f of r.files) if (!S.d.files.includes(f)) S.d.files.push(f);
    return r;
  });
}
async function plate() { if (!S.d.files.includes('print/plate.3mf') && !(await act('print-files.export'))) return null; return 'print/plate.3mf'; }
const sep = () => (S.d.dir.includes('\\') ? '\\' : '/');

on({
  open: (i) => { S.open = S.open === +i ? -1 : +i; S.broke = ''; render(); },
  asm: (d) => { const n = now.making.steps.length; if (S.asm >= n - 1 && +d > 0) S.open = 3; else S.asm = Math.max(0, S.asm + +d); render(); },
  asmto: (i) => { S.asm = +i; render(); },
  have: (v, el, id) => { S.have[id] = el.checked; try { localStorage.setItem('have-' + S.p.project.id, JSON.stringify(S.have)); } catch { /* private mode */ } render(); },
  get: async () => { const f = await plate(); if (f) download({ url: fileUrl(version(), f) + '?download', name: `${S.p.project.id}-v${version().n}.3mf` }); },
  slice: async () => {
    const f = await plate();
    if (!f) return;
    const path = S.d.dir + sep() + f.replace('/', sep()), d = window.desktop;
    if (!d) { await attempt(() => call('version_open', { project: S.p.project.id, run: S.v.run, n: S.v.n })); return; }
    const prog = setting('slicer');
    if (!prog) { toast(t('Choose your slicer first.')); go('set', { pane: 'Printer' }); return; }
    attempt(() => d.openWith(prog, path));
  },
  getfile: (x) => download({ url: fileUrl(version(), x) + '?download', name: x.split('/').pop() }),
  folder: () => attempt(() => call('version_open', { project: S.p.project.id, run: S.v.run, n: S.v.n })),
  partscsv: () => attempt(async () => download(await call('version_parts_csv', { project: S.p.project.id, run: S.v.run, n: S.v.n }))),
  act: async (k) => { const a = action(k), r = await act(k, await readForm(`a-${k}`, a.fields)); if (r) toast(tm(r, 'message')); },
  fit3: async (k) => {
    S.fit = k;
    if (k === 'broke') { render(); return; }
    if (!(await record(k))) return;
    S.fit = '';
    toast(t('Recorded. The model reads it at the next run.'));
    render();
  },
  broke: async () => { if (await record('broke', S.broke, document.getElementById('brokenote').value)) { S.fit = ''; S.broke = ''; toast(t('Recorded. The model reads it at the next run.')); render(); } },
  brokefix: async () => { const note = document.getElementById('brokenote').value, part = instance(S.broke)?.part || S.broke; if (await record('broke', S.broke, note)) { S.fit = ''; S.broke = ''; S.step = 'design'; A.ai(`The part ${part} broke after printing. ${note} Make it stronger there.`); } },
});
