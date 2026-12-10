// Rehearsal: asks the planned questions for real and screenshots each answer (shots/r-*.png), to check the storyline.
import { chromium } from 'playwright'
import { env, signIn, pickRole, ask, sleep } from './lib.mjs'

const E = env()
const [role, ...qs] = process.argv.slice(2)          // node rehearse.mjs S101 "question 1" "question 2"
const b = await chromium.launch()
const p = await (await b.newContext({ viewport: { width: 1600, height: 900 } })).newPage()
await signIn(p, E.DEMO_USER, E.DEMO_PASSWORD)
await pickRole(p, role)
let i = 0
for (const q of qs) {
  i++
  await p.getByRole('button', { name: 'New chat', exact: true }).click(); await sleep(600)
  const t0 = Date.now()
  try { await ask(p, q) } catch (e) { console.log(`TIMEOUT ${q}`) }
  await sleep(2500)
  const name = `shots/r-${role}-${i}.png`
  await p.screenshot({ path: name, fullPage: true })
  const main = await p.locator('main').innerText().catch(() => '')
  console.log(`\n=== ${q}  (${((Date.now() - t0) / 1000).toFixed(0)}s) -> ${name}\n${main.slice(0, 1800)}`)
}
await b.close()
