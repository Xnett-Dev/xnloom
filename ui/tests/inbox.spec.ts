import { randomUUID } from 'node:crypto'
import { type Page, type Route, expect, test } from '@playwright/test'

// A harness with its own approvals inbox (capability inbox, as Ops Center): the Approvals page with its count, and the card a
// chat answer shows (details.approval_card). Only the person's click decides; a high-risk item asks once more. The harness of the
// tests has no inbox, so here it is given one in the browser: its list and its answers are synthetic.

const K1 = 'actions:action:a1', K2 = 'actions:action:a2', K3 = 'mcp_requests:mcp_request:m1'
const at = Date.now() / 1000 - 600
const item = (key: string, extra: object) => ({ key, source: key.split(':')[0], source_label: 'Agent actions', title: '', detail: null, risk: 'medium',
  level: 2, code: null, requested_by: 'assistant', at, expires_at: null, open: null, note: null, can_approve: true, can_reject: true, confirm: false, here: false, fp: `fp-${key}`, ...extra })
const ITEMS = [
  item(K1, { title: 'Restart the web server on web-01', code: 'ACT-2026-1A2B3C4D', risk: 'low', here: true,
    arguments: { hostname: 'web-01', service: 'nginx' },
    // The harness's canonical ASCII text is shown verbatim; a long one is neither cut nor scrolled away.
    arguments_text: `{\n  "big": 1180591620717411303424,\n  "hostname": "web-01",\n${Array.from({ length: 60 }, (_, n) => `  "line${n}": "${'x'.repeat(40)}",`).join('\n')}\n  "service": "nginx\\u202egnp"\n}`,
    reason: '502 errors since 10:02 \u202eevil' }),
  item(K2, { title: 'Reboot db-01', code: 'ACT-2026-FFFF0000', risk: 'high', level: 3, confirm: true }),
  item(K3, { source_label: 'MCP change requests', title: 'A client wants to run a tool', can_approve: false, can_reject: false,
    open: '/ai-agents/mcp-access', note: 'Review the exact arguments on MCP access' }),
]

async function harnessWithInbox(page: Page) {
  const decided: string[] = []
  const bodies: { keys: string[]; decision: string; confirm: boolean; fingerprints: Record<string, string> }[] = []
  await page.route('**/harness/v1/info', async (route: Route) => {
    const real = await (await route.fetch()).json()
    await route.fulfill({ json: { ...real, capabilities: [...real.capabilities, 'inbox'] } })
  })
  await page.route(/\/harness\/v1\/inbox(\?.*)?$/, route => {
    const keys = new URL(route.request().url()).searchParams.get('keys')
    const items = ITEMS.filter(i => !decided.includes(i.key) && (keys === null || keys.split(',').includes(i.key)))
    return route.fulfill({ json: { items, total: items.length, decidable: items.filter(i => i.can_approve || i.can_reject).length, unreadable: [] } })
  })
  await page.route('**/harness/v1/inbox/decide', route => {
    const body = route.request().postDataJSON()
    bodies.push(body)
    decided.push(...body.keys)
    return route.fulfill({ json: { decision: body.decision, done: body.keys.length, results: body.keys.map((key: string) => ({ key, ok: true, status: 200, title: key, message: '' })) } })
  })
  return { bodies }
}

const open = async (page: Page) => {
  const problems: string[] = []
  page.on('pageerror', e => problems.push(e.message))
  await page.goto('/#token=test-token')
  await expect(page.getByTitle(/^[1-9]\d* models? available$/)).toBeVisible({ timeout: 20_000 })     // a loaded test host is slow
  return problems
}

test('the approvals page lists what waits and decides only on a click, a high-risk item after a second one', async ({ page }) => {
  const { bodies } = await harnessWithInbox(page)
  const problems = await open(page)
  await expect(page.getByLabel('3 waiting')).toBeVisible()
  await expect(page.getByRole('button', { name: '3 to approve' })).toBeVisible()
  await page.getByRole('button', { name: /^Approvals/ }).click()
  await expect(page.getByText('Restart the web server on web-01')).toBeVisible()
  await expect(page.getByText('Needs a second confirmation')).toBeVisible()
  // Every argument, uncut, before the agent's own reason and apart from it.
  const args = page.getByLabel('Exact arguments')
  await expect(args).toContainText('"service": "nginx\\u202egnp"')
  await expect(args).toContainText('1180591620717411303424')
  expect(await args.evaluate(e => e.scrollHeight <= e.clientHeight + 1 && getComputedStyle(e).unicodeBidi === 'isolate' && getComputedStyle(e).direction === 'ltr')).toBe(true)
  // Bidi and invisible characters in what others wrote become visible escapes.
  const reason = page.getByText('502 errors since 10:02 \\u202eevil')
  expect((await args.boundingBox())!.y).toBeLessThan((await reason.boundingBox())!.y)
  await expect(page.getByRole('checkbox', { name: 'Choose A client wants to run a tool' })).toHaveCount(0)     // decided on its own page
  await page.screenshot({ path: 'test-results/inbox-page.png' })
  expect(bodies).toEqual([])

  await page.getByRole('button', { name: 'Approve selected (2)' }).click()
  const confirm = page.getByRole('alertdialog', { name: 'Confirm high-risk approval' })
  await expect(confirm.getByText('Reboot db-01')).toBeVisible()
  expect(bodies).toEqual([])
  await page.screenshot({ path: 'test-results/inbox-confirm.png' })
  await confirm.getByRole('button', { name: 'Yes, approve 2' }).click()
  await expect(page.getByRole('status').filter({ hasText: '2 decided' })).toBeVisible()
  expect(bodies).toEqual([{ keys: [K1, K2], decision: 'approve', confirm: true, fingerprints: { [K1]: `fp-${K1}`, [K2]: `fp-${K2}` } }])
  await expect(page.getByText('Restart the web server on web-01')).toHaveCount(0)
  await expect(page.getByLabel('1 waiting')).toBeVisible()
  expect(problems).toEqual([])
})

test('a chat answer that offers decisions shows the card; an unticked item is left alone', async ({ page }) => {
  const { bodies } = await harnessWithInbox(page)
  const problems = await open(page)
  // Repetitions share a server, so select only the conversation created in this run.
  const question = `what is waiting ${randomUUID().slice(0, 12)}`
  await page.getByLabel('Message', { exact: true }).fill(question)
  await page.keyboard.press('Enter')
  await expect(page.getByText(`You said: ${question}`)).toBeVisible()
  // The harness of the tests has no card of its own: the answer is given the one Ops Center adds (details.approval_card).
  await page.route(/\/harness\/v1\/sessions\/[^/?]+$/, async route => {
    if (route.request().method() !== 'GET') return route.fallback()
    const real = await (await route.fetch()).json()
    const turns = real.turns.map((t: { details: object }, i: number) => i === real.turns.length - 1 ? { ...t, details: { ...t.details, approval_card: { keys: [K1, K2] } } } : t)
    await route.fulfill({ json: { ...real, turns } })
  })
  await page.reload()
  await page.getByRole('button', { name: 'Sessions', exact: true }).click()
  await page.getByRole('button', { name: new RegExp(`^${question}\\b`) }).click()
  const card = page.getByRole('region', { name: 'Waiting for your decision' })
  await expect(card.getByText('Asked in this conversation')).toBeVisible()
  await expect(card.getByText('A client wants to run a tool')).toHaveCount(0)        // not one of the card's items
  await page.screenshot({ path: 'test-results/inbox-card.png' })
  await card.getByRole('checkbox', { name: 'Choose Reboot db-01' }).uncheck()
  await card.getByRole('button', { name: 'Reject selected (1)' }).click()
  await expect(card.getByRole('status')).toContainText('1 decided')
  expect(bodies).toEqual([{ keys: [K1], decision: 'reject', confirm: false, fingerprints: { [K1]: `fp-${K1}` } }])
  await expect(card.getByText('Reboot db-01')).toBeVisible()
  expect(problems).toEqual([])
})

test('a harness without an inbox shows no approvals page', async ({ page }) => {
  await open(page)
  await expect(page.getByRole('button', { name: /^Approvals/ })).toHaveCount(0)
})

for (const [why, extra] of [
  ['without the harness text', { arguments: { hostname: 'web-01', n: 1 } }],
  ['with harness text that is not printable ASCII', { arguments: { hostname: 'web-01' }, arguments_text: '{\n  "hostname": "web\u202e-01"\n}' }],
  ['with empty harness text', { arguments: { hostname: 'web-01' }, arguments_text: ' \n ' }],
] as const) {
  test(`an item whose arguments come ${why} is not approved here`, async ({ page }) => {
    await page.route('**/harness/v1/info', async (route: Route) => {
      const real = await (await route.fetch()).json()
      await route.fulfill({ json: { ...real, capabilities: [...real.capabilities, 'inbox'] } })
    })
    // Hidden characters in the title: zero width, a Hangul filler (default ignorable), the Braille blank, a no-break space.
    const odd = item(K1, { title: 'Restart\u200b\u3164\u2800\u00a0nginx', ...extra })
    await page.route(/\/harness\/v1\/inbox(\?.*)?$/, route => route.fulfill({ json: { items: [odd], total: 1, decidable: 1, unreadable: [] } }))
    await open(page)
    await page.getByRole('button', { name: /^Approvals/ }).click()
    await expect(page.getByText('Restart\\u200b\\u3164\\u2800\\u00a0nginx')).toBeVisible()
    const args = await page.getByLabel('Exact arguments').textContent()
    expect(args && /^[\n\t\x20-\x7e]+$/.test(args)).toBe(true)                 // shown escaped, never as it came
    await expect(page.getByRole('button', { name: /^Approve selected/ })).toBeDisabled()
    await expect(page.getByRole('button', { name: 'Reject selected (1)' })).toBeEnabled()
  })
}
