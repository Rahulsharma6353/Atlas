'use strict';
// Atlas island: a Coucou-style pill at the top-centre of the screen (replica of Coucou's island geometry,
// springs and palette, using the Atlas logo as the only character). Renderer: island.html.
// Inputs: atlas-core\data\voice-status.json (wake word / voice events), Ctrl+Alt+A, typed chat,
// and atlas-core\data\island-event.json (test hook). Typed chat is sent with client:'island' so the dashboard chat sync can show it. Config: atlas-core\data\island-config.json.
const fs=require('node:fs');
const path=require('node:path');
const {BrowserWindow,screen,session,ipcMain,globalShortcut}=require('electron');
const DATA='D:/Atlas/atlas-core/data/';
const STATUS=DATA+'voice-status.json',TEST=DATA+'island-event.json',CONFIG=DATA+'island-config.json';
const BASE='http://127.0.0.1:9120';
const W=720,H=320;
const DEFAULTS={voiceCaption:true,hideAfterSeconds:60,collapseAfterSeconds:6,chatCollapseSeconds:15,replyHoldSeconds:6,keepVisible:false,hotkey:'Control+Alt+A',enabled:true};
let win=null,ready=false,lastId=null,lastTest=null,busy=null,cfgText='',cfg={...DEFAULTS},token='',hotkey='';

function readJSON(file){try{return JSON.parse(fs.readFileSync(file,'utf8'));}catch{return null;}}
function send(ev){if(win&&!win.isDestroyed()&&ready)win.webContents.send('island',ev);}
function place(){const b=screen.getPrimaryDisplay().bounds;win.setBounds({x:Math.round(b.x+(b.width-W)/2),y:b.y,width:W,height:H});}
function loadConfig(){
  if(!fs.existsSync(CONFIG)){try{fs.writeFileSync(CONFIG,JSON.stringify(DEFAULTS,null,2));}catch{}}
  let text='';try{text=fs.readFileSync(CONFIG,'utf8');}catch{}
  if(text===cfgText)return;cfgText=text;
  let user={};try{user=JSON.parse(text);}catch{}
  cfg={...DEFAULTS,...user};
  send({type:'cfg',cfg});
  applyBar();
  if(cfg.hotkey!==hotkey){
    try{if(hotkey)globalShortcut.unregister(hotkey);}catch{}
    hotkey=cfg.hotkey;
    try{globalShortcut.register(hotkey,()=>{if(cfg.enabled!==false)send({type:'hotkey'});});}catch{}
  }
}
function applyBar(){
  if(!win||win.isDestroyed()||!ready)return;
  if(cfg.enabled===false){try{if(win.isVisible())win.hide();}catch{}return;}
  try{if(!win.isVisible()){place();win.showInactive();}win.setAlwaysOnTop(true,'screen-saver');}catch{}
}
async function getToken(force){
  if(token&&!force)return token;
  const r=await fetch(BASE+'/',{signal:AbortSignal.timeout(5000)});
  const m=/var t=("[^"]+");localStorage/.exec(await r.text());
  token=m?JSON.parse(m[1]):'';return token;
}
async function chat(text){
  for(let attempt=0;attempt<2;attempt++){
    const t=await getToken(attempt>0);
    const r=await fetch(BASE+'/api/chat',{method:'POST',headers:{'Content-Type':'application/json','X-Atlas-Token':t},
      body:JSON.stringify({message:text,source:'chat',client:'island'}),signal:AbortSignal.timeout(260000)});
    if(r.status===401&&attempt===0)continue;
    const j=await r.json().catch(()=>({error:'Bad reply'}));
    return j;
  }
  return {error:'Not authorised'};
}
async function shot(){
  const log=m=>{try{fs.appendFileSync('D:/Atlas/archive/island-shot-log.txt',new Date().toISOString()+' '+m+'\n');}catch{}};
  try{
    log('start');
    const img=await Promise.race([win.capturePage(),new Promise((_,rej)=>setTimeout(()=>rej(new Error('capturePage timeout')),6000))]);
    const f='D:/Atlas/archive/island-shot-'+Date.now()+'.png';
    fs.mkdirSync('D:/Atlas/archive',{recursive:true});fs.writeFileSync(f,img.toPNG());log('saved '+f+' '+img.getSize().width+'x'+img.getSize().height);
  }catch(e){log('error '+String(e&&e.stack||e));}
}let guardTicks=0;
function guard(){applyBar();}
function tick(){
  if(++guardTicks%20===0)guard();
  loadConfig();
  const s=readJSON(STATUS);
  if(s){
    const events=Array.isArray(s.events)?s.events:[];
    if(lastId===null){lastId=events.length?Number(events[events.length-1].id):0;}
    else for(const e of events){const id=Number(e.id);if(id>lastId){lastId=id;send({type:e.type,text:e.text});}}
    const b=['thinking','recognizing','speaking'].includes(s.voice_state);
    if(b!==busy){busy=b;send({type:'busy',busy:b});}
  }
  const t=readJSON(TEST);
  if(t&&t.id!==undefined&&t.id!==lastTest){lastTest=t.id;if(t.type==='shot')void shot();else send({type:t.type,text:t.text});}
}
function start(){
  const part=session.fromPartition('atlas-island');
  part.setPermissionRequestHandler((_wc,_p,cb)=>cb(false));
  win=new BrowserWindow({width:W,height:H,x:0,y:0,show:false,frame:false,transparent:true,resizable:false,movable:false,
    skipTaskbar:true,focusable:false,hasShadow:false,alwaysOnTop:true,fullscreenable:false,thickFrame:false,
    icon:path.join(__dirname,'atlas.ico'),title:'Atlas',
    webPreferences:{partition:'atlas-island',nodeIntegration:false,contextIsolation:true,sandbox:true,
      preload:path.join(__dirname,'island-preload.cjs'),backgroundThrottling:false}});
  win.setIgnoreMouseEvents(true,{forward:true});
  ipcMain.on('island:capture',(e,v)=>{if(win&&e.sender===win.webContents)win.setIgnoreMouseEvents(!v,{forward:true});});
  ipcMain.on('island:focus',(e,v)=>{if(!win||e.sender!==win.webContents)return;win.setFocusable(!!v);if(v){win.focus();}else{win.blur();}});
  ipcMain.handle('island:send',(e,t)=>{if(!win||e.sender!==win.webContents)return {error:'denied'};return chat(String(t).slice(0,2000));});
  win.webContents.on('did-finish-load',()=>{ready=true;loadConfig();send({type:'cfg',cfg});applyBar();});
  win.webContents.on('will-navigate',e=>e.preventDefault());
  win.webContents.setWindowOpenHandler(()=>({action:'deny'}));
  screen.on('display-metrics-changed',()=>{if(win&&!win.isDestroyed())place();});
  const t0=readJSON(TEST);lastTest=t0&&t0.id!==undefined?t0.id:'__none__';
  win.loadFile(path.join(__dirname,'island.html'));
  setInterval(tick,250);
}
module.exports={start};