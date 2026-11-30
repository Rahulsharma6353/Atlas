import ingest
import subprocess
exe = ingest.codex_json.__globals__['codex_exe']()
import tempfile, os
env = os.environ.copy(); env['CODEX_HOME'] = str(ingest.CODEX_HOME)
r = subprocess.run([exe, 'exec', '--skip-git-repo-check', '--ephemeral', '-C', str(ingest.WORK), '-m', 'gpt-6-luna', '--sandbox', 'read-only', '-'], input='test', text=True, capture_output=True, env=env)
print('STDOUT', r.stdout)
print('STDERR', r.stderr)
