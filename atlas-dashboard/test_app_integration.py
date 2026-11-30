"""Real executable integration tests (run after building). No remote browser needed."""
import json
import subprocess
import time
import unittest
from pathlib import Path
import psutil

ROOT=Path(__file__).resolve().parent
EXE=ROOT/'app/Atlas Dashboard.exe'
PYTHON=Path('C:/Users/User/AppData/Local/hermes/hermes-agent/venv/Scripts/pythonw.exe')
STARTUP=Path('C:/Users/User/AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup/Atlas Dashboard.vbs')

class AppTests(unittest.TestCase):
    def test_01_real_app_render_duplicate_and_safe_close(self):
        self.assertTrue(EXE.exists(), 'dedicated Atlas application must be built')
        report=ROOT/'app-verification.json'
        report.unlink(missing_ok=True)
        from urllib.request import urlopen
        backend=json.load(urlopen('http://127.0.0.1:4173/api/health'))['pid']
        hermes={p.pid for p in psutil.process_iter(['name']) if p.info['name']=='Hermes.exe'}
        app=subprocess.Popen([str(EXE),'--verify-shell'],cwd=ROOT)
        try:
            time.sleep(3)
            duplicate=subprocess.Popen([str(EXE)],cwd=ROOT)
            self.assertEqual(duplicate.wait(timeout=20),0)
            self.assertIsNone(app.poll(), 'duplicate must not terminate first app')
            self.assertEqual(app.wait(timeout=60),0)
            result=json.loads(report.read_text())
            self.assertEqual(result['pid'],app.pid)
            self.assertIn('ATLAS',result['body'].upper())
            self.assertEqual(result['url'],'http://127.0.0.1:4173/')
            self.assertTrue(result['canvasChanged'])
            self.assertTrue(result['resizeStable'])
            self.assertTrue(result['reducedMotion'])
            self.assertTrue(result['hiddenEvent'])
            self.assertTrue(result['ok'])
            self.assertEqual(result['nodeType'],'undefined')
            self.assertTrue(result['nativeHandle'])
            self.assertTrue((ROOT/'atlas-repaired-shell.png').stat().st_size>10000)
            self.assertTrue(psutil.pid_exists(backend))
            self.assertTrue(all(psutil.pid_exists(pid) for pid in hermes))
        finally:
            if app.poll() is None: app.terminate()
    def test_02_all_entrypoints_use_dedicated_app(self):
        self.assertNotIn('webbrowser',(ROOT/'open_at_login.py').read_text())
        import open_at_login
        self.assertEqual(open_at_login.app_command(),[str(EXE)])
        self.assertIn('open_at_login.py',STARTUP.read_text())
        self.assertIn('open_at_login.py',Path('D:/Atlas/Start-Atlas-Dashboard.cmd').read_text())
        import ctypes
        desktop=ctypes.create_unicode_buffer(32768)
        self.assertEqual(ctypes.windll.shell32.SHGetFolderPathW(None,0x10,None,0,desktop),0)
        self.assertTrue((Path(desktop.value)/'Atlas Dashboard.lnk').exists())
    def test_03_executable_has_atlas_branding(self):
        result=subprocess.check_output(['powershell.exe','-NoProfile','-Command',f"(Get-Item '{EXE}').VersionInfo.ProductName"],text=True).strip()
        self.assertEqual(result,'Atlas Dashboard')

if __name__=='__main__': unittest.main(verbosity=2)
