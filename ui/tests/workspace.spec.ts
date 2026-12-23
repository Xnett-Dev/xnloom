import { type Page, expect, test } from '@playwright/test'
import { readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

// Tabs, split panes, the session manager, terminals in panes and saved layouts, against the real server with a scripted model.

const open = async (page: Page) => {
  const problems: string[] = []
  page.on('pageerror', e => problems.push(e.message))
  page.on('console', m => { if (m.type() === 'error' && !m.text().includes('409')) problems.push(m.text()) })
  await page.goto('/#token=test-token')
  await expect(page.getByTitle(/^[1-9]\d* models? available$/)).toBeVisible()      // loaded: "0" is shown while it loads
  return problems
}
/** A pane by what it shows: a new session, or a session by its title. */
const pane = (page: Page, name: string | RegExp) => page.getByRole('group', { name: typeof name === 'string' ? `Chat pane: ${name}` : name })
const say = async (where: ReturnType<Page['locator']>, text: string) => { await where.getByLabel('Message', { exact: true }).fill(text); await where.getByLabel('Message', { exact: true }).press('Enter') }
const tabs = (page: Page) => page.getByRole('tablist', { name: 'Open sessions' }).getByRole('tab')
const split = async (page: Page, where: 'Beside it' | 'Below it', kind: string) => {
  await page.getByRole('tablist', { name: 'Open sessions' }).getByRole('button', { name: 'Split this pane' }).click()
  const menu = page.locator('.tabbar .menu')
  await menu.locator(`button:below(:text("${where}"))`).getByText(kind, { exact: true }).first().click()
}

test('tabs and split panes each hold their own session, and are kept', async ({ page }) => {
  const problems = await open(page)
  await say(page.locator('.main'), 'Tab one')
  await expect(page.getByText('You said: Tab one')).toBeVisible()
  await page.getByRole('button', { name: 'New tab' }).click()
  await expect(tabs(page)).toHaveCount(2)
  await say(page.locator('.main'), 'Tab two')
  await expect(page.getByText('You said: Tab two')).toBeVisible()
  await expect(page.getByText('You said: Tab one')).toHaveCount(0)
  await tabs(page).filter({ hasText: 'Tab one' }).click()
  await expect(page.getByText('You said: Tab one')).toBeVisible()

  // Split beside: a new session in its own pane, with the first still there.
  await split(page, 'Beside it', 'Chat')
  await say(pane(page, 'New session'), 'Right side')
  await expect(pane(page, 'Right side').getByText('You said: Right side')).toBeVisible()
  await expect(pane(page, 'Tab one').getByText('You said: Tab one')).toBeVisible()
  await page.screenshot({ path: 'test-results/split.png' })

  // The divider moves with the keys; a pane is maximised and back.
  const divider = page.getByRole('separator', { name: 'Move the divider' })
  const before = await page.locator('.cell').first().evaluate(e => parseFloat(getComputedStyle(e).flexGrow))
  await divider.focus()
  await page.keyboard.press('ArrowRight')
  await expect.poll(() => page.locator('.cell').first().evaluate(e => parseFloat(getComputedStyle(e).flexGrow))).toBeGreaterThan(before)
  await pane(page, 'Right side').getByRole('button', { name: 'Maximise this pane' }).click()
  await expect(pane(page, 'Tab one')).toHaveCount(0)
  await pane(page, 'Right side').getByRole('button', { name: 'Back to all panes' }).click()
  await expect(pane(page, 'Tab one')).toBeVisible()

  // Closed and brought back; a tab is renamed; all of it is still there after a reload.
  await pane(page, 'Right side').getByRole('button', { name: 'Close this pane' }).click()
  await expect(pane(page, 'Right side')).toHaveCount(0)
  await page.getByRole('button', { name: 'Reopen what was closed' }).click()
  await expect(pane(page, 'Right side').getByText('You said: Right side')).toBeVisible()
  await tabs(page).filter({ hasText: 'Tab two' }).dblclick()
  await page.getByLabel('Name of the tab').fill('Second')
  await page.getByLabel('Name of the tab').press('Enter')
  await expect(tabs(page).filter({ hasText: 'Second' })).toHaveCount(1)
  await page.reload()
  await expect(tabs(page)).toHaveCount(2)
  await tabs(page).filter({ hasText: 'Tab one' }).click()
  await expect(pane(page, 'Right side').getByText('You said: Right side')).toBeVisible()
  await tabs(page).filter({ hasText: 'Second' }).click()
  await expect(page.getByText('You said: Tab two')).toBeVisible()
  // Closing a tab does not stop or delete its session.
  await page.getByRole('button', { name: 'Close Second' }).click()
  await expect(tabs(page)).toHaveCount(1)
  await page.getByRole('navigation').getByRole('button', { name: 'Sessions', exact: true }).click()
  await expect(page.getByRole('main').getByRole('button', { name: /^Tab two/ })).toBeVisible()
  expect(problems).toEqual([])
})

test('two chats work side by side; the second waits for the model and says why', async ({ page }) => {
  const problems = await open(page)
  // The first answer waits after its first words until the second is seen waiting for it (tests/ui_server.py, slowly).
  const hold = join(process.env.XNLOOM_UI_HOME!, 'hold')
  writeFileSync(hold, '')
  try {
    await page.getByRole('button', { name: 'New tab' }).click()
    await say(page.locator('.main'), 'First, slowly')
    await expect(pane(page, /First, slowly/).or(page.locator('.main')).getByText(/word5 /).first()).toBeVisible()
    await split(page, 'Beside it', 'Chat')
    await say(pane(page, 'New session'), 'Second, slowly')
    // The first is held, so this can take its time: a busy computer opens the second's stream a few seconds late.
    await expect(pane(page, 'Second, slowly').getByText(/Waiting: .* is busy with the session “First, slowly”/)).toBeVisible({ timeout: 15_000 })
    await expect(page.locator('.tabbar .dot.work').first()).toBeAttached()
    await page.screenshot({ path: 'test-results/queued.png' })
  } finally { rmSync(hold, { force: true }) }
  // The first goes on to its end, and the second goes on once the first is done.
  const second = pane(page, 'Second, slowly')
  await expect(pane(page, 'First, slowly').getByText(/word399/)).toBeVisible({ timeout: 20_000 })
  await expect(second.getByText(/word399/)).toBeVisible({ timeout: 20_000 })
  await expect(second.getByText(/Waiting:/)).toHaveCount(0)
  expect(problems).toEqual([])
})

test('the session manager shows each session and opens it in a tab or beside', async ({ page }) => {
  const problems = await open(page)
  await page.getByRole('navigation').getByRole('button', { name: 'Sessions', exact: true }).click()
  const table = page.getByRole('table', { name: 'Sessions' })
  for (const column of ['Name', 'Model', 'Folder', 'Status', 'tok/s', 'Tokens', 'Cost', 'Open in', 'Last activity']) await expect(table.getByText(column, { exact: true })).toBeVisible()
  const row = table.getByRole('row').filter({ hasText: 'Tab one' })
  await expect(row).toContainText('completed')
  await page.getByLabel('Show', { exact: true }).selectOption('working')
  await expect(table.getByRole('row').filter({ hasText: 'Tab one' })).toHaveCount(0)
  await page.getByLabel('Show', { exact: true }).selectOption('all')
  await page.getByLabel('Sort by').selectOption('name')
  // Settings of one session: kept with it, and shown again.
  await row.getByRole('button', { name: 'Settings', exact: true }).click()
  const settings = page.getByRole('region', { name: 'Settings of Tab one' })
  await settings.getByLabel('Instructions for this session').fill('Answer in short sentences.')
  await settings.getByRole('checkbox').uncheck()
  await settings.getByRole('button', { name: 'Save' }).click()
  await expect(settings).toHaveCount(0)
  await row.getByRole('button', { name: 'Settings', exact: true }).click()
  await expect(settings.getByLabel('Instructions for this session')).toHaveValue('Answer in short sentences.')
  await expect(settings.getByRole('checkbox')).not.toBeChecked()
  await page.screenshot({ path: 'test-results/session-manager.png' })
  await settings.getByRole('button', { name: 'Cancel' }).click()
  const tabsBefore = await (async () => { await page.getByRole('navigation').getByRole('button', { name: 'New session' }).click(); return tabs(page).count() })()
  await page.getByRole('navigation').getByRole('button', { name: 'Sessions', exact: true }).click()
  await table.getByRole('row').filter({ hasText: 'Tab two' }).getByRole('button', { name: 'Open in a new tab' }).click()
  await expect(tabs(page)).toHaveCount(tabsBefore + 1)
  await expect(page.getByText('You said: Tab two')).toBeVisible()
  await page.getByRole('navigation').getByRole('button', { name: 'Sessions', exact: true }).click()
  await table.getByRole('row').filter({ hasText: 'Second, slowly' }).getByRole('button', { name: 'Open beside' }).click()
  await expect(pane(page, 'Second, slowly')).toBeVisible()
  await expect(pane(page, 'Tab two')).toBeVisible()
  // The monitor lists the sessions open in this window, and opens one with a click.
  const monitor = page.getByLabel('Monitor')
  const part = monitor.getByRole('region', { name: 'Session activity' })
  await expect(part.getByRole('button', { name: /Tab two/ })).toBeVisible({ timeout: 10_000 })
  await expect(part.getByText('Attached clients')).toBeVisible()
  await part.getByRole('button', { name: /Tab two/ }).click()
  await expect(page.getByText('You said: Tab two')).toBeVisible()
  expect(problems).toEqual([])
})

test('a terminal in a pane shows the computer and the folder, and a layout is saved and restored', async ({ page, request }) => {
  const problems = await open(page)
  const path = readFileSync(join(process.env.XNLOOM_UI_HOME!, 'project-path'), 'utf8').trim()
  expect((await request.post('/harness/v1/workspaces', { headers: { Authorization: 'Bearer test-token' }, data: { path } })).ok()).toBe(true)
  await page.reload()
  await page.getByRole('button', { name: 'New tab' }).click()
  await page.getByLabel('Assistant and folder').click()
  await page.getByRole('button', { name: /^demo-project/ }).click()
  await say(page.locator('.main'), 'In the project')
  await expect(page.getByText('You said: In the project')).toBeVisible()
  await split(page, 'Below it', 'Terminal')
  const terminal = page.getByRole('group', { name: /^Terminal pane/ })
  await expect(terminal.locator('.xterm')).toBeVisible()
  await expect(terminal.locator('.shelltabs')).toContainText('demo-project')
  await terminal.locator('.xterm').click()
  await page.keyboard.type('echo pane-$((20+3))\n')
  await expect(terminal.locator('.xterm-rows')).toContainText('pane-23')
  await page.screenshot({ path: 'test-results/terminal-pane.png' })

  // Saved, the window changed, restored: the same tabs and panes, and nothing was asked of the model.
  page.once('dialog', d => d.accept('Work'))
  await page.getByRole('button', { name: 'Layouts' }).click()
  await page.getByRole('button', { name: 'Save this layout…' }).click()
  const count = await tabs(page).count()
  await page.getByRole('button', { name: 'New tab' }).click()
  await expect(tabs(page)).toHaveCount(count + 1)
  const turns = async () => ((await (await request.get('/harness/v1/sessions', { headers: { Authorization: 'Bearer test-token' } })).json()).sessions as { turns: number }[]).reduce((n, x) => n + x.turns, 0)
  const before = await turns()
  await page.getByRole('button', { name: 'Layouts' }).click()
  await page.locator('.tabbar .menu').getByRole('button').filter({ hasText: /^Work/ }).click()
  await expect(tabs(page)).toHaveCount(count)
  await expect(page.getByRole('group', { name: /^Terminal pane/ }).locator('.xterm-rows')).toContainText('pane-23')
  await expect(page.getByText('You said: In the project')).toBeVisible()
  expect(await turns()).toBe(before)
  await page.getByRole('group', { name: /^Terminal pane/ }).locator('.xterm').click()
  await page.keyboard.type('exit\n')
  await expect(page.getByText('The shell in this terminal has ended.')).toBeVisible()
  expect(problems).toEqual([])
})
