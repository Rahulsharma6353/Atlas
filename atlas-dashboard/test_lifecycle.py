import importlib.util
import unittest
from pathlib import Path

class LifecycleTests(unittest.TestCase):
    def test_only_exact_desktop_executable_triggers_and_launch_env_is_clean(self):
        path=Path(__file__).with_name('lifecycle.py')
        self.assertTrue(path.exists(),'desktop lifecycle supervisor must exist')
        spec=importlib.util.spec_from_file_location('lifecycle',path); m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
        self.assertTrue(m.is_desktop({'exe':str(m.DESKTOP_EXE)}))
        self.assertFalse(m.is_desktop({'exe':'C:/other/Hermes.exe'}))
        self.assertFalse(m.is_desktop({'exe':'C:/other/python.exe'}))
        e=m.child_env({'HERMES_DESKTOP':'1','HERMES_WEB_DIST':'bad','HERMES_SERVE_HEADLESS':'1','KEEP':'yes','HERMES_PROFILE':'other'})
        self.assertEqual(e['HERMES_HOME'],'D:/Atlas/home')
        self.assertEqual(e['KEEP'],'yes')
        for key in ['HERMES_DESKTOP','HERMES_WEB_DIST','HERMES_SERVE_HEADLESS','HERMES_PROFILE']:self.assertNotIn(key,e)

if __name__=='__main__':unittest.main()
