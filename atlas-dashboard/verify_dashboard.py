import asyncio, json, time, urllib.request
import websockets

async def main():
    deadline = time.time() + 10
    tabs = None
    while time.time() < deadline:
        try:
            tabs = json.load(urllib.request.urlopen('http://127.0.0.1:9333/json'))
            break
        except Exception:
            await asyncio.sleep(.2)
    if not tabs:
        raise RuntimeError('CDP did not become ready')
    page_tabs = [tab for tab in tabs if tab.get('type') == 'page']
    if not page_tabs:
        raise RuntimeError('No page target found')
    ws_url = page_tabs[0]['webSocketDebuggerUrl']
    async with websockets.connect(ws_url, max_size=2**22) as ws:
        next_id = 0
        async def call(method, params=None):
            nonlocal next_id
            next_id += 1
            ident = next_id
            await ws.send(json.dumps({'id': ident, 'method': method, 'params': params or {}}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get('id') == ident:
                    if 'error' in msg:
                        raise RuntimeError(msg['error'])
                    return msg.get('result', {})
        await call('Page.enable')
        await call('Runtime.enable')
        await call('Page.navigate', {'url':'http://127.0.0.1:4173/'})
        async def value(expr):
            result = await call('Runtime.evaluate', {'expression':expr,'returnByValue':True,'awaitPromise':True})
            return result['result'].get('value')
        for _ in range(40):
            if await value("document.readyState === 'complete' && document.querySelectorAll('.node').length > 0"):
                break
            await asyncio.sleep(.5)
        title = await value('document.title')
        nodes = await value("document.querySelectorAll('.node').length")
        stage_children = await value("document.querySelector('.stage').children.length")
        ready = await value("document.readyState")
        await value("document.querySelector('.node').dispatchEvent(new MouseEvent('click',{bubbles:true}))")
        detail_open = await value("!document.querySelector('#detail').hidden && document.querySelector('#dtitle').textContent.length>0")
        await value("(()=>{const i=document.querySelector('#chatIn');i.value='Reply with exactly UI_CHATGPT_OK';i.dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('#send').click();return true})()")
        for _ in range(60):
            if await value("document.querySelector('#stateLbl').textContent === 'idle' && document.querySelector('#thread').textContent.includes('UI_CHATGPT_OK')"):
                break
            await asyncio.sleep(.5)
        chat_ok = await value("document.querySelector('#thread').textContent.includes('UI_CHATGPT_OK') && !document.querySelector('#thread').textContent.includes('Unable to answer')")
        provider_ready = await value("document.querySelector('#serverState').textContent.includes('ready')")
        idle = await value("document.querySelector('#stateLbl').textContent")
        print(json.dumps({'title':title,'ready':ready,'nodes':nodes,'stage_children':stage_children,'detail_interaction':detail_open,'chatgpt_connected':provider_ready,'chat_interaction':chat_ok,'final_state':idle}, indent=2))

asyncio.run(main())
