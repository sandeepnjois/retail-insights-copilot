// Voice check: a fake microphone plays a spoken question into dictation or live voice mode.
//   node voice-test.mjs dictate|live
import { chromium } from 'playwright'
import { join } from 'node:path'
import { HERE, env, signIn, pickRole, sleep } from './lib.mjs'

const mode = process.argv[2] || 'dictate'
const wav = join(HERE, 'out/mic', `mic-${mode === 'live' ? 'live' : 'dictate'}-padded.wav`)
const b = await chromium.launch({ args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream',
                                        `--use-file-for-fake-audio-capture=${wav}%noloop`, '--autoplay-policy=no-user-gesture-required'] })
const ctx = await b.newContext({ viewport: { width: 1600, height: 900 }, permissions: ['microphone'] })
const p = await ctx.newPage()
p.on('console', (m) => { if (m.type() === 'error') console.log('console:', m.text().slice(0, 200)) })
let audioBytes = 0
p.on('websocket', (ws) => ws.on('framereceived', (f) => {
  try { const m = JSON.parse(f.payload); if (m.type === 'audio') audioBytes += m.audio.length * 0.75; else console.log('ws<', JSON.stringify(m).slice(0, 160)) } catch { /* binary */ }
}))
const E = env()
await signIn(p, E.DEMO_USER, E.DEMO_PASSWORD)
await pickRole(p, 'S101')
await p.getByRole('button', { name: 'New chat', exact: true }).click(); await sleep(500)
if (mode === 'dictate') {
  await p.getByRole('button', { name: 'Dictate a message' }).click()
  await sleep(5500)
  await p.screenshot({ path: 'shots/v-recording.png' })
  await p.getByRole('button', { name: 'Stop and transcribe' }).click()
  await sleep(4000)
  console.log('composer:', await p.getByLabel('Message', { exact: true }).inputValue())
  await p.screenshot({ path: 'shots/v-dictated.png' })
} else {
  await p.getByRole('button', { name: 'Start voice mode' }).click()
  for (let i = 0; i < 12; i++) { await sleep(5000); await p.screenshot({ path: `shots/v-live-${i}.png` }) }
  console.log('voice audio received (s):', (audioBytes / 48000).toFixed(1))
}
await b.close()
