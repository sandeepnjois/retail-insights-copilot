/*
 * Voice helpers.
 *   Recorder  - captures the mic with an AudioWorklet and encodes 16-bit mono WAV in the browser, so the
 *               upload format is identical in every browser (no webm/mp4 codec differences).
 *   Speaker   - one shared player: reads an answer aloud part by part, prefetching the next part
 *               while the current one plays. Starting another answer stops the previous one.
 */
import { settingsStore } from './settings'
import { speakText } from './api'

const WORKLET = `class Tap extends AudioWorkletProcessor {
  process(inputs) { const ch = inputs[0] && inputs[0][0]; if (ch) this.port.postMessage(ch.slice(0)); return true }
}
registerProcessor('tap', Tap)`

export class Recorder {
  private ctx?: AudioContext
  private stream?: MediaStream
  private node?: AudioWorkletNode
  private chunks: Float32Array[] = []
  onLevel: (rms: number) => void = () => {}

  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    })
    try { this.ctx = new AudioContext({ sampleRate: 16000 }) } catch { this.ctx = new AudioContext() }
    const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }))
    await this.ctx.audioWorklet.addModule(url)
    URL.revokeObjectURL(url)
    const src = this.ctx.createMediaStreamSource(this.stream)
    this.node = new AudioWorkletNode(this.ctx, 'tap')
    this.node.port.onmessage = (e: MessageEvent<Float32Array>) => {
      this.chunks.push(e.data)
      let sum = 0
      for (const v of e.data) sum += v * v
      this.onLevel(Math.sqrt(sum / e.data.length))
    }
    src.connect(this.node)
  }

  /** Stop and return the recording as a WAV blob (null if nothing was captured). */
  async stop(): Promise<Blob | null> {
    const rate = this.ctx?.sampleRate ?? 16000
    this.release()
    const n = this.chunks.reduce((a, c) => a + c.length, 0)
    if (n < rate * 0.3) return null                       // < 0.3 s: treat as a mis-click
    const pcm = new Int16Array(n)
    let o = 0
    for (const c of this.chunks) for (const v of c) pcm[o++] = Math.max(-1, Math.min(1, v)) * 0x7fff
    this.chunks = []
    return wav(pcm, rate)
  }

  cancel() { this.release(); this.chunks = [] }

  private release() {
    this.node?.disconnect()
    this.stream?.getTracks().forEach((t) => t.stop())
    this.ctx?.close().catch(() => {})
    this.node = undefined; this.stream = undefined; this.ctx = undefined
  }
}

function wav(pcm: Int16Array, rate: number): Blob {
  const buf = new ArrayBuffer(44 + pcm.length * 2)
  const v = new DataView(buf)
  const str = (o: number, s: string) => [...s].forEach((ch, i) => v.setUint8(o + i, ch.charCodeAt(0)))
  str(0, 'RIFF'); v.setUint32(4, 36 + pcm.length * 2, true); str(8, 'WAVE')
  str(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true)
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true)
  str(36, 'data'); v.setUint32(40, pcm.length * 2, true)
  new Int16Array(buf, 44).set(pcm)
  return new Blob([buf], { type: 'audio/wav' })
}

/** Is the mic recording? Read-aloud is disabled meanwhile (and dictation is disabled while reading aloud). */
class RecordingState {
  active = false
  private listeners = new Set<(on: boolean) => void>()
  set(on: boolean) { this.active = on; this.listeners.forEach((l) => l(on)) }
  subscribe(l: (on: boolean) => void) { this.listeners.add(l); return () => { this.listeners.delete(l) } }
}
export const recording = new RecordingState()

type SpeakState = 'idle' | 'loading' | 'playing'
type Listener = (messageId: string | null, state: SpeakState) => void

// ---------------------------------------------------------------------------------------------
// Read-along: segment the rendered answer into sentences and words (with their DOM positions),
// speak sentence by sentence, highlight the current sentence + word, and let a click jump there.
// Highlights use the CSS Custom Highlight API, so React's DOM is never modified.
// ---------------------------------------------------------------------------------------------
type Piece = { node: Text; from: number; to: number; at: number }      // block-string offsets
type Word = { start: number; end: number }                               // offsets within the sentence text
type Sentence = { text: string; pieces: Piece[]; base: number; words: Word[] }

const BLOCKS = 'p, li, .md-section'
const SKIP = '.cite, em.ref, table, pre, code, .md-table-dl'
const ABBREV = /\b(?:vs|e\.g|i\.e|etc|approx|incl|avg|wk|no|est)\.$/i
const SENT = /(?:[^.!?]|[.!?](?=\S))+(?:[.!?]+(?=\s|$)|$)/g     // "." inside 57.1% or 4.3 never ends a sentence

function segment(root: HTMLElement): Sentence[] {
  const out: Sentence[] = []
  for (const block of root.querySelectorAll<HTMLElement>(BLOCKS)) {
    if (block.closest('table')) continue
    const pieces: Piece[] = []
    let text = ''
    const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT, {
      acceptNode: (n) => {
        const el = n.parentElement
        if (!el || el.closest(SKIP)) return NodeFilter.FILTER_REJECT
        if (el.closest(BLOCKS) !== block) return NodeFilter.FILTER_REJECT   // nested list items are their own blocks
        return NodeFilter.FILTER_ACCEPT
      },
    })
    for (let n = walker.nextNode() as Text | null; n; n = walker.nextNode() as Text | null) {
      pieces.push({ node: n, from: text.length, to: text.length + n.data.length, at: 0 })
      text += n.data
    }
    // sentence spans; a span ending in an abbreviation ("vs.", "e.g.") continues into the next one
    const spans: [number, number][] = []
    for (const m of text.matchAll(SENT)) {
      const span: [number, number] = [m.index ?? 0, (m.index ?? 0) + m[0].length]
      const prev = spans[spans.length - 1]
      if (prev && ABBREV.test(text.slice(prev[0], prev[1]).trim())) prev[1] = span[1]
      else spans.push(span)
    }
    for (const [from, to] of spans) {
      const raw = text.slice(from, to)
      const lead = raw.length - raw.trimStart().length
      const sentence = raw.trim()
      if (!/[A-Za-z0-9]/.test(sentence)) continue
      const base = from + lead
      const words = [...sentence.matchAll(/\S+/g)].map((w) => ({ start: w.index!, end: w.index! + w[0].length }))
      out.push({ text: sentence, base, words, pieces: pieces.filter((p) => p.to > base && p.from < base + sentence.length) })
    }
  }
  return out
}

function rangesFor(s: Sentence, a: number, b: number): Range[] {
  const from = s.base + a, to = s.base + b
  const out: Range[] = []
  for (const p of s.pieces) {
    const x = Math.max(from, p.from), y = Math.min(to, p.to)
    if (x >= y) continue
    const r = new Range()
    r.setStart(p.node, x - p.from)
    r.setEnd(p.node, y - p.from)
    out.push(r)
  }
  return out
}

const highlightsSupported = typeof CSS !== 'undefined' && 'highlights' in CSS && typeof Highlight !== 'undefined'
function paint(name: string, ranges: Range[]) {
  if (!highlightsSupported) return
  if (ranges.length) CSS.highlights.set(name, new Highlight(...ranges))
  else CSS.highlights.delete(name)
}

function caretAt(x: number, y: number): { node: Node; offset: number } | null {
  const d = document as Document & { caretPositionFromPoint?: (x: number, y: number) => { offsetNode: Node; offset: number } | null }
  const p = d.caretPositionFromPoint?.(x, y)
  if (p) return { node: p.offsetNode, offset: p.offset }
  const r = document.caretRangeFromPoint?.(x, y)
  return r ? { node: r.startContainer, offset: r.startOffset } : null
}

/** Single shared read-aloud player with read-along highlighting and click-to-jump. */
class Speaker {
  private audio = new Audio()
  private current: string | null = null
  private token = 0
  private clipId = 0                                    // one per clip: stops a finished clip's highlight loop
  private listeners = new Set<Listener>()
  private cache = new Map<string, Promise<Blob>>()
  private root: HTMLElement | null = null
  private sentences: Sentence[] = []
  private onClick = (e: MouseEvent) => this.handleClick(e)
  busy = false

  subscribe(l: Listener) { this.listeners.add(l); return () => { this.listeners.delete(l) } }
  private emit(state: SpeakState) { this.busy = state !== 'idle'; this.listeners.forEach((l) => l(this.current, state)) }

  private clip(id: string, text: string): Promise<Blob> {
    const key = `${id}|${text}`
    if (!this.cache.has(key)) {
      const p = speakText(id, text)
      p.catch(() => this.cache.delete(key))
      this.cache.set(key, p)
    }
    return this.cache.get(key)!
  }

  /** Start reading `messageId` (rendered inside `root`), optionally from a sentence / word. */
  async play(messageId: string, root: HTMLElement, fromSentence = 0, fromWord = 0) {
    this.halt()
    const token = ++this.token
    if (this.current !== messageId || this.root !== root) {
      this.detach()
      this.current = messageId
      this.root = root
      this.sentences = segment(root)
      root.addEventListener('click', this.onClick)
      root.classList.add('is-reading')
    }
    this.emit('loading')
    const id = messageId
    const textOf = (i: number, w = 0) => this.sentences[i].text.slice(this.sentences[i].words[w]?.start ?? 0)
    try {
      for (let i = fromSentence; i < this.sentences.length && token === this.token; i++) {
        const w0 = i === fromSentence ? fromWord : 0
        const clip = this.clip(id, textOf(i, w0))
        for (let k = 1; k <= 2 && i + k < this.sentences.length; k++) this.clip(id, textOf(i + k))   // prefetch
        const s = this.sentence(i)
        paint('tts-sentence', rangesFor(s, s.words[w0]?.start ?? 0, s.text.length))
        const blob = await clip
        if (token !== this.token) return
        await this.speak(blob, i, w0, token)
      }
    } catch {
      /* fall through to idle; the user can press play again */
    }
    if (token === this.token) this.stop()
  }

  /** Play one clip, moving the word highlight along an estimate of where speech is (no word timestamps). */
  private async speak(blob: Blob, i: number, w0: number, token: number) {
    const clip = ++this.clipId
    const url = URL.createObjectURL(blob)
    this.audio.src = url
    this.audio.defaultPlaybackRate = this.audio.playbackRate = settingsStore.value.tts_speed || 1   // Settings > Voice
    await this.audio.play()
    this.emit('playing')
    let s = this.sentence(i)
    const words = s.words.slice(w0)
    // weight = characters, plus a pause for punctuation; skip ~0.15 s of leading/trailing silence
    const weights = words.map((w) => w.end - w.start + 1 + (/[,;:]$/.test(s.text.slice(w.start, w.end)) ? 4 : 0))
    const total = weights.reduce((a, b) => a + b, 0)
    let shown = -1
    const tick = () => {
      if (clip !== this.clipId || token !== this.token || this.audio.paused) return
      const d = this.audio.duration || 1
      const p = Math.min(1, Math.max(0, (this.audio.currentTime - 0.15) / Math.max(0.3, d - 0.35)))
      let acc = 0, k = 0
      while (k < words.length - 1 && acc + weights[k] < p * total) acc += weights[k++]
      const now = this.sentence(i)
      if (now !== s) {                                 // the answer was re-rendered: paint the sentence again
        s = now
        shown = -1
        paint('tts-sentence', rangesFor(s, s.words[w0]?.start ?? 0, s.text.length))
      }
      if (k !== shown) { shown = k; paint('tts-word', rangesFor(s, words[k].start, words[k].end)) }
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
    await new Promise<void>((res) => { this.audio.onended = () => res(); this.audio.onpause = () => res() })
    this.clipId++                                       // end this clip's highlight loop before the next clip starts
    paint('tts-word', [])
    URL.revokeObjectURL(url)
  }

  /** Sentence `i`, segmenting the answer again if its text nodes were replaced (a re-render keeps the same text,
   *  so the sentence order and word offsets are unchanged). */
  private sentence(i: number): Sentence {
    const s = this.sentences[i]
    if (this.root && s?.pieces.some((p) => !p.node.isConnected)) {
      const fresh = segment(this.root)
      if (fresh.length === this.sentences.length) this.sentences = fresh
    }
    return this.sentences[i]
  }

  private handleClick(e: MouseEvent) {
    if (!this.current || !this.root) return
    if ((e.target as HTMLElement).closest('button, a, .chart-card, .md-table')) return
    if (window.getSelection()?.toString()) return                  // user is selecting text, not seeking
    const caret = caretAt(e.clientX, e.clientY)
    if (!caret) return
    for (let i = 0; i < this.sentences.length; i++) {
      const s = this.sentence(i)
      const p = s.pieces.find((x) => x.node === caret.node)
      if (!p) continue
      const at = p.from + caret.offset - s.base
      if (at < 0 || at > s.text.length) continue
      let w = s.words.findIndex((x) => at < x.end)
      if (w < 0) w = s.words.length - 1
      this.play(this.current, this.root, i, w)
      return
    }
  }

  private halt() {
    this.token++
    this.audio.pause()
    this.audio.removeAttribute('src')
  }

  private detach() {
    this.root?.removeEventListener('click', this.onClick)
    this.root?.classList.remove('is-reading')
    this.root = null
    this.sentences = []
  }

  stop() {
    this.halt()
    paint('tts-sentence', [])
    paint('tts-word', [])
    this.detach()
    if (this.current) { this.current = null; this.emit('idle') }
  }
}

export const speaker = new Speaker()
