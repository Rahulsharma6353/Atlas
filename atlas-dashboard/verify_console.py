"""Render and exercise the real loopback dashboard in isolated headless Chrome. No model calls."""
import asyncio
import base64
import json
from pathlib import Path
import urllib.request
import websockets

ROOT=Path(__file__).resolve().parent
async def main():
    tabs=json.load(urllib.request.urlopen('http://127.0.0.1:9337/json'))
    tab=next(t for t in tabs if t['type']=='page')
    async with websockets.connect(tab['webSocketDebuggerUrl'],max_size=16_000_000) as ws:
        ident=0;errors=[]
        async def call(method,params=None):
            nonlocal ident
            ident+=1;await ws.send(json.dumps({'id':ident,'method':method,'params':params or {}}))
            while True:
                message=json.loads(await ws.recv())
                if message.get('method')=='Runtime.exceptionThrown':errors.append(message['params']['exceptionDetails'].get('text'))
                if message.get('id')==ident:
                    if 'error' in message:raise RuntimeError(message['error'])
                    return message.get('result',{})
        async def evaluate(expression):
            result=await call('Runtime.evaluate',{'expression':expression,'returnByValue':True,'awaitPromise':True})
            if 'exceptionDetails' in result:raise AssertionError(result['exceptionDetails'])
            return result['result'].get('value')
        await call('Runtime.enable');await call('Page.enable')
        await call('Emulation.setDeviceMetricsOverride',{'width':1440,'height':1000,'deviceScaleFactor':1,'mobile':False})
        await call('Page.navigate',{'url':'http://127.0.0.1:4173/'})
        for _ in range(60):
            if await evaluate("document.querySelectorAll('.session').length>0"):break
            await asyncio.sleep(.2)
        result=await evaluate("({title:document.title,rows:document.querySelectorAll('.session').length,connection:document.getElementById('connection').textContent,sendDisabled:document.getElementById('send').disabled,overflow:document.documentElement.scrollWidth>innerWidth})")
        assert result['rows']>0 and result['connection']=='Local telemetry online' and result['sendDisabled'] and not result['overflow'],result
        assert await evaluate("(()=>{const b=document.querySelectorAll('.session')[1];b.click();return document.getElementById('sessionId').textContent===b.dataset.sessionId})()")
        assert await evaluate("(()=>{const i=document.getElementById('search');i.value='zzzz-no-such-atlas-session';i.dispatchEvent(new Event('input'));return document.querySelectorAll('.session').length===0})()")
        await evaluate("document.getElementById('search').value='';document.getElementById('search').dispatchEvent(new Event('input'))")
        image=await call('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False});(ROOT/'atlas-console-desktop.png').write_bytes(base64.b64decode(image['data']))
        await evaluate("document.getElementById('nativeControls').click()")
        for _ in range(50):
            tree=await call('Page.getFrameTree')
            children=tree['frameTree'].get('childFrames',[])
            if children and children[0]['frame']['url'].startswith('http://127.0.0.1:9119'):break
            await asyncio.sleep(.2)
        result['native_frame_url']=children[0]['frame']['url'] if children else None
        assert result['native_frame_url'] and result['native_frame_url'].startswith('http://127.0.0.1:9119'),result
        await asyncio.sleep(2)
        image=await call('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False});(ROOT/'atlas-native-controls.png').write_bytes(base64.b64decode(image['data']))
        await evaluate("document.getElementById('overview').click()")
        await call('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        result['mobile_overflow']=await evaluate('document.documentElement.scrollWidth>innerWidth')
        assert not result['mobile_overflow']
        image=await call('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False});(ROOT/'atlas-console-mobile.png').write_bytes(base64.b64decode(image['data']))
        result['uncaught_errors']=errors;assert not errors,result
        result['selection_and_filter']='passed';result['model_calls']=0
        (ROOT/'browser-verification.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2))
asyncio.run(main())
