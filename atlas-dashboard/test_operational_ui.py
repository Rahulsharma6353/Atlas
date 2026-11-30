import unittest
from pathlib import Path

class OperationalUI(unittest.TestCase):
    def test_no_simulated_operations(self):
        html=Path('index.html').read_text(encoding='utf-8')
        js=Path('console.mjs').read_text(encoding='utf-8')
        for value in ['BLUEPRINT DESIGN DEMO','Sector 7 Drift','Coolant Pressure','96.4','idle — listening']:
            self.assertNotIn(value,html)
        for value in ['function drift','var seeds=','var acts=','transits/min','Math.random']:
            self.assertNotIn(value,js)
        self.assertIn('nativeFrame',html)
        self.assertIn('sessionSelect',html)
        self.assertIn('/api/live',js)
        self.assertIn('/api/native',js)
        self.assertIn('samples',js)

if __name__=='__main__': unittest.main()
