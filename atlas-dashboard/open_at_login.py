"""Quiet login/manual launcher for the single-instance Atlas Windows application."""
import os
import subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parent

def app_command():
    return [str(ROOT/'app/Atlas Dashboard.exe')]

def main():
    env=dict(os.environ)
    for key in ('ELECTRON_RUN_AS_NODE','NODE_OPTIONS','NODE_PATH'):
        env.pop(key,None)
    try:
        import psutil
        active = any('atlas-core\\watchdog.py' in ' '.join(p.info.get('cmdline') or []).replace('/', '\\').lower()
                     for p in psutil.process_iter(['cmdline']))
    except Exception:
        active = False
    if not active:
        subprocess.Popen([r'C:\Program Files\Python313\pythonw.exe', r'D:\Atlas\atlas-core\watchdog.py'],
                         cwd=r'D:\Atlas\atlas-core', env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)|getattr(subprocess,'DETACHED_PROCESS',0))
    try:
        with (ROOT/'app-runtime.log').open('ab') as log:
            subprocess.Popen(app_command(),cwd=ROOT,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)|getattr(subprocess,'DETACHED_PROCESS',0))
    except OSError as error:
        (ROOT/'app-launch-error.log').write_text(str(error),encoding='utf-8')
        raise

if __name__=='__main__':main()
