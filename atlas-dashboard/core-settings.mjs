// Dashboard transport and DOM helpers. Model/skill controls share the canonical APIs.
export function h(tag,attrs={},...children){const el=document.createElement(tag);for(const [k,v] of Object.entries(attrs)){if(v==null||v===false)continue;if(k==='text')el.textContent=String(v);else if(k==='class')el.className=String(v);else if(k.startsWith('on')&&typeof v==='function')el.addEventListener(k.slice(2),v);else el.setAttribute(k,v===true?'':String(v));}for(const child of children)if(child!=null&&child!==false)el.append(typeof child==='string'?document.createTextNode(child):child);return el;}
export function clear(el){el.replaceChildren();}
export function catalogAgents(data){return Array.isArray(data.bots)?data.bots.filter(b=>b&&typeof b.id==='string'&&b.id):[];}
export function ownsTask(own,value){return !!own&&value?.id===own.id&&value.origin_bot_id===own.bot_id&&value.origin_thread_id===own.thread_id;}
export async function controlTask(api,own,observed,action,currentOrigin,isCurrent=()=>true){
 if(!ownsTask(own,observed)||currentOrigin()?.bot_id!==own.bot_id||currentOrigin()?.thread_id!==own.thread_id||!isCurrent())throw Error('Select the originating conversation first');
 const value=await api('/api/bots/tasks/'+encodeURIComponent(own.id));
 if(!ownsTask(own,value)||!isCurrent()||currentOrigin()?.bot_id!==own.bot_id||currentOrigin()?.thread_id!==own.thread_id)throw Error('Task origin changed');
 let body={};if(action==='approve'){if(value.state!=='awaiting_approval'||!value.approval_required||!value.task?.approval_code||value.task.id!==observed.task?.id||value.task.approval_code!==observed.task?.approval_code)throw Error('Approval changed; review the current action');body={thread_id:own.thread_id,job_id:value.task.id,approval_code:value.task.approval_code};}else if(action!=='stop')throw Error('Unknown task control');
 const result=await api('/api/bots/tasks/'+encodeURIComponent(own.id)+'/'+action,body);if(!ownsTask(own,result)||!isCurrent())throw Error('Task origin changed');return result;
}
export function createBridge(api,bots){
 const tasks=new Map(),loads=new Map();
 const path=(owner,id)=>'/api/bots/agents/'+encodeURIComponent(owner)+'/skills'+(id?'/'+encodeURIComponent(id):'');
 async function snapshot(owner,own){const value=await api('/api/bots/tasks/'+encodeURIComponent(own.id));if(!ownsTask(own,value))throw Error('Task origin does not match this conversation');if(tasks.get(owner)!==own)throw Error('Task was replaced');own.snapshot=value;return value;}
 return {
 modelConfig:()=>api('/api/models/config'),modelConfigSave:body=>api('/api/models/config',body),modelConnectionTest:()=>api('/api/models/test',{}),
 async modelKeySet(provider,key){const wire={openai:'openai',anthropic:'claude',gemini:'google',compatible:'compatible'}[provider];if(!wire)throw Error('Unsupported key provider');try{await api('/api/keys',{provider:wire,action:key===null?'clear':'save',...(key===null?{}:{key})});}catch{throw Error('Provider key could not be saved');}},
 agentSkills:owner=>api(path(owner)),skillCreate:(owner,body)=>api(path(owner),body),skillUpdate:(owner,id,body)=>api(path(owner,id),body),skillSetEnabled:(owner,id,enabled,expected_revision)=>api(path(owner,id)+'/enabled',{enabled,expected_revision}),
 async skillRun(owner,id,body,test){if(tasks.has(owner)&&!['completed','failed','stopped','cancelled'].includes(tasks.get(owner).snapshot?.state))throw Error('An active retained skill task must finish or be stopped first');if(loads.has(owner))throw Error('Skill submission already pending');const run=(async()=>{const thread_id=await bots.thread(owner);const result=await api(path(owner,id)+(test?'/test':'/run'),{...body,thread_id});if(result.bot_id!==owner||result.thread_id!==thread_id||result.skill_id!==id||!result.task_id)throw Error('Skill task origin mismatch');const own={id:result.task_id,bot_id:owner,thread_id};tasks.set(owner,own);const marker={id:own.id,origin_bot_id:owner,origin_thread_id:thread_id,state:result.state||'queued',skill:{id,owner,revision:result.revision}};own.snapshot=marker;return marker;})();loads.set(owner,run);try{return await run;}finally{loads.delete(owner);}},
 async skillTask(owner){const own=tasks.get(owner);if(!own)throw Error('No retained skill task');return snapshot(owner,own);},
 async skillTaskControl(owner,action){const own=tasks.get(owner);if(!own)throw Error('No retained skill task');const result=await controlTask(api,own,own.snapshot,action,()=>bots.origin(),()=>tasks.get(owner)===own);own.snapshot=result;return result;}
 };
}
export let Bridge;
export function configureBridge(api,bots){Bridge=createBridge(api,bots);return Bridge;}
