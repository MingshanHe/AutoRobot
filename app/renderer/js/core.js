// A small rendering core. Pages are functions that return markup, morph() brings the document in line with it.
// html`` escapes everything that is put into it, except markup made by html`` itself.

class Markup {
  constructor(s) { this.s = s; }
  toString() { return this.s; }
}
export const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const put = (v) => (v == null || v === false || v === true ? '' : v instanceof Markup ? v.s : Array.isArray(v) ? v.map(put).join('') : esc(v));
// true and false are nothing in the text, so that `${open && html`...`}` works, but words in an attribute: aria-pressed="${on}"
export const html = (s, ...v) => new Markup(s.reduce((a, x, i) => a + x + (i < v.length ? (typeof v[i] === 'boolean' && x.endsWith('="') ? String(v[i]) : put(v[i])) : ''), ''));
export const raw = (s) => new Markup(s);            // only for drawings that are part of the app

export const $ = (q, r = document) => r.querySelector(q);
export const $$ = (q, r = document) => [...r.querySelectorAll(q)];

/* ---------- morph ---------- */
const key = (n) => (n.nodeType === 1 ? n.id || n.getAttribute('data-k') || '' : '');

export function morph(el, markup) {
  const t = document.createElement('template');
  t.innerHTML = String(markup);
  children(el, t.content);
}

// Nodes with data-own were put there by a script, such as the 3D picture. They stay where they are.
const mine = (n) => { while (n && n.nodeType === 1 && n.hasAttribute('data-own')) n = n.nextSibling; return n; };

function children(a, b) {
  const keyed = new Map();
  for (const c of a.children) if (key(c)) keyed.set(key(c), c);
  let cur = mine(a.firstChild);
  for (const n of [...b.childNodes]) {
    const k = key(n);
    let m = null;
    if (k) {
      m = keyed.get(k);
      if (m && m.nodeName !== n.nodeName) m = null;
    } else if (cur && cur.nodeType === n.nodeType && cur.nodeName === n.nodeName && !key(cur)) m = cur;
    if (!m) { a.insertBefore(n, cur); fresh(n); continue; }
    if (m === cur) cur = mine(cur.nextSibling);
    else a.insertBefore(m, cur);
    same(m, n);
  }
  while (cur) { const x = mine(cur.nextSibling); cur.remove(); cur = x; }
}

function same(a, b) {
  if (a.nodeType !== 1) { if (a.data !== b.data) a.data = b.data; return; }
  for (const x of [...a.attributes]) if (!b.hasAttribute(x.name) && !(a.hasAttribute('data-keep') && x.name === 'style')) a.removeAttribute(x.name);
  for (const x of b.attributes) if (a.getAttribute(x.name) !== x.value) a.setAttribute(x.name, x.value);
  if (a.hasAttribute('data-keep')) return;          // canvases and charts look after themselves
  const tag = a.nodeName;
  if (tag === 'TEXTAREA') { settle(a, b.textContent); return; }
  children(a, b);
  if (tag === 'INPUT') {
    if (a.type === 'checkbox') a.checked = b.hasAttribute('checked');
    else if (a.type !== 'file') settle(a, b.getAttribute('value'));
  } else if (tag === 'SELECT') pickOption(a);
}

// A field is only overwritten when the app has a new value for it, never because the page was drawn again while somebody types
function settle(a, v) {
  if (v === null || v === a._shown) return;
  a._shown = v;
  if (a.value !== v) a.value = v;
}
function pickOption(a) { const o = [...a.options].find((x) => x.hasAttribute('selected')); if (o && a.value !== o.value) a.value = o.value; }
function fresh(n) {
  if (n.nodeType !== 1) return;
  for (const x of [n, ...n.querySelectorAll('input,textarea')]) if (/^(INPUT|TEXTAREA)$/.test(x.nodeName)) x._shown = x.nodeName === 'TEXTAREA' ? x.defaultValue : x.getAttribute('value');
}

/* ---------- small helpers ---------- */
// A Mac has the command key where other keyboards have Ctrl. app.js listens to both, this is only what the page shows.
export const MAC = globalThis.desktop ? globalThis.desktop.platform === 'darwin' : /^Mac/.test(navigator.platform);
export const keys = (s) => (MAC ? s.replace('Ctrl Enter', '\u2318\u21a9').replace('Ctrl ', '\u2318') : s);
export const fmt = (x, d = 1) => (x == null || !Number.isFinite(+x) ? '' : String(+(+x).toFixed(d)));
export const usd = (x) => (x == null ? '' : `$${x >= 100 ? x.toFixed(0) : x.toFixed(2)}`);
export const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
export const debounce = (f, ms) => { let id; return (...a) => { clearTimeout(id); id = setTimeout(() => f(...a), ms); }; };
export const clone = (x) => (x === undefined ? undefined : structuredClone(x));
export const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
