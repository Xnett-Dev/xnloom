import { type Browser, type Page, devices, expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

// xnloom on a phone: the installable web app, pairing through the proxy (the test server stands for one at /xnloom/), and the
// main pages at the sizes of common iPhones.
const { defaultBrowserType: _, ...iPhone } = devices['iPhone 13']
const SIZES = [{ width: 375, height: 812 }, { width: 390, height: 844 }]
const fromServer = (name: string) => readFileSync(join(process.env.XNLOOM_UI_HOME!, name), 'utf8')
const ask = async (page: Page, text: string) => { await page.getByLabel('Message', { exact: true }).fill(text); await page.keyboard.press('Enter') }
const phone = (browser: Browser, viewport = SIZES[1]) => browser.newContext({ ...iPhone, viewport, baseURL: test.info().project.use.baseURL })
const menu = async (page: Page, name: string | RegExp) => {
  await page.getByLabel('Open the menu').click()
  await page.locator('nav.side').getByRole('button', { name, exact: typeof name === 'string' }).click()
}
const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width)

// Elsewhere the service worker is blocked (playwright.config.ts): requests that pass it are not seen by page.route in WebKit.
test.describe('the installed app', () => {
  test.use({ serviceWorkers: 'allow' })
  test('xnloom can be installed as an app, and its service worker keeps only the app shell', async ({ page, request }) => {
    const manifest = await (await request.get('/manifest.webmanifest')).json()
    expect(manifest).toMatchObject({ name: 'xnloom', short_name: 'xnloom', start_url: './', scope: './', display: 'standalone', background_color: '#0a0a0a', theme_color: '#0a0a0a' })
    expect(manifest.icons.map((i: { sizes: string; purpose: string }) => `${i.sizes} ${i.purpose}`)).toEqual(expect.arrayContaining(['192x192 any', '512x512 any', '512x512 maskable']))
    for (const icon of manifest.icons) expect((await request.get(`/${icon.src}`)).ok()).toBe(true)
    expect((await request.get('/manifest.webmanifest')).headers()['content-type']).toContain('application/manifest+json')
    expect((await request.get('/icons/apple-touch-icon.png')).ok()).toBe(true)
    await page.goto('/#token=test-token')
    await expect(page.locator('link[rel=manifest]')).toHaveAttribute('href', 'manifest.webmanifest')
    await expect(page.locator('meta[name=apple-mobile-web-app-capable]')).toHaveAttribute('content', 'yes')
    await expect(page.locator('meta[name=viewport]')).toHaveAttribute('content', /viewport-fit=cover/)
    await expect(page.getByTitle(/^[1-9]\d* models? available$/)).toBeVisible()
    expect(await page.evaluate(async () => (await navigator.serviceWorker.ready).active?.scriptURL)).toMatch(/\/sw\.js$/)
    await page.reload()      // now the worker serves the page
    await expect(page.getByTitle(/^[1-9]\d* models? available$/)).toBeVisible()
    const kept: string[] = await page.evaluate(async () => (await Promise.all((await caches.keys()).map(async k => (await (await caches.open(k)).keys()).map(r => r.url)))).flat())
    expect(kept.length).toBeGreaterThan(0)
    expect(kept.filter(url => /harness\/v1|connect\/|token/.test(url))).toEqual([])
  })
})

test('a phone is paired through the proxy, works there, and is signed out when it is removed', async ({ page, browser }) => {
  // On the computer: Settings > Devices > Add a device.
  await page.goto('/#token=test-token')
  await page.getByRole('button', { name: 'Settings', exact: true }).click()
  await page.getByRole('button', { name: 'Add a device' }).click()
  await page.getByLabel('Name of the device').fill('Test phone')
  await page.getByRole('button', { name: 'Make a code' }).click()
  const box = page.getByRole('group', { name: 'Pair a device' })
  await expect(box.getByRole('img', { name: 'QR code to pair a device' })).toBeVisible()
  const code = (await box.getByLabel('Pairing code').textContent())!.trim()
  expect(code).toMatch(/^[A-Z2-9]{4}-[A-Z2-9]{4}$/)
  await page.screenshot({ path: 'test-results/devices-pairing.png' })

  // The phone opens the address of the QR code: the app is under /xnloom/, behind the proxy.
  const context = await phone(browser)
  const mobile = await context.newPage()
  const problems: string[] = []
  mobile.on('pageerror', e => problems.push(e.message))
  await mobile.goto(`/xnloom/#pair=${code}`)
  expect(mobile.url()).not.toContain('pair=')
  await expect(mobile.getByLabel('Code')).toHaveValue(code)
  await expect(mobile.getByLabel('Name of this device')).toHaveValue('iPhone')
  await mobile.screenshot({ path: 'test-results/phone-pair.png' })
  await mobile.getByRole('button', { name: 'Pair this device' }).click()
  await expect(mobile.getByLabel('Message', { exact: true })).toBeVisible()
  await expect(box.getByText('iPhone is paired.')).toBeVisible()           // the computer sees it at once
  // The secret is kept for good, under the app's own path; no token of this computer is anywhere.
  const kept = await mobile.evaluate(() => ({ ...localStorage }))
  expect(Object.keys(kept)).toContain('xnloom-device:/xnloom')
  expect(JSON.stringify(kept) + JSON.stringify(await mobile.evaluate(() => ({ ...sessionStorage })))).not.toContain('test-token')

  // A conversation, streamed through the proxy.
  await ask(mobile, 'Hello from the phone')
  await expect(mobile.getByText('You said: Hello from the phone')).toBeVisible()
  await fits(mobile)
  await mobile.screenshot({ path: 'test-results/phone-device-chat.png' })
  // Its settings: this device, and no way to start programs on the computer.
  await menu(mobile, 'Settings')
  await expect(mobile.getByRole('heading', { name: 'This device' })).toBeVisible()
  await expect(mobile.getByRole('button', { name: 'Add a server' })).toHaveCount(0)
  await expect(mobile.getByRole('button', { name: 'Add a device' })).toHaveCount(0)
  await fits(mobile)
  // After a restart of the app it is still signed in.
  await mobile.goto('/xnloom/')
  await expect(mobile.getByLabel('Message', { exact: true })).toBeVisible()

  // Removed on the computer: the phone is out at once.
  await box.getByRole('button', { name: 'Done' }).click()
  page.once('dialog', d => d.accept())
  await page.getByRole('button', { name: 'Remove iPhone' }).click()
  await expect(page.getByRole('button', { name: 'Remove iPhone' })).toHaveCount(0)
  await mobile.reload()
  await expect(mobile.getByText('This device was signed out. Pair it again to go on.')).toBeVisible()
  expect(await mobile.evaluate(() => localStorage.getItem('xnloom-device:/xnloom'))).toBeNull()
  expect(problems).toEqual([])
  await context.close()
})

test('a code is refused when it is wrong', async ({ browser }) => {
  const context = await phone(browser)
  const mobile = await context.newPage()
  await mobile.goto('/xnloom/')
  await mobile.getByLabel('Code').fill('ABCD-EFGH')
  await mobile.getByRole('button', { name: 'Pair this device' }).click()
  await expect(mobile.getByRole('alert')).toHaveText('this code is not valid; make a new one on the computer')
  await context.close()
})

test('with Tailscale, a phone pairs at its address in the tailnet, and Tailscale is turned off again', async ({ page, browser, request }) => {
  // On the computer: Settings > Devices > Use Tailscale. Port 443 serves something else there already (ui_server.py).
  await page.goto('/#token=test-token')
  await page.getByRole('button', { name: 'Settings', exact: true }).click()
  const box = page.getByRole('group', { name: 'Tailscale' })
  await expect(box.getByText(/The easy way/)).toBeVisible()
  await box.getByRole('button', { name: 'Use Tailscale' }).click()
  await expect(box.getByRole('alert')).toContainText('Tailscale already serves something else at port 443')
  await box.getByRole('button', { name: 'Use port 8443' }).click()
  const address = 'https://build-box.tailnet-example.ts.net:8443/'
  await expect(box.getByText(`Your phone opens ${address}, inside your tailnet only.`)).toBeVisible()
  await expect(box.getByRole('button', { name: 'Turn off Tailscale' })).toBeVisible()
  await page.screenshot({ path: 'test-results/devices-tailscale.png' })
  await page.getByRole('button', { name: 'Add a device' }).click()
  await expect(page.getByLabel('Pair through')).toHaveValue('tailscale')
  await page.getByRole('button', { name: 'Make a code' }).click()
  const pairing = page.getByRole('group', { name: 'Pair a device' })
  await expect(pairing.getByText(`open ${address} on it`)).toBeVisible()
  const code = (await pairing.getByLabel('Pairing code').textContent())!.trim()

  // tailscale serve passes requests from 127.0.0.1 to xnloom's listener for Tailscale; the computer's token is no good there.
  const port = Number(/tailscale_port: (\d+)/.exec(readFileSync(join(process.env.XNLOOM_UI_HOME!, 'xnloom', 'config.yaml'), 'utf8'))![1])
  const listener = `http://127.0.0.1:${port}`
  const tailscaled = { 'x-forwarded-host': 'build-box.tailnet-example.ts.net:8443', 'x-forwarded-proto': 'https' }
  expect((await request.get(`${listener}/harness/v1/sessions`, { headers: { ...tailscaled, Authorization: 'Bearer test-token' } })).status()).toBe(401)
  expect((await request.get(`${listener}/harness/v1/sessions`, { headers: { Authorization: 'Bearer test-token' } })).status()).toBe(403)
  // The phone opens the address in the tailnet; what tailscale serve does is done here by routing it to that listener.
  const context = await phone(browser)
  await context.route(`${address}**`, async route => {
    const headers = { ...route.request().headers(), 'x-forwarded-for': '100.64.0.7', 'x-forwarded-proto': 'https', 'x-forwarded-host': 'build-box.tailnet-example.ts.net:8443' }
    await route.fulfill({ response: await route.fetch({ url: route.request().url().replace(address, `${listener}/`), headers }) })
  })
  const mobile = await context.newPage()
  const problems: string[] = []
  mobile.on('pageerror', e => problems.push(e.message))
  await mobile.goto(`${address}#pair=${code}`)
  await expect(mobile.locator('link[rel=manifest]')).toHaveAttribute('href', 'manifest.webmanifest')
  expect(await mobile.evaluate(async () => (await (await fetch('manifest.webmanifest')).json()).start_url)).toBe('./')
  await expect(mobile.getByLabel('Code')).toHaveValue(code)
  await mobile.getByRole('button', { name: 'Pair this device' }).click()
  await expect(mobile.getByLabel('Message', { exact: true })).toBeVisible()
  await expect(pairing.getByText('iPhone is paired.')).toBeVisible()
  await ask(mobile, 'Hello through Tailscale')
  await expect(mobile.getByText('You said: Hello through Tailscale')).toBeVisible()
  await pairing.getByRole('button', { name: 'Done' }).click()
  await expect(page.getByText('from 100.64.0.7')).toBeVisible()

  // Off: xnloom's entry goes, and the listener refuses everything at once.
  await box.getByRole('button', { name: 'Turn off Tailscale' }).click()
  await expect(box.getByRole('button', { name: 'Use Tailscale' })).toBeVisible()
  const refused = await request.post(`${listener}/harness/v1/devices/token`, { data: { secret: 'xnd_any' } })
  expect(refused.status()).toBe(403)
  expect((await refused.json()).error.message).toContain('Tailscale is off')
  const state = JSON.parse(readFileSync(join(process.env.XNLOOM_UI_HOME!, 'tailscale.json'), 'utf8'))
  expect(Object.keys(state.serve.Web)).toEqual(['build-box.tailnet-example.ts.net:443'])      // the other entry is left alone
  page.once('dialog', d => d.accept())
  await page.getByRole('button', { name: 'Remove iPhone' }).click()
  await expect(page.getByRole('button', { name: 'Remove iPhone' })).toHaveCount(0)
  expect(problems).toEqual([])
  await context.close()
})

for (const size of SIZES) {
  test(`the main pages fit a phone of ${size.width} × ${size.height}`, async ({ browser, request }) => {
    const context = await phone(browser, size)
    const page = await context.newPage()
    const at = `test-results/phone-${size.width}`
    const { workspaces } = await (await request.get('/harness/v1/workspaces', { headers: { Authorization: 'Bearer test-token' } })).json()
    if (!workspaces.length) await request.post('/harness/v1/workspaces', { headers: { Authorization: 'Bearer test-token' }, data: { path: fromServer('project-path').trim() } })
    await page.goto('/#token=test-token')
    await expect(page.getByLabel('Message', { exact: true })).toBeVisible()
    await fits(page)
    await page.screenshot({ path: `${at}-home.png` })

    // A running task and its status card; Stop is in reach.
    await ask(page, 'On the phone, write until I stop it')
    const card = page.locator('.status-card')
    await expect(card.getByText('Writing the answer')).toBeVisible()
    await fits(page)
    await page.screenshot({ path: `${at}-status-card.png` })
    await page.getByLabel('Stop', { exact: true }).click()
    await expect(page.getByText('Stopped', { exact: true })).toBeVisible()

    // A question about a change: its three answers are large enough to tap.
    await menu(page, /^New session/)
    await page.getByLabel('Assistant and folder').click()
    await page.getByRole('button', { name: /^demo-project/ }).click()
    await ask(page, 'From the phone, write a file')
    const question = page.getByRole('region', { name: 'Approval' })
    await expect(question).toContainText('+Hello')
    // (Always is offered only when there is a rule to remember.)
    for (const name of ['Yes, once', /^Always in this folder/, 'No']) {
      const button = question.getByRole('button', { name, exact: typeof name === 'string' })
      if (typeof name !== 'string' && !await button.count()) continue
      await expect(button).toBeVisible()
      const area = (await button.boundingBox())!
      expect(area.height, String(name)).toBeGreaterThanOrEqual(40)
      expect(area.x + area.width, String(name)).toBeLessThanOrEqual(size.width)
    }
    await fits(page)
    await page.screenshot({ path: `${at}-approval.png` })
    await question.getByRole('button', { name: 'No', exact: true }).click()
    await expect(question).toHaveCount(0)

    await menu(page, 'Sessions')
    await expect(page.getByRole('heading', { name: 'Sessions', exact: true })).toBeVisible()
    await fits(page)
    await page.screenshot({ path: `${at}-sessions.png` })
    await menu(page, 'Settings')
    await expect(page.getByRole('heading', { name: 'Devices' })).toBeVisible()
    await fits(page)
    await page.screenshot({ path: `${at}-settings.png`, fullPage: true })
    await context.close()
  })
}

for (const mode of ['confirmed', 'expired', 'offline']) {
  test(`sign-out reports server confirmation – ${mode}`, async ({ page, browser }) => {
    await page.goto('/#token=test-token')
    await page.getByRole('button', { name: 'Settings', exact: true }).click()
    await page.getByRole('button', { name: 'Add a device' }).click()
    await page.getByLabel('Name of the device').fill('Test phone')
    await page.getByRole('button', { name: 'Make a code' }).click()
    const code = (await page.getByLabel('Pairing code').textContent())!.trim()
    const context = await phone(browser)
    const mobile = await context.newPage()
    await mobile.goto(`/xnloom/#pair=${code}`)
    await mobile.getByRole('button', { name: 'Pair this device' }).click()
    await expect(mobile.getByLabel('Message', { exact: true })).toBeVisible()
    await menu(mobile, 'Settings')
    let attempts = 0
    await mobile.route('**/devices/sign-out', async route => {
      attempts++
      if (mode === 'offline') return route.abort()
      if (mode === 'expired' && attempts === 1) return route.fulfill({ status: 401 })
      await route.continue()
    })
    const messages: string[] = []
    mobile.on('dialog', async dialog => { messages.push(dialog.message()); await dialog.accept() })
    await mobile.getByRole('button', { name: 'Sign out', exact: true }).click()
    await expect.poll(() => messages[1]).toContain(mode === 'offline' ? 'not confirmed' : 'server confirmed')
    expect(attempts).toBe(mode === 'expired' ? 2 : 1)
    await expect(mobile.getByLabel('Code')).toBeVisible()
    await context.close()
  })
}
