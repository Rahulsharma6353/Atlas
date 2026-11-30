import assert from 'node:assert/strict'
import test from 'node:test'

import { WakeWordListener } from './wake-word.mjs'

class FakeRecognition {
  constructor() { FakeRecognition.instance = this; this.started = 0; this.stopped = 0 }
  start() { this.started += 1 }
  stop() { this.stopped += 1 }
  emit(transcript) {
    this.onresult?.({ results: [{ 0: { transcript } }] })
  }
}

test('wake listener starts continuous recognition and wakes only for Atlas', () => {
  const wakes = []
  const states = []
  const listener = new WakeWordListener({
    RecognitionCtor: FakeRecognition,
    onWake: transcript => wakes.push(transcript),
    onState: state => states.push(state),
    now: () => 10_000,
  })

  listener.start()
  FakeRecognition.instance.emit('hello there')
  FakeRecognition.instance.emit('Atlas please help me')

  assert.equal(FakeRecognition.instance.continuous, true)
  assert.equal(FakeRecognition.instance.interimResults, true)
  assert.deepEqual(wakes, ['Atlas please help me'])
  assert.deepEqual(states, ['armed', 'woke'])
})

test('wake listener restarts after recognition ends while armed', () => {
  const listener = new WakeWordListener({ RecognitionCtor: FakeRecognition })
  listener.start()
  const recognition = FakeRecognition.instance

  recognition.onend()

  assert.equal(recognition.started, 2)
  listener.stop()
  recognition.onend()
  assert.equal(recognition.started, 2)
})
