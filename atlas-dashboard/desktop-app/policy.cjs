'use strict';
const path = require('node:path');
const ICON_PATH = path.join(__dirname, 'atlas.ico');
const ORIGINS = new Set([
  'http://127.0.0.1:9120',
  'http://localhost:9120',
  'http://127.0.0.1:4173',
  'http://127.0.0.1:9119',
  'ws://127.0.0.1:9119'
]);
const CONNECTED_HOSTS = [
  'google.com', 'gmail.com', 'googleapis.com', 'gstatic.com', 'googleusercontent.com', 'youtube.com',
  'trello.com', 'atlassian.com', 'atl-paas.net',
  'slack.com', 'slack-edge.com',
  'canva.com', 'canva.cn',
  'figma.com',
  'notion.so', 'notion.site',
  'linkedin.com', 'licdn.com',
  'whatsapp.com',
  'discord.com', 'discordapp.com',
  'telegram.org',
  'instagram.com', 'facebook.com',
  'x.com', 'twitter.com',
  'openai.com', 'chatgpt.com', 'auth0.com',
  'x.ai', 'grok.com',
  'github.com', 'githubusercontent.com',
  'microsoftonline.com', 'live.com', 'microsoft.com', 'apple.com'
];

function allowedURL(value) {
  try { return ORIGINS.has(new URL(value).origin); } catch { return false; }
}

function allowedConnectedURL(value) {
  try {
    const u = new URL(value);
    const h = u.hostname.toLowerCase();
    return u.protocol === 'https:' && CONNECTED_HOSTS.some(d => h === d || h.endsWith('.' + d));
  } catch {
    return false;
  }
}

const windowOptions = {
  title: 'Atlas',
  icon: ICON_PATH,
  width: 1440,
  height: 940,
  minWidth: 860,
  minHeight: 620,
  backgroundColor: '#13151a',
  show: false,
  autoHideMenuBar: true,
  webPreferences: {
    nodeIntegration: false,
    contextIsolation: true,
    sandbox: true,
    webSecurity: true,
    backgroundThrottling: false
  }
};

function popupOptions(url) {
  if (allowedURL(url) && url.startsWith('http:')) {
    return { action: 'allow', overrideBrowserWindowOptions: { ...windowOptions, width: 1220, height: 840, title: 'Atlas — Studio', show: true } };
  }
  if (allowedConnectedURL(url)) {
    const isAuth = /\/(login|signin|oauth|authorize|ServiceLogin|AccountChooser|accounts\/login|i\/flow\/login)\b/i.test(url);
    return {
      action: 'allow',
      overrideBrowserWindowOptions: {
        ...windowOptions,
        width: isAuth ? 560 : 1160,
        height: isAuth ? 740 : 800,
        title: isAuth ? 'Atlas — Sign in' : 'Atlas — Connected App',
        autoHideMenuBar: true,
        show: true
      }
    };
  }
  return { action: 'deny' };
}

const ALLOWED_VIEWS = new Set(['settings', 'bots', 'screen', 'voice', 'overview', 'studio']);
function launchView(argv) {
  for (const arg of (argv || [])) {
    if (typeof arg === 'string' && arg.startsWith('--atlas-view=')) {
      const v = arg.slice('--atlas-view='.length).trim().toLowerCase();
      if (ALLOWED_VIEWS.has(v)) return v;
    }
    if (typeof arg === 'string' && arg.startsWith('atlas://')) {
      try {
        const u = new URL(arg);
        const v = (u.hostname || u.pathname.replace(/^\/+/, '')).toLowerCase();
        if (ALLOWED_VIEWS.has(v)) return v;
      } catch {}
    }
  }
  return '';
}

module.exports = { allowedURL, allowedConnectedURL, windowOptions, popupOptions, launchView };
