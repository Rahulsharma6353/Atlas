"""Bounded native loopback contract probes; never reads stored user credentials."""
import json, re, time, urllib.request, urllib.parse
from pathlib import Path
from websockets.sync.client import connect
BASE='http://127.0.0.1:9119'

def credentials():
    health=json.load(urllib.request.urlopen(BASE+'/api/health', timeout=5))
    if health.get('auth_required'): raise RuntimeError('Native login required; authenticate interactively')
    html=urllib.request.urlopen(BASE+'/',timeout=5).read().decode()
    match=re.search(r'window\.__HERMES_SESSION_TOKEN__\s*=\s*("[^"\n]+")',html)
    if not match: raise RuntimeError('Native loopback bootstrap token unavailable')
    return json.loads(match.group(1))

def main():
    token=credentials()
    result={}
    with connect(BASE.replace('http:','ws:')+'/api/console?token='+urllib.parse.quote(token),origin=BASE,open_timeout=5) as ws:
        result['ready']=json.loads(ws.recv(timeout=5))
        ws.send(json.dumps({'type':'ping'}))
        result['ping']=json.loads(ws.recv(timeout=5))
    Path('native-probe.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))

if __name__=='__main__': main()
