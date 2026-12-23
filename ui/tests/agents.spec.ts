import { type APIRequestContext, type Page, expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

// The agents of the harness at work (capability agents_live), against the real harness of the tests and, over SSH, another
// xnloom: what they show is what those harnesses report, nothing made up here.
const fromServer = (name: string) => readFileSync(join(process.env.XNLOOM_UI_HOME!, name), 'utf8')
const auth = { Authorization: 'Bearer test-token' }

const open = async (page: Page) => {
  const problems: string[] = []
  page.on('pageerror', e => problems.push(e.message))
  page.on('console', m => { if (m.type() === 'error') problems.push(m.text()) })
  await page.goto('/#token=test-token')
  await expect(page.getByTitle(/^[1-9]\d* models? available$/)).toBeVisible()
  return problems
}
const ask = async (page: Page, text: string) => { await page.getByLabel('Message', { exact: true }).fill(text); await page.keyboard.press('Enter') }
const agents = (page: Page) => page.locator('.context').getByRole('region', { name: 'Agents' })
const settle = async (request: APIRequestContext, base = '') => {
  // Nothing of an earlier test still runs: the rows below start from Ready.
  await expect.poll(async () => (await (await request.get(`${base}/harness/v1/agents/live`, { headers: auth })).json()).agents.every((a: { state: string }) => !['working', 'queued', 'waiting'].includes(a.state)), { timeout: 30_000 }).toBe(true)
}

test('the context shows the assistant start, work and finish a task', async ({ page, request }) => {
  await settle(request)
  const problems = await open(page)
  const part = agents(page)
  await expect(part).toBeVisible()
  const row = part.locator('.agent-row').filter({ hasText: 'Assistant' })
  await expect(row).toContainText('Ready')
  await expect(row).toContainText('in use')

  await ask(page, 'count slowly for the agents')
  // It starts: a spinner, what it does now, and the time since it began.
  await expect(row).toHaveClass(/working/, { timeout: 10_000 })
  await expect(row.locator('.busy')).toBeVisible()
  await expect(row.locator('.agent-text > small')).toContainText(/Asks |Chose |count slowly/)
  await expect(part.getByRole('button', { name: /^Agents/ })).toContainText('1 working')
  await row.getByRole('button', { name: /^Assistant/ }).click()
  const detail = row.locator('.agent-detail')
  await expect(detail).toContainText('count slowly for the agents')
  await expect(detail.getByRole('list', { name: 'Steps' }).locator('li').first()).toBeVisible()
  await expect(detail.getByRole('button', { name: 'Open' })).toBeVisible()
  await page.locator('.context').screenshot({ path: 'test-results/agents-context-working.png' })

  // The page of all agents shows the same, with its steps.
  await part.getByRole('button', { name: 'All agents' }).click()
  await expect(page.getByRole('heading', { name: 'Agents', exact: true })).toBeVisible()
  const pane = page.getByRole('region', { name: 'Assistant' })
  await expect(pane).toContainText('count slowly for the agents')
  await expect(pane.getByRole('list', { name: 'Steps' })).toBeVisible()
  await page.screenshot({ path: 'test-results/agents-page-working.png' })
  // The task opens as its session.
  await pane.getByRole('button', { name: 'Open' }).first().click()
  await expect(page.getByText('word0', { exact: false }).first()).toBeVisible()

  // It ends: Ready again, and its last task is shown with how it ended.
  await expect(row).toHaveClass(/idle/, { timeout: 30_000 })
  await expect(row).toContainText('Last task')
  await expect(row.locator('.agent-detail')).toContainText('completed')
  await expect(row.getByRole('list', { name: 'Steps' })).toContainText('Finished: completed')
  await page.locator('.context').screenshot({ path: 'test-results/agents-context-done.png' })
  expect(problems).toEqual([])
})

test('the part fits the 288 px context, also with a task open', async ({ page }) => {
  const problems = await open(page)
  const part = agents(page)
  await expect(part.locator('.agent-row').first()).toBeVisible()
  expect(Math.round((await page.locator('.context').boundingBox())!.width)).toBe(288)
  await part.locator('.agent-row').first().getByRole('button').first().click()
  await expect(part.locator('.agent-detail')).toBeVisible()
  // Nothing in the part reaches past its right edge: long titles and steps are cut, not pushed out.
  const over = await part.evaluate(el => {
    const edge = el.getBoundingClientRect().right
    return [...el.querySelectorAll('*')].filter(e => e.getBoundingClientRect().right > edge + 0.5).map(e => e.className)
  })
  expect(over).toEqual([])
  await page.locator('.context').screenshot({ path: 'test-results/agents-context-detail.png' })
  expect(problems).toEqual([])
})

test('connected to another harness, its agents are shown', async ({ page, request }) => {
  // xnloom on "the other computer", reached over SSH (tests/fake_ssh.py), with the same scripted model.
  const name = 'agents-box'
  expect((await request.put(`/harness/v1/settings/profiles/${name}`, { headers: auth, data: { url: 'ssh://me@box' } })).ok()).toBe(true)
  const there = `/connect/${name}`
  const added = await request.put(`${there}/harness/v1/settings/providers/local`, { headers: auth, data: { kind: 'openai-compatible', base_url: fromServer('model-url').trim() }, timeout: 30_000 })
  expect(added.ok(), await added.text()).toBe(true)
  expect((await request.put(`${there}/harness/v1/settings/agents/reviewer`, { headers: auth, data: { title: 'Reviewer', instructions: 'Reads changes before they are merged.' } })).ok()).toBe(true)
  await settle(request, there)
  expect((await request.patch('/harness/v1/settings', { headers: auth, data: { profile: name } })).ok()).toBe(true)
  try {
    const problems = await open(page)
    await expect(page.getByText('Connected Mode')).toBeVisible()
    const part = agents(page)
    await expect(part.locator('.agent-row')).toHaveCount(2)
    const reviewer = part.locator('.agent-row').filter({ hasText: 'Reviewer' })
    await expect(reviewer).toContainText('Ready')
    await reviewer.getByRole('button', { name: /^Reviewer/ }).click()
    await expect(reviewer).toContainText('Reads changes before they are merged.')
    await reviewer.getByRole('button', { name: 'Use for new sessions' }).click()
    await expect(reviewer).toContainText('in use')
    await ask(page, 'count slowly over there')
    await expect(reviewer).toHaveClass(/working/, { timeout: 15_000 })
    await expect(reviewer.locator('.agent-detail')).toContainText('count slowly over there')
    await page.locator('.context').screenshot({ path: 'test-results/agents-connected-working.png' })
    await expect(reviewer).toHaveClass(/idle/, { timeout: 30_000 })
    expect(problems).toEqual([])
  } finally {
    await request.patch('/harness/v1/settings', { headers: auth, data: { profile: 'Local Harness' } })
    await request.delete(`/harness/v1/settings/profiles/${name}`, { headers: auth })
  }
})
