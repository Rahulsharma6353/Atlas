export class WakeWordListener {
  constructor({
    RecognitionCtor,
    wakeWord = 'atlas',
    language = 'en-IN',
    cooldownMs = 5000,
    onWake = () => {},
    onState = () => {},
    onError = () => {},
    now = () => Date.now(),
  } = {}) {
    this.RecognitionCtor = RecognitionCtor || globalThis.SpeechRecognition || globalThis.webkitSpeechRecognition
    this.wakeWord = wakeWord.toLowerCase()
    this.language = language
    this.cooldownMs = cooldownMs
    this.onWake = onWake
    this.onState = onState
    this.onError = onError
    this.now = now
    this.recognition = null
    this.armed = false
    this.lastWakeAt = -Infinity
  }

  start() {
    if (!this.RecognitionCtor) throw new Error('Wake-word recognition is not supported in this browser')
    if (this.armed) return
    this.armed = true
    const recognition = new this.RecognitionCtor()
    recognition.continuous = true
    recognition.interimResults = true
    recognition.lang = this.language
    recognition.onresult = event => {
      const transcript = Array.from(event.results || [])
        .map(result => result?.[0]?.transcript || '')
        .join(' ')
        .trim()
      const pattern = new RegExp(`\\b${this.wakeWord.replace(/[.*+?^${}()|[\\]\\]/g, '\\$&')}\\b`, 'i')
      const current = this.now()
      if (pattern.test(transcript) && current - this.lastWakeAt >= this.cooldownMs) {
        this.lastWakeAt = current
        this.onState('woke')
        this.onWake(transcript)
      }
    }
    recognition.onerror = event => this.onError(new Error(event?.error || 'Wake-word recognition failed'))
    recognition.onend = () => {
      if (!this.armed) return
      try { recognition.start() } catch (error) { this.onError(error) }
    }
    this.recognition = recognition
    recognition.start()
    this.onState('armed')
  }

  stop() {
    this.armed = false
    this.recognition?.stop()
    this.recognition = null
    this.onState('off')
  }
}
