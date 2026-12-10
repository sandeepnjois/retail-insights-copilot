// Renders the fictional S104 store visit notes (eval/fixtures) as a PDF, the document uploaded in the demo.
import { chromium } from 'playwright'
import { readFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { HERE } from './lib.mjs'

const md = readFileSync(join(HERE, '../../eval/fixtures/s104_visit_notes.md'), 'utf8')
const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;')
let html = '', list = null
for (const line of md.split('\n')) {
  const li = line.match(/^\s*(?:-|\d+\.)\s+(.*)/)
  const tag = /^\s*\d+\./.test(line) ? 'ol' : 'ul'
  if (li) { if (list !== tag) { if (list) html += `</${list}>`; html += `<${tag}>`; list = tag } html += `<li>${esc(li[1])}</li>`; continue }
  if (list) { html += `</${list}>`; list = null }
  if (line.startsWith('# ')) html += `<h1>${esc(line.slice(2))}</h1>`
  else if (line.startsWith('## ')) html += `<h2>${esc(line.slice(3))}</h2>`
  else if (line.trim()) html += `<p>${esc(line)}</p>`
}
if (list) html += `</${list}>`
mkdirSync(join(HERE, 'out', 'docs'), { recursive: true })
const b = await chromium.launch()
const p = await b.newPage()
await p.setContent(`<html><body style="font:14px/1.6 Inter,-apple-system,Segoe UI,sans-serif;color:#1c1f1d;padding:30px 44px">
  <div style="color:#1f5e4a;font-weight:600;letter-spacing:.12em;font-size:11px">CASCADE RIDGE OUTFITTERS · DISTRICT D10</div>
  <style>h1{font-size:24px;margin:8px 0 4px}h2{font-size:16px;margin:22px 0 6px;color:#1f5e4a}li{margin:4px 0}</style>${html}</body></html>`)
await p.pdf({ path: join(HERE, 'out', 'docs', 'S104 store visit notes.pdf'), format: 'A4', margin: { top: '20mm', bottom: '20mm' } })
await b.close()
console.log('out/docs/S104 store visit notes.pdf')
