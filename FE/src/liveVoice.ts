/*
 * Live voice client: talk to the chat over the API's WebSocket (/api/voice/live).
 *   mic    - AudioWorklet at 24 kHz, 16-bit PCM in ~100 ms frames, base64 in JSON (the relay forwards it)
 *   heard  - the relay sends what the user said ({type: transcript}); the chat posts it like typed text
 *   spoken - the chat streams its answer into a SpeechFeed, which sends finished paragraphs to be read aloud;
 *            the voice's PCM chunks are scheduled back to back on the same AudioContext
 *   barge-in - when the user starts speaking (server VAD: `speech_started`) or taps the orb, playback is flushed
 *            and anything still being fed for that answer is dropped
 *   echo   - the browser's echo cancellation keeps the voice out of the mic
 * The gateway key never reaches the browser: the API relays to the realtime model with its own key.
 */

export type LiveState = 'connecting' | 'listening' | 'thinking' | 'speaking' | 'ended'
export interface LiveMessage { type: string; [k: string]: unknown }

const RATE = 24000
const FRAME = 2400                        // 100 ms at 24 kHz
const WORKLET = `class Tap extends AudioWorkletProcessor {
  process(inputs) { const ch = inputs[0] && inputs[0][0]; if (ch) this.port.postMessage(ch.slice(0)); return true }
}
registerProcessor('live-tap', Tap)`

function toBase64(pcm: Int16Array): string {
  const bytes = new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength)
  let s = ''
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(s)
}

function fromBase64(b64: string): Float32Array {
  const bin = atob(b64)
  const pcm = new Int16Array(bin.length >> 1)
  for (let i = 0; i < pcm.length; i++) pcm[i] = (bin.charCodeAt(2 * i) | (bin.charCodeAt(2 * i + 1) << 8)) << 16 >> 16
  const out = new Float32Array(pcm.length)
  for (let i = 0; i < pcm.length; i++) out[i] = pcm[i] / 0x8000
  return out
}

export class LiveVoiceCall {
  onMessage: (m: LiveMessage) => void = () => {}
  onLevel: (mic: number, voice: number) => void = () => {}
  onPlaying: (playing: boolean) => void = () => {}
  muted = false
  epoch = 0                               // bumps on every interruption; feeds from before it go quiet
  private ws?: WebSocket
  private ctx?: AudioContext
  private stream?: MediaStream
  private node?: AudioWorkletNode
  private analyser?: AnalyserNode
  private pending = new Float32Array(0)
  private playing = new Set<AudioBufferSourceNode>()
  private nextTime = 0
  private raf = 0
  private micLevel = 0
  private ended = false                   // end() was called: a start() still awaiting must not open a session

  async start(opts: { conversationId: string | null }) {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    })
    if (this.ended) { this.release(); return }      // ended while asking for the mic (e.g. a StrictMode remount)
    this.ctx = new AudioContext({ sampleRate: RATE })
    const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }))
    await this.ctx.audioWorklet.addModule(url)
    URL.revokeObjectURL(url)
    if (this.ended) { this.release(); return }
    this.analyser = this.ctx.createAnalyser()
    this.analyser.fftSize = 512
    this.analyser.connect(this.ctx.destination)

    const q = new URLSearchParams()
    if (opts.conversationId) q.set('conversation_id', opts.conversationId)
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    this.ws = new WebSocket(`${proto}://${location.host}/api/voice/live?${q}`)
    this.ws.onmessage = (e) => this.receive(JSON.parse(e.data) as LiveMessage)
    this.ws.onclose = (e) => {
      if (e.code === 4401) this.onMessage({ type: 'error', message: 'Please sign in again.' })
      this.onMessage({ type: 'closed' })
      this.release()
    }
    this.ws.onerror = () => this.onMessage({ type: 'error', message: 'Could not reach the voice service.' })
    await new Promise<void>((resolve, reject) => {
      this.ws!.addEventListener('open', () => resolve(), { once: true })
      this.ws!.addEventListener('close', () => reject(new Error('closed')), { once: true })
    }).catch((e) => { if (!this.ended) throw e })
    if (this.ended) return

    const src = this.ctx.createMediaStreamSource(this.stream)
    this.node = new AudioWorkletNode(this.ctx, 'live-tap')
    this.node.port.onmessage = (e: MessageEvent<Float32Array>) => this.capture(e.data)
    src.connect(this.node)
    const loop = () => {
      const buf = new Uint8Array(this.analyser!.fftSize)
      this.analyser!.getByteTimeDomainData(buf)
      let sum = 0
      for (const v of buf) sum += ((v - 128) / 128) ** 2
      this.onLevel(this.muted ? 0 : this.micLevel, Math.sqrt(sum / buf.length))
      this.raf = requestAnimationFrame(loop)
    }
    this.raf = requestAnimationFrame(loop)
  }

  send(m: LiveMessage) {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(m))
  }

  setConversation(conversationId: string) { this.send({ type: 'conversation', conversation_id: conversationId }) }
  speak(text: string, final = false) { if (text.trim() || final) this.send({ type: 'speak', text, final }) }

  /** Stop talking now: drop what is playing and what the relay still has queued. */
  interrupt() {
    this.epoch++
    this.flushPlayback()
    this.send({ type: 'interrupt' })
  }

  /** Hang up: the server records and charges the call, sends `ended`, then closes. */
  end() {
    this.ended = true
    this.flushPlayback()
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.send({ type: 'end' })
      setTimeout(() => this.ws?.close(), 3000)
    } else {
      if (this.ws) { this.ws.onclose = null; this.ws.onmessage = null; this.ws.close() }   // still connecting
      this.release()
    }
  }

  private capture(frame: Float32Array) {
    let sum = 0
    for (const v of frame) sum += v * v
    this.micLevel = Math.sqrt(sum / frame.length)
    if (this.muted) return
    const merged = new Float32Array(this.pending.length + frame.length)
    merged.set(this.pending)
    merged.set(frame, this.pending.length)
    this.pending = merged
    while (this.pending.length >= FRAME) {
      const chunk = this.pending.subarray(0, FRAME)
      const pcm = new Int16Array(FRAME)
      for (let i = 0; i < FRAME; i++) pcm[i] = Math.max(-1, Math.min(1, chunk[i])) * 0x7fff
      this.send({ type: 'audio', audio: toBase64(pcm) })
      this.pending = this.pending.slice(FRAME)
    }
  }

  private receive(m: LiveMessage) {
    if (m.type === 'audio') { this.play(m.audio as string); return }
    if (m.type === 'speech_started') { this.epoch++; this.flushPlayback() }
    this.onMessage(m)
  }

  private play(b64: string) {
    if (!this.ctx || !this.analyser) return
    const samples = fromBase64(b64)
    const buf = this.ctx.createBuffer(1, samples.length, RATE)
    buf.copyToChannel(samples as Float32Array<ArrayBuffer>, 0)
    const src = this.ctx.createBufferSource()
    src.buffer = buf
    src.connect(this.analyser)
    const at = Math.max(this.ctx.currentTime + 0.02, this.nextTime)
    src.start(at)
    this.nextTime = at + buf.duration
    if (!this.playing.size) this.onPlaying(true)
    this.playing.add(src)
    src.onended = () => { if (this.playing.delete(src) && !this.playing.size) this.onPlaying(false) }
  }

  private flushPlayback() {
    const was = this.playing.size > 0
    for (const s of this.playing) { try { s.stop() } catch { /* already stopped */ } }
    this.playing.clear()
    this.nextTime = 0
    if (was) this.onPlaying(false)
  }

  private release() {
    cancelAnimationFrame(this.raf)
    this.flushPlayback()
    this.node?.disconnect()
    this.stream?.getTracks().forEach((t) => t.stop())
    this.ctx?.close().catch(() => {})
    this.node = undefined; this.stream = undefined; this.ctx = undefined
  }
}

/** Reads one streamed answer aloud as it is written: each sentence goes to the voice as soon as it is finished
 *  (the relay gathers later ones while the first plays). Tables are never read cell by cell: a table becomes one
 *  line saying the details are on screen. An interruption (the user speaking, or a tap) silences the feed for
 *  the rest of the answer. */
export class SpeechFeed {
  private sent = 0
  private inTable = false
  private epoch: number
  private call: () => LiveVoiceCall | null
  constructor(call: () => LiveVoiceCall | null) { this.call = call; this.epoch = call()?.epoch ?? -1 }

  private live() { const c = this.call(); return c && c.epoch === this.epoch ? c : null }

  /** Where the text written so far can safely be cut: after the last complete line, or after the last finished
   *  sentence of the line being written (never inside a table row, heading or list marker). */
  private static cut(draft: string): number {
    let cut = draft.lastIndexOf('\n') + 1
    const line = draft.slice(cut)
    if (/^\s*(\||#|```)/.test(line)) return cut
    const marker = line.match(/^\s*(?:[-*•]|\d+\.)\s+/)?.[0].length ?? 0
    const ends = [...line.slice(marker).matchAll(/[.!?](?=\s)/g)]
    if (ends.length) cut += marker + ends[ends.length - 1].index! + 1
    return cut
  }

  private emit(text: string, final = false) {
    const out: string[] = []
    for (const line of text.split('\n')) {
      if (line.trimStart().startsWith('|')) {
        if (!this.inTable) out.push('The details are summarised in the table on screen.')
        this.inTable = true
      } else {
        if (line.trim()) this.inTable = false
        out.push(line)
      }
    }
    this.live()?.speak(out.join('\n'), final)
  }

  push(draft: string) {
    const cut = SpeechFeed.cut(draft)
    if (!this.live() || cut <= this.sent) return
    this.emit(draft.slice(this.sent, cut))
    this.sent = cut
  }

  finish(draft: string) {
    if (this.live()) this.emit(draft.slice(this.sent), true)
    this.sent = draft.length
  }

  /** The answer was rewritten from the start (answer.reset): stop and start over. */
  reset() {
    const c = this.live()
    if (c && this.sent) { c.interrupt(); this.epoch = c.epoch }
    this.sent = 0
    this.inTable = false
  }

  say(text: string) { this.live()?.speak(text, true) }
}
