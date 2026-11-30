"""Recover from original bytes, never from displayed/truncated tool output."""
from pathlib import Path
import re, subprocess, hashlib,json,shutil
R=Path(__file__).resolve().parent
source=Path('D:/Atlas/home/attachments/atlas-blueprint-hud.html')
s=source.read_text(encoding='utf-8')
assert '[OUTPUT TRUNCATED' not in s
assert s.count('<script>')==s.count('</script>')==1
js=re.search(r'<script>(.*?)</script>',s,re.S).group(1)
(R/'original-script-check.js').write_text(js,encoding='utf-8')
subprocess.run(['node','--check',str(R/'original-script-check.js')],check=True)
# Keep the complete original markup and chamber artwork.
s=re.sub(r'<link[^>]+href="https://fonts\.[^"]+"[^>]*>\s*','',s)
s=s.replace("--f-display:'Michroma','Arial Narrow',sans-serif;","--f-display:'Arial Narrow',sans-serif;").replace("--f-data:'IBM Plex Mono',ui-monospace,monospace;","--f-data:Consolas,ui-monospace,monospace;").replace("--f-label:'Barlow Semi Condensed','Helvetica Neue',sans-serif;","--f-label:'Arial Narrow','Segoe UI',sans-serif;")
s=s.replace('<title>Atlas Core</title>','<title>Atlas Dashboard — Blueprint HUD</title>')
s=s.replace('<div class="bay">','''<aside class="truth-banner"><strong>BLUEPRINT DESIGN DEMO</strong> · Chamber, vitals, thermal trace, logs and subsystems below are simulated artwork — not machine telemetry. Mock actions and voice are disabled.</aside>
  <section class="live-strip" aria-label="Real local session metadata"><strong id="liveStatus">Connecting to local telemetry…</strong><span>Sessions <b id="liveSessions">—</b></span><span>Profile <b id="liveProfile">—</b></span><span>Latest session messages <b id="liveMessages">—</b></span><span>Tool calls <b id="liveTools">—</b></span><small id="liveSample">Source: /api/live · read-only</small></section>
  <div class="bay">''')
s=s.replace('id="vitalStamp">live','id="vitalStamp">demo').replace('id="vstate">idle — listening','id="vstate">demo · voice disabled')
s=s.replace('<label for="thr">Output</label>','<label for="thr">Demo speed</label>')
s=re.sub(r'<button class="gbtn"', '<button disabled aria-disabled="true" class="gbtn"',s)
s=s.replace('<button class="engage" id="engage">','<button disabled aria-disabled="true" class="engage" id="engage">')
s=s.replace('  var rm = window.matchMedia', '  var rm = window.matchMedia',1)
s=s.replace("  var $ = function(id)","  var nativeInterval=window.setInterval.bind(window);\n  function setInterval(fn,ms){return nativeInterval(function(){if(!document.hidden&&!rm)fn();},ms);}\n  var $ = function(id)")
s=s.replace('clock(); setInterval(clock,1000);','clock(); nativeInterval(function(){if(!document.hidden)clock();},1000);')
s=s.replace("document.querySelector('.spin-a').style.animationDuration=(26/s).toFixed(1)+'s';", "var spinA=document.querySelector('.spin-a'); if(spinA)spinA.style.animationDuration=(26/s).toFixed(1)+'s';")
s=s.replace("document.querySelector('.spin-b').style.animationDuration=(17/s).toFixed(1)+'s';", "var spinB=document.querySelector('.spin-b'); if(spinB)spinB.style.animationDuration=(17/s).toFixed(1)+'s';")
s=s.replace('    c.width=r.width*d; c.height=r.height*d;', '''    var width=Math.round(r.width*d), height=Math.round(r.height*d);
    if(c.width!==width||c.height!==height){c.width=width;c.height=height;window.atlasMotion.resizes++;}''')
start=s.index('  function loop(){');end=s.index('\n})();',start)
s=s[:start]+'''  var media=window.matchMedia('(prefers-reduced-motion: reduce)');
  var frame=0,lastFrame=0;
  window.atlasMotion={frames:0,resizes:0};
  function loop(time){
    frame=0;
    if(media.matches!==rm){motion();return;}
    if(document.hidden||rm)return;
    if(time-lastFrame>=1000/30){
      lastFrame=time; fireAcc+=fireRate;while(fireAcc>=1){fire();fireAcc-=1;}
      cortex();wave();window.atlasMotion.frames++;
    }
    frame=requestAnimationFrame(loop);
  }
  function motion(){
    rm=media.matches;cancelAnimationFrame(frame);frame=0;
    var paused=document.hidden||rm;document.body.dataset.motion=paused?'paused':'running';
    if(document.hidden)return;
    thermal();cortex();wave();
    if(!paused)frame=requestAnimationFrame(loop);
  }
  document.addEventListener('visibilitychange',motion);
  media.addEventListener('change',motion);
  window.addEventListener('resize',function(){if(!document.hidden){thermal();cortex();wave();}});
  motion();
  var liveBusy=false;
  async function live(){
    if(document.hidden||liveBusy)return;liveBusy=true;
    try{
      var response=await fetch('/api/live',{cache:'no-store',signal:AbortSignal.timeout(5000)});
      if(!response.ok)throw Error('HTTP '+response.status);
      var data=await response.json();if(!data.ok)throw Error('Telemetry unavailable');
      var latest=data.sessions&&data.sessions[0];
      $('liveStatus').textContent='LIVE · LOCAL SESSION METADATA';
      $('liveSessions').textContent=String(data.session_count);
      $('liveProfile').textContent=data.profile;
      $('liveMessages').textContent=latest?String(latest.message_count):'—';
      $('liveTools').textContent=latest?String(latest.tool_call_count):'—';
      $('liveSample').textContent='Read-only · sampled '+new Date(data.sampled_at*1000).toLocaleTimeString();
    }catch(error){$('liveStatus').textContent='OFFLINE · prior metadata stale';}
    finally{liveBusy=false;}
  }
  live();nativeInterval(live,5000);document.addEventListener('visibilitychange',live);
'''+s[end:]
s=s.replace('</style>','''
.truth-banner{padding:9px 12px;border:1px solid #F2B21C;color:#f5d380;background:#172535;font-size:12px;line-height:1.5}
.live-strip{display:flex;flex-wrap:wrap;gap:9px 20px;padding:9px 12px;border:1px solid var(--edge);color:var(--ash);font-size:11px}.live-strip strong{color:var(--good)}.live-strip b{color:var(--copper-hot)}.live-strip small{margin-left:auto}
.gbtn:disabled,.engage:disabled{cursor:not-allowed;opacity:.48}.gbtn:disabled:hover::after{animation:none}
body[data-motion="paused"] *,body[data-motion="paused"] *::before,body[data-motion="paused"] *::after{animation-play-state:paused!important;transition:none!important}
.voice{grid-template-columns:auto minmax(30px,1fr);gap:10px}.throttle{grid-column:1/-1;justify-content:flex-end}.cr-unit{max-width:210px;font-size:9px}
@media(max-width:800px){.topbar{flex-wrap:wrap}.mark{flex-wrap:wrap}.frame{padding:22px}.deck{width:100%}.slab{padding:12px}.chipset{gap:4px}.live-strip small{margin-left:0}}
</style>''',1)
js=re.search(r'<script>(.*?)</script>',s,re.S).group(1)
(R/'repaired-hud-script.js').write_text(js,encoding='utf-8')
subprocess.run(['node','--check',str(R/'repaired-hud-script.js')],check=True)
assert '[OUTPUT TRUNCATED' not in s and s.rstrip().endswith('</html>')
if not (R/'renderer-regression-red.json').exists():shutil.copy2(R/'renderer-regression.json',R/'renderer-regression-red.json')
backup=R/'backups'/'corruption-repair-20260906-135201'/'console.mjs'
if not backup.exists():shutil.copy2(R/'console.mjs',backup)
(R/'console.mjs').write_text(js,encoding='utf-8')
s=re.sub(r'<script>.*?</script>','<script type="module" src="/console.mjs"></script>',s,flags=re.S)
(R/'index.html').write_text(s,encoding='utf-8')
print(json.dumps({'restored_from':str(source),'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'bytes_written':(R/'index.html').stat().st_size,'syntax':'passed'}))
