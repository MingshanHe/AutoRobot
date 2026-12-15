// The only bridge between the page and the computer. main.js checks every argument.
const { contextBridge, ipcRenderer } = require('electron');
const call = (name) => (...a) => ipcRenderer.invoke(name, ...a);
const calls = (names, prefix = '') => Object.fromEntries(names.map((n) => [n, call(prefix + n)]));
const listen = (channel) => (cb) => { const f = (_, data) => cb(data); ipcRenderer.on(channel, f); return () => ipcRenderer.removeListener(channel, f); };
const VERSION = '--autorobot-version=';
contextBridge.exposeInMainWorld('desktop', {
  version: process.argv.find((a) => a.startsWith(VERSION))?.slice(VERSION.length) ?? '',
  platform: process.platform,
  ...calls(['pickFile', 'pickFolder', 'saveAs', 'openPath', 'openWith', 'slicers', 'notify', 'setTheme', 'setBusy']),
  onNotify: listen('notified'),
  updates: { ...calls(['get', 'check', 'download', 'install'], 'updates.'), on: listen('updates') },
});
