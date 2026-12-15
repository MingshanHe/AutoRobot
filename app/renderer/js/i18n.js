// Languages. The English sentence is the key, so a missing translation shows up in English instead of as a code.
// Sentences from the core carry `tr`: the template and its values (see autorobot/msg.py).

let words = {};
export let lang = 'en';
export const missing = new Set();                   // what has no translation yet, for the test of the dictionaries

export async function setLanguage(l) {
  words = {};
  if (l !== 'en') {
    const r = await fetch(`/locales/${l}.json`);
    if (r.ok) words = await r.json();
  }
  lang = l;
  document.documentElement.lang = l === 'zh' ? 'zh-CN' : l;
}

const word = (k) => {
  if (lang === 'en' || !k) return k;
  if (words[k]) return words[k];
  if (/[A-Za-z]{3}/.test(k)) missing.add(k);
  return k;
};

// A number and its unit stay on one line
const tie = (s) => s.replace(/(\d) (mm²|mm³|mm|s|min|h|g|kg|N·m\/rad|N·m|N|V|A|W|rpm|°C|MB|GB|KB)(?![\p{L}\d·/])/gu, '$1\u00a0$2');
const HOLE = /\{(\d*)(?:\|([^|}]*)\|([^|}]*))?\}/g;
function fill(s, a) {
  let n = 0;
  return s.replace(HOLE, (_, i, one, many) => {
    const v = a[i === '' ? n++ : +i];
    if (v === undefined || v === null) return '';
    return one === undefined ? String(v) : Number(v) === 1 ? one : many;
  });
}

// Chinese and Japanese have no space between words, also where a name was put into the sentence
const CJK = '[\\u3040-\\u30ff\\u4e00-\\u9fff]', gap = new RegExp(`(${CJK}) (?=${CJK})`, 'g');
const close = (s) => (lang === 'zh' || lang === 'ja' ? s.replace(gap, '$1') : s);
export const t = (k, ...a) => close(tie(fill(word(k), a)));
export const tx = (s) => (typeof s === 'string' ? words[s] || s : s ?? '');        // names from the core: translated when known
const wire = (w) => fill(word(w.k), (w.a || []).map((x) => (x && typeof x === 'object' ? wire(x) : typeof x === 'string' ? tx(x) : x)));
export const tm = (o, f = 'message') => (o?.tr?.[f] ? close(tie(wire(o.tr[f]))) : typeof o?.[f] === 'string' ? tie(tx(o[f])) : o?.[f] ?? '');

const LOCALE = { en: 'en-GB', zh: 'zh-CN', ja: 'ja-JP', ko: 'ko-KR' };
export const day = (s) => new Date(s * 1000).toLocaleDateString(LOCALE[lang], { day: 'numeric', month: 'short', year: 'numeric' });
export const when = (s) => new Date(s * 1000).toLocaleString(LOCALE[lang], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
export const count = (n) => (n ?? 0).toLocaleString(LOCALE[lang]);
export function ago(s) {
  const d = Date.now() / 1000 - s;
  return d < 60 ? t('just now') : d < 3600 ? t('{} min ago', Math.round(d / 60)) : d < 86400 ? t('{} h ago', Math.round(d / 3600)) : day(s);
}
export const span = (s) => (s == null ? '' : s < 60 ? t('{} s', Math.max(1, Math.round(s))) : s < 3600 ? t('{} min', Math.round(s / 60)) : t('{} h', (s / 3600).toFixed(1)));
export const minutes = (m) => (m < 90 ? t('{} min', Math.max(1, Math.round(m))) : t('{} h', (m / 60).toFixed(1)));
