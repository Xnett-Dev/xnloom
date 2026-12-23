import { type Page, expect, test } from '@playwright/test'

// Loomi in the app: the welcome screen, the status of a running answer, a session behind another tab, the settings and a phone,
// against the real server with a scripted model.

const open = async (page: Page) => {
  const problems: string[] = []
  page.on('pageerror', e => problems.push(e.message))
  page.on('console', m => { if (m.type() === 'error' && !m.text().includes('409')) problems.push(m.text()) })
  await page.goto('/#token=test-token')
  await expect(page.getByTitle(/^[1-9]\d* models? available$/)).toBeVisible()
  return problems
}
const ask = async (page: Page, text: string) => { await page.getByLabel('Message', { exact: true }).fill(text); await page.keyboard.press('Enter') }
const settings = async (page: Page) => {
  await page.getByRole('navigation').getByRole('button', { name: 'Settings', exact: true }).click()
  await page.locator('#settings-loomi').scrollIntoViewIfNeeded()
}

test('the welcome screen shows Loomi by the name, ready to weave', async ({ page }) => {
  const problems = await open(page)
  const hero = page.locator('.hero-name svg.loomi')
  await expect(hero).toBeVisible()
  await expect(hero).toHaveAttribute('data-visual', 'idle')
  await expect(hero).toHaveAttribute('data-motion', 'on')
  await expect(page.getByText('Ready to weave.')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'xnloom', exact: true })).toBeVisible()      // the wordmark stays
  await expect(page.locator('.hero-logo')).toHaveCount(0)                                   // no X logo above Loomi
  // A hidden page stops every figure.
  await page.evaluate(() => { Object.defineProperty(document, 'hidden', { value: true, configurable: true }); document.dispatchEvent(new Event('visibilitychange')) })
  await expect(page.locator('html')).toHaveAttribute('data-loomi-paused', '')
  await page.evaluate(() => { Object.defineProperty(document, 'hidden', { value: false, configurable: true }); document.dispatchEvent(new Event('visibilitychange')) })
  await expect(page.locator('html')).not.toHaveAttribute('data-loomi-paused', '')
  await page.screenshot({ path: 'test-results/loomi-welcome.png' })
  expect(problems).toEqual([])
})

test('a running answer has one small Loomi, the loom line over the technical one, and nothing moves', async ({ page }) => {
  const problems = await open(page)
  await ask(page, 'Write until I stop it')
  const card = page.locator('.status-card')
  await expect(card.locator('svg.loomi')).toBeVisible()
  await expect(card.locator('.loom-text')).toHaveText(/\.\.\.$|\.$/)
  await expect(card.locator('.status-tech')).toHaveText('Writing the answer')
  await expect(page.locator('.main svg.loomi')).toHaveCount(1)                     // only beside the status
  // While the words stream in, the card keeps its height and the message box its place.
  const box = page.getByLabel('Message', { exact: true })
  const samples: number[][] = []
  for (let i = 0; i < 8; i++) {
    samples.push([(await card.boundingBox())!.height, (await box.boundingBox())!.y])
    await page.waitForTimeout(150)
  }
  expect(new Set(samples.map(s => s[0])).size).toBe(1)
  expect(new Set(samples.map(s => s[1])).size).toBe(1)
  await page.screenshot({ path: 'test-results/loomi-chat.png' })
  await page.getByLabel('Stop', { exact: true }).click()
  await expect(card).toHaveCount(0)
  // A finished answer: a short "All threads connected." that goes again.
  // Watched from before the question: on a busy computer the moment can come and go between two looks.
  const moment = page.waitForFunction(() => [...document.querySelectorAll('.loomi-moment')].some(e => e.textContent === 'All threads connected.'), null, { polling: 'raf', timeout: 20_000 })
  await ask(page, 'Good morning')
  await moment
  await expect(page.getByText('All threads connected.')).toHaveCount(0, { timeout: 5_000 })
  expect(problems).toEqual([])
})

test('a session that works behind another tab shows Loomi in its tab', async ({ page }) => {
  const problems = await open(page)
  await ask(page, 'Write until I stop it')
  await expect(page.locator('.status-card')).toBeVisible()
  await page.getByRole('button', { name: 'New tab' }).click()
  const tab = page.getByRole('tablist', { name: 'Open sessions' }).getByRole('tab').filter({ hasText: 'until I stop it' })
  await expect(tab.locator('svg.loomi')).toBeVisible({ timeout: 10_000 })
  await expect(tab).toHaveAttribute('title', /Looming\.\.\.|Weaving|threads|weave/)
  await page.screenshot({ path: 'test-results/loomi-tabs.png' })
  await tab.click()
  await page.getByLabel('Stop', { exact: true }).click()
  expect(problems).toEqual([])
})

test('the settings change Loomi, are kept, and follow reduced motion', async ({ page }) => {
  const problems = await open(page)
  await settings(page)
  await expect(page.getByRole('navigation', { name: 'Parts of the settings' }).getByText('Loomi', { exact: true })).toBeVisible()
  const preview = page.getByRole('figure', { name: 'Loomi preview' })
  await expect(preview.locator('svg.loomi')).toHaveAttribute('data-motion', 'on')
  await page.getByRole('group', { name: 'Preview state' }).getByRole('button', { name: 'Working' }).click()
  await expect(preview.locator('svg.loomi')).toHaveAttribute('data-visual', 'working')
  await page.screenshot({ path: 'test-results/loomi-settings.png' })

  // The system asks for less motion: Loomi stands still, unless told never to.
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect(preview.locator('svg.loomi')).toHaveAttribute('data-motion', 'off')
  await page.getByLabel('Reduce motion').selectOption('off')
  await expect(preview.locator('svg.loomi')).toHaveAttribute('data-motion', 'on')
  await page.getByLabel('Reduce motion').selectOption('system')
  await page.emulateMedia({ reducedMotion: 'no-preference' })

  // Minimal: no figure, the old status dot, and so after a reload.
  await page.getByRole('group', { name: 'Mode' }).getByRole('button', { name: 'Minimal' }).click()
  await page.reload()
  await expect(page.getByTitle(/^[1-9]\d* models? available$/)).toBeVisible()
  await page.getByRole('button', { name: /New session/ }).first().click()
  await expect(page.getByRole('heading', { name: 'xnloom', exact: true })).toBeVisible()
  await expect(page.locator('.hero-name svg.loomi')).toHaveCount(0)
  await expect(page.getByText('Ready to weave.')).toHaveCount(0)
  await expect(page.locator('.hero-logo')).toBeVisible()                                     // without Loomi the logo comes back
  await ask(page, 'Write until I stop it')
  await expect(page.locator('.status-card .pulse')).toBeVisible()
  await expect(page.locator('.status-card svg.loomi')).toHaveCount(0)
  await expect(page.locator('.status-card .status-text')).toHaveText('Writing the answer')
  await page.getByLabel('Stop', { exact: true }).click()
  await page.evaluate(() => localStorage.removeItem('loomi'))
  expect(problems).toEqual([])
})

test('on a phone, Loomi fits the welcome screen and the settings without sideways scrolling', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const problems: string[] = []
  page.on('pageerror', e => problems.push(e.message))
  await page.goto('/#token=test-token')
  await expect(page.locator('.hero-name svg.loomi')).toBeVisible()
  const wide = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  expect(await wide()).toBeLessThanOrEqual(0)
  await page.screenshot({ path: 'test-results/loomi-phone-welcome.png' })
  await ask(page, 'Write until I stop it')
  await expect(page.locator('.status-card svg.loomi')).toBeVisible()
  expect(await wide()).toBeLessThanOrEqual(0)
  await page.screenshot({ path: 'test-results/loomi-phone-chat.png' })
  await page.getByLabel('Stop', { exact: true }).click()
  await page.getByLabel('Open the menu').click()
  await page.locator('nav.side').getByRole('button', { name: 'Settings', exact: true }).click()
  await page.locator('#settings-loomi').scrollIntoViewIfNeeded()
  await page.getByRole('group', { name: 'Mode' }).scrollIntoViewIfNeeded()
  await expect(page.getByRole('figure', { name: 'Loomi preview' })).toBeVisible()
  expect(await wide()).toBeLessThanOrEqual(0)
  await page.screenshot({ path: 'test-results/loomi-phone-settings.png' })
  expect(problems).toEqual([])
})

test('a session refresh can complete the same turn before its stream finishes', async ({ page }) => {
  await open(page)
  let finished = false
  await page.route(/\/harness\/v1\/tasks\/[^/]+\/events\?/, route =>
    route.fulfill({ contentType: 'text/event-stream', body: ': waiting\n\n' }))
  await page.route(/\/harness\/v1\/sessions\/[^/?]+$/, async route => {
    if (route.request().method() !== 'GET') return route.fallback()
    const session = await (await route.fetch()).json()
    const turn = session.turns.at(-1)
    if (turn) Object.assign(turn, finished
      ? { status: 'completed', answer: 'Session completion' }
      : { status: 'running', answer: '' })
    await route.fulfill({ json: session })
  })
  await ask(page, 'Good morning')
  await expect(page.locator('.status-card')).toBeVisible()
  await expect(page.locator('.loomi-moment')).toHaveCount(0)
  finished = true
  const title = page.getByLabel('Title', { exact: true })
  await title.fill('Refresh the session')
  await title.blur()
  await expect(page.locator('.loomi-moment')).toHaveText('All threads connected.')
  await expect(page.getByText('Session completion', { exact: true })).toBeVisible()
  await expect(page.locator('.loomi-moment')).toHaveCount(0)
  await page.reload()
  await expect(page.getByText('Session completion', { exact: true })).toBeVisible()
  await expect(page.locator('.loomi-moment')).toHaveCount(0)
})
