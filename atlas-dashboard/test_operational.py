import unittest
import console_server as app

class TelemetryTests(unittest.TestCase):
    def test_real_machine_sample(self):
        data = app.snapshot()
        self.assertIn('machine', data)
        self.assertEqual(data['machine']['source'], 'psutil')
        self.assertGreater(data['machine']['memory_total'], 0)
        self.assertTrue(0 <= data['machine']['cpu_percent'] <= 100)
        self.assertIsNone(data['machine']['temperature_c'])
        self.assertIn('samples', data)

    def test_native_metadata(self):
        self.assertTrue(hasattr(app, 'native_snapshot'), 'Native metadata connector missing')
        data = app.native_snapshot()
        self.assertIn(data['state'], ['online', 'offline', 'authentication_required'])
        self.assertIn('cron', data)
        self.assertNotIn('token', str(data).lower())

if __name__ == '__main__': unittest.main()
