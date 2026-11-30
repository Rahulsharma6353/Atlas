"""Convert the complete on-disk original, never a truncated display of it."""
from pathlib import Path
import re
root=Path(__file__).resolve().parent
original=(root/'console.mjs').read_text(encoding='utf-8')
assert '[OUTPUT TRUNCATED' not in original
canvas=original[original.index('  /* ---- gateway:'):original.index("  window.addEventListener('resize', function(){});")]
# Drop simulated transit counters, preserve all PCB/chamber drawing geometry.
canvas=canvas.replace('var surge=0, gT=0, fireRate=1, spikeCt=0;', 'var surge=0, gT=0;')
canvas=canvas.replace('function fire(){ surge=Math.min(1.5,surge+0.12); spikeCt++; }','')
(root/'chamber.mjs').write_text('export function createChamber(){\nvar rm=false,gauge=100;\nvar $=id=>document.getElementById(id);\n'+original[original.index('  function fit(c)'):original.index('  /* ---- thermal sparkline')]+canvas+'\nreturn {draw(paused=false){rm=paused;cortex();}};\n}\n',encoding='utf-8')
p=root/'index.html'; html=p.read_text(encoding='utf-8')
html=re.sub(r'  <aside class="truth-banner">.*?</aside>\n','',html)
replacements={
'Autonomous Tactical Logic &amp; Analysis System':'Local Hermes Operations',
'Uplink <span':'API <span',
'<div class="chip"><i class="dot w"></i> Sector 7 Drift</div>':'<div class="chip" id="nativeChip">Native · checking</div>',
'Core Vitals <span id="vitalStamp">demo</span>':'Host Vitals <span id="vitalStamp">psutil</span>',
'Cognition Load':'CPU utilisation','Memory Lattice':'RAM utilisation','I/O Throughput':'System disk used','Coolant Pressure':'Network receive',
'Ring Segments <span>64 coils</span>':'Logical CPUs <span id="cpuCount">measured</span>',
'<span>Energised</span>':'<span>CPU threads</span>',
'<span>Offline coils</span><em>2 · 41, 58</em>':'<span>Temperature</span><em>Sensor unavailable</em>',
'Thermal Trace <span>last 90 s</span>':'CPU History <span>up to 90 samples</span>',
'Core temperature over the last ninety seconds':'Actual CPU samples collected while dashboard is open',
'<span>Core</span><em id="tempNow">':'<span>CPU</span><em id="tempNow">',
'<span>Ceiling</span><em>412.0 K</em>':'<span>Range</span><em>0–100%</em>',
'aria-label="Gateway display mode"':'aria-label="Measured data display"',
'data-mode="sync" aria-pressed="true">Sync':'data-mode="cpu" aria-pressed="true">CPU',
'data-mode="flux" aria-pressed="false">Flux':'data-mode="ram" aria-pressed="false">RAM',
'data-mode="depth" aria-pressed="false">Depth':'data-mode="disk" aria-pressed="false">Disk',
'data-mode="trust" aria-pressed="false">Trust':'data-mode="sessions" aria-pressed="false">Chats',
'<div class="stamp">Gateway <b>ATL-9</b><br>Ring segs <b id="ringlock">24 / 24</b><br>Band <b id="phase">&#947;-2</b></div>':'<div class="stamp">Atlas <b>local</b><br>Chamber <b>decorative</b><br>Data <b id="phase">waiting</b></div>',
'Gateway aperture: printed-circuit fabrication drawing with live signal traffic, held inside the ring housing, with the transit walkway leading into it':'Decorative PCB chamber artwork. Light pulses are not measured traffic.',
'<div class="cr-cap" id="coreCap">SYNC</div>':'<div class="cr-cap" id="coreCap">CPU</div>',
'<div class="cr-num" id="coreNum">96.4</div>':'<div class="cr-num" id="coreNum">—</div>',
'PERCENT APERTURE STABILITY':'MEASURED HOST UTILISATION',
'aperture open':'PCB artwork','field stable':'not a sensor','— transits/min':'motion · decorative',
'Voice Channel <span id="vstate">demo · voice disabled</span>':'Native Chat <span id="vstate">permission-safe</span>',
'<button disabled aria-disabled="true" class="engage" id="engage">◈ Engage</button>':'<button class="engage" id="engage">◈ Open Chat</button>',
'Voice channel waveform':'Measured network receive history, not microphone audio',
'Demo speed':'Motion rate','min="40" max="100" value="82"':'min="0" max="30" value="20"',
'aria-label="Core output throttle"':'aria-label="Decorative animation frames per second; zero pauses"',
'>82%</span>':'>20 fps</span>',
'<b>ATLAS:</b> Standing by. All three containment rings locked; drift in sector 7 is inside tolerance.':'Chat, streaming, new session and cancel use the embedded Hermes terminal below. Voice is unavailable in this shell: microphone permission has not been granted. No audio is captured.',
'Signal Log <span>stream</span>':'Session Activity <span>database timestamps</span>',
'Subsystems <span>14 online</span>':'Services <span id="serviceStamp">checking</span>',
'Latest session messages':'Selected messages',
'Source: /api/live · read-only':'Source: psutil + Hermes state.db',
'<div>Scale<b>1 : 1  ·  MM</b></div>':'<div>Data source<b>psutil / Hermes</b></div>',
'<div>Revision<b>9.4.1 — 2026.248</b></div>':'<div>Chamber<b>Decorative artwork</b></div>',
}
for a,b in replacements.items():
    assert a in html,a
    html=html.replace(a,b)
for old,label,title in [('link','Chat','Native Hermes chat'),('scan','Refresh','Refresh actual measurements'),('purge','Jobs','View scheduled jobs'),('archive','History','View session history'),('shield','System','View native system status'),('lock','Motion','Pause or resume decorative motion')]:
    pattern=r'<button disabled aria-disabled="true" class="gbtn" data-act="'+old+r'"[^>]*>'
    html,n=re.subn(pattern,f'<button class="gbtn" data-act="{old}" aria-pressed="false" title="{title}">',html);assert n==1
    # label within the specific button only
    html=re.sub(r'(data-act="'+old+r'".*?<i>).*?(</i>)',lambda m:m[1]+label+m[2],html,flags=re.S)
html=html.replace('</style>', '''
select,button,input{font-family:inherit}select{background:var(--ground);color:var(--copper-hot);border:1px solid var(--edge);padding:7px;max-width:100%}
.session-controls{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}.session-controls select{flex:1;min-width:100px}
.native-panel{border:1px solid var(--edge);padding:14px}.native-panel iframe{width:100%;height:640px;border:1px solid var(--edge-soft);background:var(--void)}
.native-panel[hidden]{display:none}.native-nav{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}.native-note{font-size:12px;line-height:1.6}.native-nav button{background:var(--ground);color:var(--copper);border:1px solid var(--edge);padding:8px;cursor:pointer}
.egrid b{position:relative}.egrid b::after{content:attr(data-load);font-size:8px;position:absolute;inset:5px 0;text-align:center}
#tr{line-height:1.5}.sub-row{grid-template-columns:1fr auto}.cellstat span{overflow-wrap:anywhere}.log{height:225px}.entry{grid-template-columns:58px 1fr}
</style>''')
html=html.replace('<div class="voice">','<div class="session-controls"><select id="sessionSelect" aria-label="Select Hermes session"><option value="">Loading sessions…</option></select><button class="engage" id="inspectSession">Inspect</button></div><div class="voice">')
html=html.replace('  <div class="tblock">','''  <section class="native-panel" id="nativePanel" hidden aria-label="Authenticated native Hermes controls">
    <div class="native-nav"><button data-route="/chat">Chat / new session</button><button data-route="/sessions">Sessions</button><button data-route="/cron">Scheduled jobs</button><button data-route="/system">System</button><button id="hideNative">Collapse</button></div>
    <p class="native-note">Native Hermes controls retain their own authentication and approvals. In Chat: type a prompt and press Enter to send; replies stream live. Use the native New chat control for a fresh session and Escape to interrupt only the displayed turn. Selecting a row above does not send or cancel anything. Opening a session for chat asks for confirmation; do not resume a session active in another window.</p>
    <iframe id="nativeFrame" title="Native Hermes management and streaming chat" referrerpolicy="no-referrer"></iframe>
  </section>
  <div class="tblock">''')
p.write_text(html,encoding='utf-8')
print('Preserved chamber:',len(canvas),'characters; converted complete HTML.')
