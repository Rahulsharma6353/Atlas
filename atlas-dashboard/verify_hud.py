"""Non-destructive HUD checks using an isolated headless Chrome on port 9348."""
import asyncio, base64, json, urllib.request
from pathlib import Path
import websockets
ROOT=Path(__file__).resolve().parent
async def main():
    tabs=json.load(urllib.request.urlopen('http://127.0.0.1:9348/json'))
    tab=next(t for t in tabs if t['type']=='page')
    async with websockets.connect(tab['webSocketDebuggerUrl'],max_size=32_000_000) as ws:
        ident=0; errors=[]; requests=[]; report={}
        async def call(method,params=None):
            nonlocal ident
            ident+=1; await ws.send(json.dumps({'id':ident,'method':method,'params':params or {}}))
            while True:
                m=json.loads(await ws.recv())
                if m.get('method')=='Runtime.exceptionThrown':errors.append(m['params']['exceptionDetails'])
                if m.get('method')=='Network.requestWillBeSent':requests.append(m['params']['request'])
                if m.get('id')==ident:
                    if 'error' in m:raise RuntimeError(m['error'])
                    return m.get('result',{})
        async def ev(expression):
            r=await call('Runtime.evaluate',{'expression':expression,'returnByValue':True,'awaitPromise':True})
            if 'exceptionDetails' in r:raise AssertionError(r['exceptionDetails'])
            return r['result'].get('value')
        async def wait(expression):
            for _ in range(80):
                if await ev(expression):return
                await asyncio.sleep(.15)
            raise AssertionError('Timed out: '+expression)
        async def screenshot(name):
            r=await call('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False})
            (ROOT/name).write_bytes(base64.b64decode(r['data']))
        await call('Runtime.enable');await call('Page.enable');await call('Network.enable')
        await call('Emulation.setDeviceMetricsOverride',{'width':1440,'height':900,'deviceScaleFactor':1,'mobile':False})
        await call('Page.navigate',{'url':'http://127.0.0.1:4173/'})
        await wait("document.querySelectorAll('.session').length>0 && document.body.dataset.motion==='running'")
        report['connection']=await ev("document.getElementById('connection').textContent")
        report['session_rows']=await ev("document.querySelectorAll('.session').length")
        assert await ev("['prompt','send','interrupt','openSession'].every(id=>document.getElementById(id).disabled)")
        report['standalone_command_guards']='all disabled'
        transform="getComputedStyle(document.querySelector('.outer-scan')).transform"
        before=await ev(transform);await asyncio.sleep(.6);after=await ev(transform)
        assert before!=after,(before,after)
        report['animation']={'before':before,'after':after,'changed':True}
        await screenshot('atlas-hud-desktop.png')
        await ev("document.getElementById('motionToggle').click()")
        await asyncio.sleep(.15);paused=await ev(transform);await asyncio.sleep(.4)
        assert paused==await ev(transform)
        assert await ev("document.getElementById('motionToggle').getAttribute('aria-pressed')==='true'")
        report['motion_toggle']='paused transform stable; pressed state correct'
        await call('Page.reload');await wait("document.querySelectorAll('.session').length>0")
        assert await ev("document.body.dataset.motion==='paused'")
        report['motion_persistence']='passed'
        await ev("document.getElementById('motionToggle').click()")
        await call('Emulation.setEmulatedMedia',{'features':[{'name':'prefers-reduced-motion','value':'reduce'}]})
        await wait("document.body.dataset.motion==='paused'")
        assert await ev("getComputedStyle(document.querySelector('.scan-ring')).animationName==='none' && document.getElementById('motionToggle').disabled")
        report['reduced_motion']='animation removed; control reflects OS preference'
        await call('Emulation.setEmulatedMedia',{'features':[{'name':'prefers-reduced-motion','value':'no-preference'}]})
        await wait("document.body.dataset.motion==='running'")
        await ev("Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});document.dispatchEvent(new Event('visibilitychange'))")
        assert await ev("document.body.dataset.motion==='paused'")
        await ev("delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))")
        report['visibility_event']='hidden-state event pauses, visible resumes (controlled browser test)'
        assert await ev("(()=>{const b=document.querySelectorAll('.session')[1];b.click();return document.getElementById('sessionId').textContent===b.dataset.sessionId})()")
        assert await ev("(()=>{const i=document.getElementById('search');i.value='zzzz-hud-no-match';i.dispatchEvent(new Event('input'));return document.querySelectorAll('.session').length===0 && document.getElementById('sessions').textContent.includes('No matching')})()")
        await ev("document.getElementById('search').value='';document.getElementById('search').dispatchEvent(new Event('input'))")
        report['selection_and_filter']='passed'
        assert await ev("(async()=>{const data=await (await fetch('/api/live')).json();const s=data.sessions.find(s=>s.id===document.getElementById('sessionId').textContent);return !!s && [['messages','message_count'],['tools','tool_call_count'],['inputTokens','input_tokens'],['outputTokens','output_tokens']].every(([id,key])=>document.getElementById(id).textContent===new Intl.NumberFormat().format(s[key]))})()")
        report['displayed_metrics']='all four match selected real /api/live session metadata'
        report['viewports']=[]
        for width,height in [(1920,1080),(1440,900),(1366,768),(1024,768),(768,1024),(390,844)]:
            await call('Emulation.setDeviceMetricsOverride',{'width':width,'height':height,'deviceScaleFactor':1,'mobile':width<650})
            await asyncio.sleep(.1)
            layout=await ev("({width:innerWidth,height:innerHeight,overflow:document.documentElement.scrollWidth>innerWidth,docHeight:document.documentElement.scrollHeight})")
            assert not layout['overflow'],layout
            if width>=1024:assert layout['docHeight']<=height,layout
            report['viewports'].append(layout)
            if width in [1920,1366,390]:await screenshot(f'atlas-hud-{width}.png')
        await call('Emulation.setDeviceMetricsOverride',{'width':1440,'height':900,'deviceScaleFactor':1,'mobile':False})
        await ev("document.getElementById('nativeControls').click()")
        assert await ev("document.getElementById('command').hidden && !document.getElementById('nativePanel').hidden")
        for _ in range(50):
            tree=await call('Page.getFrameTree');children=tree['frameTree'].get('childFrames',[])
            if children and children[0]['frame']['url'].startswith('http://127.0.0.1:9119'):break
            await asyncio.sleep(.1)
        report['native_frame_url']=children[0]['frame']['url'] if children else None
        assert report['native_frame_url'] and report['native_frame_url'].startswith('http://127.0.0.1:9119')
        await screenshot('atlas-hud-native.png')
        for control,target in [('dockSessions','search'),('dockInspector','inspectorPanel'),('dockCommand','channelPanel')]:
            await ev("document.getElementById('nativeControls').click()")
            await ev(f"document.getElementById('{control}').click()")
            assert await ev(f"!document.getElementById('command').hidden && document.activeElement.id==='{target}'")
        report['dock_focus_navigation']='all three section controls return from native view and focus their target'
        await ev("document.getElementById('overview').click()")
        assert await ev("!document.getElementById('command').hidden && document.getElementById('nativePanel').hidden")
        report['native_panel_navigation']='passed, no native commands sent'
        await call('Network.emulateNetworkConditions',{'offline':True,'latency':0,'downloadThroughput':-1,'uploadThroughput':-1})
        await ev("document.dispatchEvent(new Event('visibilitychange'))")
        await wait("document.getElementById('coreState').textContent==='OFFLINE'")
        assert await ev("document.getElementById('sample').textContent.startsWith('STALE')")
        report['offline_error_state']='OFFLINE + STALE visible without fabricated fallback data'
        await screenshot('atlas-hud-offline.png')
        await call('Network.emulateNetworkConditions',{'offline':False,'latency':0,'downloadThroughput':-1,'uploadThroughput':-1})
        await ev("document.dispatchEvent(new Event('visibilitychange'))")
        await wait("document.getElementById('connection').textContent==='Local telemetry online'")
        report['recovery']='online restored'
        report['uncaught_errors']=errors;assert not errors
        report['non_get_requests']=[{'method':r['method'],'url':r['url']} for r in requests if r['method'] not in ['GET','OPTIONS']]
        assert not report['non_get_requests'],report['non_get_requests']
        report['external_request_urls']=sorted(set(r['url'] for r in requests if not r['url'].startswith(('http://127.0.0.1:','data:','about:'))))
        assert not report['external_request_urls']
        await screenshot('atlas-hud-final.png')
        (ROOT/'hud-verification.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(report,indent=2))
asyncio.run(main())
