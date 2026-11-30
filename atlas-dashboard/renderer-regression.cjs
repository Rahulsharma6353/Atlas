'use strict';
const fs=require('node:fs');const path=require('node:path');
module.exports=async function(win,root,errors){
 const ev=s=>win.webContents.executeJavaScript(s);
 const wait=ms=>new Promise(r=>setTimeout(r,ms));
 const result={url:win.webContents.getURL(),errors};
 try{
 await wait(1800);
 const image=await win.webContents.capturePage();fs.writeFileSync(path.join(root,'atlas-repaired-shell.png'),image.toPNG());
 result.initial=await ev(`({raw: /OUTPUT TRUNCATED|function\\s*\\(|var\\s+\\w+\\s*=/.test(document.body.innerText),canvas:!!document.getElementById('neuro'),clock:document.getElementById('clk')?.textContent,hidden:document.hidden})`);
 if(result.initial.raw||!result.initial.canvas)throw Error('CORRUPTED RENDER: raw JavaScript/truncation visible or missing chamber canvas');
 const sample=`({clock:document.getElementById('clk').textContent,pixels:document.getElementById('neuro').toDataURL(),motion:document.body.dataset.motion,frames:window.atlasMotion?.frames,resizes:window.atlasMotion?.resizes})`;
 let a=await ev(sample);await wait(1250);let b=await ev(sample);
 result.clock=[a.clock,b.clock];result.canvasChanged=a.pixels!==b.pixels;result.resizeStable=a.resizes===b.resizes;
 if(a.clock===b.clock||!result.canvasChanged||!result.resizeStable)throw Error('Clock/canvas/resize regression');
 result.controls=await ev(`(()=>{document.getElementById('thr').value='60';document.getElementById('thr').dispatchEvent(new Event('input'));return [...document.querySelectorAll('.gbtn,#engage')].every(b=>b.disabled)})()`);
 if(!result.controls)throw Error('Mock actions enabled');
 result.live=await ev(`(async()=>{const d=await(await fetch('/api/live')).json();return {rendered:document.getElementById('liveSessions').textContent,actual:String(d.session_count),status:document.getElementById('liveStatus').textContent}})()`);
 if(result.live.rendered!==result.live.actual)throw Error('Live telemetry mismatch');
 await win.webContents.debugger.attach('1.3');
 await win.webContents.debugger.sendCommand('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});
 for(let i=0;i<30;i++){if(await ev("document.body.dataset.motion==='paused'"))break;await wait(100);}
 a=await ev(sample);await wait(1200);b=await ev(sample);
 result.reducedDetails={before:{frames:a.frames,motion:a.motion},after:{frames:b.frames,motion:b.motion},samePixels:a.pixels===b.pixels,media:await ev("matchMedia('(prefers-reduced-motion: reduce)').matches")};
 result.reducedMotion=a.pixels===b.pixels&&a.frames===b.frames&&b.motion==='paused';
 if(!result.reducedMotion)throw Error('Reduced motion failed');
 await win.webContents.debugger.sendCommand('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'no-preference'}]});
 await ev(`Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});document.dispatchEvent(new Event('visibilitychange'))`);
 a=await ev(sample);await wait(450);b=await ev(sample);result.hiddenEvent=a.frames===b.frames&&b.motion==='paused';
 if(!result.hiddenEvent)throw Error('Hidden-state event failed');
 await ev(`delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))`);await wait(400);
 result.resumed=await ev(`document.body.dataset.motion==='running'`);
 await win.webContents.debugger.sendCommand('Emulation.setDeviceMetricsOverride',{width:1920,height:1080,deviceScaleFactor:1,mobile:false});await wait(350);
 fs.writeFileSync(path.join(root,'atlas-repaired-1920.png'),(await win.webContents.capturePage()).toPNG());
 await win.webContents.debugger.sendCommand('Emulation.clearDeviceMetricsOverride');await wait(350);
 result.body=await ev('document.body.innerText.slice(0,500)');result.nativeHandle=win.getNativeWindowHandle().readBigUInt64LE().toString();
 result.nodeType=await ev('typeof require');result.errors=[...errors];
 if(errors.length)throw Error('Renderer console/uncaught errors');
 fs.writeFileSync(path.join(root,'atlas-repaired-shell.png'),(await win.webContents.capturePage()).toPNG());
 result.ok=true;
 }catch(e){result.ok=false;result.failure=e.message;}
 fs.writeFileSync(path.join(root,'renderer-regression.json'),JSON.stringify(result,null,2));return result;
};
