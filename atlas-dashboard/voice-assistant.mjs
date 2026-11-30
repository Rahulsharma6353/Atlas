export class VoiceAssistant {
  constructor({
    fetchImpl,
    AudioCtor,
    mediaDevices,
    MediaRecorderCtor,
    createObjectURL,
    revokeObjectURL,
    onTranscript = () => {},
    onState = () => {},
    onError = () => {},
  } = {}) {
    this.fetchImpl = fetchImpl || globalThis.fetch.bind(globalThis)
    this.AudioCtor = AudioCtor || globalThis.Audio
    this.mediaDevices = mediaDevices || globalThis.navigator?.mediaDevices
    this.MediaRecorderCtor = MediaRecorderCtor || globalThis.MediaRecorder
    this.createObjectURL = createObjectURL || globalThis.URL.createObjectURL.bind(globalThis.URL)
    this.revokeObjectURL = revokeObjectURL || globalThis.URL.revokeObjectURL.bind(globalThis.URL)
    this.onTranscript = onTranscript
    this.onState = onState
    this.onError = onError
    this.player = null
    this.audioUrl = null
    this.stream = null
    this.recorder = null
    this.chunks = []
  }

  setState(state) {
    this.onState(state)
  }

  async transcribe(recording) {
    this.setState('transcribing')
    try {
      const response = await this.fetchImpl('/api/stt', {
        method: 'POST',
        headers: { 'Content-Type': recording.type || 'audio/webm' },
        body: recording,
      })
      const payload = await response.json()
      if (!response.ok) throw new Error(payload.error || `Transcription failed (${response.status})`)
      const transcript = String(payload.transcript || '').trim()
      if (!transcript) throw new Error('No speech was detected')
      this.onTranscript(transcript)
      return transcript
    } catch (error) {
      this.onError(error)
      throw error
    } finally {
      this.setState('idle')
    }
  }

  async startListening() {
    if (!this.mediaDevices?.getUserMedia || !this.MediaRecorderCtor) {
      throw new Error('Microphone recording is not supported in this browser')
    }
    this.stopPlayback()
    try {
      this.stream = await this.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
        video: false,
      })
      const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4']
      const mimeType = candidates.find(type => this.MediaRecorderCtor.isTypeSupported?.(type))
      this.recorder = new this.MediaRecorderCtor(
        this.stream,
        mimeType ? { mimeType } : undefined,
      )
      this.chunks = []
      this.recorder.ondataavailable = event => {
        if (event.data?.size) this.chunks.push(event.data)
      }
      this.recorder.start()
      this.setState('listening')
    } catch (error) {
      this.stopTracks()
      this.onError(error)
      this.setState('idle')
      throw error
    }
  }

  stopListening() {
    if (!this.recorder || this.recorder.state === 'inactive') return Promise.resolve('')
    const recorder = this.recorder
    return new Promise((resolve, reject) => {
      recorder.onstop = async () => {
        try {
          const recording = new Blob(this.chunks, {
            type: recorder.mimeType || 'audio/webm',
          })
          resolve(await this.transcribe(recording))
        } catch (error) {
          reject(error)
        } finally {
          this.stopTracks()
          this.recorder = null
          this.chunks = []
        }
      }
      recorder.stop()
    })
  }

  stopTracks() {
    this.stream?.getTracks().forEach(track => track.stop())
    this.stream = null
  }

  async speak(text) {
    this.stopPlayback()
    this.setState('speaking')
    try {
      const response = await this.fetchImpl('/api/tts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
      })
      if (!response.ok) {
        const payload = await response.json()
        throw new Error(payload.error || `Voice synthesis failed (${response.status})`)
      }
      const audio = await response.blob()
      this.audioUrl = this.createObjectURL(audio)
      this.player = new this.AudioCtor(this.audioUrl)
      this.player.onended = () => this.finishPlayback()
      this.player.onerror = () => {
        const error = new Error('Voice playback failed')
        this.onError(error)
        this.finishPlayback()
      }
      await this.player.play()
    } catch (error) {
      this.onError(error)
      this.finishPlayback()
      throw error
    }
  }

  finishPlayback() {
    if (this.audioUrl) this.revokeObjectURL(this.audioUrl)
    this.audioUrl = null
    this.player = null
    this.setState('idle')
  }

  stopPlayback() {
    if (this.player) this.player.pause()
    if (this.audioUrl) this.revokeObjectURL(this.audioUrl)
    this.audioUrl = null
    this.player = null
  }
}
