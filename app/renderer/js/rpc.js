// The connection to the core: commands wait for their answer, events go to everybody who listens. Reconnects by itself.
import { t, tm } from './i18n.js';

const pending = new Map(), subs = new Set();
let ws = null, n = 0, tries = 0;
export const link = { up: false };

export const subscribe = (f) => { subs.add(f); return () => subs.delete(f); };
const tell = (event, data) => { for (const f of [...subs]) f(event, data); };

export function connect() {
  return new Promise((resolve) => {
    const open = () => {
      ws = new WebSocket(`ws://${location.host}/ws`);
      ws.onopen = () => { tries = 0; link.up = true; tell('link', true); resolve(); };
      ws.onmessage = (m) => {
        const d = JSON.parse(m.data);
        if (d.event) return tell(d.event, d.data);
        const p = pending.get(d.id);
        if (!p) return;
        pending.delete(d.id);
        if (d.ok) p.resolve(d.data);
        else p.reject(new Error(tm(d, 'error')));
      };
      ws.onclose = () => {
        if (link.up) tell('link', false);
        link.up = false;
        for (const p of pending.values()) p.reject(new Error(t('The connection to the core was lost')));
        pending.clear();
        setTimeout(open, Math.min(4000, 300 * 2 ** tries++));
      };
    };
    open();
  });
}

export const call = (cmd, args = {}) => new Promise((resolve, reject) => {
  if (!link.up) { reject(new Error(t('The core is not running yet'))); return; }
  const id = ++n;
  pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, cmd, args }));
});

export async function upload(blob) {
  const r = await fetch('/upload', { method: 'POST', body: blob });
  if (!r.ok) throw new Error(t('The file could not be read'));
  return (await r.json()).id;
}

// A file from the core as a download. The app shows the save dialog, a browser uses its download folder
export function download({ url, name }) {
  const a = document.createElement('a');
  a.href = url;
  a.download = name || url.split('/').pop();
  document.body.append(a);
  a.click();
  a.remove();
}
export function chooseFile(accept, many = false) {
  return new Promise((resolve) => {
    const i = document.createElement('input');
    i.type = 'file';
    i.accept = accept;
    i.multiple = many;
    i.onchange = () => resolve(many ? [...i.files] : i.files[0] || null);
    i.oncancel = () => resolve(many ? [] : null);
    i.click();
  });
}
