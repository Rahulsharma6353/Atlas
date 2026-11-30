'use strict';
const { app, BrowserWindow, Menu, Tray, globalShortcut, nativeImage, nativeTheme, session, shell } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const { allowedURL, allowedConnectedURL, windowOptions, popupOptions, launchView } = require('./policy.cjs');

const URL_BASE = 'http://127.0.0.1:9120/';
const RETRY_URL = URL_BASE + '?atlas-retry';

function resolveAtlasRoot() {
  if (process.env.ATLAS_ROOT && fs.existsSync(process.env.ATLAS_ROOT)) return process.env.ATLAS_ROOT;
  // Support both D:\Atlas\atlas-dashboard\desktop-app and D:\Atlas\atlas-dashboard\app\resources\app
  const candidates = [
    path.resolve(__dirname, '..', '..'),
    path.resolve(__dirname, '..', '..', '..', '..'),
    'D:\\Atlas'
  ];
  for (const c of candidates) {
    if (fs.existsSync(path.join(c, 'atlas-core', 'server.py'))) return c;
  }
  return 'D:\\Atlas';
}

const ATLAS_ROOT = resolveAtlasRoot();
const SERVER = path.join(ATLAS_ROOT, 'atlas-core', 'server.py');
const LAUNCHER = path.join(ATLAS_ROOT, 'app', 'atlas_launcher.py');
const ICON_PATH = path.join(__dirname, 'atlas.ico');

function resolvePythonw() {
  const candidates = [
    'C:\\Program Files\\Python313\\pythonw.exe',
    path.join(process.env.LOCALAPPDATA || '', 'Programs', 'Python', 'Python313', 'pythonw.exe'),
    path.join(ATLAS_ROOT, 'voice-live', '.venv', 'Scripts', 'pythonw.exe')
  ];
  for (const p of candidates) {
    if (p && fs.existsSync(p)) return p;
  }
  return 'pythonw.exe';
}
const PYTHON = resolvePythonw();

// Fixed navigation scripts only — CLI arguments never become arbitrary executable JS.
const VIEW_SCRIPTS = {
  settings: "location.hash='#settings/general';",
  bots: "location.hash='#bot/atlas';",
  screen: "location.hash='#settings/screen';",
  voice: "location.hash='#settings/voice';",
  overview: "location.hash='#settings/overview';",
  studio: "location.href='http://127.0.0.1:9120/studio';"
};

let win = null;
let tray = null;
let quitting = false;
let starting = false;
let failed = false;
let apiToken = '';
let view = launchView(process.argv);
let pendingView = '';

nativeTheme.themeSource = 'dark';
app.setName('Atlas');
app.setAppUserModelId('local.atlas.dashboard');
app.setPath('userData', path.join(app.getPath('appData'), 'Atlas Dashboard'));
app.commandLine.appendSwitch('disable-background-networking');

try {
  if (process.defaultApp && process.argv.length >= 2) {
    app.setAsDefaultProtocolClient('atlas', process.execPath, [path.resolve(process.argv[1])]);
  } else {
    app.setAsDefaultProtocolClient('atlas');
  }
} catch {}

function setupJumpList() {
  try {
    app.setUserTasks([
      {
        program: process.execPath,
        arguments: '--atlas-view=bots',
        iconPath: ICON_PATH,
        iconIndex: 0,
        title: 'Open Atlas Chat',
        description: 'Open Atlas workspace and agents'
      },
      {
        program: process.execPath,
        arguments: '--atlas-view=screen',
        iconPath: ICON_PATH,
        iconIndex: 0,
        title: 'PC Operator & Live Screen',
        description: 'Open Autonomous PC Operator, Set-of-Marks & OCR'
      },
      {
        program: process.execPath,
        arguments: '--atlas-view=voice',
        iconPath: ICON_PATH,
        iconIndex: 0,
        title: 'Voice & Wake Controls',
        description: 'Configure microphone & spoken replies'
      },
      {
        program: process.execPath,
        arguments: '--atlas-view=settings',
        iconPath: ICON_PATH,
        iconIndex: 0,
        title: 'Atlas Settings',
        description: 'Open general settings & permissions'
      }
    ]);
  } catch {}
}

async function checkAndReloadIfUpdated() {
  if (!win || win.isDestroyed() || failed || starting) return;
  try {
    const curUrl = win.webContents.getURL() || '';
    if (!curUrl.startsWith(URL_BASE) || curUrl.includes('/studio')) return;
    const [r, loadedVer] = await Promise.all([
      fetch(URL_BASE + '?_cb=' + Date.now(), { cache: 'no-store', signal: AbortSignal.timeout(2500) }),
      win.webContents.executeJavaScript('(document.querySelector("meta[name=\\"atlas-build\\"]") || {}).content || ""').catch(() => '')
    ]);
    if (!r.ok) return;
    const m = /<meta name="atlas-build" content="([^"]+)"/.exec(await r.text());
    if (m && m[1] && loadedVer && m[1] !== loadedVer) {
      await session.defaultSession.clearCache().catch(() => {});
      win.webContents.reloadIgnoringCache();
    }
  } catch {}
}

function showWorkspace() {
  if (!win || win.isDestroyed()) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
  void checkAndReloadIfUpdated();
}

function toggleWorkspace() {
  if (!win || win.isDestroyed()) return;
  if (win.isVisible() && win.isFocused()) {
    win.hide();
  } else {
    showWorkspace();
  }
}

function workspaceURL() {
  if (view === 'studio') return URL_BASE + 'studio';
  const hashMap = {
    settings: 'settings/general',
    screen: 'settings/screen',
    voice: 'settings/voice',
    overview: 'settings/overview',
    bots: 'bot/atlas'
  };
  const h = hashMap[view] || '';
  return URL_BASE + (h ? '#' + h : '');
}

async function navigateToView(targetView) {
  view = targetView;
  showWorkspace();
  if (!win || win.isDestroyed()) return;
  if (failed) {
    await startWorkspace();
    return;
  }
  const currentUrl = win.webContents.getURL();
  if (targetView === 'studio') {
    await win.loadURL(URL_BASE + 'studio').catch(() => {});
  } else if (!currentUrl.startsWith(URL_BASE) || currentUrl.includes('/studio')) {
    await win.loadURL(workspaceURL()).catch(() => {});
  } else if (VIEW_SCRIPTS[targetView]) {
    await win.webContents.executeJavaScript(VIEW_SCRIPTS[targetView]).catch(() => {});
  }
}

function escapeHTML(value) {
  return String(value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

async function showFailure(error) {
  failed = true;
  const logPath = path.join(ATLAS_ROOT, 'logs', 'atlas-core-launch.log');
  const html = '<!doctype html><html><head><title>Atlas</title></head><body style="background:#13151a;color:#e8ecf2;font:15px/1.6 system-ui;padding:48px;max-width:680px;margin:auto">' +
    '<h1 style="margin:0 0 12px;font-size:24px">Atlas Backend Offline</h1>' +
    '<p style="color:#a9b1bd">' + escapeHTML(error) + '</p>' +
    '<p style="color:#a9b1bd">Log file: <code>' + escapeHTML(logPath) + '</code></p>' +
    '<p style="margin-top:24px"><a style="display:inline-block;padding:10px 18px;background:#3b9eff;color:#fff;border-radius:8px;text-decoration:none;font-weight:600" href="' + RETRY_URL + '">Retry Starting Atlas</a></p>' +
    '</body></html>';
  if (win && !win.isDestroyed()) {
    await win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(html));
    showWorkspace();
  }
}

async function healthy() {
  try {
    return (await fetch(URL_BASE + 'api/health', { signal: AbortSignal.timeout(1500) })).ok;
  } catch {
    return false;
  }
}

async function getApiToken(force = false) {
  if (apiToken && !force) return apiToken;
  try {
    const r = await fetch(URL_BASE, { signal: AbortSignal.timeout(4000) });
    const m = /var t=("[^"]+");localStorage/.exec(await r.text());
    apiToken = m ? JSON.parse(m[1]) : '';
  } catch {
    apiToken = '';
  }
  return apiToken;
}

async function callBackendPost(apiPath, body = {}) {
  for (let attempt = 0; attempt < 2; attempt++) {
    const tok = await getApiToken(attempt > 0);
    const r = await fetch(URL_BASE.replace(/\/$/, '') + apiPath, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Atlas-Token': tok },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(8000)
    });
    if (r.status === 401 && attempt === 0) continue;
    return await r.json().catch(() => ({}));
  }
  return {};
}

async function syncConnectedAppSessions() {
  try {
    const sessionsToScan = [
      ['Atlas Auth Session', session.defaultSession],
      ['Atlas Browser', session.fromPartition('persist:bot-atlas')]
    ];
    const detected = {};
    const rules = [
      { id: 'github', host: 'github.com', cookies: ['user_session', '__Host-user_session_same_site'], userCookie: 'dotcom_user', loggedInCookie: ['logged_in', 'yes'] },
      { id: 'gmail', host: 'google.com', cookies: ['SID', 'SAPISID', '__Secure-1PSID'] },
      { id: 'docs', host: 'google.com', cookies: ['SID', 'SAPISID', '__Secure-1PSID'] },
      { id: 'calendar', host: 'google.com', cookies: ['SID', 'SAPISID', '__Secure-1PSID'] },
      { id: 'drive', host: 'google.com', cookies: ['SID', 'SAPISID', '__Secure-1PSID'] },
      { id: 'slides', host: 'google.com', cookies: ['SID', 'SAPISID', '__Secure-1PSID'] },
      { id: 'linkedin', host: 'linkedin.com', cookies: ['li_at'] },
      { id: 'x', host: 'x.com', cookies: ['auth_token'] },
      { id: 'instagram', host: 'instagram.com', cookies: ['sessionid'] },
      { id: 'notion', host: 'notion.so', cookies: ['token_v2'] },
      { id: 'slack', host: 'slack.com', cookies: ['d'] },
      { id: 'trello', host: 'trello.com', cookies: ['token', 'loggedIn', 'cloud.session.token'] },
      { id: 'figma', host: 'figma.com', cookies: ['__Host-figma.authn', 'figma.session'] },
      { id: 'canva', host: 'canva.com', cookies: ['CAU', 'CAS'] },
      { id: 'telegram', host: 'telegram.org', cookies: ['stel_ssid', 'stel_token'] }
    ];
    for (const [profLabel, ses] of sessionsToScan) {
      if (!ses || !ses.cookies) continue;
      const allCookies = await ses.cookies.get({}).catch(() => []);
      if (!allCookies.length) continue;
      for (const r of rules) {
        if (detected[r.id]) continue;
        const domCookies = allCookies.filter(c => {
          const d = String(c.domain || '').replace(/^\./, '').toLowerCase();
          return d === r.host || d.endsWith('.' + r.host);
        });
        if (!domCookies.length) continue;
        const hasAuth = domCookies.some(c => r.cookies.includes(c.name) && String(c.value || '').length > 4)
          || (r.loggedInCookie && domCookies.some(c => c.name === r.loggedInCookie[0] && c.value === r.loggedInCookie[1]));
        if (hasAuth) {
          const uCook = r.userCookie ? domCookies.find(c => c.name === r.userCookie && c.value) : null;
          detected[r.id] = {
            connected: true,
            account: uCook ? ('@' + uCook.value) : (r.id.charAt(0).toUpperCase() + r.id.slice(1) + ' Session'),
            profile: profLabel
          };
        }
      }
    }
    if (Object.keys(detected).length > 0) {
      await callBackendPost('/api/oauth/session-sync', { sessions: detected });
    }
    return detected;
  } catch {
    return {};
  }
}

async function restartBackend() {
  try {
    const child = spawn(PYTHON, [SERVER], { cwd: path.dirname(SERVER), detached: true, stdio: 'ignore', windowsHide: true });
    child.unref();
    await new Promise(r => setTimeout(r, 1500));
    if (win && !win.isDestroyed()) await startWorkspace();
  } catch {}
}

function isStartupEnabled() {
  try {
    const startupLnk = path.join(app.getPath('appData'), 'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Startup', 'Atlas.lnk');
    return fs.existsSync(startupLnk);
  } catch {
    return false;
  }
}

function setStartupEnabled(enable) {
  if (!fs.existsSync(LAUNCHER)) return;
  const child = spawn(PYTHON, [LAUNCHER, '--root', ATLAS_ROOT, '--startup-setting', enable ? 'enable' : 'disable'], {
    cwd: ATLAS_ROOT,
    windowsHide: true,
    stdio: 'ignore'
  });
  child.on('exit', () => refreshTrayMenu());
}

function isIslandEnabled() {
  try {
    const cfgPath = path.join(ATLAS_ROOT, 'atlas-core', 'data', 'island-config.json');
    if (!fs.existsSync(cfgPath)) return true;
    const data = JSON.parse(fs.readFileSync(cfgPath, 'utf8'));
    return data.enabled !== false;
  } catch {
    return true;
  }
}

function refreshTrayMenu() {
  if (!tray || tray.isDestroyed()) return;
  const startupOn = isStartupEnabled();
  const islandOn = isIslandEnabled();
  const menu = Menu.buildFromTemplate([
    { label: 'Open Atlas (Ctrl+Shift+Space)', click: () => showWorkspace() },
    { label: 'PC Operator & Live Screen', click: () => { void navigateToView('screen'); } },
    { label: 'Atlas Image Studio', click: () => { void navigateToView('studio'); } },
    { type: 'separator' },
    { label: 'Wake Voice Microphone (60s)', click: () => { void callBackendPost('/api/voice/wake', { seconds: 60 }); } },
    {
      label: 'Show Top Island Bar',
      type: 'checkbox',
      checked: islandOn,
      click: item => {
        void callBackendPost('/api/bar', { enabled: !!item.checked }).then(() => refreshTrayMenu());
      }
    },
    { label: 'Emergency Stop PC Operator', click: () => { void callBackendPost('/api/computer-use/stop', {}); } },
    { type: 'separator' },
    {
      label: 'Launch at Windows Sign-In',
      type: 'checkbox',
      checked: startupOn,
      click: item => setStartupEnabled(!!item.checked)
    },
    { label: 'Settings', click: () => { void navigateToView('settings'); } },
    { label: 'Open Logs Folder', click: () => { void shell.openPath(path.join(ATLAS_ROOT, 'logs')); } },
    { label: 'Restart Atlas Backend', click: () => { void restartBackend(); } },
    { type: 'separator' },
    { label: 'Quit Atlas', click: () => { quitting = true; app.quit(); } }
  ]);
  tray.setContextMenu(menu);
}

function createTray() {
  if (tray) return;
  try {
    const trayImg = nativeImage.createFromPath(ICON_PATH);
    tray = new Tray(trayImg.isEmpty() ? ICON_PATH : trayImg.resize({ width: 16, height: 16, quality: 'best' }));
    tray.setToolTip('Atlas AI — Personal Desktop OS & PC Operator');
    tray.on('click', () => showWorkspace());
    tray.on('double-click', () => showWorkspace());
    refreshTrayMenu();
  } catch (err) {
    process.stderr.write('tray: ' + err + '\n');
  }
}

function buildAppMenu() {
  return Menu.buildFromTemplate([
    {
      label: 'Atlas',
      submenu: [
        { label: 'Open Chat Workspace', accelerator: 'CmdOrCtrl+1', click: () => { void navigateToView('bots'); } },
        { label: 'PC Operator & Live Screen', accelerator: 'CmdOrCtrl+2', click: () => { void navigateToView('screen'); } },
        { label: 'Atlas Image Studio', accelerator: 'CmdOrCtrl+3', click: () => { void navigateToView('studio'); } },
        { label: 'Voice & Wake Settings', accelerator: 'CmdOrCtrl+4', click: () => { void navigateToView('voice'); } },
        { label: 'General Settings', accelerator: 'CmdOrCtrl+,', click: () => { void navigateToView('settings'); } },
        { type: 'separator' },
        { label: 'Wake Microphone (60s)', click: () => { void callBackendPost('/api/voice/wake', { seconds: 60 }); } },
        { label: 'Hide to System Tray', accelerator: 'CmdOrCtrl+W', click: () => { if (win && !win.isDestroyed()) win.hide(); } },
        { type: 'separator' },
        { label: 'Quit Atlas', accelerator: 'CmdOrCtrl+Q', click: () => { quitting = true; app.quit(); } }
      ]
    },
    {
      label: 'Edit',
      submenu: [
        { role: 'undo' }, { role: 'redo' }, { type: 'separator' },
        { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' }
      ]
    },
    {
      label: 'View',
      submenu: [
        { role: 'reload' }, { role: 'forceReload' }, { type: 'separator' },
        { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' },
        { role: 'togglefullscreen' }, { role: 'toggleDevTools' }
      ]
    }
  ]);
}

async function startWorkspace() {
  if (starting || quitting) return;
  starting = true;
  try {
    let ready = await healthy();
    if (!ready) {
      let launchError;
      const child = spawn(PYTHON, [SERVER], { cwd: path.dirname(SERVER), detached: true, stdio: 'ignore', windowsHide: true });
      child.on('error', error => { launchError = error; });
      child.unref();
      for (let i = 0; i < 50; i++) {
        await new Promise(resolve => setTimeout(resolve, 300));
        if (launchError) throw Error('The local backend could not be launched: ' + launchError.message);
        if (await healthy()) { ready = true; break; }
      }
    }
    if (!ready) throw Error('The local backend did not become ready at 127.0.0.1:9120.');
    await win.loadURL(workspaceURL());
    failed = false;
    if (!process.argv.includes('--atlas-hidden')) {
      showWorkspace();
    }
    while (pendingView && !quitting) {
      const requested = pendingView;
      pendingView = '';
      await navigateToView(requested);
    }
    refreshTrayMenu();
  } catch (error) {
    await showFailure(error.message || error);
  } finally {
    starting = false;
  }
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('before-quit', () => {
    quitting = true;
    try { globalShortcut.unregisterAll(); } catch {}
  });
  app.on('second-instance', (_event, argv) => {
    const requested = launchView(argv || []);
    if (requested) {
      view = requested;
      pendingView = starting ? requested : '';
    }
    if (!(argv || []).includes('--atlas-hidden')) showWorkspace();
    if (win && !starting) {
      if (failed) void startWorkspace();
      else if (requested) void navigateToView(requested);
    }
  });
  app.on('activate', showWorkspace);
  app.on('window-all-closed', () => {});

  app.whenReady().then(async () => {
    setupJumpList();
    Menu.setApplicationMenu(buildAppMenu());
    createTray();

    try {
      globalShortcut.register('CommandOrControl+Shift+Space', () => toggleWorkspace());
    } catch {}

    session.defaultSession.webRequest.onBeforeRequest((details, callback) => {
      const u = details.url;
      callback({
        cancel: !(
          allowedURL(u) ||
          u.startsWith('data:') ||
          u.startsWith('blob:') ||
          u === 'about:blank' ||
          u.startsWith('https://') ||
          u.startsWith('wss://')
        )
      });
    });

    session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
      if (details.resourceType === 'subFrame' && details.responseHeaders) {
        const headers = { ...details.responseHeaders };
        for (const k of Object.keys(headers)) {
          const lk = k.toLowerCase();
          if (lk === 'x-frame-options') delete headers[k];
          else if (lk === 'content-security-policy' && Array.isArray(headers[k])) {
            headers[k] = headers[k].map(v => String(v).replace(/frame-ancestors[^;]*;?/gi, ''));
          }
        }
        callback({ cancel: false, responseHeaders: headers });
        return;
      }
      callback({ cancel: false });
    });

    const SAFE_PERMISSIONS = new Set(['clipboard-read', 'clipboard-sanitized-write', 'media', 'notifications', 'fullscreen']);
    session.defaultSession.setPermissionRequestHandler((wc, permission, callback) => {
      const originUrl = (wc && wc.getURL && wc.getURL()) || '';
      if (allowedURL(originUrl) && SAFE_PERMISSIONS.has(permission)) {
        callback(true);
        return;
      }
      callback(false);
    });

    app.on('web-contents-created', (_event, contents) => {
      const watchNav = async () => {
        try {
          const url = (contents.getURL && contents.getURL()) || '';
          if (!url.startsWith('https://')) return;
          const det = await syncConnectedAppSessions();
          if (win && contents !== win.webContents && (!contents.getType || contents.getType() !== 'webview')) {
            const u = new URL(url);
            const h = u.hostname.toLowerCase();
            const isLoginPath = /\/(login|signin|session|two-factor|oauth|authorize|ServiceLogin|AccountChooser|accounts\/login|i\/flow\/login)\b/i.test(u.pathname);
            if (!isLoginPath) {
              if ((h === 'github.com' && det.github) || (h.endsWith('linkedin.com') && det.linkedin) || (h === 'x.com' && det.x) || (h.endsWith('notion.so') && det.notion)) {
                const bw = BrowserWindow.fromWebContents(contents);
                if (bw && bw !== win && !bw.isDestroyed() && bw.getTitle().includes('Sign in')) {
                  setTimeout(() => { if (!bw.isDestroyed()) bw.close(); }, 600);
                }
              }
            }
          }
        } catch {}
      };
      contents.on('did-navigate', () => { void watchNav(); });
      contents.on('did-finish-load', () => { void watchNav(); });
      if (contents.getType && contents.getType() === 'webview') {
        contents.setWindowOpenHandler(({ url }) => {
          if (/^https?:\/\//i.test(url)) {
            void contents.loadURL(url).catch(() => {});
          }
          return { action: 'deny' };
        });
        contents.on('will-navigate', (event, url) => {
          if (!/^https?:\/\//i.test(url) && url !== 'about:blank') {
            event.preventDefault();
          }
        });
        return;
      }
      contents.setWindowOpenHandler(({ url }) => {
        if (allowedURL(url) && url.startsWith('http://127.0.0.1:9120')) {
          void win.loadURL(url).catch(error => showFailure(error.message));
          return { action: 'deny' };
        }
        const pop = popupOptions(url);
        if (pop.action === 'deny' && url.startsWith('https://')) {
          void shell.openExternal(url);
        }
        return pop;
      });
      contents.on('will-navigate', (event, url) => {
        if (win && contents === win.webContents) {
          if (failed && url === RETRY_URL) {
            event.preventDefault();
            void startWorkspace();
          } else if (!allowedURL(url)) {
            event.preventDefault();
            if (url.startsWith('https://')) void shell.openExternal(url);
          }
        } else if (!allowedURL(url) && !allowedConnectedURL(url) && url !== 'about:blank') {
          event.preventDefault();
          if (url.startsWith('https://')) void shell.openExternal(url);
        }
      });
    });

    const appIcon = nativeImage.createFromPath(ICON_PATH);
    win = new BrowserWindow({
      ...windowOptions,
      icon: appIcon.isEmpty() ? ICON_PATH : appIcon,
      webPreferences: {
        ...windowOptions.webPreferences,
        webviewTag: true
      }
    });
    // Lock down every per-bot <webview> guest session (isolated cookies + strict sandbox).
    win.webContents.on('will-attach-webview', (event, webPreferences, params) => {
      delete webPreferences.preload;
      delete webPreferences.preloadURL;
      webPreferences.nodeIntegration = false;
      webPreferences.contextIsolation = true;
      webPreferences.sandbox = true;
      webPreferences.webSecurity = true;
      if (!/^persist:(?:bot|app)-[a-z0-9-]{1,50}$/.test(String(params.partition || ''))) {
        params.partition = 'persist:bot-atlas';
      }
      if (params.src && !/^https?:\/\//i.test(params.src) && params.src !== 'about:blank') {
        event.preventDefault();
      }
    });
    win.webContents.on('console-message', (_ev, level, message, line, sourceId) => {
      if (level >= 2) {
        try {
          fs.appendFileSync(path.join(ATLAS_ROOT, 'logs', 'renderer-console.log'),
            `[${new Date().toISOString()}] L${level} ${sourceId}:${line} ${message}\n`);
        } catch {}
      }
    });
    if (!appIcon.isEmpty()) {
      try { win.setIcon(appIcon); } catch {}
    }
    win.once('ready-to-show', () => {
      if (!process.argv.includes('--atlas-hidden')) showWorkspace();
    });
    win.on('close', event => {
      if (!quitting) {
        event.preventDefault();
        win.hide();
      }
    });

    // Preserve the top Coucou/Island bar untouched
    try {
      require('./island.cjs').start();
    } catch (error) {
      process.stderr.write('island: ' + error + '\n');
    }

    await session.defaultSession.clearCache().catch(() => {});
    await startWorkspace();
  }).catch(error => {
    process.stderr.write(String(error));
    app.exit(1);
  });
}
