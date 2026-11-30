"""Save full test evidence, distinguish current HUD tests from the legacy voice-UI fixture."""
import subprocess
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
commands=[('app-python-tests.log',[sys.executable,'-m','unittest','discover','-p','test_*.py','-v']),('app-node-tests.log',['node','--test','test_app_shell.cjs','test_console_ui.mjs','test_desktop_console.mjs','test_hud_motion.mjs','test_voice_assistant.mjs','test_wake_word.mjs'])]
failed=False
for name,command in commands:
    result=subprocess.run(command,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace')
    (ROOT/name).write_text(result.stdout,encoding='utf-8')
    print(name,'exit',result.returncode)
    print(result.stdout[-750:])
    failed=failed or result.returncode!=0
sys.exit(int(failed))
