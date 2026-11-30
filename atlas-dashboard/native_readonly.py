"""Read-only client for the documented Hermes loopback SPA bootstrap.
Does not bypass gated auth: if a login is required, only the native UI can log in.
No credentials leave this process and no user-controlled native URL is accepted.
"""
import json
import re
import threading
import time
import urllib.request
import urllib.error
BASE = 'http://127.0.0.1:9119'
_LOCK = threading.Lock()
_CACHE = None
_WHEN = 0

def native_snapshot():
    global _CACHE, _WHEN
    with _LOCK:
        if _CACHE is not None and time.monotonic()-_WHEN < 10:
            return _CACHE
        data = {'state':'offline', 'cron':None, 'sampled_at':time.time(), 'source':BASE}
        try:
            def get(path, token=None):
                headers={'X-Hermes-Session-Token':token} if token else {}
                req=urllib.request.Request(BASE+path,headers=headers)
                with urllib.request.urlopen(req,timeout=2) as response:
                    return response.read()
            health=json.loads(get('/api/health'))
            if health.get('auth_required'):
                data['state']='authentication_required'
            else:
                html=get('/').decode()
                match=re.search(r'window\.__HERMES_SESSION_TOKEN__\s*=\s*("[^"\n]+")', html)
                if not match:
                    data['state']='authentication_required'
                else:
                    token=json.loads(match.group(1))
                    status=json.loads(get('/api/status',token))
                    jobs=json.loads(get('/api/cron/jobs',token))
                    data.update(state='online',version=health.get('version'),
                        gateway_state=status.get('gateway_state','unknown'),
                        active_agents=status.get('active_agents'),
                        gateway_busy=status.get('gateway_busy'),
                        cron=[{k:j.get(k) for k in ['id','name','enabled','state','schedule_display','next_run_at','last_run_at','last_status']} for j in jobs])
        except urllib.error.HTTPError as exc:
            data['state']='authentication_required' if exc.code in (401,403) else 'offline'
        except (OSError, ValueError, TypeError):
            pass
        _CACHE=data
        _WHEN=time.monotonic()
        return data
