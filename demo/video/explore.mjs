// Exploration only: screenshots the signed-in screens so the storyboard can be planned (writes shots/*.png).
import { chromium } from 'playwright'
import { mkdirSync } from 'node:fs'
import { APP, env, signIn, sleep } from './lib.mjs'

const E = env()
mkdirSync('shots', { recursive: true })
const b = await chromium.launch()
const shot = (p, n) => p.screenshot({ path: `shots/${n}.png` })

const ctx = await b.newContext({ viewport: { width: 1600, height: 900 } })
const p = await ctx.newPage()
await signIn(p, E.DEMO_USER, E.DEMO_PASSWORD)
await sleep(800); await shot(p, '10-roles')
await p.locator('.persona-tile.tile-sm').first().click()
await p.waitForLoadState('networkidle'); await sleep(1500); await shot(p, '11-chat-home')
await p.getByRole('button', { name: /about your role/i }).click(); await sleep(1200); await shot(p, '12-role-guide')
await p.keyboard.press('Escape'); await sleep(400)
await p.getByRole('button', { name: 'Settings', exact: true }).click(); await sleep(1000); await shot(p, '13-settings')
await p.keyboard.press('Escape'); await sleep(400)
await ctx.close()

const actx = await b.newContext({ viewport: { width: 1600, height: 900 } })
const a = await actx.newPage()
await signIn(a, E.ADMIN_USER, E.ADMIN_PASSWORD)
await sleep(800); await shot(a, '20-admin-landing')
for (const tab of ['usage', 'traces', 'verified', 'models', 'trees', 'users']) {
  await a.goto(`${APP}/#/admin/${tab}`); await a.waitForLoadState('networkidle'); await sleep(1500); await shot(a, `21-admin-${tab}`)
}
await b.close()
