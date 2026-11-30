from pathlib import Path
import re,shutil,subprocess,hashlib,json,datetime
R=Path(__file__).resolve().parent
B=R/'backups'/('corruption-repair-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
B.mkdir(parents=True,exist_ok=True)
for rel in ['index.html','desktop-app/main.cjs','app/resources/app/main.cjs']:
 p=R/rel; dest=B/rel; dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dest)
# Add a real renderer regression path without changing normal startup/lifecycle.
for rel in ['desktop-app/main.cjs','app/resources/app/main.cjs']:
 p=R/rel;s=p.read_text(encoding='utf-8')
 s=s.replace("let win;", "let win; const rendererErrors=[];")
 s=s.replace("  win.on('page-title-updated'", "  win.webContents.on('console-message',(_event,level,message)=>{if(level>=3)rendererErrors.push(message);});\n  win.webContents.on('render-process-gone',(_event,details)=>rendererErrors.push(JSON.stringify(details)));\n  win.on('page-title-updated'")
 s=s.replace("win.once('ready-to-show',()=>{win.showInactive();status('running');});", "win.once('ready-to-show',()=>{if(!verify)win.showInactive();status('running');});")
 start=s.index('  if(verify){');end=s.index("\n }).catch",start)
 s=s[:start]+"  if(verify){\n   const result=await require(path.join(ROOT,'renderer-regression.cjs'))(win,ROOT,rendererErrors);\n   report('app-verification.json',{...result,pid:process.pid,electron:process.versions.electron});\n   win.close(); if(!result.ok)app.exit(1);\n  }"+s[end:]
 p.write_text(s,encoding='utf-8')
print(json.dumps({'backup':str(B),'shell_test_installed':True}))
