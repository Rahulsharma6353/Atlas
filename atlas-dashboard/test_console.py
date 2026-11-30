import importlib.util
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from pathlib import Path

class ConsoleTests(unittest.TestCase):
    def test_live_snapshot_only_returns_session_metadata(self):
        path = Path(__file__).with_name('console_server.py')
        self.assertTrue(path.exists(), 'safe console runtime must exist')
        spec = importlib.util.spec_from_file_location('console_server', path)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as d:
            db = Path(d)/'state.db'
            with sqlite3.connect(db) as c:
                c.execute('CREATE TABLE sessions(id,title,model,source,started_at,last_activity_at,message_count,tool_call_count,input_tokens,output_tokens,hidden,archived)')
                c.execute("INSERT INTO sessions VALUES('test','Real title','local-model','desktop',1,2,3,4,5,6,0,0)")
            c.close()
            data = module.snapshot(db)
            self.assertEqual(data['sessions'][0]['title'], 'Real title')
            self.assertEqual(data['sessions'][0]['tool_call_count'], 4)
            self.assertNotIn('messages', data)
            self.assertNotIn('model_config', json.dumps(data))

class HttpTests(unittest.TestCase):
    def test_http_boundaries_and_live_health(self):
        import console_server as server
        self.assertTrue(hasattr(server, 'make_server'), 'HTTP console must implement guarded routes')
        http = server.make_server(0)
        thread = threading.Thread(target=http.serve_forever, daemon=True); thread.start()
        root = f'http://127.0.0.1:{http.server_port}'
        def request(path, **kwargs):
            try:
                return urllib.request.urlopen(urllib.request.Request(root+path, **kwargs))
            except urllib.error.HTTPError as error: return error
        try:
            with request('/api/health') as r:
                self.assertEqual(r.status, 200); self.assertTrue(json.load(r)['ok'])
            for path in ['/server.py','/data/chat-memory.json','/../home/.env','/.chrome-shared-final/Default/History']:
                with request(path) as r: self.assertEqual(r.status,404)
            with request('/api/live', headers={'Host':'evil.example'}) as r: self.assertEqual(r.status,403)
            with request('/api/live', headers={'Origin':'https://evil.example'}) as r: self.assertEqual(r.status,403)
            with request('/api/chat',data=b'{}') as r: self.assertEqual(r.status,405)
            with request('/') as r:
                self.assertEqual(r.status,200)
                self.assertIn('Atlas',r.read().decode())
        finally: http.shutdown(); http.server_close(); thread.join()

if __name__ == '__main__': unittest.main()
