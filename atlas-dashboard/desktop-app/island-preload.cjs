'use strict';
const {contextBridge,ipcRenderer}=require('electron');
contextBridge.exposeInMainWorld('atlasIsland',{
  onEvent:cb=>ipcRenderer.on('island',(_e,s)=>cb(s)),
  capture:v=>ipcRenderer.send('island:capture',!!v),
  focus:v=>ipcRenderer.send('island:focus',!!v),
  mode:m=>ipcRenderer.send('island:mode',String(m)),
  send:t=>ipcRenderer.invoke('island:send',String(t))
});