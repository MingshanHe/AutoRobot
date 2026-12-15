// Building blocks that every page uses. Buttons name their action in data-a, fields in data-c (after a change) or data-i (while typing).
import { html, raw } from './core.js';
import { t, tx } from './i18n.js';

export const A = {};                                // all actions by name
export const on = (o) => Object.assign(A, o);
const attr = ({ off, on: pressed, title, type, id } = {}) => raw(`${off ? 'disabled ' : ''}${pressed === undefined ? '' : `aria-pressed="${!!pressed}" `}type="${type || 'button'}" ${id ? `id="${id}"` : ''}`) + (title ? ` title="${title.replace(/["<>&]/g, '')}"` : '');

export const bt = (a, label, c = '', o = {}) => html`<button class="bt ${c}" data-a="${a}" ${raw(attr(o))}>${label}</button>`;
export const lk = (a, label, c = '') => html`<button type="button" class="lk ${c}" data-a="${a}">${label}</button>`;
export const sw = (a, value, label, o = {}) => html`<button type="button" class="sw" role="switch" aria-checked="${!!value}" aria-label="${label}" data-a="${a}" ${raw(o.off ? 'disabled' : '')}></button>`;
// options: [value, title, disabled]
export const pick = (a, options, value, label, { c = '', style = '', off = false, id = '' } = {}) => html`<select class="in ${c}" ${raw(id ? `id="${id}"` : '')} data-c="${a}" aria-label="${label}" style="${style}" ${raw(off ? 'disabled' : '')}>${options.map(([v, n, no]) => html`<option value="${v}" ${raw(String(v) === String(value) ? 'selected' : '')} ${raw(no ? 'disabled' : '')}>${n}</option>`)}</select>`;
export const input = (id, value, label, { a = '', i = '', type = 'text', c = '', style = '', ph = '', off = false, step = '' } = {}) => html`<input class="in ${c}" id="${id}" type="${type}" value="${value ?? ''}" aria-label="${label}" placeholder="${ph}" style="${style}" ${raw(a ? `data-c="${a}"` : '')} ${raw(i ? `data-i="${i}"` : '')} ${raw(off ? 'disabled' : '')} ${raw(step ? `step="${step}"` : '')} autocomplete="off" spellcheck="false">`;
export const kv = (k, v, c = '') => html`<div class="kv"><span>${k}</span><b class="${c}">${v}</b></div>`;
export const field = (label, body, small = '') => html`<div class="fd"><div>${label}${small && html`<small>${small}</small>`}</div><div class="row wrap">${body}</div></div>`;
export const dialog = (body, c = '', label = '') => html`<div class="dlg ${c}" role="dialog" aria-modal="true" aria-label="${label}">${body}</div>`;
export const spinner = html`<span class="ld" aria-hidden="true"></span>`;
export const seg = (a, options, value) => html`<div class="seg">${options.map(([v, n]) => html`<button type="button" data-a="${a}|${v}" aria-pressed="${String(v) === String(value)}">${n}</button>`)}</div>`;
export const loading = () => html`<div class="pg"><p class="dim">${spinner} ${t('Loading')}</p></div>`;

// A form from the Field descriptions of a module: settings and actions. Values are read back with readForm
export function form(prefix, fields, values, change = '') {
  return html`<div class="frm">${fields.map((f) => {
    const id = `${prefix}-${f.id}`, v = values?.[f.id] ?? f.default ?? '', label = `${tx(f.title)}${f.unit ? ` (${f.unit})` : ''}`, a = change && `${change}|${f.id}`;
    const body = f.type === 'choice' ? pick(a, f.options.map((o) => (Array.isArray(o) ? [o[0], tx(o[1])] : [o, tx(String(o))])), v, label, { id })
      : f.type === 'bool' ? html`<input type="checkbox" id="${id}" ${raw(v ? 'checked' : '')} ${raw(a ? `data-c="${a}"` : '')}>`
      : f.type === 'long' ? html`<textarea class="in" id="${id}" rows="4" ${raw(a ? `data-c="${a}"` : '')}>${v}</textarea>`
      : f.type === 'file' ? html`<input type="file" id="${id}" accept=".csv,.txt">`
      : input(id, v, label, { a, type: f.type === 'number' ? 'number' : 'text', step: f.type === 'number' ? 'any' : '' });
    return html`<label for="${id}">${label}</label><div>${body}${f.help && html`<div class="sm dim" style="margin-top:3px">${tx(f.help)}</div>`}</div>`;
  })}</div>`;
}
export async function readForm(prefix, fields) {
  const out = {};
  for (const f of fields) {
    const el = document.getElementById(`${prefix}-${f.id}`);
    if (!el) continue;
    if (f.type === 'bool') out[f.id] = el.checked;
    else if (f.type === 'file') out[f.id] = el.files[0] ? await el.files[0].text() : '';
    else if (f.type === 'number') out[f.id] = el.value === '' ? null : +el.value;
    else out[f.id] = el.value;
  }
  return out;
}
