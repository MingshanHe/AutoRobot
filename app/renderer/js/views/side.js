// The sidebar: search, projects with their state, the workshop pages, settings.
import { LOGO, icon } from '../art.js';
import { $, html, keys, morph } from '../core.js';
import { ago, t } from '../i18n.js';
import { S, render } from '../state.js';
import { on } from '../ui.js';

const STATE = () => ({ needs: ['red', t('Needs you')], retry: ['red', t('Paused')], working: ['run', t('Working')], passed: ['ok', t('Passed')], open: ['', t('Unfinished')], new: ['', t('New')], broken: ['red', t('Cannot be read')] });

export function side() {
  const nav = (p, i, l, k = '') => html`<button type="button" class="n" data-a="go|${p}" ${S.pg === p && html`aria-current="page"`} title="${l}">${icon(i)}<span class="t">${l}</span>${k && html`<kbd>${k}</kbd>`}</button>`, st = STATE(), sync = S.sync;
  const rows = S.app.projects, cloud = !sync?.signed_in ? t('Not synced') : sync.busy ? t('Syncing') : sync.conflicts?.length ? t('Two versions, please choose') : sync.problem ? t('Sync failed') : sync.when_last || sync.last ? t('Synced {}', ago(sync.last?.at || sync.last)) : t('Signed in');
  morph($('#side'), html`<div class="logo">${LOGO}<span class="t">AutoRobot</span></div>
  <button type="button" class="n" data-a="pal" title="${t('Search')}">${icon('search')}<span class="t">${t('Search')}</span><kbd>${keys('Ctrl K')}</kbd></button>${nav('new', 'plus', t('New project'), keys('Ctrl N'))}
  ${rows.length > 0 && html`<h4>${t('Projects')}</h4>`}${rows.slice(0, 40).map((p) => { const [d, s] = st[p.state] || st.open; return html`<button type="button" class="n" data-a="proj|${p.id}" data-k="proj-${p.id}" ${S.pg === 'proj' && S.p?.project.id === p.id && html`aria-current="page"`} title="${p.title}, ${s}"><span class="dot ${d}"></span><span class="t">${p.title}</span><kbd>${s}</kbd></button>`; })}
  <h4>${t('Workshop')}</h4>${nav('lib', 'lib', t('Library'))}${nav('har', 'har', t('Harness'))}
  <span class="sp"></span>${nav('set', 'set', t('Settings'))}<button type="button" class="n" data-a="pane|GitHub" title="GitHub">${icon('cloud')}<span class="t ${sync?.conflicts?.length || sync?.problem ? 'red' : 'dim'}">${cloud}</span></button>
  <button type="button" class="n" data-a="slim" title="${S.slim ? t('Show the sidebar') : t('Collapse the sidebar')}">${icon('side')}<span class="t dim">${t('Collapse')}</span></button>`);
  $('#app').classList.toggle('slim', S.slim);
}
on({ slim: () => { S.slim = !S.slim; try { localStorage.setItem('slim', S.slim ? '1' : ''); } catch { /* private mode */ } render(); } });
