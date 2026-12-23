import { type Page, expect, test } from '@playwright/test'

/** How the conversation stays at its newest part while an answer comes: measured at every change of size from sending to the end. */

test.describe.configure({ timeout: 90_000 })      // each test waits for two or three answers that come slowly

const open = async (page: Page) => {
  await page.goto('/#token=test-token')
  await expect(page.getByTitle(/^[1-9]\d* models? available$/)).toBeVisible()
}
const ask = async (page: Page, text: string) => { await page.getByLabel('Message', { exact: true }).fill(text); await page.keyboard.press('Enter') }
/** Until the newest answer is complete: its last paragraph is there and the turn has its buttons. */
const done = async (page: Page, last = 59) => {
  const turn = page.locator('.chat > .turn').last()
  await expect(turn).toContainText(`Paragraph ${last} `, { timeout: 60_000 })
  await expect(turn.locator('.acts')).toBeVisible()
}

type Sample = { top: number; max: number; gap: number; ask: number; turns: number; what: string; at: number }
/** After every change of size, as it is painted (this observer comes after the conversation's own): where the view is, how far
 *  it can go, the space between the newest content and the composer, and where the message that was sent is on the screen. */
const watch = (page: Page) => page.evaluate(() => {
  const w = window as any
  w.samples = []
  const look = () => {
    const box = document.querySelector('.conversation')?.closest('.scroll')
    const dock = document.querySelector('.dock.sticky')
    const turns = [...document.querySelectorAll('.chat > .turn')]
    const last = turns.at(-1) && [...turns.at(-1)!.children].filter(c => (c as HTMLElement).offsetHeight > 0).at(-1)
    if (box && dock && last) w.samples.push({ top: box.scrollTop, max: box.scrollHeight - box.clientHeight,
      gap: dock.getBoundingClientRect().top - last.getBoundingClientRect().bottom, ask: turns.at(-1)!.querySelector('.ask')!.getBoundingClientRect().top,
      turns: turns.length, what: last.className, at: performance.now() })
  }
  w.watcher?.disconnect()
  w.watcher = new ResizeObserver(look)
  w.watcher.observe(document.querySelector('.conversation')!)
  w.watcher.observe(document.querySelector('.chat')!)
  w.watcher.observe(document.querySelector('.conversation')!.closest('.scroll')!)
})
const samples = (page: Page): Promise<Sample[]> => page.evaluate(() => { const w = window as any; w.watcher.disconnect(); return w.samples })

for (const viewport of [{ width: 1672, height: 941 }, { width: 1280, height: 800 }]) {
  test(`the view follows a coming answer to its end at ${viewport.width}x${viewport.height}`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await open(page)
    await ask(page, 'Please follow along, the first time')
    await done(page)
    await watch(page)
    await ask(page, 'Please follow along, once more')
    await expect(page.locator('.chat > .turn')).toHaveCount(2)
    await expect(page.locator('.status-card')).toBeVisible()
    await done(page)
    await page.waitForTimeout(300)
    const seen = await samples(page)
    expect(seen.length).toBeGreaterThan(5)
    // Pinned to the bottom in every frame, with no more space below the newest content than the conversation keeps there.
    const off = seen.filter(s => s.max - s.top > 1)
    const gaps = seen.map(s => s.gap)
    // The content only ever moves up the screen while it comes. When the status card gives way at the end, the text slides
    // down over a moment, in more than one step, instead of jumping.
    const down = seen.slice(1).flatMap((s, i) => s.turns === seen[i].turns && s.ask > seen[i].ask + 1 ? [{ by: s.ask - seen[i].ask, at: s.at, what: s.what }] : [])
    const back = down.filter(d => d.what !== 'acts').map(d => `${d.by.toFixed(0)} px down, now ${d.what}`)
    const slide = down.filter(d => d.what === 'acts'), slid = slide.reduce((n, d) => n + d.by, 0)
    console.log(`${viewport.width}x${viewport.height}: ${seen.length} changes, ${off.length} off the bottom (worst ${Math.max(0, ...seen.map(s => s.max - s.top))} px), gap ${Math.min(...gaps).toFixed(0)}..${Math.max(...gaps).toFixed(0)} px (${Math.max(...seen.filter(s => s.what !== 'acts').map(s => s.gap)).toFixed(0)} px while it ran, ${seen.at(-1)!.gap.toFixed(0)} px at the end), ${back.length} jumps down ${back.join(', ')}; at the end ${slid.toFixed(0)} px down in ${slide.length} steps over ${slide.length ? (slide.at(-1)!.at - slide[0].at).toFixed(0) : 0} ms`)
    expect(off).toEqual([])
    expect(Math.min(...gaps)).toBeGreaterThanOrEqual(0)
    expect(Math.max(...seen.filter(s => s.what !== 'acts').map(s => s.gap))).toBeLessThan(64)
    // and once the end has slid into place, the newest content sits right above the composer
    await expect.poll(() => page.evaluate(() => document.querySelector('.dock.sticky')!.getBoundingClientRect().top
      - [...document.querySelectorAll('.chat > .turn > .acts')].at(-1)!.getBoundingClientRect().bottom)).toBeLessThan(64)
    expect(back).toEqual([])
    if (slid > 8) expect(slide.length, 'the end slides down').toBeGreaterThan(1)
  })
}

test('a reader who scrolled up is left where they are while the answer comes, and followed again back at the bottom', async ({ page }) => {
  await open(page)
  await ask(page, 'Please follow along, the first time')
  await done(page)
  await ask(page, 'Please follow along, and I read above')
  await expect(page.locator('.status-card')).toBeVisible()
  await expect(page.locator('.chat > .turn').last()).toContainText('Paragraph 3 ')
  const box = page.locator('.scroll').filter({ has: page.locator('.conversation') }).first()
  await box.hover()
  await page.mouse.wheel(0, -600)
  await page.waitForTimeout(300)
  const before = await box.evaluate(e => e.scrollTop)
  expect(await box.evaluate(e => e.scrollHeight - e.clientHeight - e.scrollTop)).toBeGreaterThan(300)
  await watch(page)
  await page.waitForTimeout(1000)
  const reading = await samples(page)
  expect(reading.length).toBeGreaterThan(1)
  expect(Math.max(...reading.map(s => Math.abs(s.top - before)))).toBeLessThan(4)
  await expect(page.locator('.status-card')).toBeVisible()      // still coming
  await page.mouse.wheel(0, 100000)
  await done(page, 149)
  await page.waitForTimeout(500)
  expect(await box.evaluate(e => e.scrollHeight - e.clientHeight - e.scrollTop)).toBeLessThan(2)
})
