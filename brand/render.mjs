// Draws the PNG files from the SVGs that brand/make.py and brand/loomi/make.py write, with the browser of the interface's tests:
//   (cd ui && node ../brand/render.mjs)
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const { chromium } = createRequire(join(here, '../ui/package.json'))('@playwright/test')
// [svg, png, width, height, background, share]: the mark on nothing, for avatars and icons; the banner as GitHub's social
// preview; and the icons of the installed web app (share: how much of the square the mark fills). A maskable icon keeps the
// mark inside the middle 80 %, which every phone's mask leaves; iOS puts its own corners on an apple-touch-icon.
const FILES = [
  ['xnloom-mark.svg', 'xnloom-mark-512.png', 512, 512, 'transparent', 1],
  ['xnloom-banner.svg', 'xnloom-banner.png', 1280, 640, '#0a0a0a', 1],
  ['xnloom-mark.svg', '../ui/public/icons/icon-192.png', 192, 192, 'transparent', 0.86],
  ['xnloom-mark.svg', '../ui/public/icons/icon-512.png', 512, 512, 'transparent', 0.86],
  ['xnloom-mark.svg', '../ui/public/icons/maskable-512.png', 512, 512, '#0a0a0a', 0.6],
  ['xnloom-mark.svg', '../ui/public/icons/apple-touch-icon.png', 180, 180, '#0a0a0a', 0.68],
  // Loomi, still, in each look (brand/loomi/make.py draws the SVGs): for documents, release notes and the website.
  ...['idle', 'thinking', 'working', 'learning', 'completed', 'waiting', 'error'].map(v => [`loomi/static/loomi-${v}.svg`, `loomi/png/loomi-${v}-256.png`, 256, 256, 'transparent', 0.9]),
  ['loomi/static/loomi-idle.svg', 'loomi/png/loomi-idle-512.png', 512, 512, 'transparent', 0.9],
]
// `node ../brand/render.mjs loomi` draws only the files whose name holds "loomi".
const only = process.argv[2]
const browser = await chromium.launch()
const page = await browser.newPage({ deviceScaleFactor: 1 })
for (const [svg, png, width, height, background, share] of FILES.filter(f => !only || f[1].includes(only))) {
  await page.setViewportSize({ width, height })
  const data = readFileSync(join(here, svg)).toString('base64')
  await page.setContent(`<body style="margin:0;background:${background};display:grid;place-items:center;width:${width}px;height:${height}px">
    <img src="data:image/svg+xml;base64,${data}" style="width:${width * share}px;height:${height * share}px;object-fit:contain"></body>`)
  await page.waitForFunction(() => document.images[0].complete)
  mkdirSync(dirname(join(here, png)), { recursive: true })
  writeFileSync(join(here, png), await page.screenshot({ omitBackground: background === 'transparent' }))
}
await browser.close()
