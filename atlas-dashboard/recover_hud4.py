"""Recover full artwork directly from authoritative attachment; never tool output."""
from pathlib import Path
import re,hashlib,json
r=Path(__file__).resolve().parent
src=Path('D:/Atlas/home/attachments/atlas-blueprint-hud-4.html')
h=src.read_text(encoding='utf-8')
script=re.search(r'<script>([\s\S]*?)</script>',h)[1]
art=script[script.index('  /* ---- gateway:'):script.index("  window.addEventListener('resize', function(){});")]
fit=script[script.index('  function fit(c)'):script.index('  /* ---- thermal sparkline') ] if '  /* ---- thermal sparkline' in script else ''
# Fit is a self-contained helper before the thermal simulation.
start=script.index('  function fit(c)'); end=script.index('\n  }',start)+4
fit=script[start:end]
(r/'chamber.mjs').write_text('export function createChamber(){\nvar rm=false,gauge=96;\nvar $=id=>document.getElementById(id);\n'+fit+'\n'+art+'\nreturn {draw(paused=false){rm=paused;cortex();}};\n}\n',encoding='utf-8')
h=re.sub(r'<link[^>]*>\n?','',h)
h=re.sub(r'<script>[\s\S]*?</script>','<script type="module" src="/console.mjs"></script>',h)
replacements={
'<title>Atlas Core</title>':'<title>Atlas Dashboard</title>',
'Autonomous Tactical Logic &amp; Analysis System':'Local Hermes Operations',
'Uplink <span':'API <span',
'<div class="chip"><i class="dot w"></i> Sector 7 Drift</div>':'<div class="chip" id="nativeChip">Native · checking</div>',
'Core Vitals <span id="vitalStamp">live</span>':'Host Vitals <span id="vitalStamp">waiting</span>',
'Cognition Load':'CPU utilisation','Memory Lattice':'RAM utilisation','I/O Throughput':'Atlas disk used','Coolant Pressure':'Network receive',
'Ring Segments <span>64 coils</span>':'Logical CPUs <span>measured load</span>',
'<span>Energised</span>':'<span>CPU threads</span>',
'<span>Offline coils</span><em>2 · 41, 58</em>':'<span>Temperature</span><em>Sensor unavailable</em>',
'Thermal Trace <span>last 90 s</span>':'CPU History <span id="sampleCount">awaiting samples</span>',
'Core temperature over the last ninety seconds':'Measured CPU history collected while dashboard is open',
'<span>Core</span><em id="tempNow">':'<span>CPU</span><em id="tempNow">',
'<span>Ceiling</span><em>412.0 K</em>':'<span>Range</span><em>0–100%</em>',
'Gateway display mode':'Measured data display',
'data-mode="sync"':'data-mode="cpu"','>Sync</button>':'>CPU</button>',
'data-mode="flux"':'data-mode="ram"','>Flux</button>':'>RAM</button>',
'data-mode="depth"':'data-mode="disk"','>Depth</button>':'>Disk</button>',
'data-mode="trust"':'data-mode="sessions"','>Trust</button>':'>Chats</button>',
'<div class="stamp">Gateway <b>ATL-9</b><br>Ring segs <b id="ringlock">24 / 24</b><br>Band <b id="phase">&#947;-2</b></div>':'<div class="stamp">Atlas <b>local</b><br>Chamber <b>decorative</b><br>Data <b id="phase">waiting</b></div>',
'Gateway aperture: printed-circuit fabrication drawing with live signal traffic, held inside the ring housing, with the transit walkway leading into it':'Decorative PCB chamber and walkway artwork; light pulses are not measured traffic',
'<div class="cr-cap" id="coreCap">SYNC</div>':'<div class="cr-cap" id="coreCap">CPU</div>',
'<div class="cr-num" id="coreNum">96.4</div>':'<div class="cr-num" id="coreNum">—</div>',
'PERCENT APERTURE STABILITY':'MEASURED HOST UTILISATION',
'aperture open':'PCB artwork','field stable':'not a sensor','— transits/min':'motion · decorative',
'Voice Channel <span id="vstate">idle — listening</span>':'Network History <span id="vstate">receive · measured</span>',
'◈ Engage':'◈ Sessions','Voice channel waveform':'Measured network receive history; not microphone audio',
'<label for="thr">Output</label>':'<label for="thr">Motion</label>',
'min="40" max="100" value="82"':'min="0" max="30" value="20"',
'Core output throttle':'Decorative animation FPS; zero pauses',
'>82%</span>':'>20 fps</span>',
'<b>ATLAS:</b> Standing by. All three containment rings locked; drift in sector 7 is inside tolerance.':'Local read-only telemetry. Session inspection never sends, resumes or interrupts a conversation.',
'Signal Log <span>stream</span>':'Recent Sessions <span>database timestamps</span>',
'Subsystems <span>14 online</span>':'Services <span id="serviceStamp">checking</span>',
'<div>Scale<b>1 : 1  ·  MM</b></div>':'<div>Data source<b>psutil / Hermes</b></div>',
'<div>Revision<b>9.4.1 — 2026.248</b></div>':'<div>Chamber<b>Decorative artwork</b></div>',
'System Diagnostics':'Measured System Diagnostics',
}
for a,b in replacements.items():
 assert a in h,a
 h=h.replace(a,b)
for act,label in [('link','Sessions'),('scan','Refresh'),('purge','Jobs'),('archive','Export'),('shield','System'),('lock','Motion')]:
 pat=r'(<button class="gbtn" data-act="'+act+r'"[\s\S]*?</button>)'
 match=re.search(pat,h)[1]
 new=re.sub(r'title="[^"]*"','title="'+label+'"',match)
 new=re.sub(r'<i>.*?</i>','<i>'+label+'</i>',new)
 new=new.replace('aria-pressed="true"','aria-pressed="false"')
 h=h.replace(match,new)
h=h.replace('<div class="mod stage">','<div class="mod stage" title="Decorative chamber artwork from the supplied HUD-4. Only the labelled numerical readout is measured.">')
h=h.replace('</style>','</style><link rel="stylesheet" href="/console.css">')
h=h.replace('  <div class="tblock">','''  <section class="mod operations" id="operations" aria-label="Read-only operations">
    <h2>Local Operations <span id="liveStatus">Connecting</span></h2>
    <div class="opsbar"><button data-view="sessions">Sessions</button><button data-view="jobs">Scheduled jobs</button><button data-view="system">System</button><span id="notice" role="status"></span></div>
    <div id="sessionsView"><label for="sessionSearch">Search visible sessions</label><input id="sessionSearch" type="search" placeholder="Title, model or session ID"><span id="searchStatus"></span>
    <div class="session-layout"><div><div id="sessionList"></div><div class="opsbar"><button id="prevPage">Previous</button><button id="nextPage">Next</button></div></div><div><h3>Selected session metadata</h3><dl id="sessionDetail">Select a session to inspect its recorded metadata.</dl><p>No chat bridge is installed here. Use Hermes Desktop's session list to continue a conversation. This viewer never sends messages.</p></div></div></div>
    <div id="jobsView" hidden><p>Read-only native cron metadata. No job is run or modified here.</p><div id="jobsList"></div></div>
    <div id="systemView" hidden><div id="systemDetails"></div></div>
  </section>
  <div class="tblock">''')
(r/'index.html').write_text(h,encoding='utf-8')
(r/'hud4-provenance.json').write_text(json.dumps({'source':str(src),'sha256':hashlib.sha256(src.read_bytes()).hexdigest(),'chamber_characters':len(art),'artwork_exact_substring':art in (r/'chamber.mjs').read_text(encoding='utf-8')},indent=2))
print('Recovered',len(art),'characters of exact chamber artwork')
