// Opens a downloaded PDF on screen during a recording, the way a person would open the file they just downloaded:
// a document window over the app, with every page drawn by pdf.js from the real file (nothing is mocked).
// The pdf.js files and the PDF are served to the page through Playwright routes under <app>/__demo/, so they load
// from the app's own origin. The window's scroller is '.__pdf-body' (for Stage.scrollTo).
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { HERE } from './lib.mjs'

const PDFJS = join(HERE, 'node_modules', 'pdfjs-dist', 'build')

/** Serve pdf.js and `file` at /__demo/ on the page's origin. Call once per page before openPdf. */
export async function servePdf(page, file) {
  await page.route('**/__demo/**', (route) => {
    const name = new URL(route.request().url()).pathname.split('/').pop()
    if (name === 'doc.pdf') return route.fulfill({ body: readFileSync(file), contentType: 'application/pdf' })
    if (name === 'pdf.mjs' || name === 'pdf.worker.mjs')
      return route.fulfill({ body: readFileSync(join(PDFJS, name)), contentType: 'text/javascript' })
    return route.fulfill({ status: 404, body: '' })
  })
}

/** Show the document window with every page rendered; resolves when the pages are drawn. */
export async function openPdf(page, title) {
  await page.evaluate(async (title) => {
    const pdfjs = await import('/__demo/pdf.mjs')
    pdfjs.GlobalWorkerOptions.workerSrc = '/__demo/pdf.worker.mjs'
    const doc = await pdfjs.getDocument({ url: '/__demo/doc.pdf' }).promise
    const shade = document.createElement('div')
    shade.id = '__pdf'
    shade.innerHTML = `<style>
      #__pdf { position: fixed; inset: 0; z-index: 2147483000; background: rgba(20,22,21,.42); display: flex;
               align-items: center; justify-content: center; opacity: 0; transition: opacity .35s ease; }
      #__pdf.on { opacity: 1; }
      #__pdf .__pdf-win { width: 940px; height: 760px; background: #fff; border-radius: 12px; overflow: hidden; display: flex;
               flex-direction: column; box-shadow: 0 24px 70px rgba(0,0,0,.35); transform: scale(.94); transition: transform .4s cubic-bezier(.2,.7,.2,1); }
      #__pdf.on .__pdf-win { transform: none; }
      #__pdf .__pdf-bar { height: 44px; flex: none; display: flex; align-items: center; gap: 10px; padding: 0 16px;
               background: #f1f1ef; border-bottom: 1px solid #dcdcd6; font: 500 14px Inter, -apple-system, system-ui, sans-serif; color: #1c1f1d; }
      #__pdf .__pdf-dots { display: flex; gap: 7px; margin-right: 8px; }
      #__pdf .__pdf-dots i { width: 12px; height: 12px; border-radius: 50%; background: #d9d9d4; display: block; }
      #__pdf .__pdf-dots i:first-child { background: #ec6a5e; } #__pdf .__pdf-dots i:nth-child(2) { background: #f4bf4f; }
      #__pdf .__pdf-dots i:nth-child(3) { background: #61c554; }
      #__pdf .__pdf-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      #__pdf .__pdf-meta { color: #6b716d; font-weight: 450; }
      #__pdf .__pdf-body { flex: 1; overflow: auto; background: #e6e6e3; padding: 22px 0; display: flex; flex-direction: column;
               align-items: center; gap: 18px; }
      #__pdf canvas { width: 760px; background: #fff; box-shadow: 0 2px 10px rgba(0,0,0,.18); flex: none; }
    </style>
    <div class="__pdf-win"><div class="__pdf-bar"><span class="__pdf-dots"><i></i><i></i><i></i></span>
      <span class="__pdf-name"></span><span class="__pdf-meta"></span></div><div class="__pdf-body"></div></div>`
    shade.querySelector('.__pdf-name').textContent = title
    shade.querySelector('.__pdf-meta').textContent = `${doc.numPages} page${doc.numPages === 1 ? '' : 's'}`
    const body = shade.querySelector('.__pdf-body')
    for (let i = 1; i <= doc.numPages; i++) {
      const pg = await doc.getPage(i)
      const base = pg.getViewport({ scale: 1 })
      const vp = pg.getViewport({ scale: (760 / base.width) * 2 })        // drawn at 2x for sharp frames
      const c = document.createElement('canvas')
      c.width = vp.width; c.height = vp.height
      body.appendChild(c)
      await pg.render({ canvasContext: c.getContext('2d'), viewport: vp, canvas: c }).promise
    }
    document.body.appendChild(shade)
    requestAnimationFrame(() => requestAnimationFrame(() => shade.classList.add('on')))
  }, title)
  await page.waitForTimeout(500)
}

export async function closePdf(page) {
  await page.evaluate(() => { const s = document.getElementById('__pdf'); if (s) { s.classList.remove('on'); setTimeout(() => s.remove(), 400) } })
  await page.waitForTimeout(450)
}
