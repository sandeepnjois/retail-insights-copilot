// Shared helpers for the demo video tooling: credentials from .env.demo, the app URL, and signing in through the
// real sign-in page (so the recording never needs database access or minted sessions).
import { readFileSync, existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const HERE = dirname(fileURLToPath(import.meta.url))
export const APP = process.env.DEMO_APP_URL || 'http://localhost:5173'

export function env() {
  const file = join(HERE, '.env.demo')
  if (!existsSync(file)) throw new Error('Missing demo/video/.env.demo (copy .env.demo.example and fill it in).')
  const out = {}
  for (const line of readFileSync(file, 'utf8').split('\n')) {
    const m = line.match(/^\s*([A-Z_]+)\s*=\s*(.*)\s*$/)
    if (m) out[m[1]] = m[2].replace(/^['"]|['"]$/g, '')
  }
  return out
}

/** Sign in on the sign-in page. `typeSlowly` types like a person (for the recorded take). */
export async function signIn(page, user, password, { typeSlowly = false } = {}) {
  await page.goto(`${APP}/`, { waitUntil: 'networkidle' })
  const btn = page.getByRole('button', { name: /^sign in$/i }).first()
  if (await btn.count()) await btn.click()
  const login = page.getByLabel(/email or username/i)
  await login.waitFor()
  if (typeSlowly) {
    await login.pressSequentially(user, { delay: 45 })
    await page.getByLabel(/^password$/i).pressSequentially(password, { delay: 30 })
  } else {
    await login.fill(user)
    await page.getByLabel(/^password$/i).fill(password)
  }
  await page.getByRole('button', { name: /^sign in$/i }).last().click()
  await page.waitForLoadState('networkidle')
}

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

/** Pick a role tile by its persona label and scope text (e.g. 'Store Manager', 'S101'). */
export async function pickRole(page, scopeText) {
  await page.locator('.persona-tile', { hasText: scopeText }).first().click()
  await page.waitForLoadState('networkidle')
  const notNow = page.getByRole('button', { name: /^not now$/i })
  try { await notNow.waitFor({ timeout: 2500 }); await notNow.click() } catch { /* no tour bubble */ }
}

/** Type a question in the composer and send it; resolves when the answer has finished. */
export async function ask(page, text, { typeDelay = 0, timeout = 240000 } = {}) {
  const done = page.getByRole('button', { name: 'Good response' })
  const before = await done.count()
  const box = page.getByLabel('Message', { exact: true })
  await box.click()
  if (typeDelay) await box.pressSequentially(text, { delay: typeDelay })
  else await box.fill(text)
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await page.waitForFunction(([n]) => document.querySelectorAll('[aria-label="Good response"]').length > n,
                             [before], { timeout })
}
