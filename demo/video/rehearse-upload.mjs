// Rehearsal for an upload question: attaches a file, asks, prints the answer (shots/r-upload.png).
//   node rehearse-upload.mjs "<role scope text>" "<file>" "<question>"
import { chromium } from 'playwright'
import { env, signIn, pickRole, ask, sleep } from './lib.mjs'
const [role, file, q] = process.argv.slice(2)
const E = env()
const b = await chromium.launch()
const p = await (await b.newContext({ viewport: { width: 1600, height: 900 } })).newPage()
await signIn(p, E.DEMO_USER, E.DEMO_PASSWORD)
await pickRole(p, role)
await p.getByRole('button', { name: 'New chat', exact: true }).click(); await sleep(500)
const [chooser] = await Promise.all([p.waitForEvent('filechooser'), p.getByRole('button', { name: 'Attach files' }).click()])
await chooser.setFiles(file)
await p.waitForFunction(() => !document.querySelector('[title="Waiting for the upload to finish"]'), null, { timeout: 60000 })
await sleep(1500)
const t0 = Date.now()
await ask(p, q)
await sleep(2000)
await p.screenshot({ path: 'shots/r-upload.png' })
console.log(`(${((Date.now() - t0) / 1000).toFixed(0)}s)\n` + (await p.locator('.msg.msg-assistant').last().innerText()).slice(0, 2000))
await b.close()
