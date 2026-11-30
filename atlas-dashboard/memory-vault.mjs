// Supermemory + Portable Obsidian Vault UI for Atlas (`#memoryVaultApp`):
// 1. Memory Graph (Sector-clustered force graph with strict AABB label collision culling + Structured Explorer view)
// 2. User Profile (Auto-maintained Static Profile + Dynamic Context + Topical Buckets + Version History + Soft Forget/Restore)
// 3. Vault Explorer (Clean 2-pane Folder Tree + Wide Markdown Reader/Editor + Connected Notes & collision-free Local Note Map)
// + Clean structured "+ Add Memory / URL" ingestion drawer & "Dream Graph" synthesis trigger.

function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') n.className = v;
    else if (k === 'text') n.textContent = String(v);
    else if (k === 'value' || k === 'disabled' || k === 'hidden' || k === 'checked') n[k] = v;
    else n.setAttribute(k, v === true ? '' : String(v));
  }
  for (const c of kids.flat()) {
    if (c == null || c === false) continue;
    n.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return n;
}

const CAT_COLORS = ['#a78bfa', '#60a5fa', '#34d399', '#f59e0b', '#f472b6', '#38bdf8', '#fb7185', '#4ade80'];
function colorFor(cat) {
  let h = 0;
  const s = String(cat || 'General');
  for (let i = 0; i < s.length; i++) h = ((h << 5) - h + s.charCodeAt(i)) | 0;
  return CAT_COLORS[Math.abs(h) % CAT_COLORS.length];
}

function getGraphPalette() {
  const light = document.documentElement.getAttribute('data-theme') === 'light';
  return light ? {
    bg: '#f7f7f8',
    dot: 'rgba(15,23,42,0.09)',
    docFill: '#ffffff',
    docStack: '#f1f5f9',
    docStroke: '#cbd5e1',
    memFill: '#eff6ff',
    memFillSup: '#f1f5f9',
    memStroke: '#2563eb',
    memRecent: '#059669',
    memExpiring: '#d97706',
    memSup: '#94a3b8',
    textPrimary: '#0f172a',
    textSecondary: '#334155',
    textMuted: '#64748b',
    labelBg: 'rgba(255,255,255,0.92)',
    labelBorder: 'rgba(203,213,225,0.85)',
    edgeDoc: 'rgba(100,116,139,0.32)',
    edgeUpdates: '#7c3aed',
    edgeDerives: '#d97706',
    edgeExtends: '#0284c7',
    accent: '#db2777',
  } : {
    bg: '#0f1419',
    dot: 'rgba(148,163,184,0.12)',
    docFill: '#1B1F24',
    docStack: '#13161A',
    docStroke: '#2A2F36',
    memFill: '#0D2034',
    memFillSup: '#161b22',
    memStroke: '#3B73B8',
    memRecent: '#10B981',
    memExpiring: '#F59E0B',
    memSup: '#64748B',
    textPrimary: '#f8fafc',
    textSecondary: '#cbd5e1',
    textMuted: '#94a3b8',
    labelBg: 'rgba(15,20,25,0.88)',
    labelBorder: 'rgba(51,65,85,0.75)',
    edgeDoc: 'rgba(100,116,139,0.36)',
    edgeUpdates: '#9B8AE6',
    edgeDerives: '#FBBF24',
    edgeExtends: '#38BDF8',
    accent: '#ff91ac',
  };
}

function drawRoundedRect(ctx, x, y, w, h, r) {
  const rr = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.arcTo(x + w, y, x + w, y + h, rr);
  ctx.arcTo(x + w, y + h, x, y + h, rr);
  ctx.arcTo(x, y + h, x, y, rr);
  ctx.arcTo(x, y, x + w, y, rr);
  ctx.closePath();
}

function drawHexagon(ctx, cx, cy, r) {
  ctx.beginPath();
  for (let i = 0; i < 6; i++) {
    const a = (Math.PI / 3) * i - Math.PI / 6;
    const px = cx + r * Math.cos(a);
    const py = cy + r * Math.sin(a);
    if (i === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  }
  ctx.closePath();
}

function boxesOverlap(a, b) {
  return !(a.x2 < b.x1 || a.x1 > b.x2 || a.y2 < b.y1 || a.y1 > b.y2);
}

function drawLabelPill(ctx, text, cx, topY, pal, { bold = false, fontSize = 11, strokeColor = null } = {}) {
  ctx.font = `${bold ? '600 ' : '500 '}${fontSize}px Inter, system-ui, sans-serif`;
  const tw = Math.ceil(ctx.measureText(text).width);
  const padX = 7, padY = 3;
  const bw = tw + padX * 2;
  const bh = fontSize + padY * 2 + 2;
  const bx = cx - bw / 2;
  const by = topY;
  drawRoundedRect(ctx, bx, by, bw, bh, 6);
  ctx.fillStyle = pal.labelBg;
  ctx.fill();
  ctx.lineWidth = 1;
  ctx.strokeStyle = strokeColor || pal.labelBorder;
  ctx.stroke();
  ctx.fillStyle = pal.textPrimary;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, cx, by + bh / 2 + 0.5);
  ctx.textBaseline = 'alphabetic';
  return { x1: bx - 3, y1: by - 2, x2: bx + bw + 3, y2: by + bh + 2 };
}

function renderInline(text, onWiki, onTag) {
  const frag = document.createDocumentFragment();
  const re = /(\[\[[^\]|#]+(?:[|#][^\]]*)?\]\]|`[^`]+`|\*\*[^*]+\*\*|(?<!\w)#[A-Za-z][A-Za-z0-9/_-]{1,32}|https?:\/\/[^\s)]+)/g;
  let last = 0, m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) frag.append(document.createTextNode(text.slice(last, m.index)));
    const tok = m[0];
    if (tok.startsWith('[[')) {
      const inner = tok.slice(2, -2);
      const [target, alias] = inner.split('|');
      const name = target.split('#')[0].trim();
      const a = el('button', { class: 'ov-wikilink', type: 'button', text: alias || name });
      a.addEventListener('click', () => onWiki(name));
      frag.append(a);
    } else if (tok.startsWith('`')) {
      frag.append(el('code', { class: 'ov-code', text: tok.slice(1, -1) }));
    } else if (tok.startsWith('**')) {
      frag.append(el('strong', { text: tok.slice(2, -2) }));
    } else if (tok.startsWith('#')) {
      const tag = tok.slice(1);
      const b = el('button', { class: 'ov-tag', type: 'button', text: tok });
      b.addEventListener('click', () => onTag(tag));
      frag.append(b);
    } else {
      frag.append(el('a', { href: tok, target: '_blank', rel: 'noopener noreferrer', class: 'ov-ext', text: tok }));
    }
    last = m.index + tok.length;
  }
  if (last < text.length) frag.append(document.createTextNode(text.slice(last)));
  return frag;
}

function renderMarkdown(md, onWiki, onTag) {
  const box = el('div', { class: 'ov-md' });
  const text = String(md || '').replace(/^---[\r\n]+[\s\S]*?[\r\n]+---[\r\n]*/, '');
  const lines = text.split(/\r?\n/);
  let inCode = false, codeBuf = [], listEl = null;
  const flushList = () => { if (listEl) { box.append(listEl); listEl = null; } };
  for (const raw of lines) {
    if (raw.trim().startsWith('```')) {
      flushList();
      if (inCode) {
        box.append(el('pre', { class: 'ov-pre' }, el('code', { text: codeBuf.join('\n') })));
        codeBuf = []; inCode = false;
      } else { inCode = true; }
      continue;
    }
    if (inCode) { codeBuf.push(raw); continue; }
    const line = raw.trimEnd();
    if (!line.trim()) { flushList(); continue; }
    const hm = line.match(/^(#{1,4})\s+(.+)$/);
    if (hm) {
      flushList();
      const lvl = Math.min(4, hm[1].length);
      box.append(el('h' + lvl, { class: 'ov-h' + lvl }, renderInline(hm[2], onWiki, onTag)));
      continue;
    }
    if (line.startsWith('> ')) {
      flushList();
      box.append(el('blockquote', { class: 'ov-quote' }, renderInline(line.slice(2), onWiki, onTag)));
      continue;
    }
    const lm = line.match(/^\s*(?:[-*+]|\d+\.)\s+(.+)$/);
    if (lm) {
      if (!listEl) listEl = el('ul', { class: 'ov-ul' });
      listEl.append(el('li', {}, renderInline(lm[1], onWiki, onTag)));
      continue;
    }
    flushList();
    box.append(el('p', { class: 'ov-p' }, renderInline(line, onWiki, onTag)));
  }
  flushList();
  return box;
}

export function createMemoryVault({ mount, api, post, toast }) {
  const st = {
    tab: 'graph', // 'graph' | 'profile' | 'vault'
    graphSubmode: 'canvas', // 'canvas' | 'structured'
    addOpen: false,

    // Supermemory Graph state
    smGraph: null,
    smSpace: 'all',
    smQuery: '',
    smNodes: [],
    smEdges: [],
    smMap: new Map(),
    smHighlights: new Set(),
    sectorCenters: new Map(),
    selectedSmId: '',
    hoveredSmId: '',
    cam: { x: 0, y: 0, zoom: 0.9 },
    simAlpha: 0,
    simRaf: 0,
    dragNode: null,
    panDrag: null,

    // Structured View & Vault state
    structCat: 'all',
    structSort: 'facts', // 'facts' | 'az'
    structShowRaw: false,

    // Supermemory Profile state
    profileData: null,

    // Obsidian Vault Explorer state
    tree: null,
    activeId: '',
    activeNote: null,
    mode: 'read',
    filter: '',
    tag: '',
    openFolders: new Set(['Saved Memory', 'Core Notes', 'Profile']),
    graph: null,
    graphMode: 'local',
    graphNodes: [],
    hoverNode: null,
  };

  /* ==================== TOP SUPERMEMORY CONSOLE HEADER ==================== */
  const tabGraphBtn = el('button', { class: 'sm-tab on', type: 'button', text: 'Memory Graph' });
  const tabProfileBtn = el('button', { class: 'sm-tab', type: 'button', text: 'User Profile' });
  const tabVaultBtn = el('button', { class: 'sm-tab', type: 'button', text: 'Vault Explorer' });
  const tabBar = el('div', { class: 'sm-tabs', role: 'tablist' }, tabGraphBtn, tabProfileBtn, tabVaultBtn);

  const statsBadge = el('span', { class: 'sm-stat-pill', text: 'Loading Supermemory…' });
  const addMemBtn = el('button', { class: 'btn sm nod-pink', type: 'button', text: '+ Add Memory' });
  const dreamBtn = el('button', { class: 'btn sm', type: 'button', title: 'Extract atomic facts & infer cross-memory links via GLM-5', text: '✦ Dream Graph' });
  const syncAllBtn = el('button', { class: 'btn sm', type: 'button', text: 'Sync Vault' });

  const consoleTop = el('div', { class: 'sm-top' },
    el('div', { class: 'sm-top-l' }, tabBar, statsBadge),
    el('div', { class: 'sm-top-r' }, dreamBtn, syncAllBtn, addMemBtn)
  );

  /* ==================== STRUCTURED "+ ADD MEMORY / URL" DRAWER ==================== */
  const addTitleIn = el('input', { class: 'in', type: 'text', placeholder: 'Optional title (e.g. Voice Preference)' });
  const addCatIn = el('input', { class: 'in', type: 'text', placeholder: 'Space / Folder (e.g. Saved Memory)', value: 'Saved Memory' });
  const addInput = el('textarea', {
    class: 'in sm-add-ta',
    rows: '3',
    placeholder: 'Write a fact ("I prefer concise Hinglish voice replies"), paste notes, or paste an https:// URL to extract into the graph…',
  });
  const addSubmitBtn = el('button', { class: 'btn sm primary', type: 'button', text: 'Ingest & Extract Facts' });
  const addCloseBtn = el('button', { class: 'btn sm', type: 'button', text: 'Cancel' });
  const addStatus = el('div', { class: 'small muted sm-add-status' });
  const addDrawer = el('div', { class: 'sm-add-drawer', hidden: true },
    el('div', { class: 'sm-add-hd' },
      el('strong', { text: 'Insert Memory, Note, or Web URL' }),
      el('span', { class: 'small muted', text: 'Automatically extracts atomic facts & links into your Knowledge Graph' })
    ),
    el('div', { class: 'sm-add-grid' },
      el('label', { class: 'field' }, el('span', { class: 'lbl', text: 'Title (optional)' }), addTitleIn),
      el('label', { class: 'field' }, el('span', { class: 'lbl', text: 'Space / Folder' }), addCatIn)
    ),
    el('label', { class: 'field' }, el('span', { class: 'lbl', text: 'Memory content or URL' }), addInput),
    el('div', { class: 'sm-add-ft' },
      addStatus,
      el('div', { class: 'row', style: 'gap:8px;margin-left:auto' }, addCloseBtn, addSubmitBtn)
    )
  );

  /* ==================== TAB 1: SUPERMEMORY INTERACTIVE GRAPH + STRUCTURED VIEW ==================== */
  const spaceSelect = el('select', { class: 'in sm-ctl-in', 'aria-label': 'Filter space' },
    el('option', { value: 'all', text: 'All Spaces' })
  );
  const smSearchIn = el('input', {
    class: 'in sm-ctl-in',
    type: 'search',
    placeholder: 'Search memories or highlight nodes…',
    style: 'min-width:210px;flex:1;max-width:300px',
  });
  const viewCanvasBtn = el('button', { class: 'sm-vbtn on', type: 'button', text: 'Graph Map' });
  const viewStructBtn = el('button', { class: 'sm-vbtn', type: 'button', text: 'Structured View' });
  const viewSwitch = el('div', { class: 'sm-vswitch' }, viewCanvasBtn, viewStructBtn);
  const graphCountLabel = el('div', { class: 'small muted', id: 'smGraphCounts', text: '' });

  const graphFilterBar = el('div', { class: 'sm-gbar' },
    el('div', { class: 'row', style: 'gap:8px;align-items:center;flex:1;min-width:240px;flex-wrap:wrap' }, spaceSelect, smSearchIn, viewSwitch),
    graphCountLabel
  );

  const smCanvas = el('canvas', { class: 'sm-graph-canvas', width: 960, height: 540 });
  const zoomInBtn = el('button', { class: 'sm-cbtn', type: 'button', title: 'Zoom in', text: '+' });
  const zoomOutBtn = el('button', { class: 'sm-cbtn', type: 'button', title: 'Zoom out', text: '−' });
  const fitBtn = el('button', { class: 'sm-cbtn', type: 'button', title: 'Fit graph in view', text: 'Fit' });
  const relayoutBtn = el('button', { class: 'sm-cbtn', type: 'button', title: 'Re-layout clusters', text: '↻' });
  const navControls = el('div', { class: 'sm-nav-ctls' }, zoomInBtn, zoomOutBtn, fitBtn, relayoutBtn);

  const legendBar = el('div', { class: 'sm-legend' },
    el('span', { class: 'sm-leg-i' }, el('i', { class: 'sm-sq' }), 'Document'),
    el('span', { class: 'sm-leg-i' }, el('i', { class: 'sm-hx' }), 'Atomic Fact'),
    el('span', { class: 'sm-leg-i' }, el('i', { class: 'sm-ln', style: 'background:#9B8AE6' }), 'Updates'),
    el('span', { class: 'sm-leg-i' }, el('i', { class: 'sm-ln', style: 'background:#FBBF24' }), 'Derives'),
    el('span', { class: 'sm-leg-i' }, el('i', { class: 'sm-ln', style: 'background:#38BDF8' }), 'Extends')
  );

  const hoverPop = el('div', { class: 'sm-hover-pop', hidden: true });
  const canvasStage = el('div', { class: 'sm-stage' }, smCanvas, legendBar, navControls, hoverPop);
  const inspectorBox = el('aside', { class: 'sm-inspector' });
  const graphSplit = el('div', { class: 'sm-graph-split' }, canvasStage, inspectorBox);
  const structuredBox = el('div', { class: 'sm-structured', hidden: true });

  const graphPane = el('div', { class: 'sm-graph-pane' }, graphFilterBar, graphSplit, structuredBox);

  /* ==================== TAB 2: SUPERMEMORY USER PROFILE ==================== */
  const profilePane = el('div', { class: 'sm-profile-pane', hidden: true });

  /* ==================== TAB 3: OBSIDIAN VAULT EXPLORER (SPACIOUS 2-PANE + FOOTER MAP) ==================== */
  const countBadge = el('span', { class: 'pill ok', text: 'Loading vault…' });
  const vaultPathBadge = el('span', { class: 'small muted', style: 'overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:420px' });
  const newBtn = el('button', { class: 'btn sm primary', type: 'button', text: '+ New Note' });
  const graphToggleBtn = el('button', { class: 'btn sm', type: 'button', text: 'Global Note Map' });
  const ovTopBar = el('div', { class: 'ov-top' },
    el('div', { class: 'row', style: 'gap:8px;align-items:center;min-width:0;flex:1' }, countBadge, vaultPathBadge),
    el('div', { class: 'row', style: 'gap:6px;flex:none' }, newBtn, graphToggleBtn)
  );

  const filterIn = el('input', { class: 'in', type: 'search', placeholder: 'Filter notes, folders, #tags…', style: 'height:34px;font-size:13px' });
  const tagBar = el('div', { class: 'ov-tags' });
  const treeBox = el('div', { class: 'ov-tree' });
  const leftPane = el('aside', { class: 'ov-left' }, filterIn, tagBar, treeBox);

  const noteTitleIn = el('input', { class: 'ov-title-in', type: 'text', placeholder: 'Note title…' });
  const noteCatIn = el('input', { class: 'in', type: 'text', placeholder: 'Folder', style: 'width:148px;height:32px;font-size:12.5px' });
  const modeBtn = el('button', { class: 'btn sm', type: 'button', text: 'Edit' });
  const saveBtn = el('button', { class: 'btn sm primary', type: 'button', text: 'Save', hidden: true });
  const delBtn = el('button', { class: 'btn sm danger', type: 'button', text: 'Delete', hidden: true });
  const noteMeta = el('div', { class: 'small muted ov-meta' });
  const readWrap = el('div', { class: 'ov-read' });
  const editArea = el('textarea', { class: 'ov-edit', hidden: true, placeholder: 'Write Markdown here… Use [[Note Title]] to link notes and #tags to organize.' });
  const centerHead = el('div', { class: 'ov-chead' },
    noteTitleIn,
    el('div', { class: 'row', style: 'gap:6px;flex-wrap:wrap;align-items:center;flex:none' }, noteCatIn, modeBtn, saveBtn, delBtn)
  );

  // Connected Notes & Collision-Free Note Map tucked cleanly into a collapsible section
  const graphCanvas = el('canvas', { class: 'ov-canvas', width: 520, height: 200 });
  const graphTip = el('div', { class: 'small muted', style: 'min-height:18px;font-size:11.5px', text: 'Click any node to open that connected note' });
  const backlinksBox = el('div', { class: 'ov-links' });
  const outgoingBox = el('div', { class: 'ov-links' });
  const connSummaryLbl = el('strong', { style: 'font-size:12.5px', text: 'Connected Notes & Links' });
  const connectionsPanel = el('details', { class: 'ov-conn-details', style: 'margin-top:12px;border-top:1px solid var(--line);padding-top:10px' },
    el('summary', { style: 'cursor:pointer;display:flex;align-items:center;justify-content:space-between;user-select:none;color:var(--muted);padding:4px 2px' },
      connSummaryLbl,
      el('span', { class: 'small muted', text: 'Show / hide links & map ▾' })
    ),
    el('div', { class: 'ov-conn-grid', style: 'margin-top:10px' },
      el('div', { class: 'ov-conn-col' },
        el('div', { class: 'ov-rhead' }, el('strong', { text: 'Referenced By' })),
        backlinksBox,
        el('div', { class: 'ov-rhead', style: 'margin-top:8px' }, el('strong', { text: 'Links From This Note' })),
        outgoingBox
      ),
      el('div', { class: 'ov-conn-map' },
        el('div', { class: 'ov-rhead', style: 'display:flex;justify-content:space-between;align-items:center' }, el('strong', { text: 'Note Connections' }), graphToggleBtn),
        graphCanvas,
        graphTip
      )
    )
  );
  connectionsPanel.addEventListener('toggle', () => { if (connectionsPanel.open) setTimeout(drawGraph, 30); });

  const ovCleanTopBar = el('div', { class: 'ov-top' },
    el('div', { class: 'row', style: 'gap:8px;align-items:center;min-width:0;flex:1' }, countBadge),
    el('div', { class: 'row', style: 'gap:6px;flex:none' }, newBtn)
  );
  const centerPane = el('section', { class: 'ov-center' }, centerHead, noteMeta, readWrap, editArea, connectionsPanel);
  const vaultPane = el('div', { class: 'ov-pane-wrap', hidden: true }, ovCleanTopBar, el('div', { class: 'ov-grid' }, leftPane, centerPane));

  const shell = el('div', { class: 'ov-shell sm-shell' }, consoleTop, addDrawer, graphPane, profilePane, vaultPane);
  mount.replaceChildren(shell);

  /* ==================== TAB & SUBMODE SWITCHING ==================== */
  function setGraphSubmode(mode) {
    st.graphSubmode = mode;
    viewCanvasBtn.classList.toggle('on', mode === 'canvas');
    viewStructBtn.classList.toggle('on', mode === 'structured');
    graphSplit.hidden = mode !== 'canvas';
    structuredBox.hidden = mode !== 'structured';
    if (mode === 'structured') renderStructuredExplorer();
    else { resizeSmCanvas(); renderSmFrame(); }
  }
  viewCanvasBtn.addEventListener('click', () => setGraphSubmode('canvas'));
  viewStructBtn.addEventListener('click', () => setGraphSubmode('structured'));

  function setTab(tab) {
    st.tab = tab;
    tabGraphBtn.classList.toggle('on', tab === 'graph');
    tabProfileBtn.classList.toggle('on', tab === 'profile');
    tabVaultBtn.classList.toggle('on', tab === 'vault');
    graphPane.hidden = tab !== 'graph';
    profilePane.hidden = tab !== 'profile';
    vaultPane.hidden = tab !== 'vault';
    if (tab === 'graph') {
      if (!st.smGraph) loadSuperGraph();
      else if (st.graphSubmode === 'structured') renderStructuredExplorer();
      else { resizeSmCanvas(); renderSmFrame(); }
    } else if (tab === 'profile') {
      loadProfile();
    } else if (tab === 'vault') {
      if (!st.tree) loadTree();
      else drawGraph();
    }
  }
  tabGraphBtn.addEventListener('click', () => setTab('graph'));
  tabProfileBtn.addEventListener('click', () => setTab('profile'));
  tabVaultBtn.addEventListener('click', () => setTab('vault'));

  /* ==================== CLEAN, SORTED STRUCTURED VIEW ==================== */
  function humanTitle(raw, fallbackText = '') {
    let t = String(raw || 'Untitled')
      .replace(/\.(md|txt|json)$/i, '')
      .replace(/^[0-9]{4}-[0-9]{2}-[0-9]{2}[_-]*/, '')
      .replace(/[_-]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    if (/^(lesson|note|doc|clip)\s+[0-9a-f]{12,}$/i.test(t) || /^[0-9a-f]{16,}$/i.test(t)) {
      const fb = String(fallbackText || '').replace(/^[-*•\s]+/, '').split(/[.;:\n]/)[0].trim();
      if (fb.length >= 8) {
        t = fb.length > 48 ? fb.slice(0, 47).trim() + '…' : fb;
      } else {
        const shortHash = (t.match(/[0-9a-f]{6}/i) || [''])[0];
        t = `Saved Lesson${shortHash ? ' #' + shortHash : ''}`;
      }
    }
    return t || 'Untitled Note';
  }

  function humanCategory(raw) {
    const s = String(raw || 'General').trim();
    if (/^agent\/(.+)$/i.test(s)) {
      const ag = s.replace(/^agent\//i, '');
      return ag.charAt(0).toUpperCase() + ag.slice(1) + ' Knowledge';
    }
    const map = {
      chat: 'Conversations',
      voice: 'Voice Notes',
      training: 'Learned Knowledge',
      profile: 'Personal Profile',
      obsidian: 'Vault Notes',
      manual: 'Saved Memories',
      browser: 'Web Clips',
    };
    return map[s.toLowerCase()] || s;
  }

  function renderStructuredExplorer() {
    const rawNodes = (st.smGraph && Array.isArray(st.smGraph.nodes)) ? st.smGraph.nodes : [];
    const docs = rawNodes.filter(n => n.type === 'document');
    const memsByDoc = new Map();
    const standaloneMems = [];
    for (const m of rawNodes.filter(n => n.type === 'memory' && n.isLatest !== false)) {
      if (m.docId) {
        if (!memsByDoc.has(m.docId)) memsByDoc.set(m.docId, []);
        memsByDoc.get(m.docId).push(m);
      } else {
        standaloneMems.push(m);
      }
    }

    const byCat = new Map();
    const seenDocKeys = new Set();
    let hiddenEmptyCount = 0;
    for (const d of docs) {
      const cat = humanCategory(d.category || 'General');
      const facts = memsByDoc.get(d.id) || [];
      const cleanT = humanTitle(d.title, facts[0] && facts[0].fact);
      const dedupeKey = `${cat.toLowerCase()}::${cleanT.toLowerCase()}`;
      if (seenDocKeys.has(dedupeKey)) continue;
      seenDocKeys.add(dedupeKey);
      if (!facts.length && !st.structShowRaw) {
        hiddenEmptyCount++;
        continue;
      }
      if (!byCat.has(cat)) byCat.set(cat, []);
      byCat.get(cat).push({ doc: d, title: cleanT, facts });
    }

    const sortedCats = [...byCat.entries()].sort((a, b) => {
      const fa = a[1].reduce((s, x) => s + x.facts.length, 0);
      const fb = b[1].reduce((s, x) => s + x.facts.length, 0);
      return fb - fa || a[0].localeCompare(b[0]);
    });

    if (st.structCat !== 'all' && !sortedCats.some(([c]) => c === st.structCat)) {
      st.structCat = 'all';
    }

    // Clean top filter & sort bar
    const catPills = [
      el('button', { class: 'sm-vbtn' + (st.structCat === 'all' ? ' on' : ''), type: 'button', text: `All (${sortedCats.reduce((s, [, arr]) => s + arr.length, 0)})` }),
      ...sortedCats.map(([cat, arr]) => {
        const b = el('button', { class: 'sm-vbtn' + (st.structCat === cat ? ' on' : ''), type: 'button', text: `${cat} (${arr.length})` });
        b.addEventListener('click', () => { st.structCat = cat; renderStructuredExplorer(); });
        return b;
      }),
    ];
    catPills[0].addEventListener('click', () => { st.structCat = 'all'; renderStructuredExplorer(); });

    const sortSel = el('select', { class: 'in sm-ctl-in', style: 'height:30px;font-size:12px' },
      el('option', { value: 'facts', text: 'Sort: Most Key Facts' }),
      el('option', { value: 'az', text: 'Sort: A → Z' })
    );
    sortSel.value = st.structSort;
    sortSel.addEventListener('change', () => { st.structSort = sortSel.value; renderStructuredExplorer(); });

    const rawToggle = hiddenEmptyCount > 0 || st.structShowRaw
      ? el('button', { class: 'btn sm', type: 'button', style: 'height:30px;font-size:12px', text: st.structShowRaw ? 'Hide empty notes' : `Show ${hiddenEmptyCount} unindexed notes` })
      : null;
    if (rawToggle) rawToggle.addEventListener('click', () => { st.structShowRaw = !st.structShowRaw; renderStructuredExplorer(); });

    const toolbar = el('div', { class: 'row', style: 'justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:14px;padding:8px 12px;border:1px solid var(--line);border-radius:12px;background:var(--bg)' },
      el('div', { class: 'row', style: 'gap:6px;flex-wrap:wrap' }, ...catPills),
      el('div', { class: 'row', style: 'gap:8px;align-items:center' }, sortSel, rawToggle)
    );

    if (!sortedCats.length && !standaloneMems.length) {
      structuredBox.replaceChildren(
        toolbar,
        el('div', { class: 'small muted', style: 'padding:28px;text-align:center', text: 'No structured memories to display yet. Click "+ Add Memory" or "✦ Dream Graph" to organize your notes.' })
      );
      return;
    }

    const sections = [toolbar];
    for (const [cat, items] of sortedCats) {
      if (st.structCat !== 'all' && st.structCat !== cat) continue;
      const ordered = [...items].sort((a, b) => st.structSort === 'az' ? a.title.localeCompare(b.title) : (b.facts.length - a.facts.length || a.title.localeCompare(b.title)));
      sections.push(el('details', { class: 'sm-str-sec', open: true },
        el('summary', { class: 'sm-str-hd', style: 'cursor:pointer;user-select:none;list-style:none' },
          el('span', { class: 'ov-dot', style: `background:${colorFor(cat)}` }),
          el('strong', { style: 'font-size:14px', text: cat }),
          el('span', { class: 'small muted', style: 'margin-left:auto', text: `${ordered.length} ${ordered.length === 1 ? 'topic' : 'topics'}` })
        ),
        el('div', { class: 'sm-str-grid', style: 'margin-top:10px' },
          ...ordered.map(({ doc, title, facts }) => {
            const openBtn = el('button', { class: 'btn sm', type: 'button', style: 'height:26px;padding:0 10px;font-size:11.5px', text: 'Open' });
            openBtn.addEventListener('click', () => { setTab('vault'); openNote(doc.id); });
            const uniqueFacts = [];
            const seenF = new Set();
            for (const f of facts) {
              const txt = String(f.fact || '').trim();
              if (!txt || seenF.has(txt.toLowerCase())) continue;
              seenF.add(txt.toLowerCase());
              uniqueFacts.push(txt);
            }
            return el('article', { class: 'sm-str-card', style: 'padding:14px 16px;gap:10px' },
              el('div', { class: 'sm-str-card-hd' },
                el('b', { style: 'font-size:13.5px;line-height:1.35', text: title }),
                openBtn
              ),
              uniqueFacts.length
                ? el('ul', { class: 'sm-str-facts', style: 'gap:6px;margin:0;padding-left:16px;list-style:disc' },
                    ...uniqueFacts.slice(0, 4).map(txt => el('li', { style: 'display:list-item;font-size:12.5px;line-height:1.45;color:var(--muted)', text: txt })),
                    uniqueFacts.length > 4 ? el('li', { style: 'list-style:none;font-size:11.5px;color:var(--faint);margin-left:-16px', text: `+ ${uniqueFacts.length - 4} more facts in note` }) : null
                  )
                : el('div', { class: 'small muted', text: 'Saved note (no summary facts extracted yet).' })
            );
          })
        )
      ));
    }

    if (standaloneMems.length && st.structCat === 'all') {
      const seenS = new Set();
      const cleanStandalone = standaloneMems.filter(m => {
        const t = String(m.fact || '').trim().toLowerCase();
        if (!t || seenS.has(t)) return false;
        seenS.add(t);
        return true;
      });
      if (cleanStandalone.length) {
        sections.push(el('details', { class: 'sm-str-sec', open: true },
          el('summary', { class: 'sm-str-hd', style: 'cursor:pointer;user-select:none;list-style:none' },
            el('span', { class: 'ov-dot', style: 'background:#38bdf8' }),
            el('strong', { style: 'font-size:14px', text: 'Quick Facts' }),
            el('span', { class: 'small muted', style: 'margin-left:auto', text: `${cleanStandalone.length} facts` })
          ),
          el('div', { class: 'sm-fact-list', style: 'margin-top:10px' }, ...cleanStandalone.slice(0, 24).map(m => el('div', { class: 'sm-fact-item' },
            el('div', { class: 'sm-fact-txt', text: m.fact })
          )))
        ));
      }
    }
    structuredBox.replaceChildren(...sections);
  }

  /* ==================== SECTOR-CLUSTERED SUPERMEMORY GRAPH (0% LABEL OVERLAP) ==================== */
  function resizeSmCanvas() {
    const rect = canvasStage.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(320, Math.floor(rect.width));
    const h = Math.max(460, Math.floor(rect.height));
    if (smCanvas.width !== Math.floor(w * dpr) || smCanvas.height !== Math.floor(h * dpr)) {
      smCanvas.width = Math.floor(w * dpr);
      smCanvas.height = Math.floor(h * dpr);
      smCanvas.dataset.logicalW = String(w);
      smCanvas.dataset.logicalH = String(h);
    }
  }

  function logicalSize() {
    return {
      w: Number(smCanvas.dataset.logicalW) || 820,
      h: Number(smCanvas.dataset.logicalH) || 520,
    };
  }

  function worldToScreen(wx, wy) {
    const { w, h } = logicalSize();
    return {
      x: (wx - st.cam.x) * st.cam.zoom + w / 2,
      y: (wy - st.cam.y) * st.cam.zoom + h / 2,
    };
  }

  function screenToWorld(sx, sy) {
    const { w, h } = logicalSize();
    return {
      x: (sx - w / 2) / st.cam.zoom + st.cam.x,
      y: (sy - h / 2) / st.cam.zoom + st.cam.y,
    };
  }

  function fitSmGraph() {
    if (!st.smNodes.length) return;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const n of st.smNodes) {
      minX = Math.min(minX, n.x - 65);
      maxX = Math.max(maxX, n.x + 65);
      minY = Math.min(minY, n.y - 55);
      maxY = Math.max(maxY, n.y + 55);
    }
    const { w, h } = logicalSize();
    const spanX = Math.max(220, maxX - minX);
    const spanY = Math.max(180, maxY - minY);
    st.cam.x = (minX + maxX) / 2;
    st.cam.y = (minY + maxY) / 2;
    st.cam.zoom = Math.max(0.32, Math.min(1.25, Math.min((w - 90) / spanX, (h - 90) / spanY)));
    renderSmFrame();
  }

  function initSimulation(data) {
    const oldPos = new Map(st.smNodes.map(n => [n.id, { x: n.x, y: n.y }]));
    const rawNodes = Array.isArray(data.nodes) ? data.nodes : [];
    const docs = rawNodes.filter(n => n.type === 'document');
    const mems = rawNodes.filter(n => n.type === 'memory');

    // Compute clean radial sector centers by Space/Category
    const cats = [...new Set(docs.map(d => d.category || 'General'))];
    st.sectorCenters.clear();
    const ringR = Math.max(180, cats.length * 52);
    cats.forEach((c, idx) => {
      const ang = (idx / Math.max(cats.length, 1)) * Math.PI * 2 - Math.PI / 2;
      st.sectorCenters.set(c, {
        x: cats.length === 1 ? 0 : Math.cos(ang) * ringR,
        y: cats.length === 1 ? 0 : Math.sin(ang) * ringR,
      });
    });

    st.smMap.clear();
    const placed = [];
    const catSeen = new Map();
    docs.forEach(d => {
      const cat = d.category || 'General';
      const k = (catSeen.get(cat) || 0);
      catSeen.set(cat, k + 1);
      const sc = st.sectorCenters.get(cat) || { x: 0, y: 0 };
      const prev = oldPos.get(d.id);
      const localA = k * 2.39996;
      const localR = 38 * Math.sqrt(k + 1);
      const node = {
        ...d,
        x: prev ? prev.x : sc.x + Math.cos(localA) * localR,
        y: prev ? prev.y : sc.y + Math.sin(localA) * localR,
        tx: sc.x,
        ty: sc.y,
        vx: 0,
        vy: 0,
        radius: 30,
      };
      st.smMap.set(node.id, node);
      placed.push(node);
    });

    mems.forEach((m, idx) => {
      const prev = oldPos.get(m.id);
      const parent = m.docId ? st.smMap.get(m.docId) : null;
      const a = ((idx * 2.39996) % (Math.PI * 2));
      const node = {
        ...m,
        x: prev ? prev.x : (parent ? parent.x + Math.cos(a) * 82 : Math.cos(a) * (ringR + 90)),
        y: prev ? prev.y : (parent ? parent.y + Math.sin(a) * 82 : Math.sin(a) * (ringR + 90)),
        tx: parent ? parent.tx : 0,
        ty: parent ? parent.ty : 0,
        vx: 0,
        vy: 0,
        radius: 18,
      };
      st.smMap.set(node.id, node);
      placed.push(node);
    });

    st.smNodes = placed;
    st.smEdges = (data.edges || []).filter(e => st.smMap.has(e.source) && st.smMap.has(e.target));
    st.smHighlights = new Set(data.highlights || []);

    for (let i = 0; i < 120; i++) stepPhysics(0.72 * (1 - i / 135));
    if (!oldPos.size) fitSmGraph();
    startSimLoop(0.24);
  }

  function stepPhysics(alpha) {
    const nodes = st.smNodes;
    const N = nodes.length;
    if (!N) return;

    // 1. Strong repulsion + wide collision separation
    for (let i = 0; i < N; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < N; j++) {
        const b = nodes[j];
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 1) { dx = (Math.random() - 0.5) * 2; dy = (Math.random() - 0.5) * 2; d2 = 4; }
        const dist = Math.sqrt(d2);
        const bothDocs = a.type === 'document' && b.type === 'document';
        const rep = (bothDocs ? 6200 : 2400) * alpha / d2;
        const fx = (dx / dist) * rep;
        const fy = (dy / dist) * rep;
        a.vx -= fx; a.vy -= fy;
        b.vx += fx; b.vy += fy;

        const minSep = a.radius + b.radius + (bothDocs ? 46 : 20);
        if (dist < minSep) {
          const push = (minSep - dist) * 0.42;
          const px = (dx / dist) * push;
          const py = (dy / dist) * push;
          a.vx -= px; a.vy -= py;
          b.vx += px; b.vy += py;
        }
      }
    }

    // 2. Spring attraction along edges
    for (const e of st.smEdges) {
      const a = st.smMap.get(e.source);
      const b = st.smMap.get(e.target);
      if (!a || !b) continue;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      const targetDist = e.edgeType === 'document' ? 96 : (e.edgeType === 'updates' ? 115 : 155);
      const k = (e.edgeType === 'document' ? 0.085 : 0.04) * alpha;
      const force = (dist - targetDist) * k;
      const fx = (dx / dist) * force;
      const fy = (dy / dist) * force;
      a.vx += fx; a.vy += fy;
      b.vx -= fx; b.vy -= fy;
    }

    // 3. Sector cohesion + velocity damping
    for (const n of nodes) {
      if (st.dragNode && st.dragNode.id === n.id) {
        n.vx = 0; n.vy = 0;
        continue;
      }
      n.vx += ((n.tx || 0) - n.x) * 0.012 * alpha;
      n.vy += ((n.ty || 0) - n.y) * 0.012 * alpha;
      n.vx *= 0.55;
      n.vy *= 0.55;
      n.x += Math.max(-20, Math.min(20, n.vx));
      n.y += Math.max(-20, Math.min(20, n.vy));
    }
  }

  function startSimLoop(initialAlpha = 0.3) {
    st.simAlpha = Math.max(st.simAlpha, initialAlpha);
    if (st.simRaf) return;
    const tick = () => {
      st.simRaf = 0;
      if (st.tab !== 'graph' || st.graphSubmode !== 'canvas') return;
      if (st.simAlpha > 0.008 || st.dragNode) {
        stepPhysics(Math.max(st.simAlpha, st.dragNode ? 0.18 : 0));
        if (!st.dragNode) st.simAlpha *= 0.93;
        renderSmFrame();
        st.simRaf = requestAnimationFrame(tick);
      } else {
        st.simAlpha = 0;
        renderSmFrame();
      }
    };
    st.simRaf = requestAnimationFrame(tick);
  }

  function renderSmFrame() {
    resizeSmCanvas();
    const ctx = smCanvas.getContext('2d');
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const { w, h } = logicalSize();
    const pal = getGraphPalette();

    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.fillStyle = pal.bg;
    ctx.fillRect(0, 0, w, h);

    // Dot grid
    const gridStep = Math.max(14, 20 * st.cam.zoom);
    const offX = ((w / 2 - st.cam.x * st.cam.zoom) % gridStep + gridStep) % gridStep;
    const offY = ((h / 2 - st.cam.y * st.cam.zoom) % gridStep + gridStep) % gridStep;
    ctx.fillStyle = pal.dot;
    for (let gx = offX; gx < w; gx += gridStep) {
      for (let gy = offY; gy < h; gy += gridStep) {
        ctx.fillRect(gx, gy, 1.4, 1.4);
      }
    }

    if (!st.smNodes.length) {
      ctx.fillStyle = pal.textMuted;
      ctx.font = '13px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('No memories in this space yet — click "✦ Dream Graph" or "+ Add Memory".', w / 2, h / 2);
      ctx.restore();
      return;
    }

    const focusId = st.hoveredSmId || st.selectedSmId;
    const connected = new Set();
    if (focusId) {
      connected.add(focusId);
      for (const e of st.smEdges) {
        if (e.source === focusId) connected.add(e.target);
        if (e.target === focusId) connected.add(e.source);
      }
    }

    // 1. Draw Edges
    for (const e of st.smEdges) {
      const a = st.smMap.get(e.source);
      const b = st.smMap.get(e.target);
      if (!a || !b) continue;
      const pa = worldToScreen(a.x, a.y);
      const pb = worldToScreen(b.x, b.y);
      const isFocusedEdge = focusId && (e.source === focusId || e.target === focusId);
      const dimmed = focusId && !isFocusedEdge;

      ctx.save();
      ctx.beginPath();
      ctx.moveTo(pa.x, pa.y);
      ctx.lineTo(pb.x, pb.y);

      if (e.edgeType === 'updates') {
        ctx.strokeStyle = pal.edgeUpdates;
        ctx.lineWidth = isFocusedEdge ? 2.6 : 1.6;
        ctx.globalAlpha = dimmed ? 0.1 : 0.88;
      } else if (e.edgeType === 'derives') {
        ctx.strokeStyle = pal.edgeDerives;
        ctx.lineWidth = isFocusedEdge ? 2.4 : 1.5;
        ctx.globalAlpha = dimmed ? 0.1 : 0.82;
      } else if (e.edgeType === 'extends') {
        ctx.strokeStyle = pal.edgeExtends;
        ctx.lineWidth = isFocusedEdge ? 2.2 : 1.25;
        ctx.globalAlpha = dimmed ? 0.08 : 0.58;
      } else {
        ctx.strokeStyle = pal.edgeDoc;
        ctx.lineWidth = isFocusedEdge ? 1.8 : 1.0;
        ctx.globalAlpha = dimmed ? 0.08 : 0.62;
      }
      ctx.stroke();

      if (e.edgeType !== 'document' && !dimmed && st.cam.zoom >= 0.6) {
        const ang = Math.atan2(pb.y - pa.y, pb.x - pa.x);
        const stopR = (b.type === 'document' ? 22 : 15) * st.cam.zoom;
        const ax = pb.x - Math.cos(ang) * stopR;
        const ay = pb.y - Math.sin(ang) * stopR;
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(ax - 6.5 * Math.cos(ang - 0.42), ay - 6.5 * Math.sin(ang - 0.42));
        ctx.lineTo(ax - 6.5 * Math.cos(ang + 0.42), ay - 6.5 * Math.sin(ang + 0.42));
        ctx.closePath();
        ctx.fillStyle = ctx.strokeStyle;
        ctx.fill();
      }
      ctx.restore();
    }

    // 2. Draw Node Shapes & Record Occupied Node Boxes
    const occupiedBoxes = [];
    const visibleCandidates = [];

    for (const n of st.smNodes) {
      const p = worldToScreen(n.x, n.y);
      if (p.x < -80 || p.x > w + 80 || p.y < -80 || p.y > h + 80) continue;
      const isSel = n.id === st.selectedSmId;
      const isHov = n.id === st.hoveredSmId;
      const isHi = st.smHighlights.has(n.id);
      const isConn = focusId && connected.has(n.id);
      const dimmed = (focusId && !isConn) || (st.smHighlights.size > 0 && !isHi && !isSel);

      ctx.save();
      ctx.globalAlpha = dimmed ? 0.22 : 1.0;

      if (n.type === 'document') {
        const dw = Math.max(20, 38 * st.cam.zoom);
        const dh = Math.max(15, 28 * st.cam.zoom);
        if ((n.memoryCount || 0) > 1) {
          drawRoundedRect(ctx, p.x - dw / 2 + 3, p.y - dh / 2 + 3, dw, dh, 6 * st.cam.zoom);
          ctx.fillStyle = pal.docStack;
          ctx.strokeStyle = pal.docStroke;
          ctx.lineWidth = 1;
          ctx.fill();
          ctx.stroke();
        }
        drawRoundedRect(ctx, p.x - dw / 2, p.y - dh / 2, dw, dh, 6 * st.cam.zoom);
        ctx.fillStyle = pal.docFill;
        ctx.fill();
        ctx.lineWidth = isSel || isHov || isHi ? 2.3 : 1.4;
        ctx.strokeStyle = isSel || isHi ? pal.accent : (isHov ? pal.textPrimary : colorFor(n.category));
        ctx.stroke();

        if (st.cam.zoom >= 0.52) {
          ctx.fillStyle = colorFor(n.category);
          ctx.fillRect(p.x - dw * 0.28, p.y - dh * 0.22, dw * 0.56, Math.max(1.5, 2.2 * st.cam.zoom));
          ctx.fillStyle = pal.textMuted;
          ctx.fillRect(p.x - dw * 0.28, p.y + 1.5, dw * 0.4, Math.max(1.2, 1.8 * st.cam.zoom));
        }

        occupiedBoxes.push({ x1: p.x - dw / 2 - 2, y1: p.y - dh / 2 - 2, x2: p.x + dw / 2 + 2, y2: p.y + dh / 2 + 2 });
        if (!dimmed) {
          const prio = (isSel ? 1000 : 0) + (isHov ? 900 : 0) + (isHi ? 700 : 0) + (isConn ? 400 : 0) + Math.min(90, (n.memoryCount || 1) * 8);
          visibleCandidates.push({ node: n, px: p.x, topY: p.y + dh / 2 + 5, prio, isSel, isHov, isHi });
        }
      } else {
        const hr = Math.max(7, (isSel || isHov ? 15.5 : 12.5) * st.cam.zoom);
        drawHexagon(ctx, p.x, p.y, hr);
        ctx.fillStyle = n.isLatest === false ? pal.memFillSup : pal.memFill;
        ctx.fill();
        if (n.isLatest === false) ctx.setLineDash([3, 2]);
        ctx.lineWidth = isSel || isHov || isHi ? 2.4 : 1.6;
        ctx.strokeStyle = isSel || isHi
          ? pal.accent
          : (n.isLatest === false ? pal.memSup : (n.expiring ? pal.memExpiring : (n.recent ? pal.memRecent : pal.memStroke)));
        ctx.stroke();
        ctx.setLineDash([]);

        occupiedBoxes.push({ x1: p.x - hr - 2, y1: p.y - hr - 2, x2: p.x + hr + 2, y2: p.y + hr + 2 });
        if (!dimmed && (isSel || isHov || isHi || isConn || st.cam.zoom >= 1.15)) {
          const prio = (isSel ? 1000 : 0) + (isHov ? 900 : 0) + (isHi ? 700 : 0) + (isConn ? 350 : 0) + 10;
          visibleCandidates.push({ node: n, px: p.x, topY: p.y + hr + 5, prio, isSel, isHov, isHi });
        }
      }
      ctx.restore();
    }

    // 3. Collision-Free Label Pass (Sector Headers + Hub Document & Memory Labels — 0% overlapping text guaranteed)
    const placedLabels = [];
    if (!focusId && st.smHighlights.size === 0 && st.sectorCenters.size > 0) {
      for (const [catName, sc] of st.sectorCenters.entries()) {
        const sp = worldToScreen(sc.x, sc.y);
        const hdrY = sp.y - Math.max(46, 72 * st.cam.zoom);
        if (sp.x < 40 || sp.x > w - 40 || hdrY < 10 || hdrY > h - 42) continue;
        const labelTxt = catName.toUpperCase();
        ctx.font = '700 10px Inter, system-ui, sans-serif';
        const tw = Math.ceil(ctx.measureText(labelTxt).width) + 18;
        const th = 19;
        const cBox = { x1: sp.x - tw / 2, y1: hdrY, x2: sp.x + tw / 2, y2: hdrY + th };
        if (placedLabels.some(b => boxesOverlap(cBox, b)) || occupiedBoxes.some(b => boxesOverlap(cBox, b))) continue;
        placedLabels.push(drawLabelPill(ctx, labelTxt, sp.x, hdrY, pal, { bold: true, fontSize: 10, strokeColor: colorFor(catName) }));
      }
    }

    visibleCandidates.sort((a, b) => b.prio - a.prio);
    for (const c of visibleCandidates) {
      const n = c.node;
      const forceShow = c.isSel || c.isHov;
      const raw = n.type === 'document' ? (n.title || 'Document') : (n.fact || n.title || 'Memory');
      const maxLen = forceShow ? 38 : 22;
      const text = raw.length > maxLen ? raw.slice(0, maxLen - 1) + '…' : raw;
      const fontSize = forceShow ? 11.5 : 10.5;
      ctx.font = `${forceShow ? '600 ' : '500 '}${fontSize}px Inter, system-ui, sans-serif`;
      const tw = Math.ceil(ctx.measureText(text).width) + 16;
      const th = fontSize + 9;
      const candBox = { x1: c.px - tw / 2, y1: c.topY, x2: c.px + tw / 2, y2: c.topY + th };
      if (candBox.x1 < 6 || candBox.x2 > w - 6 || candBox.y2 > h - 36) {
        if (!forceShow) continue;
      }
      if (!forceShow) {
        if (placedLabels.some(b => boxesOverlap(candBox, b))) continue;
        if (occupiedBoxes.some(b => boxesOverlap(candBox, b))) continue;
      }
      const drawn = drawLabelPill(ctx, text, c.px, c.topY, pal, {
        bold: forceShow || c.isHi,
        fontSize,
        strokeColor: c.isSel || c.isHi ? pal.accent : null,
      });
      placedLabels.push(drawn);
    }

    ctx.restore();
  }

  function hitTestSm(clientX, clientY) {
    const rect = smCanvas.getBoundingClientRect();
    const sx = clientX - rect.left;
    const sy = clientY - rect.top;
    const wpt = screenToWorld(sx, sy);
    for (let i = st.smNodes.length - 1; i >= 0; i--) {
      const n = st.smNodes[i];
      const hitR = n.type === 'document' ? 26 : 17;
      if (Math.hypot(n.x - wpt.x, n.y - wpt.y) <= hitR) return n;
    }
    return null;
  }

  function renderInspector() {
    const node = st.smMap.get(st.selectedSmId);
    if (!node) {
      const gs = (st.smGraph && st.smGraph.stats) || {};
      inspectorBox.replaceChildren(
        el('div', { class: 'sm-ins-empty' },
          el('strong', { text: 'Knowledge Graph Inspector' }),
          el('p', { class: 'small muted', text: 'Click any Document card or Atomic Fact hexagon to inspect extracted memories, version chains, and source notes. Switch to "Structured View" above for a grouped list.' }),
          el('div', { class: 'sm-kv-list' },
            el('div', { class: 'sm-kv' }, el('span', { text: 'Documents' }), el('b', { text: String(gs.documents || 0) })),
            el('div', { class: 'sm-kv' }, el('span', { text: 'Atomic Facts' }), el('b', { text: String(gs.memories || 0) })),
            el('div', { class: 'sm-kv' }, el('span', { text: 'Updates Chains' }), el('b', { text: String(gs.updates || 0) })),
            el('div', { class: 'sm-kv' }, el('span', { text: 'Extends Links' }), el('b', { text: String(gs.extends || 0) })),
            el('div', { class: 'sm-kv' }, el('span', { text: 'Derived Insights' }), el('b', { text: String(gs.derives || 0) }))
          )
        )
      );
      return;
    }

    if (node.type === 'document') {
      const childMems = st.smNodes.filter(m => m.type === 'memory' && m.docId === node.id);
      const openDocBtn = el('button', { class: 'btn sm primary', type: 'button', text: 'Open in Vault Explorer →' });
      openDocBtn.addEventListener('click', () => {
        setTab('vault');
        openNote(node.id);
      });
      inspectorBox.replaceChildren(
        el('div', { class: 'sm-ins-head' },
          el('span', { class: 'sm-type-badge doc', text: 'DOCUMENT' }),
          el('span', { class: 'small muted', text: node.category || 'General' })
        ),
        el('h4', { class: 'sm-ins-title', text: node.title }),
        el('div', { class: 'small muted', text: `Source: ${node.source || 'vault'} · ${childMems.length} extracted facts` }),
        openDocBtn,
        el('div', { class: 'ov-rhead', style: 'margin-top:8px' }, el('strong', { text: 'Extracted Atomic Facts' })),
        el('div', { class: 'sm-rel-list' },
          ...(childMems.length ? childMems.map(m => {
            const b = el('button', { class: 'sm-rel-item', type: 'button' },
              el('span', { class: 'sm-bucket-pill', text: m.bucket || 'fact' }),
              el('span', { text: m.fact })
            );
            b.addEventListener('click', () => { st.selectedSmId = m.id; renderInspector(); renderSmFrame(); });
            return b;
          }) : [el('div', { class: 'small muted', text: 'Click "✦ Dream Graph" to extract atomic facts from this document.' })])
        )
      );
    } else {
      const relEdges = st.smEdges.filter(e => (e.source === node.id || e.target === node.id) && e.edgeType !== 'document');
      const parentDoc = node.docId ? st.smMap.get(node.docId) : null;
      const openSrcBtn = node.docId ? el('button', { class: 'btn sm', type: 'button', text: 'Open Source Note' }) : null;
      if (openSrcBtn) {
        openSrcBtn.addEventListener('click', () => { setTab('vault'); openNote(node.docId); });
      }
      const forgetBtn = el('button', { class: 'btn sm danger', type: 'button', text: 'Forget Fact' });
      forgetBtn.addEventListener('click', async () => {
        try {
          await post('/api/memory/forget', { id: node.id });
          toast('Memory fact soft-forgotten (source document preserved)');
          st.selectedSmId = '';
          await loadSuperGraph();
        } catch (e) { toast('Forget failed: ' + e.message, true); }
      });

      inspectorBox.replaceChildren(
        el('div', { class: 'sm-ins-head' },
          el('span', { class: 'sm-type-badge mem', text: node.factType === 'derived' ? 'DERIVED INSIGHT' : 'ATOMIC MEMORY' }),
          el('span', { class: 'sm-bucket-pill', text: node.bucket || 'context' })
        ),
        el('p', { class: 'sm-fact-body', text: node.fact }),
        el('div', { class: 'row', style: 'gap:6px;flex-wrap:wrap' },
          el('span', { class: 'sm-mini-tag', text: node.isStatic ? 'Static Profile' : 'Dynamic Context' }),
          el('span', { class: 'sm-mini-tag', text: node.isLatest === false ? 'Superseded' : 'Latest Truth' })
        ),
        parentDoc ? el('div', { class: 'small muted', style: 'overflow-wrap:anywhere', text: `From document: ${parentDoc.title}` }) : null,
        el('div', { class: 'row', style: 'gap:6px;flex-wrap:wrap;margin-top:4px' }, openSrcBtn, forgetBtn),
        el('div', { class: 'ov-rhead', style: 'margin-top:8px' }, el('strong', { text: 'Graph Relationships' })),
        el('div', { class: 'sm-rel-list' },
          ...(relEdges.length ? relEdges.map(e => {
            const otherId = e.source === node.id ? e.target : e.source;
            const other = st.smMap.get(otherId);
            if (!other) return null;
            const dir = e.source === node.id ? `${e.edgeType} →` : `← ${e.edgeType}`;
            const b = el('button', { class: 'sm-rel-item', type: 'button' },
              el('span', { class: `sm-edge-tag ${e.edgeType}`, text: dir }),
              el('span', { text: other.fact || other.title })
            );
            b.addEventListener('click', () => { st.selectedSmId = other.id; renderInspector(); renderSmFrame(); });
            return b;
          }) : [el('div', { class: 'small muted', text: 'Standalone atomic fact' })])
        )
      );
    }
  }

  async function loadSuperGraph() {
    try {
      const qs = new URLSearchParams();
      if (st.smSpace && st.smSpace !== 'all') qs.set('space', st.smSpace);
      if (st.smQuery) qs.set('q', st.smQuery);
      const data = await api('/api/memory/supergraph' + (qs.toString() ? '?' + qs.toString() : ''));
      st.smGraph = data;

      const cur = st.smSpace;
      const opts = [el('option', { value: 'all', text: 'All Spaces' })];
      for (const sp of (data.spaces || [])) {
        opts.push(el('option', { value: sp.name, text: `${sp.name} (${sp.count})` }));
      }
      spaceSelect.replaceChildren(...opts);
      spaceSelect.value = Array.from(spaceSelect.options).some(o => o.value === cur) ? cur : 'all';

      const gs = data.stats || {};
      statsBadge.textContent = `${gs.documents || 0} docs · ${gs.memories || 0} facts · ${gs.edges || 0} links`;
      graphCountLabel.textContent = `${gs.updates || 0} updates · ${gs.extends || 0} extends · ${gs.derives || 0} derives`;

      initSimulation(data);
      renderInspector();
      if (st.graphSubmode === 'structured') renderStructuredExplorer();
    } catch (e) {
      statsBadge.textContent = 'Supermemory error';
      toast('Could not load Memory Graph: ' + e.message, true);
    }
  }

  smCanvas.addEventListener('mousedown', ev => {
    const hit = hitTestSm(ev.clientX, ev.clientY);
    if (hit) {
      st.dragNode = { id: hit.id, startX: ev.clientX, startY: ev.clientY, moved: false };
      startSimLoop(0.2);
    } else {
      st.panDrag = { startX: ev.clientX, startY: ev.clientY, camX: st.cam.x, camY: st.cam.y, moved: false };
    }
  });

  window.addEventListener('mousemove', ev => {
    if (st.tab !== 'graph' || st.graphSubmode !== 'canvas') return;
    if (st.dragNode) {
      const node = st.smMap.get(st.dragNode.id);
      if (node) {
        if (Math.hypot(ev.clientX - st.dragNode.startX, ev.clientY - st.dragNode.startY) > 3) st.dragNode.moved = true;
        const rect = smCanvas.getBoundingClientRect();
        const wpt = screenToWorld(ev.clientX - rect.left, ev.clientY - rect.top);
        node.x = wpt.x; node.y = wpt.y;
        renderSmFrame();
      }
      return;
    }
    if (st.panDrag) {
      const dx = ev.clientX - st.panDrag.startX;
      const dy = ev.clientY - st.panDrag.startY;
      if (Math.hypot(dx, dy) > 3) st.panDrag.moved = true;
      st.cam.x = st.panDrag.camX - dx / st.cam.zoom;
      st.cam.y = st.panDrag.camY - dy / st.cam.zoom;
      renderSmFrame();
    }
  });

  window.addEventListener('mouseup', () => {
    if (st.dragNode) {
      if (!st.dragNode.moved) {
        st.selectedSmId = st.dragNode.id;
        renderInspector();
        renderSmFrame();
      }
      st.dragNode = null;
    }
    if (st.panDrag) {
      if (!st.panDrag.moved && st.tab === 'graph') {
        st.selectedSmId = '';
        renderInspector();
        renderSmFrame();
      }
      st.panDrag = null;
    }
  });

  smCanvas.addEventListener('mousemove', ev => {
    if (st.dragNode || st.panDrag) { hoverPop.hidden = true; return; }
    const hit = hitTestSm(ev.clientX, ev.clientY);
    const hid = hit ? hit.id : '';
    smCanvas.style.cursor = hit ? 'pointer' : 'grab';
    if (hid !== st.hoveredSmId) {
      st.hoveredSmId = hid;
      renderSmFrame();
    }
    if (hit) {
      const rect = canvasStage.getBoundingClientRect();
      hoverPop.hidden = false;
      hoverPop.style.left = Math.min(rect.width - 260, Math.max(8, ev.clientX - rect.left + 14)) + 'px';
      hoverPop.style.top = Math.min(rect.height - 96, Math.max(8, ev.clientY - rect.top + 14)) + 'px';
      hoverPop.replaceChildren(
        el('div', { class: 'sm-pop-k', text: hit.type === 'document' ? `DOCUMENT · ${hit.category}` : `${(hit.bucket || 'MEMORY').toUpperCase()} · ${hit.isStatic ? 'STATIC' : 'DYNAMIC'}` }),
        el('div', { class: 'sm-pop-t', text: hit.fact || hit.title })
      );
    } else {
      hoverPop.hidden = true;
    }
  });

  smCanvas.addEventListener('mouseleave', () => {
    hoverPop.hidden = true;
    if (st.hoveredSmId) { st.hoveredSmId = ''; renderSmFrame(); }
  });

  smCanvas.addEventListener('wheel', ev => {
    ev.preventDefault();
    const rect = smCanvas.getBoundingClientRect();
    const sx = ev.clientX - rect.left;
    const sy = ev.clientY - rect.top;
    const before = screenToWorld(sx, sy);
    const factor = ev.deltaY < 0 ? 1.13 : 0.88;
    st.cam.zoom = Math.max(0.28, Math.min(2.6, st.cam.zoom * factor));
    const after = screenToWorld(sx, sy);
    st.cam.x += before.x - after.x;
    st.cam.y += before.y - after.y;
    renderSmFrame();
  }, { passive: false });

  zoomInBtn.addEventListener('click', () => { st.cam.zoom = Math.min(2.6, st.cam.zoom * 1.2); renderSmFrame(); });
  zoomOutBtn.addEventListener('click', () => { st.cam.zoom = Math.max(0.28, st.cam.zoom / 1.2); renderSmFrame(); });
  fitBtn.addEventListener('click', fitSmGraph);
  relayoutBtn.addEventListener('click', () => startSimLoop(0.45));

  spaceSelect.addEventListener('change', () => { st.smSpace = spaceSelect.value; loadSuperGraph(); });
  let smSearchTimer = null;
  smSearchIn.addEventListener('input', () => {
    st.smQuery = smSearchIn.value.trim();
    clearTimeout(smSearchTimer);
    smSearchTimer = setTimeout(loadSuperGraph, 180);
  });

  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(() => {
      if (st.tab === 'graph' && st.graphSubmode === 'canvas') renderSmFrame();
      else if (st.tab === 'vault') drawGraph();
    }).observe(shell);
  }

  /* ==================== TAB 2: SUPERMEMORY USER PROFILE RENDERER ==================== */
  async function loadProfile() {
    try {
      const data = await api('/api/memory/profile');
      st.profileData = data;
      renderProfile();
    } catch (e) {
      profilePane.replaceChildren(el('div', { class: 'small muted', text: 'Could not load User Profile: ' + e.message }));
    }
  }

  function factRowEl(item, { allowForget = true, allowRestore = false } = {}) {
    const actBtn = allowRestore
      ? el('button', { class: 'btn sm', type: 'button', text: 'Restore' })
      : (allowForget ? el('button', { class: 'sm-forget-x', type: 'button', title: 'Remove this item', text: '×' }) : null);
    if (actBtn) {
      actBtn.addEventListener('click', async () => {
        try {
          await post('/api/memory/forget', { id: item.id, restore: !!allowRestore });
          toast(allowRestore ? 'Restored to profile' : 'Removed from profile');
          await loadProfile();
          if (st.smGraph) loadSuperGraph();
        } catch (e) { toast(e.message, true); }
      });
    }
    return el('div', { class: 'sm-fact-item', style: 'padding:8px 12px;align-items:center' },
      el('div', { class: 'sm-fact-txt', style: 'min-width:0;flex:1;font-size:13px;line-height:1.45', text: item.memory }),
      actBtn
    );
  }

  function renderProfile() {
    const d = st.profileData;
    if (!d || !d.profile) return;
    const p = d.profile;
    const ps = d.stats || {};
    statsBadge.textContent = `${(ps.static_facts || 0) + (ps.dynamic_facts || 0)} profile facts`;

    // Deduplicate facts cleanly into 4 human-friendly sections
    const seen = new Set();
    const groups = {
      about: [],
      preferences: [],
      projects: [],
      focus: [],
    };
    const pushClean = (targetArr, list) => {
      for (const it of (list || [])) {
        const txt = String(it && it.memory || '').trim();
        if (!txt) continue;
        const k = txt.toLowerCase();
        if (seen.has(k)) continue;
        seen.add(k);
        targetArr.push(it);
      }
    };

    const b = p.buckets || {};
    pushClean(groups.preferences, b.preferences);
    pushClean(groups.about, b.work);
    pushClean(groups.projects, b.skills);
    pushClean(groups.focus, b.goals);
    pushClean(groups.focus, p.dynamic);

    for (const it of (p.static || [])) {
      const bk = String(it.bucket || '').toLowerCase();
      if (bk === 'preferences') pushClean(groups.preferences, [it]);
      else if (bk === 'skills') pushClean(groups.projects, [it]);
      else if (bk === 'goals') pushClean(groups.focus, [it]);
      else pushClean(groups.about, [it]);
    }

    const profBadgeText = (() => {
      const meEl = document.getElementById('meAvatar');
      return (meEl && meEl.textContent && meEl.textContent.trim()) ? meEl.textContent.trim().slice(0, 3) : 'ME';
    })();
    const summaryHeader = el('div', { class: 'sm-prof-card', style: 'display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;padding:16px 20px;margin-bottom:14px' },
      el('div', { style: 'display:flex;align-items:center;gap:14px' },
        el('div', { style: 'width:44px;height:44px;border-radius:50%;background:rgba(255,145,172,.16);border:1px solid rgba(255,145,172,.35);display:grid;place-items:center;font-weight:700;font-size:15px;color:#ffd0d9', text: profBadgeText }),
        el('div', {},
          el('strong', { style: 'font-size:16px;display:block', text: 'Your Personal Profile' }),
          el('span', { class: 'small muted', text: 'Clean summary of who you are, how you work, and your preferences — automatically maintained by Atlas.' })
        )
      ),
      el('div', { class: 'row', style: 'gap:8px;flex-wrap:wrap' },
        el('span', { class: 'sm-stat-pill', text: `${groups.about.length + groups.projects.length} Core Facts` }),
        el('span', { class: 'sm-stat-pill', text: `${groups.preferences.length} Preferences` }),
        el('span', { class: 'sm-stat-pill', text: `${groups.focus.length} Current Focus` })
      )
    );

    const sectionSpecs = [
      ['About You & Work', 'Your role, background, and ongoing responsibilities.', groups.about],
      ['Preferences & Style', 'How you like Atlas to reply, format, and assist you.', groups.preferences],
      ['Projects, Tools & Stack', 'Apps, workflows, and systems you actively use.', groups.projects],
      ['Current Focus & Recent Context', 'Active tasks, goals, and recent context.', groups.focus],
    ];

    const grid = el('div', { class: 'sm-prof-split', style: 'gap:14px' },
      ...sectionSpecs.map(([title, sub, arr]) => el('div', { class: 'sm-prof-card', style: 'padding:16px 18px' },
        el('div', { class: 'sm-prof-hd' },
          el('strong', { style: 'font-size:14px', text: title }),
          el('span', { class: 'small muted', text: `${arr.length}` })
        ),
        el('p', { class: 'small muted', style: 'margin-bottom:8px', text: sub }),
        el('div', { class: 'sm-fact-list compact' },
          ...(arr.length
            ? arr.slice(0, 10).map(it => factRowEl(it))
            : [el('div', { class: 'small muted', style: 'padding:8px 0', text: 'Nothing saved in this section yet.' })])
        )
      ))
    );

    const hist = Array.isArray(d.version_history) ? d.version_history : [];
    const histDetails = hist.length ? el('details', { class: 'sm-prof-card', style: 'margin-top:12px;padding:12px 16px' },
      el('summary', { style: 'cursor:pointer;font-weight:600;font-size:13px;color:var(--muted)', text: `Updated Facts History (${hist.length})` }),
      el('div', { class: 'sm-fact-list compact', style: 'margin-top:10px' },
        ...hist.map(h => el('div', { class: 'sm-hist-row' },
          el('strong', { text: h.current }),
          el('span', { class: 'small muted', text: ` (updated from "${h.previous}")` })
        ))
      )
    ) : null;

    const forg = Array.isArray(d.forgotten) ? d.forgotten : [];
    const forgDetails = forg.length ? el('details', { class: 'sm-prof-card', style: 'margin-top:10px;padding:12px 16px' },
      el('summary', { style: 'cursor:pointer;font-weight:600;font-size:13px;color:var(--muted)', text: `Removed Items (${forg.length}) — click to restore` }),
      el('div', { class: 'sm-fact-list compact', style: 'margin-top:10px' },
        ...forg.map(f => factRowEl(f, { allowForget: false, allowRestore: true }))
      )
    ) : null;

    profilePane.replaceChildren(summaryHeader, grid, histDetails, forgDetails);
  }

  /* ==================== UNIVERSAL ADD & DREAM BUTTONS ==================== */
  addMemBtn.addEventListener('click', () => {
    st.addOpen = !st.addOpen;
    addDrawer.hidden = !st.addOpen;
    if (st.addOpen) addInput.focus();
  });
  addCloseBtn.addEventListener('click', () => { st.addOpen = false; addDrawer.hidden = true; });

  addSubmitBtn.addEventListener('click', async () => {
    const content = addInput.value.trim();
    if (!content) { toast('Enter a fact, note, or https:// URL first', true); return; }
    addSubmitBtn.disabled = true;
    addStatus.textContent = content.startsWith('http') ? 'Fetching URL & extracting atomic facts…' : 'Extracting facts & linking graph…';
    try {
      const res = await post('/api/memory/add', {
        content,
        title: addTitleIn.value.trim(),
        category: addCatIn.value.trim() || 'Saved Memory',
      }, 30000);
      const nFacts = Array.isArray(res.extracted_facts) ? res.extracted_facts.length : 0;
      toast(`Saved to Supermemory (${nFacts} atomic ${nFacts === 1 ? 'fact' : 'facts'} linked in graph)`);
      addInput.value = '';
      addTitleIn.value = '';
      addStatus.textContent = '';
      st.addOpen = false;
      addDrawer.hidden = true;
      await loadSuperGraph();
      if (st.tab === 'profile') await loadProfile();
      if (st.tree) await loadTree();
    } catch (e) {
      addStatus.textContent = '';
      toast('Add failed: ' + e.message, true);
    }
    addSubmitBtn.disabled = false;
  });

  dreamBtn.addEventListener('click', async () => {
    dreamBtn.disabled = true;
    dreamBtn.textContent = '✦ Dreaming…';
    try {
      const res = await post('/api/memory/dream', { max_docs: 90, use_llm: true }, 45000);
      toast(`Graph Dream complete: +${res.facts_extracted || 0} atomic facts, +${res.derived_insights || 0} derived insights`);
      await loadSuperGraph();
      if (st.tab === 'profile') await loadProfile();
    } catch (e) { toast('Dream failed: ' + e.message, true); }
    dreamBtn.textContent = '✦ Dream Graph';
    dreamBtn.disabled = false;
  });

  syncAllBtn.addEventListener('click', async () => {
    syncAllBtn.disabled = true; syncAllBtn.textContent = 'Syncing…';
    try {
      const r = await post('/api/memory/sync', {}, 60000);
      toast(`Synced ${r.total || 0} memories into Supermemory & Portable Vault`);
      await loadSuperGraph();
      if (st.tab === 'profile') await loadProfile();
      if (st.tab === 'vault') await loadTree();
    } catch (e) { toast('Sync failed: ' + e.message, true); }
    syncAllBtn.textContent = 'Sync Vault'; syncAllBtn.disabled = false;
  });

  /* ==================== TAB 3: OBSIDIAN VAULT EXPLORER LOGIC ==================== */
  function setMode(m) {
    st.mode = m;
    const isEdit = m === 'edit';
    readWrap.hidden = isEdit;
    editArea.hidden = !isEdit;
    saveBtn.hidden = !isEdit;
    modeBtn.textContent = isEdit ? 'Preview' : 'Edit';
    noteTitleIn.readOnly = !isEdit;
    noteCatIn.readOnly = !isEdit;
    if (isEdit) editArea.focus();
  }

  function renderTree() {
    const data = st.tree;
    if (!data) { treeBox.replaceChildren(el('div', { class: 'small muted', text: 'Loading notes…' })); return; }
    countBadge.textContent = `${data.total || 0} notes`;
    const tags = Array.isArray(data.tags) ? data.tags.slice(0, 6) : [];
    const tagKids = [];
    if (st.tag) {
      const clr = el('button', { class: 'ov-tag active', type: 'button', text: `#${st.tag} ×` });
      clr.addEventListener('click', () => { st.tag = ''; loadTree(); });
      tagKids.push(clr);
    }
    const seenShortTags = new Set();
    for (const t of tags) {
      if (t.tag === st.tag) continue;
      const cleanTag = String(t.tag || '').replace(/^topic\//i, '');
      const normTag = cleanTag.toLowerCase();
      if (!cleanTag || seenShortTags.has(normTag)) continue;
      seenShortTags.add(normTag);
      const b = el('button', { class: 'ov-tag', type: 'button', text: `#${cleanTag}` });
      b.addEventListener('click', () => { st.tag = t.tag; loadTree(); });
      tagKids.push(b);
    }
    tagBar.replaceChildren(...tagKids);
    tagBar.hidden = tagKids.length === 0;

    const rawFolders = Array.isArray(data.folders) ? data.folders : [];
    if (!rawFolders.length) {
      treeBox.replaceChildren(el('div', { class: 'small muted', style: 'padding:12px', text: 'No matching notes.' }));
      return;
    }
    const folderOrder = { 'Saved Memory': 1, 'Core Notes': 2, 'Profile': 3, 'Knowledge': 4, 'Business Brain': 5, 'Browser Notes': 6 };
    const folders = [...rawFolders].sort((a, b) => (folderOrder[a.folder] || 50) - (folderOrder[b.folder] || 50) || String(a.folder).localeCompare(String(b.folder)));

    treeBox.replaceChildren(...folders.map(f => {
      const hasActive = (f.notes || []).some(n => n.id === st.activeId);
      const open = st.openFolders.has(f.folder) || hasActive || !!st.filter || !!st.tag;
      const seenTitles = new Set();
      const uniqueNotes = [];
      for (const n of (f.notes || [])) {
        const cleanT = humanTitle(n.title);
        const normT = cleanT.toLowerCase();
        if (normT && seenTitles.has(normT) && n.id !== st.activeId) continue;
        if (normT) seenTitles.add(normT);
        uniqueNotes.push({ ...n, cleanTitle: cleanT });
      }
      uniqueNotes.sort((a, b) => a.cleanTitle.localeCompare(b.cleanTitle));
      const head = el('button', { class: 'ov-fhead', type: 'button' },
        el('span', { class: 'ov-dot', style: `background:${colorFor(f.folder)}` }),
        el('span', { class: 'ov-fname', text: humanCategory(f.folder) }),
        el('span', { class: 'ov-fcount', text: String(uniqueNotes.length) }));
      const list = el('div', { class: 'ov-flist', hidden: !open },
        ...uniqueNotes.slice(0, 100).map(n => {
          const item = el('button', { class: 'ov-nitem' + (n.id === st.activeId ? ' on' : ''), type: 'button', title: n.cleanTitle, text: n.cleanTitle });
          item.addEventListener('click', () => openNote(n.id));
          return item;
        }));
      head.addEventListener('click', () => {
        if (st.openFolders.has(f.folder)) st.openFolders.delete(f.folder);
        else st.openFolders.add(f.folder);
        list.hidden = !st.openFolders.has(f.folder);
      });
      return el('div', { class: 'ov-folder' }, head, list);
    }));
  }

  function renderNote() {
    const n = st.activeNote;
    if (!n) {
      noteTitleIn.value = '';
      noteCatIn.value = 'Saved Memory';
      noteMeta.textContent = 'Choose a note on the left or click + New Note.';
      readWrap.replaceChildren(el('div', { class: 'small muted', style: 'padding:24px;text-align:center', text: 'Select any note from your folders on the left to read or edit.' }));
      editArea.value = '';
      delBtn.hidden = true;
      connSummaryLbl.textContent = 'Connected Notes & Links (0)';
      backlinksBox.replaceChildren(el('div', { class: 'small muted', text: 'None' }));
      outgoingBox.replaceChildren(el('div', { class: 'small muted', text: 'None' }));
      return;
    }
    noteTitleIn.value = humanTitle(n.title || '');
    noteCatIn.value = n.category || 'Saved Memory';
    const cleanTags = (n.tags || []).map(t => String(t).replace(/^topic\//i, '')).filter(Boolean).slice(0, 4);
    noteMeta.textContent = humanCategory(n.category || 'General') + (cleanTags.length ? ' · #' + cleanTags.join(' #') : '');
    editArea.value = n.content || '';
    delBtn.hidden = !n.id;
    readWrap.replaceChildren(renderMarkdown(n.content || '', openByWikiLink, tag => { st.tag = tag; loadTree(); }));

    const bl = Array.isArray(n.backlinks) ? n.backlinks : [];
    const og = Array.isArray(n.outgoing) ? n.outgoing : [];
    connSummaryLbl.textContent = `Connected Notes & Links (${bl.length + og.length})`;

    backlinksBox.replaceChildren(...(bl.length ? bl.map(b => {
      const btn = el('button', { class: 'ov-lbtn', type: 'button', text: '← ' + humanTitle(b.title) });
      btn.addEventListener('click', () => openNote(b.id));
      return btn;
    }) : [el('div', { class: 'small muted', text: 'No incoming links yet' })]));

    outgoingBox.replaceChildren(...(og.length ? og.map(o => {
      const btn = el('button', { class: 'ov-lbtn' + (o.exists ? '' : ' ghost'), type: 'button', text: '→ ' + humanTitle(o.name) + (o.exists ? '' : ' (new)') });
      btn.addEventListener('click', () => o.id ? openNote(o.id) : openByWikiLink(o.name));
      return btn;
    }) : [el('div', { class: 'small muted', text: 'Use [[Note Title]] to link notes' })]));
  }

  function drawGraph() {
    const g = st.graph;
    const rect = graphCanvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const W = Math.max(300, Math.floor(rect.width || 480));
    const H = Math.max(180, Math.floor(rect.height || 200));
    if (graphCanvas.width !== Math.floor(W * dpr) || graphCanvas.height !== Math.floor(H * dpr)) {
      graphCanvas.width = Math.floor(W * dpr);
      graphCanvas.height = Math.floor(H * dpr);
    }
    const ctx = graphCanvas.getContext('2d');
    const pal = getGraphPalette();
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.fillStyle = pal.bg;
    ctx.fillRect(0, 0, W, H);
    if (!g || !Array.isArray(g.nodes) || !g.nodes.length) {
      ctx.restore();
      return;
    }

    const nodes = g.nodes.slice(0, 40);
    const pos = new Map();
    const cx = W / 2, cy = H / 2;
    const focus = st.activeId || g.focus_id;
    const others = nodes.filter(n => n.id !== focus);
    const focusNode = nodes.find(n => n.id === focus);
    if (focusNode) pos.set(focusNode.id, { x: cx, y: cy, r: 8, node: focusNode });
    others.forEach((n, idx) => {
      const angle = (idx / Math.max(others.length, 1)) * Math.PI * 2 - Math.PI / 2;
      const rx = (W * 0.36) * (st.graphMode === 'local' ? 1 : (0.45 + 0.55 * ((idx % 3) + 1) / 3));
      const ry = (H * 0.35) * (st.graphMode === 'local' ? 1 : (0.45 + 0.55 * ((idx % 3) + 1) / 3));
      pos.set(n.id, {
        x: cx + Math.cos(angle) * rx,
        y: cy + Math.sin(angle) * ry,
        r: Math.min(6, 3.8 + (n.weight || 1) * 0.6),
        node: n,
      });
    });
    st.graphNodes = Array.from(pos.values());
    st.graphLogicalW = W;
    st.graphLogicalH = H;

    for (const e of (g.edges || [])) {
      const a = pos.get(e.source), b = pos.get(e.target);
      if (!a || !b) continue;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.strokeStyle = e.kind === 'wikilink' ? 'rgba(167,139,250,0.68)' : pal.edgeDoc;
      ctx.lineWidth = e.kind === 'wikilink' ? 1.5 : 0.9;
      ctx.stroke();
    }

    const nodeBoxes = [];
    for (const p of st.graphNodes) {
      const isAct = p.node.id === focus;
      const isHov = st.hoverNode && st.hoverNode.node.id === p.node.id;
      const rad = isAct ? 8 : isHov ? p.r + 2.2 : p.r;
      ctx.beginPath();
      ctx.arc(p.x, p.y, rad, 0, Math.PI * 2);
      ctx.fillStyle = isAct ? pal.accent : colorFor(p.node.category);
      ctx.fill();
      nodeBoxes.push({ x1: p.x - rad - 2, y1: p.y - rad - 2, x2: p.x + rad + 2, y2: p.y + rad + 2 });
    }

    // Strict non-overlapping label placement on Local Note Map
    const ordered = [...st.graphNodes].sort((a, b) => {
      const pa = (a.node.id === focus ? 100 : 0) + (st.hoverNode && st.hoverNode.node.id === a.node.id ? 90 : 0);
      const pb = (b.node.id === focus ? 100 : 0) + (st.hoverNode && st.hoverNode.node.id === b.node.id ? 90 : 0);
      return pb - pa;
    });
    const drawnBoxes = [];
    for (const p of ordered) {
      const isAct = p.node.id === focus;
      const isHov = st.hoverNode && st.hoverNode.node.id === p.node.id;
      const raw = p.node.title || 'Note';
      const lbl = raw.length > 22 ? raw.slice(0, 21) + '…' : raw;
      ctx.font = `${isAct || isHov ? '600 ' : '500 '}10.5px Inter, system-ui, sans-serif`;
      const tw = Math.ceil(ctx.measureText(lbl).width) + 14;
      const th = 18;
      const ly = p.y + (isAct ? 11 : p.r + 5);
      const lx = Math.min(W - tw / 2 - 4, Math.max(tw / 2 + 4, p.x));
      const box = { x1: lx - tw / 2, y1: ly, x2: lx + tw / 2, y2: ly + th };
      if (!isAct && !isHov) {
        if (box.y2 > H - 4) continue;
        if (drawnBoxes.some(b => boxesOverlap(box, b))) continue;
        if (nodeBoxes.some(b => boxesOverlap(box, b))) continue;
      }
      const dbox = drawLabelPill(ctx, lbl, lx, Math.min(H - th - 2, ly), pal, {
        bold: isAct || isHov,
        fontSize: 10.5,
        strokeColor: isAct ? pal.accent : null,
      });
      drawnBoxes.push(dbox);
    }
    ctx.restore();
  }

  async function loadGraph() {
    try {
      const qs = st.graphMode === 'local' && st.activeId ? ('?focus=' + encodeURIComponent(st.activeId)) : '';
      st.graph = await api('/api/memory/graph' + qs);
      drawGraph();
    } catch (_) {}
  }

  async function loadTree() {
    try {
      const p = new URLSearchParams();
      if (st.filter) p.set('q', st.filter);
      if (st.tag) p.set('tag', st.tag);
      st.tree = await api('/api/memory/tree' + (p.toString() ? '?' + p.toString() : ''));
      renderTree();
      if (!st.activeId && st.tree.folders && st.tree.folders.length && st.tree.folders[0].notes.length) {
        openNote(st.tree.folders[0].notes[0].id);
      } else {
        loadGraph();
      }
    } catch (e) {
      treeBox.replaceChildren(el('div', { class: 'small muted', text: 'Could not load vault: ' + e.message }));
    }
  }

  async function openNote(id) {
    if (!id) return;
    try {
      const note = await api('/api/memory/note?id=' + encodeURIComponent(id));
      st.activeId = note.id;
      st.activeNote = note;
      setMode('read');
      renderTree();
      renderNote();
      loadGraph();
    } catch (e) { toast('Could not open note: ' + e.message, true); }
  }

  async function openByWikiLink(name) {
    try {
      const note = await api('/api/memory/note?title=' + encodeURIComponent(name));
      st.activeId = note.id;
      st.activeNote = note;
      setMode('read');
      renderTree();
      renderNote();
      loadGraph();
    } catch (_) {
      st.activeId = '';
      st.activeNote = { id: '', title: name, category: 'Core Notes', source: 'manual', tags: [], content: `# ${name}\n\n`, backlinks: [], outgoing: [] };
      renderNote();
      setMode('edit');
      toast(`Creating new linked note: ${name}`);
    }
  }

  async function saveCurrent() {
    const title = noteTitleIn.value.trim();
    const content = editArea.value.trim();
    const category = noteCatIn.value.trim() || 'Saved Memory';
    if (!title || !content) { toast('Enter a title and note content first', true); return; }
    saveBtn.disabled = true;
    try {
      const res = await post('/api/memory/note/save', { id: st.activeId || '', title, content, category }, 20000);
      st.activeId = res.id;
      st.activeNote = res.note;
      setMode('read');
      toast('Saved to Atlas Memory Vault (' + (res.vault_rel || title) + ')');
      await loadTree();
      await loadSuperGraph();
      renderNote();
    } catch (e) { toast('Save failed: ' + e.message, true); }
    saveBtn.disabled = false;
  }

  let filterTimer = null;
  filterIn.addEventListener('input', () => {
    st.filter = filterIn.value.trim();
    clearTimeout(filterTimer);
    filterTimer = setTimeout(loadTree, 160);
  });
  newBtn.addEventListener('click', () => {
    st.activeId = '';
    st.activeNote = { id: '', title: '', category: 'Core Notes', source: 'manual', tags: [], content: '# New Note\n\nWrite your memory here. Link another note with [[Welcome to Atlas Vault]] or add #tags.', backlinks: [], outgoing: [] };
    renderNote();
    setMode('edit');
    noteTitleIn.focus();
  });
  modeBtn.addEventListener('click', () => setMode(st.mode === 'edit' ? 'read' : 'edit'));
  saveBtn.addEventListener('click', saveCurrent);
  editArea.addEventListener('keydown', ev => { if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 's') { ev.preventDefault(); saveCurrent(); } });
  delBtn.addEventListener('click', async () => {
    if (!st.activeId || !window.confirm('Delete this note from Atlas Memory Vault?')) return;
    try {
      await post('/api/memory/delete', { id: st.activeId });
      toast('Note deleted (extracted memories soft-forgotten)');
      st.activeId = ''; st.activeNote = null;
      await loadTree();
      await loadSuperGraph();
      renderNote();
    } catch (e) { toast('Delete failed: ' + e.message, true); }
  });
  graphToggleBtn.addEventListener('click', () => {
    st.graphMode = st.graphMode === 'local' ? 'global' : 'local';
    graphToggleBtn.textContent = st.graphMode === 'local' ? 'Global Note Map' : 'Local Note Map';
    loadGraph();
  });
  const pickNode = ev => {
    const rect = graphCanvas.getBoundingClientRect();
    const lw = st.graphLogicalW || rect.width || 480;
    const lh = st.graphLogicalH || rect.height || 200;
    const x = (ev.clientX - rect.left) * (lw / Math.max(1, rect.width));
    const y = (ev.clientY - rect.top) * (lh / Math.max(1, rect.height));
    return st.graphNodes.find(p => Math.hypot(p.x - x, p.y - y) <= Math.max(10, p.r + 4)) || null;
  };
  graphCanvas.addEventListener('mousemove', ev => {
    const hit = pickNode(ev);
    graphCanvas.style.cursor = hit ? 'pointer' : 'default';
    if (hit !== st.hoverNode) {
      st.hoverNode = hit;
      graphTip.textContent = hit ? `${hit.node.title} (${hit.node.category})` : 'Hover or click any node to jump to that note';
      drawGraph();
    }
  });
  graphCanvas.addEventListener('click', ev => {
    const hit = pickNode(ev);
    if (hit && hit.node.id) openNote(hit.node.id);
  });

  async function refresh() {
    if (st.tab === 'graph') await loadSuperGraph();
    else if (st.tab === 'profile') await loadProfile();
    else await loadTree();
  }

  return { refresh, openNote, setTab };
}
