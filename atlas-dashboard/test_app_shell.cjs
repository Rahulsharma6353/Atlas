const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
test('shell only permits the existing local console and authenticated backend', () => {
 const file=path.join(__dirname,'desktop-app/policy.cjs');
 assert.ok(fs.existsSync(file), 'dedicated app policy must exist');
 const {allowedURL,windowOptions,popupOptions}=require(file);
 assert.equal(typeof popupOptions,'function');
 assert.equal(popupOptions('https://example.com/').action,'deny');
 assert.equal(popupOptions('http://127.0.0.1:9119/').action,'allow');
 assert.equal(popupOptions('http://127.0.0.1:9119/').overrideBrowserWindowOptions.webPreferences.sandbox,true);
 for(const url of ['http://127.0.0.1:4173/','http://127.0.0.1:9119/chat','ws://127.0.0.1:9119/ws']) assert.equal(allowedURL(url),true);
 for(const url of ['https://example.com/','file:///C:/secret','http://127.0.0.1:4173.evil.com/','http://localhost:9999/','garbage']) assert.equal(allowedURL(url),false);
 assert.equal(windowOptions.webPreferences.nodeIntegration,false);
 assert.equal(windowOptions.webPreferences.contextIsolation,true);
 assert.equal(windowOptions.webPreferences.sandbox,true);
 assert.equal(windowOptions.webPreferences.webSecurity,true);
});
