import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const html=fs.readFileSync(new URL('./index.html',import.meta.url),'utf8');
test('console exposes live sessions, native operations, and no automatic voice/cloud calls',()=>{
 assert.match(html,/id="sessions"/);
 assert.match(html,/id="nativeControls"/);
 assert.match(html,/id="interrupt"/);
 assert.doesNotMatch(html,/fonts.googleapis|elevenlabs|Math.random/);
});
test('HUD provides an accessible circular dock and clearly identified decorative scanner',()=>{
 assert.match(html,/class="control-dock"/);
 assert.match(html,/id="motionToggle"[^>]*aria-pressed="false"/);
 assert.match(html,/class="scan-ring/);
 assert.match(html,/Decorative scan/);
 for(const id of ['overview','nativeControls','motionToggle','search','openSession','commandForm','prompt','send','interrupt'])assert.equal((html.match(new RegExp('id="'+id+'"','g'))||[]).length,1,id);
});
