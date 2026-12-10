// Turns the recorded takes into the final video: out/demo.mp4 (1920x1080, 30 fps, H.264 + AAC).
//   1. each segment's screencast frames -> constant-rate video; waits marked fast are sped up with a "Sped up" badge
//   2. segments joined with a short dip to the page colour
//   3. audio: narration, the fake microphone's spoken questions, read-aloud and live voice replies, each placed on
//      the time-warped timeline, mixed and loudness-normalised
//   node assemble.mjs [name.mp4]      (default out/demo.mp4)
import { chromium } from 'playwright'
import { execFileSync } from 'node:child_process'
import { existsSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { HERE } from './lib.mjs'

const ORDER = ['intro', 'appA', 'appB', 'admin', 'arch', 'close']
const TAKE = join(HERE, 'out', 'take')
const WORK = join(HERE, 'out', 'work')
const FPS = 30
const BG = '0xf7f6f2'
mkdirSync(WORK, { recursive: true })

const ff = (args) => execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', ...args], { stdio: 'inherit' })
const probe = (f) => Number(execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', f]).toString())

/** How long a wait lasts on screen once sped up: short waits stay short, long ones land around 3-4 seconds. */
const fastLen = (d) => Math.min(d, 1.4 + d * 0.09)

async function badge() {
  const file = join(WORK, 'badge.png')
  if (existsSync(file)) return file
  const b = await chromium.launch()
  const p = await b.newPage({ viewport: { width: 1440, height: 810 }, deviceScaleFactor: 4 / 3 })
  await p.setContent(`<html><body style="margin:0;background:transparent">
    <div style="position:fixed;right:28px;top:22px;padding:7px 14px;border-radius:999px;background:rgba(28,31,29,.78);
      color:#fff;font:600 14px Inter,-apple-system,system-ui,sans-serif;letter-spacing:.02em">&#9654;&#9654;&nbsp; Sped up</div></body></html>`)
  await p.screenshot({ path: file, omitBackground: true })
  await b.close()
  return file
}

function pieces(events, T0, T1) {
  const out = []
  let cur = T0, open = null
  for (const e of events.filter((x) => x.type === 'fastStart' || x.type === 'fastEnd').sort((a, b) => a.t - b.t)) {
    if (e.type === 'fastStart' && open === null) { open = Math.max(e.t, cur) }
    else if (e.type === 'fastEnd' && open !== null) {
      if (open > cur) out.push({ a: cur, b: open, f: 1 })
      const d = e.t - open
      if (d > 0.3) out.push({ a: open, b: e.t, f: d / fastLen(d) })
      cur = e.t; open = null
    }
  }
  if (T1 > cur) out.push({ a: cur, b: T1, f: 1 })
  return out
}

function warpFn(ps) {
  return (t) => {
    let acc = 0
    for (const p of ps) {
      if (t <= p.a) return acc
      if (t < p.b) return acc + (t - p.a) / p.f
      acc += (p.b - p.a) / p.f
    }
    return acc
  }
}

async function segment(name, badgeFile) {
  const tl = JSON.parse(readFileSync(join(TAKE, name, 'timeline.json'), 'utf8'))
  const T0 = tl.events.find((e) => e.type === 'start').t
  const T1 = tl.events.find((e) => e.type === 'end').t
  const frames = tl.frames.sort((a, b) => a.t - b.t)
  // frames from the one on screen at T0 to the end
  let first = frames.findLastIndex((f) => f.t <= T0)
  if (first < 0) first = 0
  const use = frames.slice(first).filter((f) => f.t <= T1)
  const lines = []
  use.forEach((f, i) => {
    const start = Math.max(f.t, T0)
    const end = i + 1 < use.length ? Math.max(use[i + 1].t, T0) : T1
    lines.push(`file '${f.file}'`, `duration ${Math.max(0.001, end - start).toFixed(4)}`)
  })
  lines.push(`file '${use.at(-1).file}'`)
  const list = join(WORK, `${name}-frames.txt`)
  writeFileSync(list, lines.join('\n'))
  const raw = join(WORK, `${name}-raw.mp4`)
  ff(['-f', 'concat', '-safe', '0', '-i', list, '-vf', `scale=1920:1080:flags=lanczos,setsar=1,fps=${FPS},format=yuv420p`,
      '-c:v', 'libx264', '-preset', 'medium', '-crf', '16', raw])

  const ps = pieces(tl.events, T0, T1)
  const rel = ps.map((p) => ({ a: p.a - T0, b: p.b - T0, f: p.f }))
  const total = rel.reduce((s, p) => s + (p.b - p.a) / p.f, 0)
  const fasts = rel.filter((p) => p.f > 1).length
  let g = `[0:v]split=${rel.length}${rel.map((_, i) => `[s${i}]`).join('')};`
  if (fasts) g += `[1:v]split=${fasts}${Array.from({ length: fasts }, (_, i) => `[b${i}]`).join('')};`
  let bi = 0
  rel.forEach((p, i) => {
    g += `[s${i}]trim=start=${p.a.toFixed(3)}:end=${p.b.toFixed(3)},setpts=(PTS-STARTPTS)/${p.f.toFixed(4)}`
    if (p.f > 1) g += `,fps=${FPS}[t${i}];[t${i}][b${bi++}]overlay=0:0:shortest=1[p${i}];`
    else g += `[p${i}];`
  })
  g += `${rel.map((_, i) => `[p${i}]`).join('')}concat=n=${rel.length}:v=1:a=0,fps=${FPS},`
  g += `fade=t=in:st=0:d=0.35:color=${BG},fade=t=out:st=${Math.max(0, total - 0.35).toFixed(3)}:d=0.35:color=${BG}[v]`
  const out = join(WORK, `${name}.mp4`)
  const inputs = ['-i', raw]
  if (fasts) inputs.push('-loop', '1', '-i', badgeFile)
  ff([...inputs, '-filter_complex', g, '-map', '[v]', '-c:v', 'libx264', '-preset', 'medium', '-crf', '17',
      '-pix_fmt', 'yuv420p', '-r', String(FPS), out])
  return { name, file: out, T0, events: tl.events, warp: warpFn(ps), duration: probe(out) }
}

/** Live voice: the relay's PCM chunks, scheduled back to back as the browser plays them, as one WAV. */
function voiceWav(chunksFile, out) {
  const chunks = JSON.parse(readFileSync(chunksFile, 'utf8'))
  const RATE = 24000
  const t0 = chunks[0].t
  let cursor = 0
  const parts = []
  for (const c of chunks) {
    const pcm = Buffer.from(c.b64, 'base64')
    const start = Math.max(c.t - t0, cursor)
    parts.push({ start, pcm })
    cursor = start + pcm.length / 2 / RATE
  }
  const n = Math.ceil(cursor * RATE)
  const data = Buffer.alloc(n * 2)
  for (const p of parts) p.pcm.copy(data, Math.round(p.start * RATE) * 2)
  const h = Buffer.alloc(44)
  h.write('RIFF', 0); h.writeUInt32LE(36 + data.length, 4); h.write('WAVE', 8); h.write('fmt ', 12)
  h.writeUInt32LE(16, 16); h.writeUInt16LE(1, 20); h.writeUInt16LE(1, 22); h.writeUInt32LE(RATE, 24)
  h.writeUInt32LE(RATE * 2, 28); h.writeUInt16LE(2, 32); h.writeUInt16LE(16, 34); h.write('data', 36); h.writeUInt32LE(data.length, 40)
  writeFileSync(out, Buffer.concat([h, data]))
  return out
}

const segs = []
const badgeFile = await badge()
for (const name of ORDER) {
  if (!existsSync(join(TAKE, name, 'timeline.json'))) { console.log(`(no take for ${name}, skipped)`); continue }
  console.log(`encoding ${name}...`)
  segs.push(await segment(name, badgeFile))
}

// audio clips on the global timeline
const clips = []
let offset = 0
for (const s of segs) {
  const at = (t) => offset + s.warp(t)
  for (const e of s.events) {
    if (e.type === 'narration') clips.push({ file: join(HERE, 'out', 'narration', `${e.id}.wav`), at: at(e.t), gain: 1 })
    else if (e.type === 'mic') clips.push({ file: e.file, at: at(e.t), gain: 0.9 })
    else if (e.type === 'voice') clips.push({ file: voiceWav(e.file, join(WORK, `${s.name}-voice.wav`)), at: at(e.t), gain: 0.95 })
    else if (e.type === 'audio') {
      const pause = s.events.find((x) => x.type === 'audioPause' && x.t > e.t + 0.2)
      clips.push({ file: e.file, at: at(e.t), gain: 0.95, max: pause ? (pause.t - e.t) * e.rate : undefined })
    }
  }
  offset += s.duration
}

writeFileSync(join(WORK, 'clips.json'), JSON.stringify(clips, null, 1))
const vlist = join(WORK, 'segments.txt')
writeFileSync(vlist, segs.map((s) => `file '${s.file}'`).join('\n'))
const video = join(WORK, 'video.mp4')
ff(['-f', 'concat', '-safe', '0', '-i', vlist, '-c', 'copy', video])

const args = ['-i', video]
let g = ''
clips.forEach((c, i) => {
  args.push('-i', c.file)
  const ms = Math.max(0, Math.round(c.at * 1000))
  g += `[${i + 1}:a]aresample=48000,aformat=channel_layouts=mono${c.max ? `,atrim=duration=${c.max.toFixed(3)},afade=t=out:st=${Math.max(0, c.max - 0.25).toFixed(3)}:d=0.25` : ''},volume=${c.gain},adelay=${ms}:all=1[a${i}];`
})
g += `${clips.map((_, i) => `[a${i}]`).join('')}amix=inputs=${clips.length}:normalize=0:dropout_transition=0,apad,loudnorm=I=-16:TP=-1.5:LRA=11[aout]`
const final = join(HERE, 'out', process.argv[2] || 'demo.mp4')   // node assemble.mjs demo-v2.mp4
ff([...args, '-filter_complex', g, '-map', '0:v', '-map', '[aout]', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
    '-ar', '48000', '-shortest', '-movflags', '+faststart', final])
console.log(`\n${final}  ${probe(final).toFixed(1)}s  (${segs.map((s) => `${s.name} ${s.duration.toFixed(1)}s`).join(', ')})`)
