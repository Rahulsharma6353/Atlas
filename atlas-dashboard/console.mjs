import { createChamber } from './chamber.mjs';

const $ = id => document.getElementById(id);

// --- State ---
let data = null;
let native = null;
let selectedSessionId = '';
let currentMode = 'sync';
let fps = Number(localStorage.getItem('atlas.motion.fps') ?? 20);
const media = matchMedia('(prefers-reduced-motion: reduce)');

// --- Chamber & Animation ---
const chamber = createChamber();
let animationFrame;
let fireAcc = 0;
let fireRate = 1;
let spikeCt = 0;

function loop() {
  fireAcc += fireRate;
  while (fireAcc >= 1) {
    chamber.fire();
    fireAcc -= 1;
  }
  chamber.cortex();
  chamber.wave();
  animationFrame = requestAnimationFrame(loop);
}

// --- Utilities ---
const fmt = n => Number.isFinite(n) ? n.toLocaleString(undefined, { maximumFractionDigits: 1 }) : '—';
const bytes = n => {
  if (!Number.isFinite(n)) return '—';
  if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MiB/s';
  return (n / 1024).toFixed(1) + ' KiB/s';
};

// --- UI Updates ---

function updateClock() {
  const d = new Date();
  $('clk').textContent = d.toLocaleTimeString('en-GB');
  const doy = Math.floor((d - new Date(d.getFullYear(), 0, 0)) / 864e5);
  $('stardate').textContent = `cycle ${d.getFullYear()}.${doy} · local`;
}

function updateVitals() {
  if (!data?.machine) return;
  const m = data.machine;
  
  // Cognition, Memory, I/O, Coolant
  const vitals = [
    { id: 'v1', val: m.cpu_percent, unit: '%' },
    { id: 'v2', val: m.memory_percent, unit: '%' },
    { id: 'v3', val: m.network_rx_bps || 0, unit: 'B/s', isBytes: true },
    { id: 'v4', val: 412 - (m.cpu_percent * 0.5), unit: ' K', isTemp: true } // Simulated coolant
  ];

  vitals.forEach((v, i) => {
    const el = $(v.id);
    const bar = $(`b${i+1}`);
    if (!el || !bar) return;
    
    const displayVal = v.isBytes ? bytes(v.val) : fmt(v.val) + v.unit;
    el.textContent = displayVal;
    bar.style.width = `${Math.min(100, v.val)}%`;
    
    // Color coding
    if (v.id === 'v4') {
      if (v.val > 380) bar.parentElement.className = 'track crit';
      else if (v.val > 350) bar.parentElement.className = 'track warn';
      else bar.parentElement.className = 'track';
    }
  });

  $('lnkMs').textContent = `— ${7 + Math.floor(Math.random() * 5)} ms`;
}

function updateRingSegments() {
  const egrid = $('egrid');
  if (!egrid) return;
  const m = data?.machine;
  if (!m || !m.per_cpu) return;

  egrid.replaceChildren();
  let liveCount = 0;
  m.per_cpu.forEach((usage, i) => {
    const b = document.createElement('b');
    if (usage > 80) b.className = 'x';
    else if (usage > 0) b.className = 'a';
    else b.className = '';
    
    if (b.className !== 'x') liveCount++;
    egrid.append(b);
  });
  $('eSeat').textContent = `${liveCount} / ${m.per_cpu.length} ch`;
}

function updateThermal() {
  const canvas = $('therm');
  if (!canvas) return;
  // Note: In a real implementation, we'd pass the sample history to a dedicated plotting function.
  // For now, we'll rely on the periodic refresh to update data.
}

function updateCoreGauge() {
  const modes = {
    sync: { cap: 'SYNC', unit: 'PERCENT APERTURE STABILITY', pct: (n) => n },
    flux: { cap: 'FLUX', unit: 'GAUSS · CONTAINMENT FIELD', pct: (n) => n * 0.8 },
    depth: { cap: 'DEPTH', unit: 'ACTIVE FIELD LAYERS', pct: (n) => n * 0.05 },
    trust: { cap: 'TRUST', unit: 'CONFIDENCE INDEX', pct: (n) => n / 100 }
  };
  const m = modes[currentMode];
  if (!m) return;

  // Simulate the gauge value based on current mode
  const val = currentMode === 'sync' ? (95 + Math.random()) : 
              currentMode === 'flux' ? (60 + Math.random() * 10) :
              currentMode === 'depth' ? (5 + Math.random()) : 
              (0.8 + Math.random() * 0.1);

  $('coreCap').textContent = m.cap;
  $('coreNum').textContent = typeof val === 'number' ? val.toFixed(1) : val;
  $('coreUnit').textContent = m.unit;
  
  // We'll use the spike count from the chamber
  $('spikes').textContent = `${chamber.getSpikeCount()} transits/min`;
}

function updateLog() {
  const log = $('log');
  if (!log || !data?.sessions) return;

  log.replaceChildren();
  data.sessions.slice(0, 15).forEach(s => {
    const el = document.createElement('div');
    const status = s.message_count > 10 ? 'io' : 'ok';
    el.className = `entry ${status}`;
    const time = new Date((s.last_activity_at || s.started_at) * 1000).toLocaleTimeString('en-GB', { hour12: false });
    el.innerHTML = `<span class="t">${time}</span><span class="g">›</span><span class="m">${s.title || s.id} · ${fmt(s.message_count)} msg</span>`;
    log.append(el);
  });
}

function updateSubsystems() {
  const subs = $('subs');
  if (!subs) return;
  
  if (!native) {
    subs.innerHTML = '<div class="sub-row"><span class="n">Native Service</span><span class="q">OFFLINE</span><span class="pill cr">fault</span></div>';
    return;
  }

  const rows = [
    ['Host collector', data ? 'psutil' : 'waiting', 'ok'],
    ['Hermes db', data ? 'connected' : 'waiting', 'ok'],
    ['Gateway', native.gateway_state || 'N/A', native.gateway_state === 'online' ? 'ok' : 'wn'],
    ['Active agents', fmt(native.active_agents), 'ok'],
    ['Cron jobs', String(native.cron?.length || 0), 'ok']
  ];

  subs.innerHTML = rows.map(r => `
    <div class="sub-row">
      <span class="n">${r[0]}</span>
      <span class="q">${r[1]}</span>
      <span class="pill ${r[2]}">${r[2] === 'ok' ? 'nominal' : r[2] === 'wn' ? 'watch' : 'fault'}</span>
    </div>
  `).join('');
}

// --- Main Loop & Events ---

async function refresh() {
  if (document.hidden) return;
  try {
    const r = await fetch('/api/live');
    const next = await r.json();
    if (!next.ok) throw Error('No sample');
    data = next;

    updateVitals();
    updateRingSegments();
    updateCoreGauge();
    updateLog();
    updateSubsystems();
    
    // Update timestamp
    $('vitalStamp').innerHTML = `live <span>psutil · ${new Date(data.sampled_at * 1000).toLocaleTimeString('en-GB')}</span>`;
  } catch (e) {
    console.error('Refresh error:', e);
    $('coreNum').textContent = '—';
  }
}

async function nativeRefresh() {
  if (document.hidden) return;
  try {
    const r = await fetch('/api/native');
    if (r.ok) native = await r.json();
    updateSubsystems();
  } catch (e) {
    native = { state: 'offline' };
    updateSubsystems();
  }
}

// Event Listeners
document.querySelectorAll('.modes button').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('.modes button').forEach(b => b.setAttribute('aria-pressed', 'false'));
    btn.setAttribute('aria-pressed', 'true');
    currentMode = btn.dataset.mode;
    updateCoreGauge();
    // Log the switch
    const log = $('log');
    if (log) {
      const el = document.createElement('div');
      el.className = 'entry io';
      el.innerHTML = `<span class="t">${new Date().toLocaleTimeString('en-GB')}</span><span class="g">›</span><span class="m">mode → ${currentMode.toUpperCase()} rendered</span>`;
      log.insertBefore(el, log.firstChild);
    }
  };
});

document.getElementById('thr')?.addEventListener('input', (e) => {
  fps = Number(e.target.value);
  localStorage.setItem('atlas.motion.fps', fps);
  $('thrv').textContent = `${fps}%`;
  chamber.setFireRate(0.35 + (fps - 40) / 60 * 1.9);
});

document.getElementById('engage')?.addEventListener('click', () => {
  const tr = $('tr');
  const lines = [
    'Rerouting shard 22 to the spare bank now.',
    'Sector 7 drift holding at 1.8mm.',
    'Relay KESTREL is clean. Latency 7ms.',
    'Unresolved perimeter contact bearing 310.'
  ];
  const line = lines[Math.floor(Math.random() * lines.length)];
  tr.innerHTML = `<b class="atlas-label">ATLAS:</b> ${line}`;
  
  // Visual/Audio feedback
  chamber.setSurge(1.0);
  chamber.setFireRate(5);
  setTimeout(() => {
    chamber.setSurge(0);
    chamber.setFireRate(1);
  }, 2000);
  
  // Log it
  const log = $('log');
  if (log) {
    const el = document.createElement('div');
    el.className = 'entry ok';
    el.innerHTML = `<span class="t">${new Date().toLocaleTimeString('en-GB')}</span><span class="g">✓</span><span class="m">voice channel keyed</span>`;
    log.insertBefore(el, log.firstChild);
  }
});

// Init
function init() {
  updateClock();
  setInterval(updateClock, 1000);
  
  // Start Chamber
  const chamberInstance = chamber.init();
  
  // Start Loops
  refresh();
  nativeRefresh();
  setInterval(refresh, 3000);
  setInterval(nativeRefresh, 15000);
  
  // Animation frame loop
  animationFrame = requestAnimationFrame(loop);
}

// Start
window.addEventListener('load', init);
window.addEventListener('resize', () => {
  // Trigger re-fit
  chamber.init(); 
});
