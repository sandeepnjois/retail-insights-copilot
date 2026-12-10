// Rehearsal for the district manager scenes: the ranking chart on a chosen model, then a PDF report from it.
//   node rehearse-dm.mjs [model]
import { chromium } from 'playwright'
import { APP, env, signIn, pickRole, ask, sleep } from './lib.mjs'

const E = env()
const model = process.argv[2] || 'gpt-6-luna'
const b = await chromium.launch()
const ctx = await b.newContext({ viewport: { width: 1440, height: 810 }, acceptDownloads: true })
const p = await ctx.newPage()
await signIn(p, E.DEMO_USER, E.DEMO_PASSWORD)
await pickRole(p, '4 stores')
await p.request.put(`${APP}/api/me/settings`, { data: { chat_model: model } })
await p.getByRole('button', { name: 'New chat', exact: true }).click(); await sleep(600)
for (const [i, q] of ['Rank my stores by net sales vs plan for Q3, with a chart',
                      'Turn this into a short PDF report for my weekly business review'].entries()) {
  const t0 = Date.now()
  await ask(p, q)
  await sleep(2500)
  await p.screenshot({ path: `shots/dm-${i}.png`, fullPage: true })
  const last = p.locator('.msg.msg-assistant').last()
  console.log(`\n=== ${q} (${((Date.now() - t0) / 1000).toFixed(0)}s)\n${(await last.innerText()).slice(0, 1200)}`)
  if (i === 0) await last.screenshot({ path: 'shots/dm-chart.png' })
}
const files = await (await p.request.get(`${APP}/api/outputs`)).json()
console.log(files.map((f) => [f.filename, f.file_id]))
await p.request.put(`${APP}/api/me/settings`, { data: { chat_model: null } })
await b.close()
