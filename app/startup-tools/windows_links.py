"""WScript shortcuts and visible-process observation through an explicit shell."""
import json
from pathlib import Path
import subprocess


class WindowsLinks:
    def __init__(self,profile,powershell,root):self.profile,self.powershell,self.root=profile,powershell,root
    def _call(self,request):
        result=subprocess.run([str(self.powershell),'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(Path(__file__).with_name('startup_links.ps1'))],
                              input=json.dumps(request),capture_output=True,text=True,encoding='utf-8',timeout=15,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:raise ValueError('Shortcut operation failed: '+result.stderr.strip())
        return json.loads(result.stdout or 'null')
    def inventory(self):return self._call({'action':'inventory','profile':str(self.profile)})
    def read(self,path):return self._call({'action':'read','path':str(path)})
    def create(self,path,target,arguments,root):
        return self._call({'action':'create','path':str(path),'target':str(target),'arguments':arguments,'root':str(root)})
    def observe(self,process_id):
        return self._call({'action':'observe','pid':process_id,'expected':str(self.root/'app/bar/Atlas.exe')})
