// Panels: a module can bring its own small page (panel/index.html) that shows a design in its own way.
// It runs in a closed frame without access to the app, files or the network. The app only sends it the design on screen.
import { html } from '../core.js';
import { tx } from '../i18n.js';
import { now } from '../stage.js';
import { S, design } from '../state.js';

const frames = () => document.querySelectorAll('iframe.panel');
export const panels = () => (S.app.panels || []).filter((p) => p.setups.includes(S.p?.project.setup)).map((p) => html`<section data-k="panel-${p.id}"><h3>${tx(p.title)}</h3><iframe class="panel" data-keep data-k="pf-${p.id}" title="${tx(p.title)}" sandbox="allow-scripts" src="/panel/${p.id}/"></iframe></section>`);
let sent = null;
export function tellPanels(force = false) {
  const l = frames();
  if (!l.length) { sent = null; return; }
  const d = design(), key = [d, S.d?.reports, now.scene, document.documentElement.hasAttribute('data-dark')];
  if (!force && sent && key.every((x, i) => x === sent[i])) return;
  sent = key;
  const m = { type: 'design', design: d, reports: S.edit ? [] : S.d?.reports || [], scene: now.scene, params: S.edit?.preview?.params || S.d?.params || {}, dark: key[3], language: document.documentElement.lang };
  for (const f of l) f.contentWindow?.postMessage(m, '*');
}
addEventListener('message', (e) => { if ([...frames()].some((f) => f.contentWindow === e.source) && e.data?.type === 'ready') tellPanels(true); });
