// Desktop shell. Starts the Python core, shows its page, and stops the core again when the window closes.
// The page talks to the core over a local WebSocket. The few things it may ask of the computer are in preload.js, and each request is checked here.
'use strict';
const { app, BrowserWindow, Menu, Notification, clipboard, dialog, ipcMain, nativeTheme, screen, shell } = require('electron');
const { execFile, spawn } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');

const WIN = process.platform === 'win32', MAC = process.platform === 'darwin';
const RES = process.resourcesPath;
const CORE = app.isPackaged ? path.join(RES, 'core') : path.join(__dirname, '..');          // the folder that contains autorobot/
const PYTHON = app.isPackaged ? path.join(RES, 'python', WIN ? 'python.exe' : 'bin/python3')
  : process.env.AUTOROBOT_PYTHON || path.join(os.homedir(), '.venvs', 'autorobot', WIN ? 'Scripts/python.exe' : 'bin/python');
const HOME = path.resolve(process.env.AUTOROBOT_HOME || path.join(os.homedir(), '.autorobot'));
const SETTINGS = path.join(HOME, 'settings.yaml');
const LOG = path.join(HOME, 'logs', 'app.log');
const BACK = { light: '#ffffff', dark: '#161617' };
const LIGHTS = { x: 16, y: 18 };           // the three window buttons of macOS sit in the top left corner of the sidebar
const START_S = 120;                       // the first start after an install is slow while the virus scanner reads every file
const STOP_MS = 8000;                      // running designs save their state in this time
const SMOKE = app.commandLine.hasSwitch('smoke') && path.resolve(app.commandLine.getSwitchValue('smoke') || 'smoke.png');

const SETUP = WIN ? 'scripts\\setup.ps1' : 'scripts/setup.sh';
const TEXT = {
  en: { startFail: 'AutoRobot could not start', noPython: 'Python was not found here: {}', reinstall: 'Please install AutoRobot again.', setup: 'Run {} first.', slow: 'The core did not answer within {} seconds.',
    died: 'The AutoRobot core has stopped', diedMore: 'Everything up to the last finished step is saved. Exit code {}.', noCore: 'The core ended with exit code {}.', noPage: 'The page could not be loaded: {}',
    copy: 'Copy details', again: 'Start again', close: 'Close', busy1: 'One design is still running', busy: '{} designs are still running', busyMore: 'Runs pause when AutoRobot closes. You can let them go on later from the same step.',
    quit: 'Close AutoRobot', stay: 'Keep it open', outside: 'AutoRobot only opens files in your workspace or in a folder you picked.', missing: 'This file does not exist any more.', notProgram: 'Choose the slicer again in Settings.', noOpen: 'It could not be opened: {}',
    view: 'View', reload: 'Reload', zoomIn: 'Zoom in', zoomOut: 'Zoom out', zoomReset: 'Actual size', full: 'Full screen', dev: 'Developer tools', cut: 'Cut', copyText: 'Copy', paste: 'Paste', all: 'Select all' },
  ja: { startFail: 'AutoRobot を起動できませんでした', noPython: 'Python が見つかりません: {}', reinstall: 'AutoRobot をもう一度インストールしてください。', setup: '先に {} を実行してください。', slow: 'コアが {} 秒以内に応答しませんでした。',
    died: 'AutoRobot のコアが停止しました', diedMore: '最後に終わったステップまでは保存されています。終了コード {}。', noCore: 'コアが終了コード {} で終了しました。', noPage: '画面を読み込めませんでした: {}',
    copy: '詳細をコピー', again: 'もう一度起動', close: '閉じる', busy1: '設計が 1 件実行中です', busy: '設計が {} 件実行中です', busyMore: 'AutoRobot を閉じると一時停止します。あとで同じステップから続けられます。',
    quit: 'AutoRobot を閉じる', stay: '開いたままにする', outside: '開けるのは、ワークスペースか自分で選んだフォルダーの中のファイルだけです。', missing: 'このファイルはもうありません。', notProgram: '設定でスライサーを選び直してください。', noOpen: '開けませんでした: {}',
    view: '表示', reload: '再読み込み', zoomIn: '拡大', zoomOut: '縮小', zoomReset: '実際のサイズ', full: '全画面表示', dev: '開発者ツール', cut: '切り取り', copyText: 'コピー', paste: '貼り付け', all: 'すべて選択' },
  zh: { startFail: 'AutoRobot 没有启动起来', noPython: '这里没有找到 Python：{}', reinstall: '请重新安装 AutoRobot。', setup: '先运行 {}。', slow: '核心在 {} 秒内没有响应。',
    died: 'AutoRobot 的核心停止了', diedMore: '最后完成的那一步之前的内容都已保存。退出码 {}。', noCore: '核心退出了，退出码 {}。', noPage: '页面没有加载出来：{}',
    copy: '复制详细信息', again: '重新启动', close: '关闭', busy1: '还有 1 个设计在运行', busy: '还有 {} 个设计在运行', busyMore: '关闭 AutoRobot 后会暂停，以后可以从同一步继续。',
    quit: '关闭 AutoRobot', stay: '先不关', outside: 'AutoRobot 只打开工作区里或你选过的文件夹里的文件。', missing: '这个文件已经不在了。', notProgram: '请在设置里重新选择切片软件。', noOpen: '打不开它：{}',
    view: '视图', reload: '重新加载', zoomIn: '放大', zoomOut: '缩小', zoomReset: '原始大小', full: '全屏', dev: '开发者工具', cut: '剪切', copyText: '复制', paste: '粘贴', all: '全选' },
  ko: { startFail: 'AutoRobot을 시작하지 못했습니다', noPython: '여기에서 Python을 찾지 못했습니다: {}', reinstall: 'AutoRobot을 다시 설치해 주세요.', setup: '먼저 {} 스크립트를 실행해 주세요.', slow: '코어가 {}초 안에 응답하지 않았습니다.',
    died: 'AutoRobot 코어가 멈췄습니다', diedMore: '마지막으로 끝난 단계까지는 저장되어 있습니다. 종료 코드 {}.', noCore: '코어가 종료 코드 {}(으)로 끝났습니다.', noPage: '화면을 불러오지 못했습니다: {}',
    copy: '자세한 내용 복사', again: '다시 시작', close: '닫기', busy1: '설계 1개가 아직 실행 중입니다', busy: '설계 {}개가 아직 실행 중입니다', busyMore: 'AutoRobot을 닫으면 일시 중지됩니다. 나중에 같은 단계부터 이어서 할 수 있습니다.',
    quit: 'AutoRobot 닫기', stay: '계속 열어 두기', outside: '작업 공간이나 직접 고른 폴더 안의 파일만 열 수 있습니다.', missing: '이 파일은 이제 없습니다.', notProgram: '설정에서 슬라이서를 다시 선택해 주세요.', noOpen: '열지 못했습니다: {}',
    view: '보기', reload: '새로 고침', zoomIn: '확대', zoomOut: '축소', zoomReset: '실제 크기', full: '전체 화면', dev: '개발자 도구', cut: '잘라내기', copyText: '복사', paste: '붙여넣기', all: '모두 선택' },
};
// Language and theme are top-level keys in settings.yaml, so one line is enough to read them
const setting = (key, fallback) => { try { return new RegExp(`^${key}:\\s*['"]?([\\w-]+)`, 'm').exec(fs.readFileSync(SETTINGS, 'utf8'))?.[1] ?? fallback; } catch { return fallback; } };
const T = (key, ...a) => (TEXT[setting('language', 'en')] ?? TEXT.en)[key].replace('{}', () => a[0]);
const theme = () => (setting('theme', 'light') === 'dark' ? 'dark' : 'light');

let win = null, core = null, origin = '', busy = 0, leaving = false, gone = false, again = false;
const tail = [];                           // the last lines of the core, for the error window

function log(text) {
  try {
    fs.mkdirSync(path.dirname(LOG), { recursive: true });
    if ((fs.statSync(LOG, { throwIfNoEntry: false })?.size ?? 0) > 1e6) fs.renameSync(LOG, LOG.replace(/log$/, '1.log'));
    fs.appendFileSync(LOG, `${new Date().toISOString()} ${text}\n`);
  } catch { /* a full disk must not stop the app */ }
}

/* ---------- what this window remembers: size, zoom, slicers the user picked ---------- */
if (process.env.AUTOROBOT_HOME) app.setPath('userData', path.join(HOME, 'cache', 'shell'));       // a second workspace gets its own window and its own lock
const KEPT = path.join(app.getPath('userData'), 'window.json');
const kept = (() => { try { return { programs: [], ...JSON.parse(fs.readFileSync(KEPT, 'utf8')) }; } catch { return { programs: [] }; } })();
function keep() {
  try { fs.mkdirSync(path.dirname(KEPT), { recursive: true }); fs.writeFileSync(KEPT, JSON.stringify(kept)); } catch (e) { log(`Could not save the window size: ${e.message}`); }
}

/* ---------- the core ---------- */
function startCore() {
  return new Promise((resolve, reject) => {
    if (!fs.existsSync(PYTHON)) return reject(new Error(`${T('noPython', PYTHON)}\n${app.isPackaged ? T('reinstall') : T('setup', SETUP)}`));
    const env = { ...process.env, AUTOROBOT_HOME: HOME, PYTHONUTF8: '1', PYTHONDONTWRITEBYTECODE: '1', PYTHONNOUSERSITE: '1' };
    if (app.isPackaged) for (const k of Object.keys(env)) if (/^PYTHON(PATH|HOME|STARTUP|INSPECT|SAFEPATH|PLATLIBDIR)$/i.test(k)) delete env[k];       // another Python on this computer must not mix in
    const p = core = spawn(PYTHON, ['-X', 'utf8', '-m', 'autorobot', 'serve', '--port', '0', '--ready-line', '--watch-stdin'], { cwd: CORE, windowsHide: true, env });
    const slow = setTimeout(() => reject(new Error(T('slow', START_S))), START_S * 1000);
    const line = (s) => { log(`core: ${s}`); tail.push(s); if (tail.length > 30) tail.shift(); };
    p.stdin.on('error', () => {});
    readline.createInterface({ input: p.stderr }).on('line', line);
    readline.createInterface({ input: p.stdout }).on('line', (s) => {
      if (!s.startsWith('AUTOROBOT_READY ')) return line(s);
      clearTimeout(slow);                  // the address contains the access token, so it is never logged
      try {
        const u = new URL(JSON.parse(s.slice(16)).url);
        if (u.hostname !== '127.0.0.1' || u.protocol !== 'http:') throw new Error('unexpected address');
        resolve(u.href);
      } catch (e) { reject(e); }
    });
    p.on('error', (e) => { core = null; clearTimeout(slow); reject(e); });
    p.on('close', (code) => {              // comes after the last line of output was read
      core = null;
      clearTimeout(slow);
      log(`core: ended with exit code ${code}`);
      if (leaving) return;
      if (origin) fail(T('died'), T('diedMore', code)); else reject(new Error(T('noCore', code)));
    });
  });
}

function stopCore() {
  const p = core;
  if (!p) return Promise.resolve();
  return new Promise((resolve) => {
    const kill = setTimeout(() => {
      log('The core did not stop in time');
      if (WIN) execFile('taskkill', ['/pid', String(p.pid), '/t', '/f'], { windowsHide: true }, () => {}); else p.kill('SIGKILL');
      setTimeout(resolve, 2000);
    }, STOP_MS);
    p.once('close', () => { clearTimeout(kill); resolve(); });
    p.stdin.end();                         // the core sees the closed input, pauses the runs and ends
  });
}

async function fail(title, text) {
  log(`${title}: ${text}`);
  if (SMOKE) return smokeEnd({ error: `${title}: ${text}`, log: tail });
  const detail = [text, '', ...tail.slice(-12).map((s) => s.slice(0, 300)), '', LOG].join('\n').trim();
  for (;;) {
    const { response } = await dialog.showMessageBox({ type: 'error', title: 'AutoRobot', message: title, detail, buttons: [T('again'), T('copy'), T('close')], defaultId: 0, cancelId: 2, noLink: true });
    if (response === 1) { clipboard.writeText([`AutoRobot ${app.getVersion()}, ${os.type()} ${os.release()}`, title, text, ...tail, LOG].join('\n')); continue; }
    again = response === 0;
    return leave({ ask: false });
  }
}

/* ---------- closing: ask when designs are running, give the core time to save them, then go ---------- */
let asking = false;
async function leave({ ask = true, code = 0, last } = {}) {
  if (leaving || asking) return;
  if (ask && busy > 0) {
    asking = true;
    const { response } = await dialog.showMessageBox(win, { type: 'question', title: 'AutoRobot', message: busy === 1 ? T('busy1') : T('busy', busy), detail: T('busyMore'), buttons: [T('quit'), T('stay')], defaultId: 1, cancelId: 1, noLink: true });
    asking = false;
    if (response !== 0) return;
  }
  leaving = true;
  remember();
  win?.hide();
  await stopCore();
  gone = true;
  if (last) { last(); setTimeout(() => app.exit(code), 10000); return; }                            // never stay behind without a window
  if (again) app.relaunch();
  app.exit(code);
}

/* ---------- the window ---------- */
function remember() {
  if (!win || win.isDestroyed() || SMOKE) return;
  Object.assign(kept, { bounds: win.getNormalBounds(), max: win.isMaximized(), zoom: win.webContents.getZoomFactor() });
  keep();
}

function openWindow() {
  const b = kept.bounds, area = b && screen.getDisplayMatching(b).workArea;
  const fits = b && b.x < area.x + area.width - 100 && b.x + b.width > area.x + 100 && b.y >= area.y - 10 && b.y < area.y + area.height - 100;       // a screen may have been unplugged
  win = new BrowserWindow({
    width: 1440, height: 900, ...(fits ? b : {}), minWidth: 760, minHeight: 560, title: 'AutoRobot', backgroundColor: BACK[theme()], autoHideMenuBar: true, show: !SMOKE,
    ...(MAC ? { titleBarStyle: 'hiddenInset', trafficLightPosition: LIGHTS } : app.isPackaged ? {} : { icon: path.join(__dirname, 'build', 'icon.ico') }),      // on a Mac the page reaches up to the top edge, see .mac in app.css
    webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false, spellcheck: false, backgroundThrottling: !SMOKE, preload: path.join(__dirname, 'preload.js'),
      partition: 'page',                   // in memory only: the port changes on every start, so nothing in a disk cache would be found again
      additionalArguments: [`--autorobot-version=${app.getVersion()}`] },
  });
  if (kept.max && !SMOKE) win.maximize();
  const wc = win.webContents, ses = wc.session;
  const external = (u) => { try { if (new URL(u).protocol === 'https:') shell.openExternal(u); } catch { /* not an address */ } };
  wc.setWindowOpenHandler(({ url }) => { external(url); return { action: 'deny' }; });
  wc.on('will-navigate', (e) => { if (new URL(e.url).origin !== origin) { e.preventDefault(); external(e.url); } });
  wc.on('will-redirect', (e) => { if (new URL(e.url).origin !== new URL(wc.getURL() || e.url).origin && new URL(e.url).origin !== origin) e.preventDefault(); });
  const write = (name) => name === 'clipboard-sanitized-write';                                     // "Copy" buttons in the page. Everything else is refused.
  ses.setPermissionRequestHandler((_, name, done) => done(write(name)));
  ses.setPermissionCheckHandler((_, name) => write(name));
  ses.setDevicePermissionHandler(() => false);
  wc.on('context-menu', (_, p) => {
    const items = p.isEditable ? [['cut', 'cut', p.editFlags.canCut], ['copy', 'copyText', p.editFlags.canCopy], ['paste', 'paste', p.editFlags.canPaste], ['selectAll', 'all', true]] : p.selectionText ? [['copy', 'copyText', true]] : [];
    if (items.length) Menu.buildFromTemplate(items.map(([role, key, enabled]) => ({ role, label: T(key), enabled }))).popup({ window: win });
  });
  let crashes = 0;
  wc.on('render-process-gone', (_, d) => { log(`The page stopped: ${d.reason}`); if (!leaving && crashes++ < 3) wc.reload(); });
  wc.on('console-message', (e) => { if (e.level === 'error') log(`page: ${e.message.slice(0, 500)}`); if (SMOKE && e.level !== 'info' && e.level !== 'debug') said.push(`${e.level}: ${e.message}`.slice(0, 400)); });
  wc.on('did-finish-load', () => { if (kept.zoom && !SMOKE) wc.setZoomFactor(kept.zoom); });
  win.on('close', (e) => { if (!gone) { e.preventDefault(); leave(); } });
  win.on('session-end', () => core?.stdin.end());                                                   // Windows is shutting down and does not wait
  win.on('closed', () => { win = null; });
  // Something to look at while the core starts
  const mark = fs.readFileSync(path.join(__dirname, 'build', 'icon.svg'), 'utf8');
  win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(`<!doctype html><title>AutoRobot</title><body style="margin:0;height:100vh;display:grid;place-items:center;background:${BACK[theme()]};-webkit-app-region:drag"><div style="width:72px">${mark}</div>`)).catch(() => {});
}

function menu() {
  const item = (role, key, more) => ({ role, label: T(key), ...more });
  Menu.setApplicationMenu(Menu.buildFromTemplate([...(MAC ? [{ role: 'appMenu' }, { role: 'editMenu' }] : []),
    { label: T('view'), submenu: [item('reload', 'reload'), item('zoomIn', 'zoomIn'), item('zoomIn', 'zoomIn', { accelerator: 'CommandOrControl+=', visible: false }), item('zoomOut', 'zoomOut'), item('resetZoom', 'zoomReset'), item('togglefullscreen', 'full'), item('toggleDevTools', 'dev')] }, ...(MAC ? [{ role: 'windowMenu' }] : [])]));
}

function focus() { if (!win) return; if (win.isMinimized()) win.restore(); win.show(); win.focus(); }

/* ---------- requests from the page ---------- */
const str = (x, max = 300) => (typeof x === 'string' ? x.replace(/[\0-\x1f]+/g, ' ').trim().slice(0, max) : '');
const isPath = (x) => typeof x === 'string' && x.length < 2000 && !x.includes('\0') && path.isAbsolute(x);
const real = (p) => { try { return fs.realpathSync.native(p); } catch { return null; } };           // follows links, so a link cannot lead out of the workspace
const under = (p, dir) => { const r = path.relative(dir, p); return r !== '..' && !r.startsWith(`..${path.sep}`) && !path.isAbsolute(r); };
const picked = new Set();                  // folders and files the user chose in a dialog since the start
const allowed = (p) => [HOME, ...picked].some((d) => { const r = real(d); return r && under(p, r); });
// Opening a script or a program would run it. Those are only shown in their folder.
const DOCUMENTS = new Set(['.stl', '.3mf', '.step', '.stp', '.csv', '.json', '.jsonl', '.yaml', '.yml', '.md', '.txt', '.log', '.png', '.jpg', '.jpeg', '.webp', '.pdf', '.xml', '.zip']);
const MESHES = new Set(['.stl', '.3mf', '.step', '.stp', '.obj']);

// Every slicer enters itself in the Windows list of installed programs, wherever it was installed. The fixed places are for the case that PowerShell is blocked.
const SLICERS = [['Bambu Studio', /^bambu-studio\.exe$/i, 'Bambu Studio/bambu-studio.exe'], ['OrcaSlicer', /^orca-slicer\.exe$/i, 'OrcaSlicer/orca-slicer.exe'],
  ['PrusaSlicer', /^prusa-slicer\.exe$/i, 'Prusa3D/PrusaSlicer/prusa-slicer.exe'], ['Cura', /^(ultimaker-)?cura\.exe$/i], ['Chitubox', /^chitubox.*\.exe$/i, 'CHITUBOX Basic/CHITUBOX Basic.exe'], ['Lychee Slicer', /^lychee ?slicer\.exe$/i, 'LycheeSlicer/LycheeSlicer.exe']];
const FIND = `[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false; $u = 'Microsoft\\Windows\\CurrentVersion\\Uninstall\\*'
Get-ItemProperty "HKCU:\\SOFTWARE\\$u", "HKLM:\\SOFTWARE\\$u", "HKLM:\\SOFTWARE\\WOW6432Node\\$u" -EA 0 | ? { $_.DisplayName -match 'bambu|orca|prusa|cura|chitubox|lychee' } | % { "$($_.DisplayIcon)|$($_.InstallLocation)" }`;
// On a Mac a slicer is an application in one of the two Applications folders, sometimes one folder further down.
const APPS = [['Bambu Studio', /^bambu ?studio\.app$/i], ['OrcaSlicer', /^orca ?slicer\.app$/i], ['PrusaSlicer', /^(original )?prusa ?slicer\.app$/i], ['Cura', /^(ultimaker[ -])?cura\.app$/i], ['Chitubox', /^chitubox.*\.app$/i], ['Lychee Slicer', /^lychee ?slicer\.app$/i]];
function macSlicers(dirs = ['/Applications', path.join(os.homedir(), 'Applications')]) {
  const ls = (d) => { try { return fs.readdirSync(d).map((x) => path.join(d, x)); } catch { return []; } };
  const all = dirs.flatMap(ls).flatMap((p) => (/\.app$/i.test(p) ? [p] : ls(p)));
  return APPS.flatMap(([title, name]) => { const p = all.find((x) => name.test(path.basename(x))); return p ? [{ title, path: p }] : []; });
}
let found = null;
function slicers() {
  if (MAC) return found ??= Promise.resolve(macSlicers());
  if (!WIN) return Promise.resolve([]);
  return found ??= new Promise((resolve) => {
    execFile('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', FIND], { windowsHide: true, timeout: 15000, encoding: 'utf8' }, (_, out) => {
      const files = (out ?? '').split(/\r?\n/).filter(Boolean).flatMap((l) => {
        const [icon, dir] = l.split('|').map((s) => s.trim().replace(/,-?\d+$/, '').replace(/^"|"$/g, ''));
        try { return [icon, ...(dir ? fs.readdirSync(dir).map((f) => path.join(dir, f)) : [])]; } catch { return [icon]; }
      });
      const roots = [process.env.ProgramFiles, process.env['ProgramFiles(x86)'], process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, 'Programs')].filter(Boolean);
      const list = [];
      for (const [title, name, usual] of SLICERS) {
        const f = [...files, ...(usual ? roots.map((r) => path.join(r, usual)) : [])].find((x) => name.test(path.basename(x)) && fs.existsSync(x));
        if (f) list.push({ title, path: path.normalize(f) });
      }
      resolve(list);
    });
  });
}

const shown = new Set();
const send = (channel, data) => { if (win && !win.isDestroyed()) win.webContents.send(channel, data); };
const api = {
  async pickFile({ title, extensions } = {}) {
    const ext = (Array.isArray(extensions) ? extensions : []).filter((x) => /^[a-z0-9]{1,8}$/i.test(x)).slice(0, 12);
    const r = await dialog.showOpenDialog(win, { title: str(title), properties: ['openFile'], filters: ext.length ? [{ name: ext.map((x) => `*.${x}`).join(', '), extensions: ext }] : [] });
    if (r.canceled || !r.filePaths[0]) return null;
    const p = r.filePaths[0];
    picked.add(p);
    if (/\.(exe|app)$/i.test(p) && !kept.programs.includes(p)) { kept.programs = [...kept.programs.slice(-9), p]; keep(); }       // a slicer: still allowed after the next start
    return { name: path.basename(p), path: p };
  },
  async pickFolder({ title } = {}) {
    const r = await dialog.showOpenDialog(win, { title: str(title), properties: ['openDirectory', 'createDirectory'] });
    if (r.canceled || !r.filePaths[0]) return null;
    picked.add(r.filePaths[0]);
    return r.filePaths[0];
  },
  async saveAs({ title, name } = {}) {
    const file = str(name, 120).replace(/[<>:"/\\|?*]+/g, '-').replace(/[. ]+$/, '') || 'AutoRobot', ext = path.extname(file).slice(1);
    const r = await dialog.showSaveDialog(win, { title: str(title), defaultPath: path.join(app.getPath('downloads'), file), filters: ext ? [{ name: `*.${ext}`, extensions: [ext] }] : [] });
    if (r.canceled || !r.filePath) return null;
    picked.add(r.filePath);
    return r.filePath;
  },
  async openPath(p) {
    const f = isPath(p) && real(p);
    if (!f) return T('missing');
    if (!allowed(f)) return T('outside');
    if (!fs.statSync(f).isDirectory() && !DOCUMENTS.has(path.extname(f).toLowerCase())) { shell.showItemInFolder(f); return ''; }
    const e = await shell.openPath(f);
    return e && T('noOpen', e);
  },
  async openWith(program, file) {
    const f = isPath(file) && real(file), same = (a) => isPath(program) && path.normalize(a).toLowerCase() === path.normalize(program).toLowerCase();
    if (!f) return T('missing');
    if (!allowed(f) || !MESHES.has(path.extname(f).toLowerCase())) return T('outside');
    if (!(kept.programs.some(same) || (await slicers()).some((s) => same(s.path))) || !fs.existsSync(program)) return T('notProgram');
    return new Promise((resolve) => {
      const [cmd, args] = MAC && /\.app$/i.test(program) ? ['/usr/bin/open', ['-a', program, f]] : [program, [f]];              // an application of macOS is a folder, and "open" starts it
      const p = spawn(cmd, args, { detached: true, stdio: 'ignore', cwd: path.dirname(program) });
      p.once('spawn', () => { p.unref(); resolve(''); });
      p.once('error', (e) => resolve(T('noOpen', e.message)));
    });
  },
  slicers,
  notify({ title, body, key } = {}) {
    if (!win || win.isFocused() || !Notification.isSupported()) return;
    const n = new Notification({ title: str(title, 100), body: str(body) });
    shown.add(n);                          // without a reference it is collected and the click is lost
    for (const ev of ['click', 'close', 'failed']) n.on(ev, () => shown.delete(n));
    n.on('click', () => { focus(); send('notified', str(key)); });
    n.show();
  },
  setTheme(x) { if (Object.hasOwn(BACK, x)) { nativeTheme.themeSource = x; win.setBackgroundColor(BACK[x]); } },
  setBusy(n) { busy = Number.isInteger(n) && n > 0 ? Math.min(n, 999) : 0; },
  'updates.get': () => update,
  'updates.check': () => checkUpdate(),
  'updates.download': () => downloadUpdate(),
  // The core must be gone before the installer starts, because it holds files in the program folder
  'updates.install': () => { if (update.status === 'ready') leave({ last: () => updater().quitAndInstall(false, true) }); },
};
for (const [name, fn] of Object.entries(api)) {
  ipcMain.handle(name, (e, ...a) => {      // only our own page, only its top frame
    if (!win || e.sender !== win.webContents || !origin || e.senderFrame?.origin !== origin || e.senderFrame.parent) throw new Error('Not allowed');
    return fn(...a.map((x) => x ?? undefined));
  });
}

/* ---------- updates: look, then download and install only when the user says so ---------- */
const update = { status: app.isPackaged && fs.existsSync(path.join(RES, 'app-update.yml')) ? 'idle' : 'off', version: '', percent: 0, error: '', notes: '' };
const set = (x) => { Object.assign(update, x); send('updates', update); return update; };
// GitHub sends the release notes as HTML. The page gets plain text, one line per paragraph or list entry.
const ENT = { '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'", '&amp;': '&', '&nbsp;': ' ' };
const plain = (x) => String(x ?? '').replace(/<br\s*\/?>|<\/(p|li|h\d)>/gi, '\n').replace(/<[^>]*>/g, '').replace(/&(lt|gt|quot|#39|amp|nbsp);/g, (m) => ENT[m]).split('\n').map((l) => str(l, 400)).filter(Boolean).slice(0, 60).join('\n');
let loaded = null;
function updater() {
  if (loaded) return loaded;
  const u = loaded = require('electron-updater').autoUpdater;                                       // missing in a development setup, so it is loaded late
  Object.assign(u, { autoDownload: false, autoInstallOnAppQuit: false, logger: { info: log, warn: log, error: log, debug() {} } });
  u.on('update-available', (i) => set({ status: 'available', version: i.version, notes: plain(i.releaseNotes) }));
  u.on('update-not-available', () => set({ status: 'none' }));
  u.on('download-progress', (p) => { const n = Math.floor(p.percent); if (n !== update.percent) set({ status: 'downloading', percent: n }); });
  u.on('update-downloaded', () => set({ status: 'ready', percent: 100 }));
  u.on('error', (e) => set({ status: 'error', error: str(String(e?.message ?? e).split('\n')[0]) }));
  return u;
}
async function checkUpdate() {
  if (['off', 'checking', 'downloading', 'ready'].includes(update.status)) return update;
  set({ status: 'checking', error: '' });
  await updater().checkForUpdates().catch(() => {});                                                // the error event carries the reason
  return update;
}
async function downloadUpdate() {
  if (!update.version || !['available', 'error'].includes(update.status)) return update;
  set({ status: 'downloading', percent: 0, error: '' });
  await updater().downloadUpdate().catch(() => {});
  return update;
}

/* ---------- --smoke=<file.png>: start everything once, take a picture, report, quit. Used to test an installer. ---------- */
const t0 = Date.now(), sleep = (ms) => new Promise((r) => { setTimeout(r, ms); }), said = [];
function smokeEnd(r) {
  const out = { ok: false, version: app.getVersion(), packaged: app.isPackaged, seconds: (Date.now() - t0) / 1000, ...r, console: said.slice(0, 20) };
  fs.mkdirSync(path.dirname(SMOKE), { recursive: true });
  fs.writeFileSync(`${SMOKE}.json`, JSON.stringify(out, null, 1));
  console.log(JSON.stringify(out));
  return leave({ ask: false, code: out.ok ? 0 : 1 });
}
async function smoke() {
  const js = (code) => Promise.race([win.webContents.executeJavaScript(code), sleep(5000)]).catch(() => undefined);
  const until = Date.now() + 1000 * (Number(app.commandLine.getSwitchValue('smoke-seconds')) || 60);
  let ready = false;
  while (!ready && Date.now() < until) { ready = (await js("document.documentElement.dataset.ready === '1'")) === true; await sleep(200); }
  const started = (Date.now() - t0) / 1000;
  const desktop = await js('window.desktop.updates.get().then((u) => `${window.desktop.version} ${window.desktop.platform}, updates ${u.status}`)');
  // Wait until something is drawn in the middle of the 3D view. The number of colours there is only reported, because not every page has a 3D view.
  // The page may still be changing from one view to the next, and a hidden window hands out its last picture first.
  // So the first picture is thrown away, and one counts only when the page shows the same text before and after it.
  const shot = () => Promise.race([win.webContents.capturePage(undefined, { stayHidden: true }), sleep(10000)]), text = () => js('location.hash + document.body.innerText');
  let image, colours = null, still = false;
  for (const end = Date.now() + 10000; Date.now() < end && !(still && colours > 20);) {
    await sleep(700);
    const before = await text();
    const box = await js("[...document.querySelectorAll('canvas')].map((c) => c.getBoundingClientRect()).filter((r) => r.width > 50 && r.height > 50).map((r) => ({ x: Math.round(r.x + r.width * 0.2), y: Math.round(r.y + r.height * 0.2), width: Math.round(r.width * 0.6), height: Math.round(r.height * 0.6) }))[0]");
    await shot(); await sleep(100);
    image = await shot();
    still = !!before && before === await text();
    if (!box || !image) continue;
    const px = image.resize({ width: win.getContentSize()[0] }).crop(box).toBitmap(), seen = new Set();
    for (let i = 0; i < px.length; i += 4) seen.add(px.readUInt32LE(i));
    colours = seen.size;
  }
  if (image) { fs.mkdirSync(path.dirname(SMOKE), { recursive: true }); fs.writeFileSync(SMOKE, image.toPNG()); }
  const page = await js('({ title: document.title, lang: document.documentElement.lang, text: document.body.innerText.slice(0, 800) })');
  return smokeEnd({ ok: ready && !!image && !image.isEmpty() && !!desktop, ready, started, desktop, still, colours, page });
}

/* ---------- start ---------- */
app.setAppUserModelId('io.github.mingshanhe.autorobot');                                            // without it, notifications have no name
app.enableSandbox();
if (SMOKE) app.commandLine.appendSwitch('enable-unsafe-swiftshader');                               // build machines have no graphics card
if (!app.requestSingleInstanceLock()) {
  app.exit(SMOKE ? 1 : 0);
} else {
  app.on('second-instance', () => { if (leaving) again = true; else focus(); });                    // opened again while the old one is still saving
  app.on('before-quit', (e) => { if (!gone) { e.preventDefault(); leave(); } });
  app.on('window-all-closed', () => {});   // leave() decides
  app.on('activate', focus);               // a click on the Dock icon
  app.whenReady().then(async () => {
    log(`AutoRobot ${app.getVersion()} starts${app.isPackaged ? '' : ' from source'}`);
    nativeTheme.themeSource = theme();
    if (MAC && !app.isPackaged) app.dock?.setIcon(path.join(__dirname, 'build', 'icon.png'));        // from source the Dock would show the mark of Electron
    menu();
    fs.watchFile(SETTINGS, { interval: 2000 }, menu);                                               // the language can change while the app is open
    openWindow();
    const url = await startCore();
    if (leaving) return;
    origin = new URL(url).origin;
    try { await win.loadURL(url); } catch (e) { if (leaving) return; throw new Error(T('noPage', e.code ?? e.message)); }
    if (SMOKE) return smoke();
    if (setting('check_updates', 'true') !== 'false') setTimeout(checkUpdate, 20000);
  }).catch((e) => fail(T('startFail'), e.message));
}
