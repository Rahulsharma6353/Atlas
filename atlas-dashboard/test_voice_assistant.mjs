import assert from 'node:assert/strict'
import test from 'node:test'

import { VoiceAssistant } from './voice-assistant.mjs'

test('transcribe uploads browser audio and emits the transcript', async () => {
  const requests = []
  const transcripts = []
  const states = []
  const assistant = new VoiceAssistant({
    fetchImpl: async (url, options) => {
      requests.push({ url, options })
      return {
        ok: true,
        async json() { return { transcript: 'Hello Atlas' } },
      }
    },
    onTranscript: transcript => transcripts.push(transcript),
    onState: state => states.push(state),
  })
  const recording = new Blob(['audio-data'], { type: 'audio/webm;codecs=opus' })

  const transcript = await assistant.transcribe(recording)

  assert.equal(transcript, 'Hello Atlas')
  assert.deepEqual(transcripts, ['Hello Atlas'])
  assert.equal(requests[0].url, '/api/stt')
  assert.equal(requests[0].options.method, 'POST')
  assert.equal(requests[0].options.body, recording)
  assert.equal(requests[0].options.headers['Content-Type'], recording.type)
  assert.deepEqual(states, ['transcribing', 'idle'])
})

test('speak requests ElevenLabs audio and plays it to completion', async () => {
  const requests = []
  const states = []
  const revoked = []
  let player
  class FakeAudio {
    constructor(url) { this.url = url; player = this }
    async play() { this.played = true }
    pause() { this.paused = true }
  }
  const assistant = new VoiceAssistant({
    fetchImpl: async (url, options) => {
      requests.push({ url, options })
      return {
        ok: true,
        async blob() { return new Blob(['mp3-data'], { type: 'audio/mpeg' }) },
      }
    },
    AudioCtor: FakeAudio,
    createObjectURL: () => 'blob:atlas-voice',
    revokeObjectURL: url => revoked.push(url),
    onState: state => states.push(state),
  })

  await assistant.speak('Voice reply')

  assert.equal(requests[0].url, '/api/tts')
  assert.equal(requests[0].options.method, 'POST')
  assert.deepEqual(JSON.parse(requests[0].options.body), { text: 'Voice reply' })
  assert.equal(player.url, 'blob:atlas-voice')
  assert.equal(player.played, true)
  assert.deepEqual(states, ['speaking'])
  player.onended()
  assert.deepEqual(states, ['speaking', 'idle'])
  assert.deepEqual(revoked, ['blob:atlas-voice'])
})

test('listen captures microphone audio and returns its transcription', async () => {
  const states = []
  const track = { stopped: false, stop() { this.stopped = true } }
  const stream = { getTracks: () => [track] }
  class FakeMediaRecorder {
    static isTypeSupported(type) { return type === 'audio/webm;codecs=opus' }
    constructor(inputStream, options) {
      this.stream = inputStream
      this.mimeType = options.mimeType
      this.state = 'inactive'
    }
    start() { this.state = 'recording' }
    stop() {
      this.state = 'inactive'
      this.ondataavailable({ data: new Blob(['voice'], { type: this.mimeType }) })
      this.onstop()
    }
  }
  const assistant = new VoiceAssistant({
    mediaDevices: { async getUserMedia() { return stream } },
    MediaRecorderCtor: FakeMediaRecorder,
    fetchImpl: async () => ({
      ok: true,
      async json() { return { transcript: 'Start the dashboard' } },
    }),
    onState: state => states.push(state),
  })

  await assistant.startListening()
  const transcript = await assistant.stopListening()

  assert.equal(transcript, 'Start the dashboard')
  assert.equal(track.stopped, true)
  assert.deepEqual(states, ['listening', 'transcribing', 'idle'])
})
