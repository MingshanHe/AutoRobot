// Line charts. A page calls chart(id, spec, height), drawCharts() fills them in once their width is known.
// spec: { title, x: [a, b], y: [a, b], xLabel, yLabel, unit, xUnit, series: [{ name, pts: [[x, y]], tone: 'ink'|'red'|'base', dash, dots }], limit: { value, name }, now }
import { $$, esc, html, raw } from './core.js';

const specs = new Map();
export function chart(id, spec, height = 112) {
  specs.set(id, { spec, height });
  return raw(`<div class="chart" data-keep data-k="chart-${id}" data-chart="${id}" style="height:${height}px"></div>`);
}

const TONE = { ink: 'currentColor', red: 'var(--red)', base: 'var(--base)' };
export function ticks(a, b, n = 3) {
  const raw = (b - a) / n, p = 10 ** Math.floor(Math.log10(raw || 1)), s = [1, 2, 2.5, 5, 10].find((k) => k * p >= raw) * p, out = [];
  for (let v = Math.ceil(a / s - 1e-9) * s; v <= b + s * 1e-6; v += s) out.push(+v.toFixed(8));
  return out;
}
export function range(values, { zero = false, pad = 0.08 } = {}) {
  const v = values.filter(Number.isFinite);
  let a = Math.min(...v), b = Math.max(...v);
  if (!v.length) return [0, 1];
  if (zero) { a = Math.min(a, 0); b = Math.max(b, 0); }
  if (a === b) { a -= 1; b += 1; }
  const d = (b - a) * pad;
  return [zero && a === 0 ? 0 : a - d, b + d];
}
const num = (v) => (Math.abs(v) >= 1000 ? Math.round(v).toLocaleString('en') : String(+v.toFixed(3)));

export function drawCharts() {
  for (const el of $$('[data-chart]')) {
    const q = specs.get(el.dataset.chart), W = el.clientWidth;
    if (!q || !W || (el._spec === q.spec && el._w === W)) continue;
    el._spec = q.spec;
    el._w = W;
    paint(el, q.spec, W, q.height);
  }
}

function paint(el, s, W, H) {
  const big = H > 160, L = 52, R = big ? 130 : 112, T = s.yLabel ? 24 : 8, B = big ? 44 : 10;
  const x = (v) => L + ((v - s.x[0]) / (s.x[1] - s.x[0] || 1)) * (W - L - R), y = (v) => H - B - ((v - s.y[0]) / (s.y[1] - s.y[0] || 1)) * (H - B - T), u = s.unit || '';
  const yt = s.yTicks || ticks(...s.y, big ? 4 : 2), inside = (v) => Math.max(s.y[0], Math.min(s.y[1], v));
  let o = yt.map((v) => `<path d="M${L} ${y(v).toFixed(1)}H${W - R}" stroke="var(--line)"/><text x="${L - 7}" y="${(y(v) + 4).toFixed(1)}" text-anchor="end" fill="var(--dim)">${num(v)}${big ? '' : esc(u)}</text>`).join('');
  if (big) o += ticks(...s.x, 5).map((v) => `<text x="${x(v).toFixed(1)}" y="${H - B + 18}" text-anchor="middle" fill="var(--dim)">${num(v)}</text>`).join('');
  if (s.yLabel) o += `<text x="4" y="13" fill="currentColor" font-size="13">${esc(s.yLabel)}</text>`;
  if (s.xLabel && big) o += `<text x="${(L + W - R) / 2}" y="${H - 5}" text-anchor="middle" fill="currentColor" font-size="13">${esc(s.xLabel)}</text>`;
  // names sit at the end of their line. Two that would overlap are pushed apart
  const ends = [];
  for (const q of s.series) {
    if (!q.pts.length) continue;
    const d = q.pts.map(([a, b], i) => (i ? 'L' : 'M') + x(a).toFixed(1) + ' ' + y(inside(b)).toFixed(1)).join('');
    o += `<path d="${d}" fill="none" stroke="${TONE[q.tone || 'ink']}" stroke-width="${q.tone === 'base' ? 1.8 : 2.4}" stroke-linejoin="round" ${q.dash ? 'stroke-dasharray="6 4"' : ''}/>`;
    if (q.dots) o += q.pts.map(([a, b]) => `<circle cx="${x(a).toFixed(1)}" cy="${y(inside(b)).toFixed(1)}" r="4" fill="${TONE[q.tone || 'ink']}" stroke="var(--bg)" stroke-width="1.5"/>`).join('');
    if (q.name) ends.push({ y: y(inside(q.pts.at(-1)[1])), name: q.name, fill: q.tone === 'base' ? 'var(--dim)' : 'currentColor', bold: q.tone !== 'base' });
  }
  if (s.limit && s.limit.value >= s.y[0] && s.limit.value <= s.y[1]) {
    o += `<path d="M${L} ${y(s.limit.value)}H${W - R}" stroke="var(--red)" stroke-dasharray="5 4"/>`;
    ends.push({ y: y(s.limit.value), name: s.limit.name, fill: 'var(--red)' });
  }
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 17) ends[i].y = ends[i - 1].y + 17;
  const over = ends.length ? Math.max(0, ends.at(-1).y - (H - B + 4)) : 0;
  for (const e of ends) o += `<text x="${W - R + 8}" y="${(e.y - over + 4).toFixed(1)}" fill="${e.fill}" ${e.bold ? 'font-weight="700"' : ''}>${esc(e.name)}</text>`;
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" font-size="12.5" role="img" aria-label="${esc(s.title || '')}">${o}<path class="now" stroke="currentColor"/><g class="hv"></g></svg>`;
  el._x = x;
  el._y0 = T;
  el._y1 = H - B;
  if (s.now != null) cursor(el.dataset.chart, s.now);
  el.onpointermove = (e) => {
    const r = el.getBoundingClientRect(), k = W / r.width, v = s.x[0] + (((e.clientX - r.left) * k - L) / (W - L - R)) * (s.x[1] - s.x[0]), g = el.querySelector('.hv');
    if (v < s.x[0] || v > s.x[1]) { g.innerHTML = ''; return; }
    const rows = s.series.filter((q) => q.pts.length).map((q) => { const p = q.pts.reduce((a, b) => (Math.abs(b[0] - v) < Math.abs(a[0] - v) ? b : a)); return { q, p }; });
    if (!rows.length) return;
    const at = rows.reduce((a, b) => (Math.abs(b.p[0] - v) < Math.abs(a.p[0] - v) ? b : a)).p[0], lines = [`${num(+at.toFixed(2))}${s.xUnit ? ' ' + s.xUnit : ''}`, ...rows.map(({ q, p }) => `${q.name || ''} ${num(+p[1].toFixed(3))}${u ? (u === '%' || u === '°' ? '' : ' ') + u : ''}`.trim())];
    const w = Math.max(...lines.map((l) => l.length)) * 6.8 + 18, h = lines.length * 16 + 10, px = x(at), bx = px + w + 12 > W ? px - w - 8 : px + 8, by = Math.max(2, Math.min(H - h - 2, (e.clientY - r.top) * k - h / 2));
    g.innerHTML = `<path d="M${px} ${T}V${H - B}" stroke="var(--base)"/>${rows.map(({ q, p }) => `<circle cx="${x(p[0])}" cy="${y(inside(p[1]))}" r="4" fill="${TONE[q.tone || 'ink']}" stroke="var(--bg)" stroke-width="2"/>`).join('')}<rect x="${bx}" y="${by}" width="${w}" height="${h}" rx="3" fill="var(--bg)" stroke="var(--ink)"/>${lines.map((l, i) => `<text x="${bx + 9}" y="${by + 17 + i * 16}" fill="currentColor" ${i ? '' : 'font-weight="700"'}>${esc(l)}</text>`).join('')}`;
  };
  el.onpointerleave = () => { el.querySelector('.hv').innerHTML = ''; };
}

// The line that follows the motion. Cheap, it runs on every frame
export function cursor(id, v) {
  for (const el of $$(`[data-chart="${id}"]`)) if (el._x) el.querySelector('.now')?.setAttribute('d', `M${el._x(v).toFixed(1)} ${el._y0}V${el._y1}`);
}

export const meter = (share, over = share > 1) => html`<div class="mt ${over ? 'over' : ''}"><i style="width:${Math.min(100, over ? 100 : share * 100).toFixed(0)}%"></i>${over && html`<u style="left:${(100 / share).toFixed(0)}%"></u>`}</div>`;
