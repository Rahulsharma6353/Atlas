/**
 * Clean Per-Bot Live Browser (Chrome / Arc / Nod Minimalist Viewport).
 * - Isolated Chromium <webview> (Electron) or live interactive Chromium viewport (Playwright fallback)
 * - Clean single-row browser tabs + slim Chrome-style omnibox
 * - Zero code-editor / step-log clutter in the browser face
 * - Optional "Take control" handoff bar + 1-click DPAPI Vault autofill
 */

const ALIASES = {
  google: 'https://www.google.com',
  youtube: 'https://www.youtube.com',
  yt: 'https://www.youtube.com',
  github: 'https://github.com',
  gmail: 'https://mail.google.com',
  calendar: 'https://calendar.google.com',
  drive: 'https://drive.google.com',
  notion: 'https://www.notion.so',
  slack: 'https://app.slack.com/client',
  figma: 'https://www.figma.com',
  canva: 'https://www.canva.com',
  linkedin: 'https://www.linkedin.com',
  whatsapp: 'https://web.whatsapp.com',
  discord: 'https://discord.com/app',
  x: 'https://x.com',
  twitter: 'https://x.com',
  wikipedia: 'https://en.wikipedia.org'
};

function isElectronWebviewSupported() {
  try {
    return typeof navigator === 'object' && /Electron\//i.test(navigator.userAgent || '');
  } catch (_) {
    return false;
  }
}

export function normalizeBrowserUrl(raw) {
  const s = String(raw || '').trim();
  if (!s) return 'https://www.google.com';
  const low = s.toLowerCase();
  if (ALIASES[low]) return ALIASES[low];
  if (/^https?:\/\//i.test(s)) return s;
  if (!s.includes(' ') && s.includes('.') && !s.startsWith('.')) return 'https://' + s;
  return 'https://www.google.com/search?q=' + encodeURIComponent(s);
}

function hostOf(url) {
  try {
    return new URL(url).hostname.replace(/^www\./i, '') || url;
  } catch (_) {
    return String(url || '').replace(/^https?:\/\//i, '').split('/')[0] || 'New Tab';
  }
}

function siteKey(url) {
  let h = hostOf(url).toLowerCase().replace(/^(?:m|mobile|music)\./, '');
  if (!h || h === 'new tab') return '';
  const googleSub = {
    'mail.google.com': 'gmail',
    'drive.google.com': 'drive',
    'docs.google.com': 'docs',
    'calendar.google.com': 'calendar',
    'maps.google.com': 'maps'
  };
  if (googleSub[h]) return googleSub[h];
  if (h === 'youtube.com' || h === 'youtu.be') return 'youtube';
  if (h === 'github.com') return 'github';
  if (h.endsWith('wikipedia.org')) return 'wikipedia';
  if (h.endsWith('reddit.com')) return 'reddit';
  if (h.endsWith('linkedin.com')) return 'linkedin';
  if (h === 'x.com' || h === 'twitter.com') return 'x';
  if (h.startsWith('amazon.') || h.includes('.amazon.')) return 'amazon';
  if (h.endsWith('notion.so') || h.endsWith('notion.site')) return 'notion';
  if (h.endsWith('canva.com')) return 'canva';
  if (h.endsWith('figma.com')) return 'figma';
  if (h.endsWith('slack.com')) return 'slack';
  if (h.endsWith('discord.com')) return 'discord';
  if (h.endsWith('whatsapp.com')) return 'whatsapp';
  if (h.endsWith('telegram.org')) return 'telegram';
  if (h.endsWith('trello.com')) return 'trello';
  if (h.endsWith('instagram.com')) return 'instagram';
  if (h.startsWith('google.') || h.endsWith('.google.com') || h === 'google.com') return 'google';
  const parts = h.split('.');
  return parts.length >= 2 ? parts.slice(-2).join('.') : h;
}

function faviconUrl(url) {
  const h = hostOf(url);
  if (!h || h === 'New Tab') return '';
  return 'https://www.google.com/s2/favicons?sz=32&domain=' + encodeURIComponent(h);
}

function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') n.className = v;
    else if (k === 'text') n.textContent = String(v);
    else if (k === 'hidden') n.hidden = Boolean(v);
    else n.setAttribute(k, v === true ? '' : String(v));
  }
  for (const c of kids.flat()) {
    if (c == null || c === false) continue;
    n.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
  }
  return n;
}

export function createBotComputer({ dock, api, post, toast, onAskChat, getCurrentBot }) {
  const hasWebview = isElectronWebviewSupported();
  const state = {
    open: false,
    wide: false,
    lightbox: false,
    botId: 'atlas',
    botName: 'Atlas',
    bots: {}
  };

  // --- Row 1: Unified Chrome/Arc Tab Strip + Window Controls ---
  const tabStrip = el('div', { class: 'bc-tabs', role: 'tablist', 'aria-label': 'Browser tabs' });
  const botBadge = el('span', { class: 'bc-agent-tag', title: 'Isolated browser session', text: 'Atlas' });
  const takeOverBtn = el('button', {
    class: 'bc-takebtn',
    type: 'button',
    title: 'Pause agent automation and take manual control',
    text: 'Take control'
  });
  const wideBtn = el('button', { class: 'bc-iconbtn', type: 'button', title: 'Expand / Split width', 'aria-label': 'Expand browser width', text: '⤢' });
  const closeBtn = el('button', { class: 'bc-iconbtn close', type: 'button', title: 'Close browser panel', 'aria-label': 'Close browser', text: '×' });

  const topBar = el('div', { class: 'bc-top' },
    tabStrip,
    el('div', { class: 'bc-winacts' }, botBadge, takeOverBtn, wideBtn, closeBtn)
  );

  // --- Row 2: Clean Minimal Omnibox ---
  const backBtn = el('button', { class: 'bc-navbtn', type: 'button', title: 'Back', 'aria-label': 'Back', text: '←' });
  const fwdBtn = el('button', { class: 'bc-navbtn', type: 'button', title: 'Forward', 'aria-label': 'Forward', text: '→' });
  const reloadBtn = el('button', { class: 'bc-navbtn', type: 'button', title: 'Reload page', 'aria-label': 'Reload', text: '↻' });
  const lockIco = el('span', { class: 'bc-lock', title: 'HTTPS connection', text: '🔒' });
  const urlInput = el('input', {
    class: 'bc-url',
    type: 'text',
    spellcheck: 'false',
    autocomplete: 'off',
    placeholder: 'Search Google or type a URL',
    'aria-label': 'Address and search bar'
  });
  const urlWrap = el('div', { class: 'bc-urlwrap' }, lockIco, urlInput);

  const fillBtn = el('button', {
    class: 'bc-navbtn',
    type: 'button',
    title: 'Autofill login from DPAPI Password Vault',
    'aria-label': 'Autofill password',
    text: '🔑'
  });
  const extBtn = el('button', {
    class: 'bc-navbtn',
    type: 'button',
    title: 'Open current page in external Chrome',
    'aria-label': 'Open in Chrome',
    text: '↗'
  });

  // Compact overflow menu for secondary tools (no toolbar clutter)
  const menuSaveBtn = el('button', { class: 'bc-menu-item', type: 'button', text: 'Save page to Memory' });
  const menuAskBtn = el('button', { class: 'bc-menu-item', type: 'button', text: 'Ask Agent about this page' });
  const menuZoomBtn = el('button', { class: 'bc-menu-item', type: 'button', text: 'Enlarge viewport' });
  const menuStopBtn = el('button', { class: 'bc-menu-item danger', type: 'button', text: 'Stop active browser task' });
  const moreMenu = el('details', { class: 'bc-more' },
    el('summary', { class: 'bc-navbtn', title: 'Browser options', 'aria-label': 'More browser options', text: '⋯' }),
    el('div', { class: 'bc-more-pop' }, menuAskBtn, menuSaveBtn, menuZoomBtn, menuStopBtn)
  );

  const urlForm = el('form', { class: 'bc-bar' }, backBtn, fwdBtn, reloadBtn, urlWrap, fillBtn, extBtn, moreMenu);
  const loadProgress = el('div', { class: 'bc-progress', hidden: true });

  // --- Row 3: 100% Full-Bleed Live Webpage Viewport ---
  const stage = el('div', { class: 'bc-stage' });
  const pwCanvasWrap = el('div', { class: 'bc-pw', tabindex: '0', hidden: true, 'aria-label': 'Live browser viewport' });
  const pwEmpty = el('div', { class: 'bc-pw-empty' },
    el('span', { class: 'bc-spinner', 'aria-hidden': 'true' }),
    el('span', { class: 'bc-pw-empty-txt', text: 'Connecting live browser…' })
  );
  const pwImg = el('img', { class: 'bc-pw-img', alt: 'Live webpage', draggable: 'false', hidden: true });
  pwCanvasWrap.append(pwEmpty, pwImg);
  stage.append(pwCanvasWrap);

  // --- Conditional Vault Save Sheet & Handoff Bar (shown ONLY during manual handoff) ---
  const vUserIn = el('input', { class: 'in', type: 'text', placeholder: 'Username or email', style: 'height:32px;font-size:12.5px' });
  const vPassIn = el('input', { class: 'in', type: 'password', autocomplete: 'new-password', placeholder: 'Password', style: 'height:32px;font-size:12.5px' });
  const vSaveConfirm = el('button', { class: 'btn sm primary', type: 'button', text: 'Save encrypted' });
  const vSaveCancel = el('button', { class: 'btn sm', type: 'button', text: 'Cancel' });
  const vaultSheet = el('div', { class: 'bc-vault-sheet', hidden: true },
    el('span', { class: 'small muted', text: 'Save login to Vault:' }),
    vUserIn, vPassIn, vSaveConfirm, vSaveCancel
  );

  const handoffMsg = el('span', { class: 'bc-handoff-msg', text: 'You have control — agent actions paused.' });
  const saveVaultBtn = el('button', { class: 'bc-vaultbtn', type: 'button', text: 'Save login to Vault' });
  const returnCtrlBtn = el('button', { class: 'bc-returnbtn', type: 'button', text: 'Return to Agent' });
  const handoffBar = el('div', { class: 'bc-handoff', hidden: true },
    handoffMsg,
    el('div', { class: 'bc-handoff-r' }, saveVaultBtn, returnCtrlBtn)
  );

  // --- Fullscreen Lightbox Preview ---
  const lbImg = el('img', { class: 'bc-lb-img', alt: 'Enlarged browser screen' });
  const lbCap = el('span', { class: 'small muted', text: '' });
  const lbClose = el('button', { class: 'btn sm', type: 'button', text: 'Close (Esc)' });
  const lightboxEl = el('div', { class: 'bc-lightbox', hidden: true },
    el('div', { class: 'bc-lb-card' },
      el('div', { class: 'bc-lb-head' }, el('b', { text: 'Live Browser' }), lbCap, lbClose),
      lbImg
    )
  );
  document.body.appendChild(lightboxEl);

  const browserPane = el('div', { class: 'bc-pane' }, urlForm, loadProgress, stage, vaultSheet, handoffBar);
  dock.replaceChildren(topBar, browserPane);

  function ensureBot(botId) {
    const id = String(botId || 'atlas').toLowerCase();
    if (!state.bots[id]) {
      state.bots[id] = {
        id,
        partition: 'persist:bot-' + id,
        tabs: [{ id: 'tab-1', url: 'https://www.google.com', title: 'Google' }],
        activeTabId: 'tab-1',
        url: 'https://www.google.com',
        title: 'Google',
        pageText: '',
        webviews: new Map(),
        loadedServer: false,
        handoffPaused: false,
        loading: false,
        lastShotAt: 0,
        pwShot: ''
      };
    }
    return state.bots[id];
  }

  function currentRec() {
    return ensureBot(state.botId);
  }

  function updateSecurityChrome(rec = currentRec()) {
    const url = rec.url || 'https://www.google.com';
    const isHttps = /^https:\/\//i.test(url);
    lockIco.textContent = isHttps ? '🔒' : 'ⓘ';
    lockIco.title = isHttps ? 'Secure HTTPS connection (' + hostOf(url) + ')' : 'Connection info';
    lockIco.classList.toggle('warn', !isHttps);
    botBadge.textContent = state.botName;
    loadProgress.hidden = !rec.loading;
    dock.classList.toggle('handoff-on', !!rec.handoffPaused);
    handoffBar.hidden = !rec.handoffPaused;
    if (!rec.handoffPaused) vaultSheet.hidden = true;
    takeOverBtn.textContent = rec.handoffPaused ? 'You have control' : 'Take control';
    takeOverBtn.classList.toggle('on', !!rec.handoffPaused);
    lbCap.textContent = hostOf(url);
  }

  function activeWebview(rec = currentRec()) {
    if (!hasWebview) return null;
    const tid = rec.activeTabId || (rec.tabs[0] && rec.tabs[0].id) || 'tab-1';
    return rec.webviews.get(tid) || null;
  }

  function createOrGetWebview(rec, tab) {
    if (!hasWebview) return null;
    let wv = rec.webviews.get(tab.id);
    if (wv) return wv;
    wv = document.createElement('webview');
    wv.className = 'bc-wv';
    wv.setAttribute('partition', rec.partition);
    wv.setAttribute('allowpopups', '');
    wv.setAttribute('src', tab.url || 'https://www.google.com');
    wv.dataset.botId = rec.id;
    wv.dataset.tabId = tab.id;

    const pushStateFromWv = async (withText = false) => {
      try {
        const curUrl = typeof wv.getURL === 'function' ? wv.getURL() : (wv.getAttribute('src') || tab.url);
        const curTitle = typeof wv.getTitle === 'function' ? wv.getTitle() : (tab.title || hostOf(curUrl));
        if (curUrl) tab.url = curUrl;
        if (curTitle) tab.title = curTitle;
        if (rec.activeTabId === tab.id) {
          rec.url = tab.url;
          rec.title = tab.title;
          rec.lastShotAt = Date.now();
          if (rec.id === state.botId && document.activeElement !== urlInput) urlInput.value = tab.url;
          updateSecurityChrome(rec);
        }
        renderTabs();
        let pageText;
        if (withText && typeof wv.executeJavaScript === 'function') {
          try {
            pageText = await wv.executeJavaScript('((document.body && document.body.innerText) || "").slice(0, 12000)');
            if (typeof pageText === 'string') rec.pageText = pageText;
          } catch (_) {}
        }
        await post('/api/bot-computer/' + encodeURIComponent(rec.id) + '/sync', {
          is_open: state.open,
          is_webview: true,
          tabs: rec.tabs,
          active_tab_id: rec.activeTabId,
          url: rec.url,
          title: rec.title,
          ...(typeof pageText === 'string' ? { page_text: pageText } : {})
        }, 8000).catch(() => {});
      } catch (_) {}
    };

    wv.addEventListener('did-start-loading', () => {
      if (rec.activeTabId === tab.id) { rec.loading = true; updateSecurityChrome(rec); }
    });
    wv.addEventListener('did-navigate', () => pushStateFromWv(false));
    wv.addEventListener('did-navigate-in-page', () => pushStateFromWv(false));
    wv.addEventListener('page-title-updated', ev => {
      if (ev && ev.title) tab.title = ev.title;
      if (rec.activeTabId === tab.id) rec.title = tab.title;
      renderTabs();
    });
    wv.addEventListener('did-stop-loading', () => {
      rec.loading = false;
      pushStateFromWv(true);
    });
    wv.addEventListener('new-window', ev => {
      if (ev && ev.url && /^https?:\/\//i.test(ev.url)) openNewTab(rec, ev.url);
    });

    rec.webviews.set(tab.id, wv);
    stage.appendChild(wv);
    return wv;
  }

  function showOnlyActiveWebview() {
    const rec = currentRec();
    if (!hasWebview) {
      pwCanvasWrap.hidden = false;
      pwEmpty.hidden = !!rec.pwShot;
      pwImg.hidden = !rec.pwShot;
      return;
    }
    pwCanvasWrap.hidden = true;
    const activeTab = rec.tabs.find(t => t.id === rec.activeTabId) || rec.tabs[0];
    if (activeTab) createOrGetWebview(rec, activeTab);
    for (const r of Object.values(state.bots)) {
      for (const [tid, wv] of r.webviews.entries()) {
        const visible = state.open && r.id === rec.id && activeTab && tid === activeTab.id;
        wv.classList.toggle('active', !!visible);
      }
    }
  }

  function renderTabs() {
    const rec = currentRec();
    const nodes = rec.tabs.map(t => {
      const isAct = t.id === rec.activeTabId;
      const favSrc = faviconUrl(t.url);
      const fav = favSrc ? el('img', { class: 'bc-tab-fav', src: favSrc, alt: '', width: '14', height: '14' }) : null;
      if (fav) fav.addEventListener('error', () => { fav.hidden = true; });
      const closeX = rec.tabs.length > 1 ? el('span', { class: 'bc-tab-x', title: 'Close tab', text: '×' }) : null;
      const btn = el('button', { class: 'bc-tab' + (isAct ? ' on' : ''), type: 'button', role: 'tab', 'aria-selected': String(isAct), title: t.url || '' },
        fav,
        el('span', { class: 'bc-tab-t', text: (t.title || hostOf(t.url) || 'New Tab').slice(0, 28) }),
        closeX
      );
      btn.addEventListener('click', ev => {
        if (closeX && ev.target === closeX) {
          closeTab(rec, t.id);
          return;
        }
        rec.activeTabId = t.id;
        rec.url = t.url;
        rec.title = t.title;
        urlInput.value = t.url || '';
        updateSecurityChrome(rec);
        renderTabs();
        showOnlyActiveWebview();
        if (!hasWebview && t.url) runPlaywrightAction(rec, { action: 'navigate', url: t.url });
      });
      return btn;
    });
    const addBtn = el('button', { class: 'bc-tab-add', type: 'button', title: 'New tab', 'aria-label': 'New tab', text: '+' });
    addBtn.addEventListener('click', () => openNewTab(rec, 'https://www.google.com'));
    tabStrip.replaceChildren(...nodes, addBtn);
  }

  function openNewTab(rec, url) {
    const norm = normalizeBrowserUrl(url);
    const id = 'tab-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 5);
    const tab = { id, url: norm, title: hostOf(norm) || 'New Tab' };
    rec.tabs.push(tab);
    if (rec.tabs.length > 10) rec.tabs.shift();
    rec.activeTabId = id;
    rec.url = norm;
    rec.title = tab.title;
    urlInput.value = norm;
    updateSecurityChrome(rec);
    if (hasWebview) createOrGetWebview(rec, tab);
    else runPlaywrightAction(rec, { action: 'navigate', url: norm, user_initiated: true });
    renderTabs();
    showOnlyActiveWebview();
  }

  function closeTab(rec, tabId) {
    if (rec.tabs.length <= 1) return;
    const idx = rec.tabs.findIndex(t => t.id === tabId);
    if (idx < 0) return;
    rec.tabs.splice(idx, 1);
    const wv = rec.webviews.get(tabId);
    if (wv) { wv.remove(); rec.webviews.delete(tabId); }
    if (rec.activeTabId === tabId) {
      const next = rec.tabs[Math.max(0, idx - 1)] || rec.tabs[0];
      rec.activeTabId = next.id;
      rec.url = next.url;
      rec.title = next.title;
      urlInput.value = next.url || '';
    }
    updateSecurityChrome(rec);
    renderTabs();
    showOnlyActiveWebview();
  }

  async function runPlaywrightAction(rec, payload) {
    try {
      rec.loading = true;
      updateSecurityChrome(rec);
      const r = await post('/api/bot-computer/' + encodeURIComponent(rec.id) + '/action', { ...payload, force_backend: !hasWebview, user_initiated: true }, 30000);
      rec.loading = false;
      if (r && r.url) {
        rec.url = r.url;
        rec.title = r.title || hostOf(r.url);
        const activeTab = rec.tabs.find(t => t.id === rec.activeTabId) || rec.tabs[0];
        if (activeTab) { activeTab.url = rec.url; activeTab.title = rec.title; }
        if (rec.id === state.botId && document.activeElement !== urlInput) urlInput.value = rec.url;
      }
      if (r && r.text_excerpt) rec.pageText = r.text_excerpt;
      if (r && r.screenshot) {
        rec.pwShot = r.screenshot;
        rec.lastShotAt = Date.now();
        if (rec.id === state.botId) {
          pwImg.src = r.screenshot;
          lbImg.src = r.screenshot;
          pwImg.hidden = false;
          pwEmpty.hidden = true;
        }
      }
      if (r && r.state) applyServerState(rec, r.state);
      updateSecurityChrome(rec);
      renderTabs();
    } catch (e) {
      rec.loading = false;
      updateSecurityChrome(rec);
      const txtEl = pwEmpty.querySelector('.bc-pw-empty-txt');
      if (txtEl) txtEl.textContent = 'Browser disconnected — press Reload (↻) to reconnect.';
      toast('Browser error: ' + e.message, true);
    }
  }

  function navigate(raw, opts = {}) {
    const rec = currentRec();
    const url = normalizeBrowserUrl(raw);
    const newTab = !!(opts && opts.newTab);
    if (newTab) {
      openNewTab(rec, url);
      return;
    }
    const targetSk = siteKey(url);
    const activeTab = rec.tabs.find(t => t.id === rec.activeTabId) || rec.tabs[0];
    let chosen = activeTab;
    if (targetSk && activeTab && siteKey(activeTab.url) !== targetSk) {
      const sameSite = rec.tabs.find(t => siteKey(t.url) === targetSk);
      if (sameSite) chosen = sameSite;
    }
    if (chosen) {
      rec.activeTabId = chosen.id;
      chosen.url = url;
    }
    urlInput.value = url;
    rec.url = url;
    updateSecurityChrome(rec);
    renderTabs();
    if (hasWebview && chosen) {
      const wv = createOrGetWebview(rec, chosen);
      try {
        if (typeof wv.loadURL === 'function') wv.loadURL(url);
        else wv.setAttribute('src', url);
      } catch (_) {
        wv.setAttribute('src', url);
      }
      showOnlyActiveWebview();
    } else {
      runPlaywrightAction(rec, { action: 'navigate', url, new_tab: false, tab_id: chosen ? chosen.id : undefined });
    }
  }

  async function setHandoffMode(paused) {
    const rec = currentRec();
    takeOverBtn.disabled = true;
    returnCtrlBtn.disabled = true;
    try {
      await post('/api/bot-computer/' + encodeURIComponent(rec.id) + '/handoff', {
        paused: !!paused,
        reason: hostOf(rec.url)
      }, 10000);
      rec.handoffPaused = !!paused;
      if (!paused) {
        const wv = activeWebview(rec);
        if (wv && typeof wv.executeJavaScript === 'function') {
          try {
            rec.pageText = await wv.executeJavaScript('((document.body && document.body.innerText) || "").slice(0, 12000)');
            await post('/api/bot-computer/' + encodeURIComponent(rec.id) + '/sync', {
              is_open: state.open, is_webview: true, url: rec.url, title: rec.title, page_text: rec.pageText
            }, 6000).catch(() => {});
          } catch (_) {}
        }
        toast('Control returned to ' + state.botName + '.');
      } else {
        toast('You have control on ' + hostOf(rec.url));
      }
      await refreshCurrentBotFromServer(false);
    } catch (e) {
      toast('Could not switch control: ' + e.message, true);
    }
    takeOverBtn.disabled = false;
    returnCtrlBtn.disabled = false;
    updateSecurityChrome(rec);
  }

  async function executeQueuedCommand(rec, cmd) {
    const p = (cmd && cmd.payload) || {};
    if (rec.handoffPaused && !p.user_initiated) return;
    const act = String((cmd && cmd.action) || '').toLowerCase();
    if (!hasWebview) return;
    if (act === 'new_tab' || ((act === 'navigate' || act === 'open' || act === 'search') && p.new_tab)) {
      openNewTab(rec, p.url || p.query || 'https://www.google.com');
      return;
    }
    if (act === 'navigate' || act === 'open' || act === 'search') {
      const u = normalizeBrowserUrl(p.url || p.query || '');
      const targetSk = siteKey(u);
      const activeTab = rec.tabs.find(t => t.id === rec.activeTabId) || rec.tabs[0];
      let chosen = (p.tab_id && rec.tabs.find(t => t.id === p.tab_id)) || activeTab;
      if (!p.tab_id && targetSk && activeTab && siteKey(activeTab.url) !== targetSk) {
        const sameSite = rec.tabs.find(t => siteKey(t.url) === targetSk);
        if (sameSite) chosen = sameSite;
      }
      if (!chosen) return;
      rec.activeTabId = chosen.id;
      chosen.url = u;
      rec.url = u;
      if (rec.id === state.botId) urlInput.value = u;
      const wv = createOrGetWebview(rec, chosen);
      if (!wv) return;
      try { if (typeof wv.loadURL === 'function') wv.loadURL(u); else wv.setAttribute('src', u); } catch (_) { wv.setAttribute('src', u); }
      updateSecurityChrome(rec);
      renderTabs();
      showOnlyActiveWebview();
      return;
    }
    const activeTab = rec.tabs.find(t => t.id === rec.activeTabId) || rec.tabs[0];
    const wv = activeTab ? createOrGetWebview(rec, activeTab) : null;
    if (!wv) return;
    if (act === 'back') {
      try { if (wv.canGoBack && wv.canGoBack()) wv.goBack(); } catch (_) {}
    } else if (act === 'forward') {
      try { if (wv.canGoForward && wv.canGoForward()) wv.goForward(); } catch (_) {}
    } else if (act === 'reload') {
      try { wv.reload(); } catch (_) {}
    } else if (act === 'scroll') {
      const dy = Number(p.delta_y || 500);
      try { await wv.executeJavaScript('window.scrollBy(0,' + JSON.stringify(dy) + ')'); } catch (_) {}
    } else if (act === 'click') {
      const sel = String(p.selector || '');
      const txt = String(p.text || '');
      try {
        if (sel.startsWith('nth_result:')) {
          const nIdx = Math.max(0, (parseInt(sel.split(':')[1], 10) || 1) - 1);
          await wv.executeJavaScript('(() => { const nodes = [...document.querySelectorAll("ytd-video-renderer a#video-title, a#video-title-link, #search a h3, main a[href], article a[href]")].filter(e => e.offsetParent !== null); const el = nodes[Math.min(' + nIdx + ', Math.max(0, nodes.length - 1))]; if (el) (el.closest("a") || el).click(); })()');
        } else if (sel) await wv.executeJavaScript('(() => { const el = document.querySelector(' + JSON.stringify(sel) + '); if (el) el.click(); })()');
        else if (txt) await wv.executeJavaScript('(() => { const q = ' + JSON.stringify(txt.toLowerCase()) + '; const el = [...document.querySelectorAll("a,button,[role=button]")].find(e => (e.innerText||"").toLowerCase().includes(q)); if (el) el.click(); })()');
      } catch (_) {}
    } else if (act === 'type') {
      const txt = String(p.text || '');
      const sel = String(p.selector || '');
      try {
        await wv.executeJavaScript('(() => { const el = ' + (sel ? 'document.querySelector(' + JSON.stringify(sel) + ')' : 'document.activeElement') + '; if (el && "value" in el) { el.focus(); el.value = ' + JSON.stringify(txt) + '; el.dispatchEvent(new Event("input",{bubbles:true})); } })()');
      } catch (_) {}
    } else if (act === 'read_page') {
      try {
        const txt = await wv.executeJavaScript('((document.body && document.body.innerText) || "").slice(0, 12000)');
        if (typeof txt === 'string') rec.pageText = txt;
      } catch (_) {}
    }
  }

  function applyServerState(rec, data) {
    if (!data || typeof data !== 'object') return;
    if ((!rec.loadedServer || !hasWebview) && Array.isArray(data.tabs) && data.tabs.length) {
      rec.tabs = data.tabs.map(t => ({ id: t.id, url: t.url, title: t.title }));
      rec.activeTabId = data.active_tab_id || rec.tabs[0].id;
      rec.url = data.current_url || rec.tabs[0].url;
      rec.title = data.current_title || rec.tabs[0].title;
      rec.loadedServer = true;
    }
    if (typeof data.handoff_paused === 'boolean') rec.handoffPaused = data.handoff_paused;
    if (data.screenshot && !hasWebview) {
      rec.pwShot = data.screenshot;
      rec.lastShotAt = Date.now();
      if (rec.id === state.botId) {
        pwImg.src = data.screenshot;
        lbImg.src = data.screenshot;
        pwImg.hidden = false;
        pwEmpty.hidden = true;
      }
    }
    if (rec.id === state.botId) {
      updateSecurityChrome(rec);
    }
  }

  function syncOpenPresence() {
    const rec = currentRec();
    if (!rec || String(rec.id || '').startsWith('app-')) return;
    post('/api/bot-computer/' + encodeURIComponent(rec.id) + '/sync', {
      is_open: state.open,
      is_webview: hasWebview,
      tabs: rec.tabs,
      active_tab_id: rec.activeTabId,
      url: rec.url,
      title: rec.title
    }, 4500).catch(() => {});
  }

  async function refreshCurrentBotFromServer(withShot = false) {
    const rec = currentRec();
    try {
      const d = await api('/api/bot-computer/' + encodeURIComponent(rec.id) + '/state' + (withShot ? '?screenshot=1' : ''));
      applyServerState(rec, d);
      renderTabs();
      if (document.activeElement !== urlInput) urlInput.value = rec.url || '';
      if (state.open) showOnlyActiveWebview();
      if (!hasWebview && state.open && !rec.pwShot) {
        runPlaywrightAction(rec, { action: 'navigate', url: rec.url || 'https://www.google.com' });
      }
    } catch (_) {}
  }

  setInterval(async () => {
    if (!state.open || document.hidden) return;
    const rec = currentRec();
    if (hasWebview) {
      try {
        const r = await post('/api/bot-computer/' + encodeURIComponent(rec.id) + '/sync', {
          is_open: true,
          is_webview: true,
          tabs: rec.tabs,
          active_tab_id: rec.activeTabId,
          url: rec.url,
          title: rec.title
        }, 6000);
        if (r && typeof r.handoff_paused === 'boolean') {
          rec.handoffPaused = r.handoff_paused;
          updateSecurityChrome(rec);
        }
        const cmds = (r && Array.isArray(r.pending_commands)) ? r.pending_commands : [];
        if (cmds.length) {
          const ack = [];
          for (const c of cmds) {
            await executeQueuedCommand(rec, c);
            ack.push(c.id);
          }
          await post('/api/bot-computer/' + encodeURIComponent(rec.id) + '/sync', {
            is_open: true,
            is_webview: true,
            ack_ids: ack,
            tabs: rec.tabs,
            active_tab_id: rec.activeTabId,
            url: rec.url,
            title: rec.title,
            page_text: rec.pageText || ''
          }, 6000).catch(() => {});
        }
      } catch (_) {}
    } else {
      syncOpenPresence();
      refreshCurrentBotFromServer(true);
    }
  }, 2200);

  function applyOpenClasses() {
    document.body.classList.toggle('computer-open', state.open);
    document.body.classList.toggle('computer-wide', state.open && state.wide);
    dock.hidden = !state.open;
    const btn = document.getElementById('botComputerBtn');
    if (btn) {
      btn.setAttribute('aria-pressed', String(state.open));
      btn.classList.toggle('on', state.open);
    }
    const sideBtn = document.getElementById('navBrowserBtn');
    if (sideBtn) sideBtn.classList.toggle('on', state.open);
    showOnlyActiveWebview();
    syncOpenPresence();
  }

  function openLightbox() {
    const rec = currentRec();
    if (rec.pwShot) {
      lbImg.src = rec.pwShot;
      lightboxEl.hidden = false;
      state.lightbox = true;
    } else {
      state.wide = !state.wide;
      applyOpenClasses();
    }
  }

  function closeLightbox() {
    lightboxEl.hidden = true;
    state.lightbox = false;
  }

  // --- Controls & Events ---
  urlInput.addEventListener('focus', () => urlInput.select());
  urlForm.addEventListener('submit', ev => { ev.preventDefault(); urlInput.blur(); navigate(urlInput.value); });

  backBtn.addEventListener('click', () => {
    const rec = currentRec(), wv = activeWebview(rec);
    if (wv) { try { if (wv.canGoBack()) wv.goBack(); } catch (_) {} }
    else runPlaywrightAction(rec, { action: 'back' });
  });
  fwdBtn.addEventListener('click', () => {
    const rec = currentRec(), wv = activeWebview(rec);
    if (wv) { try { if (wv.canGoForward()) wv.goForward(); } catch (_) {} }
    else runPlaywrightAction(rec, { action: 'forward' });
  });
  reloadBtn.addEventListener('click', () => {
    const rec = currentRec(), wv = activeWebview(rec);
    if (wv) { try { wv.reload(); } catch (_) {} }
    else runPlaywrightAction(rec, { action: 'reload' });
  });
  extBtn.addEventListener('click', () => {
    const u = currentRec().url;
    if (u && /^https?:\/\//i.test(u)) window.open(u, '_blank', 'noopener');
  });

  takeOverBtn.addEventListener('click', () => setHandoffMode(!currentRec().handoffPaused));
  returnCtrlBtn.addEventListener('click', () => setHandoffMode(false));
  wideBtn.addEventListener('click', () => { state.wide = !state.wide; applyOpenClasses(); });
  closeBtn.addEventListener('click', () => { state.open = false; applyOpenClasses(); });

  menuZoomBtn.addEventListener('click', () => { moreMenu.open = false; openLightbox(); });
  menuStopBtn.addEventListener('click', async () => {
    moreMenu.open = false;
    try { await post('/api/tasks/stop', {}, 10000); toast('Stopped active browser task'); }
    catch (e) { toast('Stop error: ' + e.message, true); }
  });
  menuSaveBtn.addEventListener('click', async () => {
    moreMenu.open = false;
    const rec = currentRec();
    const curUrl = rec.url || urlInput.value.trim();
    if (!curUrl) { toast('Open a page first', true); return; }
    try {
      let liveText = rec.pageText || '';
      const wv = activeWebview(rec);
      if (wv && typeof wv.executeJavaScript === 'function') {
        try { liveText = String(await wv.executeJavaScript('(document.body && document.body.innerText) || ""') || '').slice(0, 12000); } catch (_) {}
      }
      const res = await post('/api/bot-computer/' + encodeURIComponent(rec.id) + '/save-page', {
        url: curUrl, title: rec.title || '', page_text: liveText || undefined
      }, 25000);
      toast('Saved to Memory: ' + (res.title || hostOf(curUrl)));
    } catch (e) { toast('Could not save page: ' + e.message, true); }
  });
  menuAskBtn.addEventListener('click', async () => {
    moreMenu.open = false;
    const rec = currentRec(), wv = activeWebview(rec);
    if (wv && typeof wv.executeJavaScript === 'function') {
      try {
        rec.pageText = await wv.executeJavaScript('((document.body && document.body.innerText) || "").slice(0, 12000)');
        await post('/api/bot-computer/' + encodeURIComponent(rec.id) + '/sync', {
          url: rec.url, title: rec.title, page_text: rec.pageText
        }, 6000).catch(() => {});
      } catch (_) {}
    }
    if (onAskChat) {
      onAskChat('Look at the page open in your browser (' + (rec.title || hostOf(rec.url)) + ' — ' + rec.url + ') and help me with it.');
    }
  });

  document.addEventListener('click', ev => {
    if (moreMenu.open && !moreMenu.contains(ev.target)) moreMenu.open = false;
  });

  lbClose.addEventListener('click', closeLightbox);
  lightboxEl.addEventListener('click', ev => { if (ev.target === lightboxEl) closeLightbox(); });
  document.addEventListener('keydown', ev => { if (ev.key === 'Escape' && state.lightbox) closeLightbox(); });

  // Vault save & autofill
  saveVaultBtn.addEventListener('click', () => {
    vaultSheet.hidden = !vaultSheet.hidden;
    if (!vaultSheet.hidden) vUserIn.focus();
  });
  vSaveCancel.addEventListener('click', () => { vaultSheet.hidden = true; });
  vSaveConfirm.addEventListener('click', async () => {
    const rec = currentRec();
    const dom = hostOf(rec.url);
    const username = vUserIn.value.trim();
    const password = vPassIn.value;
    if (!username || !password) { toast('Enter both username and password', true); return; }
    vSaveConfirm.disabled = true;
    try {
      await post('/api/vault/save', {
        label: dom + ' (' + username + ')',
        domain: dom,
        username,
        password,
        allowed_bots: [rec.id, 'atlas']
      }, 15000);
      vUserIn.value = '';
      vPassIn.value = '';
      vaultSheet.hidden = true;
      toast('Saved login for ' + dom + ' to Password Vault');
    } catch (e) {
      toast('Could not save login: ' + e.message, true);
    }
    vSaveConfirm.disabled = false;
  });

  fillBtn.addEventListener('click', async () => {
    const rec = currentRec();
    const curUrl = rec.url || urlInput.value.trim();
    if (!curUrl || !/^https?:\/\//i.test(curUrl)) { toast('Open an HTTPS login page first', true); return; }
    fillBtn.disabled = true;
    try {
      const m = await api('/api/vault/match?url=' + encodeURIComponent(curUrl) + '&bot_id=' + encodeURIComponent(rec.id));
      const entries = (m && Array.isArray(m.entries)) ? m.entries : [];
      if (!entries.length) {
        toast('No saved login for ' + hostOf(curUrl) + ' in Vault.', true);
        fillBtn.disabled = false;
        return;
      }
      const chosen = entries[0];
      const wv = activeWebview(rec);
      if (wv && typeof wv.executeJavaScript === 'function') {
        const res = await post('/api/vault/fill', { id: chosen.id, url: curUrl, bot_id: rec.id, mode: 'webview' }, 10000);
        const script = `(() => {
          const setVal = (el, val) => {
            if (!el) return false;
            const desc = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
            if (desc && desc.set) desc.set.call(el, val); else el.value = val;
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
            return true;
          };
          const userEl = document.querySelector("input[type='email'],input[autocomplete='username'],input[name*='email' i],input[name*='user' i],input[id*='user' i],input[type='text']");
          const passEl = document.querySelector("input[type='password']");
          const otpEl = document.querySelector("input[autocomplete='one-time-code'],input[name*='otp' i],input[name*='totp' i],input[name*='2fa' i],input[name*='mfa' i],input[id*='otp' i],input[id*='totp' i],input[inputmode='numeric']");
          const uOk = ${JSON.stringify(res.username || '')} ? setVal(userEl, ${JSON.stringify(res.username || '')}) : false;
          const pOk = ${JSON.stringify(res.password || '')} ? setVal(passEl, ${JSON.stringify(res.password || '')}) : false;
          const tOk = ${JSON.stringify(res.totp_code || '')} ? setVal(otpEl, ${JSON.stringify(res.totp_code || '')}) : false;
          return { uOk, pOk, tOk };
        })()`;
        const filled = await wv.executeJavaScript(script);
        const parts = [];
        if (filled && filled.uOk) parts.push('user');
        if (filled && filled.pOk) parts.push('password');
        if (filled && filled.tOk) parts.push('2FA');
        toast(parts.length ? 'Filled ' + parts.join(' + ') + ' for ' + chosen.domain : 'No login fields visible on page', !parts.length);
      } else {
        const res = await post('/api/vault/fill', { id: chosen.id, url: curUrl, bot_id: rec.id, mode: 'playwright' }, 15000);
        if (res && res.screenshot) {
          rec.pwShot = res.screenshot;
          rec.lastShotAt = Date.now();
          pwImg.src = res.screenshot;
          lbImg.src = res.screenshot;
          pwImg.hidden = false;
          pwEmpty.hidden = true;
        }
        toast('Filled login for ' + chosen.domain);
      }
    } catch (e) {
      toast('Vault autofill blocked: ' + e.message, true);
    }
    fillBtn.disabled = false;
  });

  // Direct mouse & keyboard interaction on Playwright fallback viewport
  pwImg.addEventListener('click', ev => {
    if (hasWebview) return;
    pwCanvasWrap.focus();
    const rect = pwImg.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const nx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
    const ny = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
    runPlaywrightAction(currentRec(), { action: 'click', x: Math.round(nx * 1280), y: Math.round(ny * 800) });
  });
  pwImg.addEventListener('wheel', ev => {
    if (hasWebview) return;
    ev.preventDefault();
    runPlaywrightAction(currentRec(), { action: 'scroll', delta_y: ev.deltaY > 0 ? 480 : -480 });
  }, { passive: false });

  let keyBuffer = '';
  let keyTimer = null;
  pwCanvasWrap.addEventListener('keydown', ev => {
    if (hasWebview || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (ev.key === 'Enter') {
      ev.preventDefault();
      clearTimeout(keyTimer);
      const txt = keyBuffer;
      keyBuffer = '';
      runPlaywrightAction(currentRec(), { action: 'type', text: txt, enter: true });
    } else if (ev.key.length === 1) {
      ev.preventDefault();
      keyBuffer += ev.key;
      clearTimeout(keyTimer);
      keyTimer = setTimeout(() => {
        const txt = keyBuffer;
        keyBuffer = '';
        if (txt) runPlaywrightAction(currentRec(), { action: 'type', text: txt, enter: false });
      }, 420);
    }
  });

  return {
    setBot(bot) {
      if (!bot || !bot.id || String(bot.id).startsWith('room:')) return;
      state.botId = String(bot.id).toLowerCase();
      state.botName = String(bot.name || bot.id);
      const rec = currentRec();
      urlInput.value = rec.url || '';
      updateSecurityChrome(rec);
      renderTabs();
      showOnlyActiveWebview();
      if (state.open) refreshCurrentBotFromServer(!hasWebview);
    },
    open(bot, urlToOpen, takeControl = false, opts = {}) {
      if (bot) this.setBot(bot);
      else if (getCurrentBot) this.setBot(getCurrentBot());
      state.open = true;
      applyOpenClasses();
      if (urlToOpen) navigate(urlToOpen, opts);
      else refreshCurrentBotFromServer(!hasWebview);
      if (takeControl && !currentRec().handoffPaused) setHandoffMode(true);
    },
    openAccountSession(acct) {
      if (!acct || !acct.partition) return;
      const targetUrl = acct.signin_url || acct.url || 'https://www.google.com';
      const key = 'app-' + acct.app_id + '-' + acct.id;
      if (!state.bots[key]) {
        state.bots[key] = {
          id: key,
          partition: acct.partition,
          tabs: [{ id: 'tab-1', url: targetUrl, title: (acct.app_title || acct.app_id) + ' · ' + (acct.label || 'Account') }],
          activeTabId: 'tab-1',
          url: targetUrl,
          title: (acct.app_title || acct.app_id) + ' · ' + (acct.label || 'Account'),
          pageText: '',
          webviews: new Map(),
          loadedServer: true,
          handoffPaused: true,
          loading: false,
          lastShotAt: Date.now(),
          pwShot: ''
        };
      }
      state.botId = key;
      state.botName = (acct.app_title || acct.app_id) + ' · ' + (acct.label || 'Account');
      urlInput.value = state.bots[key].url;
      state.open = true;
      updateSecurityChrome(state.bots[key]);
      renderTabs();
      applyOpenClasses();
      if (!hasWebview) runPlaywrightAction(state.bots[key], { action: 'navigate', url: targetUrl });
    },
    toggle(bot) {
      if (state.open) {
        state.open = false;
        applyOpenClasses();
      } else {
        this.open(bot);
      }
    },
    close() {
      state.open = false;
      applyOpenClasses();
    },
    isOpen() { return state.open; },
    handleChatResult(res) {
      if (!res || !res.open_computer) return;
      const b = getCurrentBot ? getCurrentBot() : null;
      if (b) this.setBot(b);
      const rec = currentRec();
      const bc = res.bot_computer || {};
      if (bc.mode === 'playwright' && !hasWebview) {
        state.open = true;
        applyServerState(rec, {
          ...(bc.state || {}),
          screenshot: bc.screenshot || (bc.state && bc.state.screenshot) || ''
        });
        if (typeof bc.handoff_paused === 'boolean') rec.handoffPaused = bc.handoff_paused;
        urlInput.value = rec.url || '';
        renderTabs();
        updateSecurityChrome(rec);
        applyOpenClasses();
        return;
      }
      if (hasWebview && bc.queued) {
        state.open = true;
        if (typeof bc.handoff_paused === 'boolean') rec.handoffPaused = bc.handoff_paused;
        applyOpenClasses();
        executeQueuedCommand(rec, bc.queued).then(() => {
          post('/api/bot-computer/' + encodeURIComponent(rec.id) + '/sync', {
            is_open: true,
            is_webview: true,
            ack_ids: [bc.queued.id],
            tabs: rec.tabs,
            active_tab_id: rec.activeTabId,
            url: rec.url,
            title: rec.title
          }, 5000).catch(() => {});
        });
        updateSecurityChrome(rec);
        return;
      }
      const url = bc.url || (bc.queued && bc.queued.payload && bc.queued.payload.url) || '';
      const newTab = !!(bc.queued && bc.queued.payload && bc.queued.payload.new_tab);
      this.open(b, url, !!(res.take_control || bc.handoff_paused), { newTab });
    }
  };
}
