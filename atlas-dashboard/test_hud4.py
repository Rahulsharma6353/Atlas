import unittest, re, subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parent
class Recovery(unittest.TestCase):
 def test_complete_artwork_and_valid_document(self):
  original=Path('D:/Atlas/home/attachments/atlas-blueprint-hud-4.html').read_text(encoding='utf-8')
  html=(ROOT/'index.html').read_text(encoding='utf-8')
  self.assertTrue(html.lstrip().lower().startswith('<!doctype html>'))
  self.assertIn('<style>',html)
  chamber=(ROOT/'chamber.mjs').read_text(encoding='utf-8')
  segment=original[original.index('  /* ---- gateway:'):original.index("  window.addEventListener('resize', function(){});")]
  self.assertIn(segment,chamber)
  for f in ['console.mjs','chamber.mjs']:
   r=subprocess.run(['node','--check',str(ROOT/f)],capture_output=True,text=True)
   self.assertEqual(r.returncode,0,r.stderr)
if __name__=='__main__': unittest.main(verbosity=2)
