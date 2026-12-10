// The recording engine for the demo video. One Stage = one browser and one recorded segment.
//   - frames: Chrome's screencast (CDP), sharp JPEGs at 1920x1080 with wall-clock timestamps
//   - cursor: a visible pointer drawn in the page (headless Chrome has none), moved with eased paths
//   - timeline events: narration starts, fast-forward ranges, and every sound the app makes (read-aloud audio, live
//     voice audio from the WebSocket, the fake microphone's question), all on the same clock as the frames
// assemble.mjs turns the frames + timeline into video, speeding up the fast ranges and mixing the audio.
import { chromium } from 'playwright'
import { mkdirSync, writeFileSync, rmSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { HERE, sleep } from './lib.mjs'

export const VIEW = { width: 1440, height: 810 }          // x 4/3 device scale = 1920x1080 frames
const now = () => Date.now() / 1000
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2)

const PAGE_JS = `(() => {
  // Visible cursor and click ripple (headless Chrome draws no pointer)
  const install = () => {
    if (document.getElementById('__demo_cursor')) return
    const c = document.createElement('div')
    c.id = '__demo_cursor'
    c.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24"><path d="M4 2 L4 19 L8.6 14.9 L11.6 21.5 L14.4 20.3 L11.5 13.8 L17.6 13.6 Z" fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>'
    Object.assign(c.style, { position: 'fixed', left: '0px', top: '0px', zIndex: 2147483647, pointerEvents: 'none',
      transform: 'translate(' + (window.__mx ?? innerWidth / 2) + 'px,' + (window.__my ?? innerHeight / 2) + 'px)',
      filter: 'drop-shadow(0 2px 3px rgba(0,0,0,.25))' })
    document.documentElement.appendChild(c)
    const st = document.createElement('style')
    st.textContent = '@keyframes __demo_ripple { from { transform: translate(-50%,-50%) scale(.3); opacity: .55 } to { transform: translate(-50%,-50%) scale(1.6); opacity: 0 } }'
    document.documentElement.appendChild(st)
  }
  addEventListener('mousemove', (e) => {
    window.__mx = e.clientX; window.__my = e.clientY
    const c = document.getElementById('__demo_cursor'); if (!c) return install()
    c.style.transform = 'translate(' + e.clientX + 'px,' + e.clientY + 'px)'
  }, true)
  addEventListener('mousedown', (e) => {
    const r = document.createElement('div')
    Object.assign(r.style, { position: 'fixed', left: e.clientX + 'px', top: e.clientY + 'px', width: '44px', height: '44px',
      borderRadius: '50%', background: 'rgba(31,94,74,.45)', zIndex: 2147483646, pointerEvents: 'none',
      animation: '__demo_ripple .55s ease-out forwards' })
    document.documentElement.appendChild(r); setTimeout(() => r.remove(), 700)
  }, true)
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', install); else install()

  // Read-aloud: record what an <audio> element plays and when (the clip itself is fetched from its blob URL)
  const play = HTMLMediaElement.prototype.play
  HTMLMediaElement.prototype.play = function () {
    const src = this.currentSrc || this.src, t = Date.now() / 1000, rate = this.playbackRate
    if (src && window.__demoAudio) fetch(src).then((r) => r.arrayBuffer()).then((buf) => {
      const b = new Uint8Array(buf); let s = ''
      for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode(...b.subarray(i, i + 0x8000))
      window.__demoAudio({ kind: 'play', t, rate, b64: btoa(s) })
    }).catch(() => {})
    return play.apply(this, arguments)
  }
  const pause = HTMLMediaElement.prototype.pause      // the app's Audio() is not in the DOM: wrap pause() itself
  HTMLMediaElement.prototype.pause = function () {
    if (!this.paused && window.__demoAudio) window.__demoAudio({ kind: 'pause', t: Date.now() / 1000 })
    return pause.apply(this, arguments)
  }
})()`

export class Stage {
  constructor(name, { micWav = null, durations = {} } = {}) {
    this.name = name
    this.micWav = micWav
    this.durations = durations
    this.dir = join(HERE, 'out', 'take', name)
    rmSync(this.dir, { recursive: true, force: true })
    mkdirSync(join(this.dir, 'frames'), { recursive: true })
    this.frames = []
    this.events = []
    this.narrEnd = 0
    this.mx = VIEW.width / 2
    this.my = VIEW.height / 2
    this.audioN = 0
    this.audioWaiters = []
    this.voice = null                     // live voice capture: { chunks: [{t, b64}] }
  }

  async open({ storageState } = {}) {
    const args = ['--autoplay-policy=no-user-gesture-required', '--hide-scrollbars']
    if (this.micWav) args.push('--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream',
                               `--use-file-for-fake-audio-capture=${this.micWav}%noloop`)
    this.browser = await chromium.launch({ args })
    this.ctx = await this.browser.newContext({ viewport: VIEW, deviceScaleFactor: 4 / 3, storageState,
                                               permissions: ['clipboard-read', 'clipboard-write', ...(this.micWav ? ['microphone'] : [])] })
    await this.ctx.addInitScript(PAGE_JS)
    await this.ctx.exposeBinding('__demoAudio', (_src, m) => this.onAudio(m))
    this.page = await this.ctx.newPage()
    this.page.on('websocket', (ws) => {
      if (!ws.url().includes('/api/voice/live')) return
      ws.on('framereceived', (f) => {
        let m; try { m = JSON.parse(f.payload) } catch { return }
        const t = now()
        if (m.type === 'audio' && this.voice) {
          if (this.voice.fastOpen) { this.mark('fastEnd'); this.voice.fastOpen = false }
          this.voice.chunks.push({ t, b64: m.audio })
        } else if (m.type === 'transcript' && m.role === 'user' && this.voice?.fastThinking) {
          this.mark('fastStart'); this.voice.fastOpen = true
        }
      })
    })
    return this.page
  }

  onAudio(m) {
    if (m.kind === 'play') {
      const file = join(this.dir, `readaloud-${++this.audioN}.wav`)
      writeFileSync(file, Buffer.from(m.b64, 'base64'))
      this.events.push({ type: 'audio', t: m.t, file, rate: m.rate || 1 })
      this.audioWaiters.splice(0).forEach((r) => r())
    } else this.events.push({ type: 'audioPause', t: m.t })
  }

  /** Resolves when the page next starts playing an audio clip (read-aloud). */
  waitAudio() { return new Promise((r) => this.audioWaiters.push(r)) }

  // ---- capture ----
  async startCapture() {
    this.cdp = await this.ctx.newCDPSession(this.page)
    let n = 0
    this.cdp.on('Page.screencastFrame', ({ data, metadata, sessionId }) => {
      const file = join(this.dir, 'frames', `f${String(++n).padStart(6, '0')}.jpg`)
      writeFileSync(file, Buffer.from(data, 'base64'))
      this.frames.push({ file, t: metadata.timestamp ?? now() })
      this.cdp.send('Page.screencastFrameAck', { sessionId }).catch(() => {})
    })
    await this.cdp.send('Page.startScreencast', { format: 'jpeg', quality: 88, maxWidth: 1920, maxHeight: 1080, everyNthFrame: 1 })
    await this.nudge()
    await sleep(400)
    this.t0 = now()
    this.mark('start')
  }

  async stopCapture() {
    await this.narrationDone(0.6)
    this.mark('end')
    await this.cdp.send('Page.stopScreencast').catch(() => {})
    if (this.voice?.chunks.length) {
      const file = join(this.dir, 'voice.json')
      writeFileSync(file, JSON.stringify(this.voice.chunks))
      this.events.push({ type: 'voice', t: this.voice.chunks[0].t, file })
    }
    writeFileSync(join(this.dir, 'timeline.json'), JSON.stringify({ name: this.name, frames: this.frames, events: this.events }))
  }

  async close() { await this.browser?.close() }

  /** Repaint so the screencast sends a frame now (it only sends frames when something changes). */
  async nudge() { await this.page.evaluate(() => { document.documentElement.style.outline = document.documentElement.style.outline ? '' : '0px solid transparent' }) }

  mark(type, data = {}) { this.events.push({ type, t: now(), ...data }) }

  // ---- narration ----
  narrate(id) {
    const d = this.durations[id]
    if (d == null) throw new Error(`No narration clip for ${id} (run tts.py)`)
    this.mark('narration', { id })
    this.narrEnd = now() + d
  }

  async narrationDone(pad = 0.35) {
    const wait = this.narrEnd + pad - now()
    if (wait > 0) await sleep(wait * 1000)
  }

  /** Hold the picture for a while (keeps frames flowing for the encoder). */
  async hold(seconds) { await sleep(seconds * 1000); await this.nudge() }

  /** Run `fn` (a wait on the app) and speed up whatever part of it outlasts the narration. */
  async fast(fn) {
    const p = fn()
    let finished = false
    p.then(() => { finished = true }, () => { finished = true })
    await Promise.race([p, this.narrationDone(0.2)])
    if (!finished) {
      this.mark('fastStart')
      await p
      this.mark('fastEnd')
    }
    await p
  }

  // ---- pointer ----
  async moveTo(x, y, ms) {
    const dx = x - this.mx, dy = y - this.my
    const dist = Math.hypot(dx, dy)
    ms = ms ?? Math.min(950, 320 + dist * 0.55)
    const steps = Math.max(8, Math.round(ms / 16))
    const x0 = this.mx, y0 = this.my
    for (let i = 1; i <= steps; i++) {
      const k = ease(i / steps)
      await this.page.mouse.move(x0 + dx * k, y0 + dy * k)
      await sleep(ms / steps * 0.6)
    }
    this.mx = x; this.my = y
  }

  async pointAt(locator, { dx = 0.5, dy = 0.5, ms } = {}) {
    await locator.scrollIntoViewIfNeeded()
    const b = await locator.boundingBox()
    if (!b) throw new Error(`Not visible: ${locator}`)
    await this.moveTo(b.x + b.width * dx, b.y + b.height * dy, ms)
    return b
  }

  async click(locator, opts = {}) {
    await locator.waitFor({ state: 'visible', timeout: opts.timeout ?? 15000 })
    await this.pointAt(locator, opts)
    await sleep(140)
    await this.page.mouse.down(); await sleep(70); await this.page.mouse.up()
    await sleep(opts.after ?? 250)
  }

  /** Type like a person: a little uneven, never instant. */
  async type(text, { delay = 34 } = {}) {
    for (const ch of text) {
      await this.page.keyboard.type(ch)
      await sleep(delay + Math.random() * delay * 0.8 + (ch === ' ' ? 25 : 0))
    }
  }

  // ---- scrolling ----
  /** Smoothly scroll an element (CSS selector, or null for the page) to `top` (number or a function of el). */
  async scrollTo(selector, top, ms = 1200) {
    await this.page.evaluate(async ([sel, target, dur]) => {
      const scrollable = (e) => { const o = getComputedStyle(e).overflowY; return (o === 'auto' || o === 'scroll') && e.scrollHeight > e.clientHeight + 20 }
      const inDrawer = () => { const d = [...document.querySelectorAll('.drawer')].pop()      // '@drawer': the open drawer's scroller
        return d ? [d, ...d.querySelectorAll('*')].filter(scrollable).sort((x, y) => y.clientHeight - x.clientHeight)[0] : null }
      const el = !sel ? document.scrollingElement : sel === '@drawer' ? inDrawer() : document.querySelector(sel)
      if (!el) return
      const to = typeof target === 'number' ? target : (new Function('return ' + target))()(el)
      const from = el.scrollTop, max = el.scrollHeight - el.clientHeight
      const end = Math.max(0, Math.min(max, to))
      const e = (t) => (t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2)
      await new Promise((res) => {
        const s = performance.now()
        const tick = (n) => { const k = Math.min(1, (n - s) / dur); el.scrollTop = from + (end - from) * e(k); k < 1 ? requestAnimationFrame(tick) : res() }
        requestAnimationFrame(tick)
      })
    }, [selector, typeof top === 'function' ? top.toString() : top, ms])
  }

  /** Begin capturing a live voice call (call before turning voice mode on). */
  watchVoice({ fastThinking = true } = {}) { this.voice = { chunks: [], fastThinking, fastOpen: false } }

  /** The fake microphone starts playing when the page opens it: note when, so the question is heard in the video. */
  markMic() { if (this.micWav) this.events.push({ type: 'mic', t: now() + 0.12, file: this.micWav }) }
}

export function loadDurations() {
  return JSON.parse(readFileSync(join(HERE, 'out', 'narration', 'durations.json'), 'utf8'))
}
