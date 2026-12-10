// The demo storyboard: drives the real app scene by scene in time with the narration and records each segment.
//   node record.mjs                 record every segment
//   node record.mjs appA admin      re-record only some segments (the others keep their last take)
// Segments: intro (card), appA (store manager), appB (voice, district manager, PDF report, upload, settings), admin, arch (card),
// close (card). Output: out/take/<segment>/ (frames + timeline.json). Then: node assemble.mjs
import { request } from 'playwright'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { APP, HERE, env, sleep } from './lib.mjs'
import { Stage, loadDurations } from './stage.mjs'
import { servePdf, openPdf, closePdf } from './pdf-viewer.mjs'

const E = env()
const D = loadDurations()
const MIC = (n) => join(HERE, 'out', 'mic', `mic-${n}-padded.wav`)
const STATE = join(HERE, 'out', 'take', 'demo-state.json')
const CARDS = pathToFileURL(join(HERE, 'cards.html')).href

const Q = {
  q1: 'How did my store do against plan last quarter, week by week?',
  why: 'Why was my store below plan in weeks 29 to 32?',
  whatif: 'What if we cut weekday labor hours by 10%?',
  rls: 'How did S102 Bellevue do against plan last quarter?',
  dm: 'Rank my stores by net sales vs plan for Q3, with a chart',
  deck: 'Turn this into a short PDF report for my weekly business review',
  table: 'Show my top 15 products by net sales last quarter, with units sold and gross margin %',
  upload: 'What are the action items in these visit notes, and does our data back up the shrink problem?',
}
const DOC = join(HERE, 'out', 'docs', 'S104 store visit notes.pdf')      // node make-doc.mjs
const DM_MODEL = 'gpt-6-luna'                                             // the district ranking chart is drawn best by this model
const TABLE_Q = /top 15 products/i                                        // finds this take's verified-query candidate
// Admin screens list people: anyone who is not a seeded demo user or the demo account is blurred in the recording.
const ALLOWED = { accounts: ['daniel.okafor', 'laura.mitchell', 'priya.raman', 'platform.admin', E.DEMO_USER.split('@')[0]],
                  names: ['Daniel Okafor', 'Laura Mitchell', 'Priya Raman', 'Platform Admin', 'Jordan Lee'] }

// ---------------------------------------------------------------- helpers
const answers = (p) => p.locator('[aria-label="Good response"]').count()

async function waitAnswer(p, before, timeout = 300000) {
  await p.waitForFunction((n) => document.querySelectorAll('[aria-label="Good response"]').length > n, before, { timeout })
  await sleep(600)
}

/** Type the question during the narration, send when the narration ends, fast-forward the wait. */
async function ask(s, text, narration) {
  const p = s.page
  if (narration) s.narrate(narration)
  const before = await answers(p)
  await s.click(p.getByLabel('Message', { exact: true }))
  await s.type(text)
  await s.narrationDone(0.3)
  await s.click(p.getByRole('button', { name: 'Send', exact: true }), { after: 100 })
  await s.moveTo(1180, 420)                      // park the pointer out of the way
  await s.fast(() => waitAnswer(p, before))
}

const toAnswerTop = (el) => {
  const m = [...el.querySelectorAll('.msg.msg-assistant')].pop()
  return m ? m.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 16 : 0
}
const toBottom = (el) => el.scrollHeight

/** While a read-aloud plays, keep the highlighted words in view (eased, about a third of the way down). */
async function followReading(p, seconds) {
  await p.evaluate((ms) => new Promise((done) => {
    const el = document.querySelector('.messages'), end = performance.now() + ms
    const tick = () => {
      const h = CSS.highlights?.get('tts-word') || CSS.highlights?.get('tts-sentence')
      const r = h && [...h][0]?.getBoundingClientRect()
      if (r && r.height) {
        const box = el.getBoundingClientRect(), off = r.top - box.top - box.height * 0.33
        if (Math.abs(off) > 30) el.scrollTop += off * 0.06
      }
      if (performance.now() < end) requestAnimationFrame(tick); else done()
    }
    tick()
  }), seconds * 1000)
}

async function newChat(s) {
  await s.click(s.page.getByRole('button', { name: 'New chat', exact: true }))
  await sleep(500)
}

async function dismissTour(p) {
  const b = p.getByRole('button', { name: /^not now$/i })
  try { await b.waitFor({ timeout: 2500 }); await b.click() } catch { /* not offered */ }
}

/** A clean starting point: no earlier chats or files in the demo workspaces, no cached answers. */
async function prepare(profiles) {
  const api = await request.newContext({ baseURL: APP })
  const ok = (r, what) => { if (!r.ok()) throw new Error(`${what}: HTTP ${r.status()}`) }
  ok(await api.post('/api/auth/login', { data: { login: E.DEMO_USER, password: E.DEMO_PASSWORD } }), 'demo sign-in')
  for (const profile of profiles) {
    ok(await api.post('/api/auth/profile', { data: { profile } }), `use ${profile}`)
    const { items } = await (await api.get('/api/conversations?limit=50')).json()
    for (const c of items) await api.delete(`/api/conversations/${c.conversation_id}`)
    const files = await (await api.get('/api/outputs')).json()
    for (const f of files) await api.delete(`/api/outputs/${f.file_id}`)
    await api.put('/api/me/settings', { data: { theme: 'system', chat_model: null } }).catch(() => {})
  }
  await api.post('/api/auth/profile', { data: { profile: null } })
  await api.dispose()
  const adm = await request.newContext({ baseURL: APP })
  ok(await adm.post('/api/auth/login', { data: { login: E.ADMIN_USER, password: E.ADMIN_PASSWORD } }), 'admin sign-in')
  await adm.post('/api/admin/answer-cache/flush')
  // an earlier take's verified query for the table question: out of the way, so this take's thumbs up is reviewed afresh
  const { items: vqs } = await (await adm.get('/api/admin/verified-queries')).json()
  for (const q of vqs.filter((x) => TABLE_Q.test(x.original_question || ''))) {
    const to = q.status === 'candidate' ? 'rejected' : q.status === 'approved' ? 'retired' : null
    if (to) await adm.post(`/api/admin/verified-queries/${q.query_id}/status`, { data: { status: to } })
  }
  await adm.dispose()
}

// ---------------------------------------------------------------- segments
async function card(name, steps = []) {
  const s = new Stage(name, { durations: D })
  const p = await s.open()
  await p.goto(`${CARDS}?card=${name}`)
  await s.startCapture()
  if (name === 'intro') { s.narrate('intro'); await s.narrationDone(0.8) }
  if (name === 'close') { s.narrate('close'); await s.narrationDone(1.5) }
  if (name === 'arch') {
    await p.evaluate(() => window.step(1)); s.narrate('arch1')
    await s.hold(5); await p.evaluate(() => window.step(2))
    await s.hold(6); await p.evaluate(() => window.step(3))
    await s.narrationDone(0.4)
    s.narrate('arch2'); await p.evaluate(() => window.step(4))
    await s.hold(8.5); await p.evaluate(() => window.step(5))
    await s.narrationDone(0.4)
    s.narrate('arch3'); await p.evaluate(() => window.step(6))
    await s.narrationDone(0.9)
  }
  await s.stopCapture(); await s.close()
}

async function appA() {
  const s = new Stage('appA', { micWav: MIC('dictate'), durations: D })
  const p = await s.open()
  await p.goto(APP, { waitUntil: 'networkidle' })
  await s.startCapture()

  // Home page: the use case, who it's for
  s.narrate('home')
  await s.hold(2.5)
  await s.scrollTo(null, (el) => document.querySelector('h2') ? [...document.querySelectorAll('h2')][0].getBoundingClientRect().top + el.scrollTop - 40 : 500, 2600)
  await s.hold(3)
  await s.scrollTo(null, (el) => { const h = [...document.querySelectorAll('h2')].find((x) => /what you can ask/i.test(x.textContent)); return h ? h.getBoundingClientRect().top + el.scrollTop - 40 : 1200 }, 2600)
  await s.narrationDone()
  s.narrate('who')
  await s.scrollTo(null, (el) => { const h = [...document.querySelectorAll('h2')].find((x) => /who it/i.test(x.textContent)); return h ? h.getBoundingClientRect().top + el.scrollTop - 60 : 1900 }, 2400)
  await s.pointAt(p.getByText('Store Manager', { exact: true }).last(), { ms: 900 })
  await s.hold(1.5)
  await s.pointAt(p.getByText('District Manager', { exact: true }).last(), { ms: 700 })
  await s.narrationDone()

  // Sign in, pick a role
  s.narrate('roles')
  await s.scrollTo(null, 0, 1200)
  await s.click(p.getByRole('button', { name: /^sign in$/i }).first())
  await s.pointAt(p.getByRole('button', { name: /continue with google/i }), { ms: 700 })
  await s.hold(1.6)
  await s.click(p.getByLabel(/email or username/i))
  await s.type(E.DEMO_USER, { delay: 22 })
  await s.click(p.getByLabel(/^password$/i))
  await p.keyboard.type(E.DEMO_PASSWORD, { delay: 25 })
  await s.click(p.getByRole('button', { name: /^sign in$/i }).last())
  await p.waitForLoadState('networkidle')
  await s.pointAt(p.locator('.persona-tile', { hasText: '4 stores' }), { ms: 700 })
  await s.narrationDone(0.1)
  await s.click(p.locator('.persona-tile', { hasText: 'S101' }))
  await p.waitForLoadState('networkidle')
  await dismissTour(p)

  // Start screen and role guide
  s.narrate('start')
  await p.locator('.kpi-card:not(.skeleton)').first().waitFor({ timeout: 20000 })
  for (const kpi of await p.locator('.kpi-card:not(.skeleton)').all().then((a) => a.slice(0, 3))) {
    await s.pointAt(kpi, { ms: 650 }); await s.hold(0.6)
  }
  await s.narrationDone()
  s.narrate('guide')
  await s.click(p.getByRole('button', { name: /about your role/i }))
  await s.hold(1.4)
  await s.click(p.getByRole('tab', { name: 'KPIs' }))
  await s.hold(2.2)
  await s.click(p.getByRole('tab', { name: 'Data' }))
  await s.narrationDone(0.2)
  await s.click(p.locator('.role-guide').getByRole('button', { name: 'Close' }))

  // Q1: plan vs actual, citations, chart, sources, follow-ups
  await ask(s, Q.q1, 'q1')
  s.narrate('q1a')
  await s.scrollTo('.messages', toAnswerTop, 1400)
  await s.hold(4)
  await s.scrollTo('.messages', (el) => el.scrollTop + 360, 2200)
  await s.narrationDone()
  s.narrate('q1b')
  const src = p.locator('.sources-head').last()
  await s.click(src)
  await s.hold(1.5)
  await s.scrollTo('.messages', toBottom, 1600)
  await s.pointAt(p.locator('[aria-label="Suggested next questions"] button').first(), { ms: 700 })
  await s.narrationDone()

  // Why: the driver tree
  await newChat(s)
  await ask(s, Q.why, 'why')
  s.narrate('whya')
  await s.scrollTo('.messages', toAnswerTop, 1400)
  await s.hold(5)
  await s.scrollTo('.messages', (el) => { const t = el.querySelector('.diagnosis, [class*="dtree"], [class*="diagnosis"]'); return t ? t.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 20 : el.scrollTop + 500 }, 2000)
  await s.hold(4)
  await s.scrollTo('.messages', (el) => el.scrollTop + 380, 3500)
  await s.narrationDone()

  // What-if: the scenario model
  await newChat(s)
  await ask(s, Q.whatif, 'whatif')
  s.narrate('whatifa')
  await s.scrollTo('.messages', toAnswerTop, 1400)
  await s.hold(6)
  await s.scrollTo('.messages', (el) => el.scrollTop + 420, 3000)
  await s.narrationDone()

  // Policy citation: the full document, cited section highlighted
  const answer = p.locator('.msg.msg-assistant').last()
  const chip = answer.locator('.answer-text .cite-S').first()
  if (await chip.count()) {
    s.narrate('sop')
    await s.click(chip)
    await s.hold(1)
    await s.click(answer.getByRole('button', { name: /view full document/i }).first())
    await p.locator('.sop-viewer .is-hl').first().waitFor({ timeout: 20000 })
    await s.hold(2)
    await s.scrollTo('.sop-viewer-body', (el) => el.scrollTop + 260, 2200)
    await s.hold(0.8)
    await s.scrollTo('.sop-viewer-body', (el) => { const h = el.querySelector('.is-hl'); return h ? h.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 70 : el.scrollTop }, 1600)
    await s.pointAt(p.locator('.sop-viewer .is-hl').first(), { dx: 0.4, dy: 0.3, ms: 800 })
    await s.narrationDone(0.2)
    await s.click(p.locator('.sop-viewer-head .icon-btn').last())
  } else console.log('  (no SOP citation in the what-if answer: document viewer scene skipped)')

  // Read aloud: the words are highlighted as they are read, so follow them up the answer
  s.narrate('readaloud')
  await s.scrollTo('.messages', toBottom, 1000)
  await s.narrationDone(0.2)
  const playing = s.waitAudio()
  await s.click(p.getByRole('button', { name: 'Read aloud' }).last())
  s.mark('fastStart'); await playing; s.mark('fastEnd')
  await s.moveTo(1240, 300, 500)
  await followReading(p, 10)
  await s.scrollTo('.messages', toBottom, 900)
  const stop = p.getByRole('button', { name: 'Stop reading' }).last()
  if (await stop.count()) await s.click(stop)

  // Row-level security: another store
  await newChat(s)
  await ask(s, Q.rls, 'rls')
  s.narrate('rlsa')
  await s.pointAt(p.locator('.msg.msg-assistant').last(), { dx: 0.3, dy: 0.3, ms: 900 })
  await s.narrationDone()

  // Dictation
  await newChat(s)
  s.narrate('dictate')
  await s.narrationDone(0.2)
  const before = await answers(p)
  await s.click(p.getByRole('button', { name: 'Dictate a message' }), { after: 0 })
  s.markMic()
  await s.hold(5.2)
  await s.click(p.getByRole('button', { name: 'Stop and transcribe' }))
  await p.waitForFunction(() => document.querySelector('[aria-label="Message"]')?.value?.length > 10, null, { timeout: 30000 })
  await s.hold(1)
  await s.click(p.getByRole('button', { name: 'Send', exact: true }))
  await s.moveTo(1180, 420)
  await s.fast(() => waitAnswer(p, before))
  s.narrate('dictatea')
  await s.scrollTo('.messages', toAnswerTop, 1200)
  await s.scrollTo('.messages', (el) => el.scrollTop + 300, 2200)
  await s.narrationDone()

  // A table: filter, download, copy into a spreadsheet; then a thumbs up (feeds the verified-query review)
  await newChat(s)
  await ask(s, Q.table)
  s.narrate('table')
  const tbl = p.locator('.msg.msg-assistant').last()
  await s.scrollTo('.messages', toAnswerTop, 1000)
  const tv = tbl.getByRole('button', { name: 'Table view' }).first()
  if (await tv.count()) await s.click(tv)
  await s.hold(0.8)
  const filter = tbl.getByLabel('Filter rows').first()
  if (await filter.count()) { await s.click(filter); await s.type('Kestrel', { delay: 70 }); await s.hold(1.4) }
  const dl = tbl.getByRole('button', { name: 'Download CSV' }).first()
  if (await dl.count()) await s.click(dl)
  await s.hold(0.6)
  const copy = tbl.getByRole('button', { name: 'Copy rows' }).first()
  if (await copy.count()) await s.click(copy)
  await s.narrationDone(0.2)
  s.narrate('thumbs')
  await s.scrollTo('.messages', toBottom, 900)
  await s.click(tbl.getByRole('button', { name: 'Good response' }))
  await s.narrationDone()

  await s.stopCapture()
  await s.ctx.storageState({ path: STATE })
  await s.close()
}

async function appB() {
  const s = new Stage('appB', { micWav: MIC('live'), durations: D })
  const p = await s.open({ storageState: STATE })
  await p.request.post(`${APP}/api/auth/profile`, { data: { profile: 'daniel.okafor' } })   // voice mode as Daniel
  await p.goto(APP, { waitUntil: 'networkidle' })
  await dismissTour(p)
  await p.getByRole('button', { name: 'New chat', exact: true }).click()
  await sleep(600)
  await s.startCapture()

  // Live voice mode
  s.narrate('live')
  await s.narrationDone(0.3)
  s.watchVoice()
  const before = await answers(p)
  await s.click(p.getByRole('button', { name: 'Start voice mode' }), { after: 0 })
  s.markMic()
  await s.moveTo(1180, 420)
  await waitAnswer(p, before, 180000)
  // let the voice finish reading (the floater goes back to Listening)
  await p.waitForFunction(() => document.querySelector('.voice-floater.is-listening'), null, { timeout: 90000 }).catch(() => {})
  await s.hold(1.2)
  await s.click(p.getByRole('button', { name: 'End voice mode' }))
  await s.hold(0.8)

  // District manager
  s.narrate('dm')
  await s.click(p.getByRole('button', { name: 'Switch role' }))
  await p.waitForLoadState('networkidle')
  await s.click(p.locator('.persona-tile', { hasText: '4 stores' }))
  await p.waitForLoadState('networkidle')
  await dismissTour(p)
  await p.request.put(`${APP}/api/me/settings`, { data: { chat_model: DM_MODEL } })   // shown under the answer
  await ask(s, Q.dm)
  s.narrate('dma')
  await s.scrollTo('.messages', toAnswerTop, 1400)
  await s.hold(3)
  await s.scrollTo('.messages', (el) => el.scrollTop + 300, 2200)
  await s.narrationDone()

  // A report from the conversation: downloaded and opened
  await ask(s, Q.deck, 'deck')
  await s.scrollTo('.messages', toBottom, 1200)
  const dlBtn = p.locator('.outputs').last().getByRole('button', { name: /^download .*\.pdf$/i }).first()
  if (await dlBtn.count()) {
    await s.pointAt(p.locator('.outputs').last(), { ms: 800 })
    await s.hold(0.8)
    const [download] = await Promise.all([p.waitForEvent('download'), s.click(dlBtn)])
    const pdf = join(s.dir, 'report.pdf')
    await download.saveAs(pdf)
    await servePdf(p, pdf)
    await s.narrationDone(0.1)
    s.narrate('deckopen')
    await openPdf(p, download.suggestedFilename())
    await s.moveTo(1250, 640, 600)
    await s.hold(4.5)
    await s.scrollTo('.__pdf-body', (el) => el.scrollTop + 700, 4200)
    await s.hold(1.5)
    await s.scrollTo('.__pdf-body', (el) => el.scrollTop + 520, 3000)
    await s.narrationDone(0.4)
    await closePdf(p)
  } else { console.log('  (no PDF in the report answer: open scene skipped)'); await s.narrationDone(0.4) }
  await p.request.put(`${APP}/api/me/settings`, { data: { chat_model: null } })

  // Their own document: upload and ask
  await newChat(s)
  s.narrate('upload')
  const [chooser] = await Promise.all([p.waitForEvent('filechooser'), s.click(p.getByRole('button', { name: 'Attach files' }))])
  await chooser.setFiles(DOC)
  await p.waitForFunction(() => !document.querySelector('[title="Waiting for the upload to finish"]'), null, { timeout: 60000 })
  await s.hold(0.8)
  await ask(s, Q.upload)
  s.narrate('uploada')
  await s.scrollTo('.messages', toAnswerTop, 1200)
  await s.hold(3)
  await s.scrollTo('.messages', (el) => el.scrollTop + 380, 2600)
  await s.narrationDone()

  // Settings
  s.narrate('settings')
  await s.click(p.getByRole('button', { name: 'Settings', exact: true }))
  await s.hold(1)
  const dlg = p.locator('.settings-panel')
  await s.click(dlg.getByRole('radio', { name: 'Dark', exact: true }))
  await s.hold(1.6)
  await s.click(dlg.getByRole('button', { name: 'Answers', exact: true }))
  await s.narrationDone(0.2)
  // the model list (a native drop-down is not drawn in a screen recording, so it is shown open as a list)
  s.narrate('models')
  const modelSel = 'select[aria-label="Model"]'
  await s.pointAt(dlg.locator(modelSel), { ms: 700 })
  await p.evaluate((q) => { document.querySelector(q).size = 12 }, modelSel)
  await s.hold(1.5)
  await s.scrollTo(modelSel, (el) => el.scrollHeight * 0.5, 4000)
  await s.hold(1.5)
  await s.scrollTo(modelSel, 0, 1800)
  await s.narrationDone(0.2)
  await p.evaluate((q) => { document.querySelector(q).size = 0 }, modelSel)
  await s.click(dlg.getByRole('button', { name: 'Voice', exact: true }))
  await s.hold(1.6)
  await s.click(dlg.getByRole('button', { name: 'Appearance', exact: true }))
  await s.click(dlg.getByRole('radio', { name: 'System', exact: true }).first())
  await s.narrationDone(0.2)
  await s.click(dlg.getByRole('button', { name: 'Close settings' }))

  await s.stopCapture(); await s.close()
}

async function admin() {
  const s = new Stage('admin', { durations: D })
  const p = await s.open()
  await p.goto(APP, { waitUntil: 'networkidle' })
  await p.getByRole('button', { name: /^sign in$/i }).first().click()
  await p.getByLabel(/email or username/i).fill(E.ADMIN_USER)
  await p.getByLabel(/^password$/i).fill(E.ADMIN_PASSWORD)
  await p.getByRole('button', { name: /^sign in$/i }).last().click()
  await p.waitForLoadState('networkidle')
  const tile = p.locator('.persona-tile.tile-admin')
  if (await tile.count()) { await tile.click(); await p.waitForLoadState('networkidle') }
  await p.evaluate((allowed) => {
    const ok = (cell) => {
      const t = (cell.textContent || '').trim(), acct = (t.match(/([a-z0-9._-]+)~/) || [])[1]
      return acct ? allowed.accounts.includes(acct) : allowed.names.some((n) => t.startsWith(n))
    }
    const run = () => document.querySelectorAll('table').forEach((tb) => {
      const i = [...tb.querySelectorAll('thead th')].findIndex((th) => th.textContent.trim() === 'User')
      if (i >= 0) tb.querySelectorAll('tbody tr').forEach((tr) => { const c = tr.children[i]; if (c) tr.style.filter = ok(c) ? '' : 'blur(6px)' })
    })
    new MutationObserver(run).observe(document.body, { childList: true, subtree: true }); run()
  }, ALLOWED)
  await sleep(1500)
  await s.startCapture()

  const headingTop = (text) => new Function('el', `const h = [...el.querySelectorAll('*')].find((x) => x.childElementCount === 0 && x.textContent.trim() === ${JSON.stringify(text)});
    return h ? h.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 30 : el.scrollTop + 600`)
  s.narrate('admin')
  for (const label of ['Chat turns', 'Latency', 'Feedback']) {
    const k = p.getByText(label, { exact: false }).first()
    if (await k.count()) { await s.pointAt(k, { ms: 550 }); await s.hold(0.4) }
  }
  await s.pointAt(p.getByText('Chat turns per day'), { ms: 600 })
  await s.hold(1)
  await s.scrollTo('.admin-main', headingTop('By user'), 2400)
  await s.hold(1.5)
  await s.scrollTo('.admin-main', headingTop('Agents & tools'), 2600)
  await s.pointAt(p.getByText('ask_diagnostic_analyst').first(), { ms: 800 })
  await s.narrationDone(0.2)
  await s.scrollTo('.admin-main', 0, 1000)

  s.narrate('traces')
  await s.click(p.getByRole('tab', { name: 'Agent traces' }))
  await sleep(800)
  const userSel = p.locator('.field', { hasText: 'User' }).locator('select')
  const demoUser = await userSel.locator('option').evaluateAll((os) => (os.find((o) => o.value.includes('~daniel.okafor') && /jordan/i.test(o.textContent)) || {}).value)
  if (demoUser) { await s.pointAt(userSel, { ms: 600 }); await userSel.selectOption(demoUser); await sleep(1200) }
  const row = p.locator('tr', { hasText: 'below plan in weeks 29' }).first()
  await s.click(row)
  await s.hold(2.5)
  const span = p.locator('.span-row', { hasText: 'mcp.diagnose' }).first()
  if (await span.count()) await s.click(span)
  await s.narrationDone(0.2)

  await p.keyboard.press('Escape'); await sleep(300)
  const drawer = () => p.locator('.drawer').last()
  const closeDrawer = async () => { const c = drawer().getByRole('button', { name: 'Close' }).first(); if (await c.count()) await s.click(c) }
  const idle = (label) => p.waitForFunction((l) => ![...document.querySelectorAll('button')].some((b) => b.textContent.includes(l)), label, { timeout: 90000 })

  // Verified queries: the thumbs-up answer's query, reviewed and approved
  s.narrate('verified')
  await s.click(p.getByRole('tab', { name: 'Verified queries' }))
  await sleep(1000)
  const cand = p.locator('tr.clickable', { hasText: TABLE_Q }).first()
  const mine = await cand.count()
  if (!mine) console.log('  (no candidate from the table question: showing the review drawer without approving)')
  await s.click(mine ? cand : p.locator('tr.clickable').first())
  await s.hold(1.2)
  await s.click(drawer().getByRole('button', { name: /draft with ai/i }))
  await idle('Drafting')
  await s.hold(1.5)
  await s.scrollTo('@drawer', (el) => el.scrollTop + 420, 2200)
  await s.click(drawer().getByRole('button', { name: /check & test run/i }))
  await idle('Testing')
  await s.hold(1.2)
  if (mine) { await s.click(drawer().getByRole('button', { name: /^approve$/i })); await s.hold(1.5) }
  await s.narrationDone(0.2)
  await closeDrawer()

  // Driver trees: the blueprint behind the why question
  s.narrate('trees')
  await s.click(p.getByRole('tab', { name: 'Driver trees' }))
  await sleep(800)
  await s.click(p.locator('tr.clickable', { hasText: 'Net sales' }).first())
  await s.hold(1.5)
  await s.scrollTo('@drawer', headingTop('Blueprint'), 1800)
  await s.hold(1.5)
  for (const n of (await drawer().locator('.react-flow__node').all()).slice(0, 4)) { await s.pointAt(n, { ms: 600 }); await s.hold(0.5) }
  await s.scrollTo('@drawer', (el) => el.scrollTop + 320, 2600)
  await s.narrationDone(0.2)
  await closeDrawer()

  // What-if models: persona grants, on/off, and how a hosted model is registered
  s.narrate('mdladmin')
  await s.click(p.getByRole('tab', { name: 'Models' }))
  await sleep(800)
  await s.click(p.locator('tr.clickable', { hasText: 'Labor hours' }).first())
  await s.hold(1.5)
  const sm = drawer().getByRole('checkbox', { name: 'Store Manager' })
  if (await sm.count()) { await s.click(sm); await s.hold(0.7); await s.click(sm); await s.hold(0.5) }    // shown, not saved
  await s.pointAt(drawer().getByRole('button', { name: /^(disable|enable)$/i }), { ms: 700 })
  await s.narrationDone(0.2)
  await closeDrawer()
  s.narrate('register')
  await s.click(p.getByRole('button', { name: 'Register a model' }))
  await s.hold(0.8)
  await s.click(drawer().getByPlaceholder(/models\.example\.com/))
  await s.type('http://127.0.0.1:8201/models/sales-forecast', { delay: 18 })
  await s.click(drawer().getByRole('button', { name: /read the endpoint|check the endpoint/i }))
  await idle('Reading')
  await s.hold(2)
  await s.scrollTo('@drawer', (el) => el.scrollTop + 360, 2400)
  await s.narrationDone(0.4)
  await closeDrawer()                                                           // read only: nothing is registered
  await s.stopCapture(); await s.close()
}

// ---------------------------------------------------------------- run
const ALL = ['intro', 'appA', 'appB', 'admin', 'arch', 'close']
const want = process.argv.slice(2).length ? process.argv.slice(2) : ALL
if (want.includes('appA')) await prepare(['daniel.okafor', 'laura.mitchell'])
else if (want.includes('appB')) await prepare(['laura.mitchell'])
for (const seg of ALL.filter((x) => want.includes(x))) {
  const t = Date.now()
  console.log(`recording ${seg}...`)
  if (seg === 'appA') await appA()
  else if (seg === 'appB') await appB()
  else if (seg === 'admin') await admin()
  else await card(seg)
  console.log(`  ${seg} done in ${((Date.now() - t) / 1000).toFixed(0)}s`)
}
