import { type Page, expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'

// Pictures: the test server's image model (tests/ui_server.py) makes a one-colour PNG; the assistant's scripted model asks for it.
const ask = async (page: Page, text: string) => { await page.getByLabel('Message', { exact: true }).fill(text); await page.keyboard.press('Enter') }
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC', 'base64')

// The folder of these tests is closed again after each one: the other tests expect the demo project to be the only one.
test.afterEach(async ({ request }) => {
  const headers = { Authorization: 'Bearer test-token' }
  const { workspaces } = await (await request.get('/harness/v1/workspaces', { headers })).json()
  for (const w of workspaces.filter((w: { name: string }) => w.name === 'pictures-project'))
    await request.delete(`/harness/v1/workspaces/${w.id}`, { headers })
})

const open = async (page: Page, request: any) => {
  const problems: string[] = []
  page.on('pageerror', e => problems.push(e.message))
  page.on('console', m => { if (m.type() === 'error') problems.push(m.text()) })
  await page.goto('/#token=test-token')
  await expect(page.getByLabel('Message', { exact: true })).toBeVisible()
  // A folder of its own, where changes are made without asking: the picture is the point here, not the question. The demo
  // project of the other tests stays as they expect it.
  const folder = join(process.env.XNLOOM_UI_HOME!, 'pictures-project')
  mkdirSync(folder, { recursive: true })
  const headers = { Authorization: 'Bearer test-token' }
  const made = await (await request.post('/harness/v1/workspaces', { headers, data: { path: folder } })).json()
  await request.patch(`/harness/v1/workspaces/${made.id}`, { headers, data: { mode: 'edit' } })
  await page.reload()
  await page.getByLabel('Assistant and folder').click()
  await page.getByRole('button', { name: /^pictures-project/ }).click()
  return problems
}

test('a picture is made, shown as a card, and can be changed and made again', async ({ page, request }) => {
  const problems = await open(page, request)
  await ask(page, 'Please make a picture of a lighthouse')
  const card = page.locator('.picture-card').first()
  await expect(card.locator('img')).toBeVisible()
  await expect(card).toContainText('images/a-lighthouse-on-a-cliff-at-dusk-1.png')
  await expect(card).toContainText('96×64')
  expect(await card.locator('img').evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(96)
  await expect(card.getByRole('link', { name: 'Save' })).toHaveAttribute('download', 'a-lighthouse-on-a-cliff-at-dusk-1.png')
  await expect(page.getByText('The picture is saved.')).toBeVisible()
  await page.screenshot({ path: 'test-results/picture.png' })

  await card.getByRole('button', { name: 'Edit this' }).click()
  await expect(page.getByLabel('Message', { exact: true })).toHaveValue('Edit images/a-lighthouse-on-a-cliff-at-dusk-1.png: ')
  await page.keyboard.type('make the sky purple')
  await page.keyboard.press('Enter')
  await expect(page.locator('.picture-card')).toHaveCount(2)
  await expect(page.locator('.picture-card').last()).toContainText('images/a-lighthouse-on-a-cliff-at-dusk-1-edit-1.png')

  await page.locator('.picture-card').first().getByRole('button', { name: 'Regenerate' }).click()
  await expect(page.locator('.picture-card')).toHaveCount(3)
  await expect(page.locator('.picture-card').last()).toContainText('images/a-lighthouse-on-a-cliff-at-dusk-2.png')

  // A finished conversation shows its pictures again when it is opened anew.
  await page.reload()
  await expect(page.locator('.picture-card img')).toHaveCount(3)
  expect(problems).toEqual([])
})

test('an attached picture is changed, and a long one shows its time and can be stopped', async ({ page, request }) => {
  const problems = await open(page, request)
  await page.locator('input[type=file][accept]').setInputFiles({ name: 'photo.png', mimeType: 'image/png', buffer: PNG })
  await ask(page, 'Please change this picture: a purple sky')
  await expect(page.locator('.picture-card img')).toBeVisible()
  await expect(page.locator('.picture-card')).toContainText('images/make-the-sky-purple-edit-1.png')

  await expect(page.getByText('The picture is saved.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Answer again' })).toBeVisible()      // the turn has ended: a new message is taken
  await ask(page, 'Please make a picture slowly')
  const making = page.getByRole('status', { name: 'Making a picture' })
  await expect(making).toContainText('this can take minutes')
  await expect(making).toContainText(/0:0[1-5]/)
  await making.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Stopped', { exact: true })).toBeVisible()
  await expect(making).toHaveCount(0)
  expect(problems).toEqual([])
})

test('the picture card fits a phone', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, baseURL: test.info().project.use.baseURL })
  const page = await context.newPage()
  await open(page, context.request)
  await ask(page, 'Please make a picture of a harbour')
  const card = page.locator('.picture-card').first()
  await expect(card.locator('img')).toBeVisible()
  await expect(card.getByRole('button', { name: 'Edit this' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  const box = (await card.boundingBox())!
  expect(box.x).toBeGreaterThanOrEqual(0)
  expect(box.x + box.width).toBeLessThanOrEqual(390)
  await page.screenshot({ path: 'test-results/picture-phone.png' })
  await context.close()
})

test('the assistant menu names the profile, and with one profile offers a new one instead of a list', async ({ page }) => {
  await page.goto('/#token=test-token')
  await page.getByLabel('Assistant and folder').click()
  const menu = page.locator('.menu').filter({ hasText: 'Assistant profile' })
  await expect(menu.getByRole('heading', { name: 'Assistant profile' })).toBeVisible()
  await expect(menu.getByRole('button', { name: 'Assistant', exact: true })).toHaveCount(0)
  await expect(menu.getByText('Assistant', { exact: true })).toBeVisible()
  await expect(menu.getByRole('heading', { name: 'Folder it may work in' })).toBeVisible()
  await menu.getByRole('button', { name: 'New assistant…' }).click()
  await expect(page.getByRole('heading', { name: 'Assistants on this computer' })).toBeVisible()
})
