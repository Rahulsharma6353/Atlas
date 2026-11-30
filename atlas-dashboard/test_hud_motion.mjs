import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('./console.mjs',import.meta.url),'utf8');
function harness({reduced=false,stored=null}={}) {
 const elements=new Map(), listeners={}, mediaListeners={};
 const element=id=>{if(!elements.has(id))elements.set(id,{textContent:'',value:'',dataset:{},disabled:false,classList:{add(){},remove(){},toggle(){}},setAttribute(k,v){this[k]=String(v)},addEventListener(k,v){this['on'+k]=v},focus(){this.wasFocused=true},replaceChildren(){}});return elements.get(id)};
 const document={hidden:false,body:element('body'),getElementById:element,addEventListener(k,v){listeners[k]=v}};
 const media={matches:reduced,addEventListener(k,v){mediaListeners[k]=v}};
 const storage={getItem:()=>stored,setItem:(k,v)=>stored=v};
 const context={document,matchMedia:()=>media,localStorage:storage,addEventListener(){},setInterval(){},fetch:()=>new Promise(()=>{}),AbortSignal:{timeout(){}},Intl,console};
 vm.createContext(context);vm.runInContext(source,context);
 return {document,element,listeners,media,mediaListeners,stored:()=>stored};
}
test('decorative HUD motion runs normally, pauses on toggle, and persists preference',()=>{
 const h=harness();assert.equal(h.document.body.dataset.motion,'running');
 h.element('motionToggle').onclick();assert.equal(h.document.body.dataset.motion,'paused');
 assert.equal(h.element('motionToggle')['aria-pressed'],'true');assert.equal(h.stored(),'off');
 h.element('motionToggle').onclick();assert.equal(h.document.body.dataset.motion,'running');
});
test('dock section navigation returns from native view and focuses the requested control',()=>{
 const h=harness();h.element('nativeControls').onclick();assert.equal(h.element('command').hidden,true);
 assert.equal(typeof h.element('dockSessions').onclick,'function');
 h.element('dockSessions').onclick({preventDefault(){}});
 assert.equal(h.element('command').hidden,false);assert.equal(h.element('search').wasFocused,true);
});
test('hidden pages and reduced-motion settings suspend decorative scanning',()=>{
 const h=harness();h.document.hidden=true;h.listeners.visibilitychange();
 assert.equal(h.document.body.dataset.motion,'paused');
 h.document.hidden=false;h.listeners.visibilitychange();assert.equal(h.document.body.dataset.motion,'running');
 h.media.matches=true;h.mediaListeners.change();assert.equal(h.document.body.dataset.motion,'paused');
 const reduced=harness({reduced:true});assert.equal(reduced.document.body.dataset.motion,'paused');
 assert.equal(reduced.element('motionToggle').disabled,true);
 const stored=harness({stored:'off'});assert.equal(stored.document.body.dataset.motion,'paused');
});
