"""Build from the installed Electron runtime, offline. Never copies Hermes application code."""
from pathlib import Path
import json
import shutil
from PIL import Image, ImageDraw
ROOT=Path(__file__).resolve().parent
SOURCE=Path('C:/Users/User/AppData/Local/hermes/hermes-agent/apps/desktop/release/win-unpacked')
DEST=ROOT/'app'

def build():
    DEST.mkdir(exist_ok=True)
    for src in SOURCE.iterdir():
        if src.name=='resources': continue
        dst=DEST/('Atlas Dashboard.exe' if src.name=='Hermes.exe' else src.name)
        if src.is_dir(): shutil.copytree(src,dst,dirs_exist_ok=True)
        else: shutil.copy2(src,dst)
    image=Image.new('RGBA',(256,256),'#040b12');draw=ImageDraw.Draw(image)
    for radius in (111,96):draw.ellipse((128-radius,128-radius,128+radius,128+radius),outline='#48d9f5',width=4)
    draw.line([(73,178),(128,65),(183,178)],fill='#b1f5ff',width=15)
    draw.line([(96,141),(160,141)],fill='#48d9f5',width=10)
    image.save(ROOT/'desktop-app/atlas.ico',sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])
    from brand_app import brand
    brand(DEST/'Atlas Dashboard.exe',ROOT/'desktop-app/atlas.ico')
    shutil.copytree(ROOT/'desktop-app',DEST/'resources/app',dirs_exist_ok=True)
    metadata={'source':str(SOURCE),'electron':(SOURCE/'version').read_text().strip(),'executable':str(DEST/'Atlas Dashboard.exe'),'network_downloads':False,'includes_hermes_app':False}
    (ROOT/'app-build.json').write_text(json.dumps(metadata,indent=2))
    print(json.dumps(metadata,indent=2))
if __name__=='__main__':build()
