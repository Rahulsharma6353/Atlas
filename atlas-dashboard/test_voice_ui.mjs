import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const html = await readFile(new URL('./index.html', import.meta.url), 'utf8')

test('dashboard exposes chat, push-to-talk, wake word, and ElevenLabs agent modes', () => {
  assert.match(html, /id="chatIn"/)
  assert.match(html, /id="voiceMic"/)
  assert.match(html, /id="wakeAtlas"/)
  assert.match(html, /id="voiceAgent"/)
  assert.match(html, /agent_9201m0b97400fhpbmeayzbzzk22p/)
  assert.match(html, /agtbrch_3701m0b974jwf4h88ak2pz1764m1/)
})
