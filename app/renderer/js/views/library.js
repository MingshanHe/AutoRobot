// The Library page and the editor for one entry.
import { $, clone, debounce, fmt, html } from '../core.js';
import { PartView } from '../figure.js';
import { t, tm, tx } from '../i18n.js';
import { call, chooseFile } from '../rpc.js';
import { S, anyModel, attempt, busy, during, go, model, render, setting, takeFile, toast } from '../state.js';
import { bt, dialog, input, lk, on, pick, spinner } from '../ui.js';
import { forgetServos } from './new.js';

export const L = { list: null, q: '', k: '', id: 'robotis/xc330-m288-t', look: null };
let pic = null, shown = '';
export async function loadLibrary(id) {
  const r = await attempt(() => call('library_list'));
  if (r) { L.list = r; if (id) L.id = id; if (!r.entries.some((e) => e.id === L.id)) L.id = r.entries[0]?.id; look(L.id); forgetServos(); }
}
async function look(id) {
  L.id = id;
  render();
  const r = await attempt(() => call('library_get', { id }));
  if (r && L.id === id) { L.look = r; render(); }
}
// The picture next to an entry. Called after every render
export function syncPart() {
  const slot = $('#over [data-part]') || $('#main [data-part]');
  if (!slot) { shown = ''; return; }
  pic ||= new PartView({});
  if (pic.el.parentNode !== slot) { slot.prepend(pic.el); pic.kick(); }
  const o = S.over?.kind === 'part' ? S.over.look : S.pg === 'lib' ? L.look : null, k = (o?.mesh || '') + (S.over?.face || '') + (S.over?.kind || '');
  if (k !== shown) { shown = k; if (o?.mesh) pic.part(o.mesh, o.frames, S.over?.face || '').catch(() => {}); else pic.clear?.(); }
  slot.classList.toggle('none', !o?.mesh);
}
export const themePart = () => pic?.theme();

const kinds = () => L.list.kinds;
const SRC = () => ({ official: t('data sheet'), measured: t('measured'), estimate: t('estimate') });
const size = (e) => (e.about?.length ? (Array.isArray(e.about) ? e.about.map((a) => tm({ message: a.message ?? a, tr: a.tr })).join(', ') : tm(e, 'about')) : e.size || '');
const filter = (e) => (L.k === 'mine' ? e.mine : L.k === 'est' ? e.dims_source === 'estimate' : !L.k || e.kind === L.k) && (!L.q || `${e.title} ${e.id} ${tx(e.title)}`.toLowerCase().includes(L.q.toLowerCase()));

export function pgLib() {
  if (!L.list) { loadLibrary(); return html`<div class="pg"><p class="dim">${spinner} ${t('Loading')}</p></div>`; }
  const K = kinds(), b = (q, l) => html`<button type="button" data-a="lkind|${q}" aria-pressed="${L.k === q}">${l}</button>`, rows = L.list.entries.filter(filter), x = L.look?.entry && L.look.entry.id === L.id ? L.look : null, e = L.list.entries.find((q) => q.id === L.id), src = SRC();
  return html`<div class="lb"><div class="fl"><h2 style="margin:0 0 10px 8px">${t('Library')}</h2>${b('', t('All'))}${Object.entries(K).map(([k, v]) => b(k, tx(v.title)))}<p class="sm dim" style="margin:16px 8px 4px">${t('Show only')}</p>${b('est', t('Estimates'))}${b('mine', t('Added by you'))}<p style="margin:18px 8px 0">${lk('libdir', t('Open the folder'), 'sm dim')}</p><p style="margin:4px 8px 0">${lk('libload', t('Reload files'), 'sm dim')}</p></div>
  <div><div class="row" style="margin-bottom:8px">${input('lq', L.q, t('Search parts'), { i: 'lq', ph: t('Search parts'), style: 'max-width:280px' })}<span class="sp"></span>${bt('addp', t('Add a part'), 'p')}</div>${L.list.problems.length > 0 && html`<div class="warnbox sm" style="margin:10px 0">${L.list.problems.map((p) => html`<p>${tm(typeof p === 'string' ? { message: p } : p)}</p>`)}</div>`}<table><tr><th>${t('Part')}</th><th>${t('Type')}</th><th>${t('Size')}</th><th>${t('Values')}</th></tr>${rows.map((q) => html`<tr data-a="lid|${q.id}" data-k="l-${q.id}" class="${q.id === L.id ? 'on' : ''}" tabindex="0"><td>${tx(q.title)}${q.mine && html` <span class="tag">${t('yours')}</span>`}</td><td class="dim">${tx(K[q.kind].categories[q.category])}</td><td class="dim num sm">${size(q)}</td><td style="white-space:nowrap">${q.dims_source === 'estimate' ? html`<span class="red">${src.estimate}</span>` : src[q.dims_source]}</td></tr>`)}</table>${!rows.length && html`<p class="dim" style="margin-top:14px">${t('Nothing found')}</p>`}</div>
  <div><div class="pic" data-part data-keep></div>${e && html`<h2>${tx(e.title)}</h2><p class="dim" style="margin-bottom:10px">${[x?.bbox && `${x.bbox.map((v) => fmt(v)).join(' × ')} mm`, x?.full?.mass_g && `${fmt(x.full.mass_g)} g`].filter(Boolean).join(', ')}</p>`}${x ? facts(x) : e && html`<p class="dim">${spinner}</p>`}</div></div>`;
}

const SIM = () => [['stall_torque_nm', t('Stall torque'), 'N·m'], ['continuous_ratio', t('Continuous share'), ''], ['no_load_rpm', t('No-load speed'), 'rpm'], ['kp_nm_per_rad', t('Stiffness'), 'N·m/rad'], ['frictionloss_nm', t('Friction'), 'N·m']];
const SPEC = () => ({ size: t('Thread'), major_d: t('Outer diameter'), clear_d: t('Clearance hole'), tap_plastic_d: t('Pilot hole in plastic'), insert_hole_d: t('Heat-set insert hole'), head_d: t('Head diameter'), width: t('Width'), height: t('Height'), bore_d: t('Bore'), outer_d: t('Outer diameter'), d: t('Diameter'), length: t('Length') });
const ELEC = () => ({ voltage_v: [t('Voltage'), 'V'], stall_current_a: [t('Stall current'), 'A'], no_load_current_a: [t('No-load current'), 'A'], peak_current_a: [t('Peak current'), 'A'], idle_current_a: [t('Idle current'), 'A'], torque_const_nm_per_a: [t('Torque constant'), 'N·m/A'], bus: [t('Connection'), ''] });
function facts(x) {
  const p = x.full, src = SRC(), spec = SPEC(), elec = ELEC(), row = (n, v, unit, s) => html`<div class="kv"><span>${n}</span><span><b>${typeof v === 'number' ? fmt(v, 3) : tx(String(v))} ${unit}</b> <span class="sm ${s === 'estimate' ? 'red' : 'dim'}">${src[s] || ''}</span></span></div>`;
  return html`${p.sim && SIM().filter(([k]) => p.sim[k] != null).map(([k, n, u]) => row(n, p.sim[k], u, p.sim.calibrated ? 'measured' : 'estimate'))}${Object.entries(p.spec || {}).filter(([k]) => spec[k]).map(([k, v]) => row(spec[k], v, typeof v === 'number' ? 'mm' : '', p.dims_source))}${Object.entries(p.electrical || {}).map(([k, v]) => row(elec[k]?.[0] || tx(k.replace(/_/g, ' ')), Array.isArray(v) ? v.join(' – ') : k === 'bus' ? String(v).toUpperCase() : v, elec[k]?.[1] || '', ''))}${!p.spec?.size && row(t('Dimensions'), '', '', p.dims_source)}${p.template && Object.entries(p.template.params).map(([k, v]) => row(k.replace(/_/g, ' '), v, typeof v === 'number' ? 'mm' : '', ''))}
  ${Object.keys(p.interfaces || {}).length > 0 && html`<p class="sm dim" style="margin-top:10px">${t('Interfaces')}: ${Object.entries(p.interfaces).map(([k, i]) => tx(i.title) || k).join(', ')}</p>`}${p.notes && html`<p class="sm" style="margin-top:10px">${tx(p.notes)}</p>`}${x.warnings.map((w) => html`<p class="sm dim" style="margin-top:8px">${tm(typeof w === 'string' ? { message: w } : w)}</p>`)}${(p.sources || []).map((s) => html`<p class="sm dim" style="margin-top:6px">${tx(s.what)}: ${/^https?:/.test(s.ref) ? html`<a href="${s.ref}" target="_blank" rel="noreferrer">${s.ref.split('/')[2]}</a>` : tx(s.ref)}</p>`)}
  ${x.used.length > 0 && html`<p class="sm dim" style="margin-top:10px">${t('Used in {}', x.used.map((u) => u.title || u).join(', '))}</p>`}
  <div style="display:grid;gap:8px;margin-top:16px">${x.mine ? html`${bt('partedit', t('Edit'))}${bt('partdel', x.shadows ? t('Restore the original') : t('Delete'))}` : bt('partcopy', t('Make my own copy'))}${bt('partyaml', t('Show the file'))}</div>`;
}

/* ---------- editor ---------- */
const blank = () => ({ pick: true });
export function partDialog(o) {
  if (o.pick) return dialog(html`<h1>${t('Add a part')}</h1><p class="dim" style="margin:4px 0 10px">${t('Start from something similar and change the numbers.')}</p>${[['servo', t('Servo'), t('Torque, speed, size, mounting holes'), 'towerpro/mg996r'], ['board', t('Board, sensor or another device'), t('A box with mounting holes'), 'board/raspberry-pi-4b'], ['screw', t('Screw'), t('Thread and hole sizes'), 'fastener/m3'], ['bearing', t('Bearing'), t('Bore, outer diameter, width'), 'bearing/608zz'], ['pin', t('Pin or shaft'), t('Diameter and length'), 'pin/4x20'], ['link', t('Printed part with adjustable sizes'), t('Links, brackets, plates'), 'link/two-hole']].map(([, a, b, id]) => html`<button type="button" class="opt" data-a="partfrom|${id}">${a}<small>${b}</small></button>`)}<div class="foot">${bt('datasheet', busy.has('sheet') ? html`${spinner} ${t('Reading the file')}` : t('Read a data sheet with AI'), '', { off: busy.has('sheet') || !anyModel() })}<span class="sm dim">${anyModel() ? t('PDF or picture') : t('Needs a connected model')}</span><span class="sp"></span>${bt('close', t('Cancel'))}</div>`, '', t('Add a part'));
  const e = o.entry, K = kinds(), k = o.look, spec = SPEC(), num = (path, v) => input(`pe-${path.replace(/\//g, '-')}`, v, path, { i: `pv|${path}|n`, type: 'number', step: 'any' }), f = (n, b) => html`<span>${n}</span><div>${b}</div>`;
  const box = e?.features?.findIndex((x) => x.shape === 'box'), errs = [...(o.error ? [o.error] : []), ...(k?.errors || []).map((x) => tm(typeof x === 'string' ? { message: x } : x))];
  return dialog(html`<div class="row"><h1 class="sp">${o.original ? tx(e?.title || '') : t('New part')}</h1><div class="seg"><button type="button" data-a="pmode|form" aria-pressed="${o.mode === 'form'}">${t('Form')}</button><button type="button" data-a="pmode|yaml" aria-pressed="${o.mode === 'yaml'}">${t('File')}</button></div></div>
  <div style="display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:26px;margin-top:14px"><div style="max-height:58vh;overflow:auto;padding-right:6px">${o.mode === 'yaml' ? html`<textarea class="in mono" id="pyaml" rows="24" data-i="pyaml" spellcheck="false" aria-label="${t('File')}">${o.yaml || ''}</textarea>` : html`<div class="frm">
  ${f(t('Name'), input('pe-title', e.title, t('Name'), { i: 'pv|title' }))}${f(t('ID'), input('pe-id', e.id, t('ID'), { i: 'pv|id' }))}${f(t('Type'), pick('pcat', Object.entries(K).flatMap(([a, v]) => Object.entries(v.categories).map(([c, n]) => [`${a}/${c}`, `${tx(v.title)}: ${tx(n)}`])), `${e.kind}/${e.category}`, t('Type')))}${e.kind !== 'standard' && !e.template && f(`${t('Weight')} (g)`, num('mass_g', e.mass_g))}
  ${Object.keys(e.spec || {}).filter((q) => spec[q]).map((q) => f(`${spec[q]}${q === 'size' ? '' : ' (mm)'}`, q === 'size' ? input('pe-size', e.spec.size, spec.size, { i: 'pv|spec/size' }) : num(`spec/${q}`, e.spec[q])))}
  ${e.sim && SIM().map(([q, n, u]) => f(`${n}${u ? ` (${u})` : ''}`, num(`sim/${q}`, e.sim[q])))}
  ${box >= 0 && f(`${t('Housing')} (mm)`, html`<div class="pair">${[0, 1, 2].map((i) => num(`features/${box}/size/${i}`, e.features[box].size[i]))}</div>`)}
  ${e.template && Object.entries(e.template.params).map(([q, v]) => f(q.replace(/_/g, ' '), input(`pe-t-${q}`, v, q, { i: `pv|template/params/${q}|x` })))}
  ${f(t('Where the values come from'), pick('pv2|dims_source', Object.entries(SRC()), e.dims_source || 'estimate', t('Where the values come from')))}${f(t('Notes'), html`<textarea class="in" id="pe-notes" rows="3" data-i="pv|notes" aria-label="${t('Notes')}">${e.notes || ''}</textarea>`)}</div>${!e.template && e.kind !== 'standard' && html`<p class="sm dim" style="margin-top:12px">${t('More shapes, holes and interfaces are in the file.')}</p>`}`}</div>
  <div><div class="pic" data-part data-keep style="height:230px;border:1px solid var(--line);border-radius:4px"></div>${k?.bbox && html`<p class="sm dim num" style="margin:6px 0">${k.bbox.map((v) => fmt(v)).join(' × ')} mm</p>`}${Object.keys(k?.frames || {}).length > 0 && html`<div class="row wrap" style="gap:6px;margin-bottom:8px">${Object.keys(k.frames).map((n) => bt(`pface|${n}`, n, 's', { on: o.face === n }))}</div>`}${errs.map((x) => html`<p class="err" style="margin:4px 0">${x}</p>`)}${(k?.warnings || []).map((x) => html`<p class="sm dim" style="margin:4px 0">${tm(typeof x === 'string' ? { message: x } : x)}</p>`)}${o.found?.length > 0 && html`<h3 style="margin:10px 0 4px">${t('Read from the data sheet')}</h3>${o.found.map((x) => html`<p class="sm dim">${typeof x === 'string' ? x : `${x.name || x.id}: ${x.value} ${x.unit || ''}${x.page ? `, ${t('page {}', x.page)}` : ''}`}</p>`)}<p class="sm" style="margin-top:6px">${t('Please compare these with the data sheet before you save.')}</p>`}</div></div>
  <div class="foot"><span class="sp"></span>${bt('close', t('Cancel'))}${bt('partsave', busy.has('psave') ? spinner : t('Save'), 'p', { off: errs.length > 0 || busy.has('psave') || !k })}</div>`, 'wide', t('Part'));
}
const check = debounce(async () => {
  const o = S.over;
  if (o?.kind !== 'part' || o.pick) return;
  const sent = o.mode === 'yaml' ? { yaml: o.yaml } : { entry: o.entry };
  try {
    const r = await call('library_check', { ...sent, original: o.original });
    if (S.over !== o) return;
    o.look = r;
    o.error = '';
    if (o.mode === 'form' && r.yaml) o.yaml = r.yaml;
    else if (o.mode === 'yaml' && r.entry) o.entry = r.entry;
  } catch (x) { o.error = x.message; }
  render();
}, 220);
export function editPart(entry, more = {}) {
  S.over = { kind: 'part', mode: 'form', entry: clone(entry), yaml: '', look: null, original: null, ...more };
  check();
  render();
}
const own = (id) => 'my/' + id.split('/').pop();

on({
  lkind: (k) => { L.k = L.k === k ? '' : k; render(); },
  lq: (v) => { L.q = v; render(); },
  lid: (id) => look(id),
  libopen: (id) => { go('lib'); L.k = ''; L.q = ''; if (L.list) look(id); else loadLibrary(id); },
  libload: () => loadLibrary().then(() => toast(t('Read again'))),
  libdir: () => attempt(() => call('storage_open', { what: 'library' })),
  addp: () => { S.over = { kind: 'part', ...blank() }; render(); },
  partfrom: async (id) => { const r = await attempt(() => call('library_get', { id })); if (!r) return; const e = r.entry; editPart({ ...e, id: own(id) + '-2', title: '', mass_g: e.mass_g, dims_source: 'estimate', sources: [], notes: '', ...(e.sim ? { sim: { ...e.sim, calibrated: false } } : {}) }); },
  partcopy: () => { const e = L.look.entry; editPart({ ...e, id: own(e.id), title: t('{} copy', e.title) }); },
  partedit: () => editPart(L.look.entry, { original: L.id }),
  partyaml: () => { const mine = L.look.mine; editPart(mine ? L.look.entry : { ...L.look.entry, id: own(L.id) }, { original: mine ? L.id : null, mode: 'form' }); S.over.yaml = L.look.yaml; S.over.entry = clone(L.look.entry); if (!mine) S.over.entry.id = own(L.id); setTimeout(() => { if (S.over?.kind === 'part') { S.over.mode = 'yaml'; render(); } }, 420); },
  partdel: () => attempt(async () => { await call('library_delete', { id: L.id }); await loadLibrary(); toast(t('Deleted')); }),
  pmode: (m) => { const o = S.over; o.mode = m; check(); render(); },
  pyaml: (v) => { S.over.yaml = v; check(); },
  pface: (n) => { S.over.face = S.over.face === n ? '' : n; render(); },
  pcat: (v) => { const e = S.over.entry; [e.kind, e.category] = v.split('/'); check(); render(); },
  pv2: (v, el, path) => { S.over.entry[path] = v; check(); },
  pv: (v, el, path, kind) => {
    const ks = path.split('/'), last = ks.pop();
    let x = S.over.entry;
    for (const k of ks) x = x[k] ??= {};
    if (kind === 'n') { if (v === '') delete x[last]; else x[last] = +v; } else if (kind === 'x') x[last] = v !== '' && Number.isFinite(+v) ? +v : v;
    else x[last] = v;
    check();
  },
  partsave: () => during('psave', async () => {
    const o = S.over, id = await call('library_save', { ...(o.mode === 'yaml' ? { yaml: o.yaml } : { entry: o.entry }), original: o.original });
    S.over = null;
    L.k = '';
    L.q = '';
    await loadLibrary(id);
    if (S.pg !== 'lib') go('lib');
    toast(t('Saved to your library'));
  }),
  datasheet: async () => {
    const f = await chooseFile('.pdf,.png,.jpg,.jpeg,.webp');
    if (!f) return;
    const m = setting('model');
    if (!model(m)?.ready || model(m).adapter === 'scripted') { toast(t('Choose a model in Settings first.'), true); return; }
    await during('sheet', async () => { const x = await takeFile(f), r = await call('library_datasheet', { upload: x.id, name: f.name, model: m }); editPart(r.entry, { found: r.found }); });
  },
  keep: async (part) => { const d = S.edit?.design || S.d.design, e = await attempt(() => call('library_from_design', { design: d, part })); if (e) { if (!L.list) await loadLibrary(); editPart(e); } },
});
