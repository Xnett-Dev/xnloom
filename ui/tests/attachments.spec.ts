import { type Page, expect, test } from '@playwright/test'

// Hold the actual browser reads until after the user has pressed Send.
const prepare = async (page: Page) => {
  await page.addInitScript(() => {
    let release!: (ok: boolean) => void
    const ready = new Promise<boolean>(resolve => { release = resolve })
    Object.assign(window, { releaseReads: release })
    const picture = FileReader.prototype.readAsDataURL
    FileReader.prototype.readAsDataURL = function (file) {
      ready.then(ok => ok ? picture.call(this, file) : this.dispatchEvent(new Event('error')))
    }
    const text = File.prototype.text
    File.prototype.text = async function () {
      if (!await ready) throw new Error('read failed')
      return text.call(this)
    }
  })
  const messages: { text: string; images: { data: string; media_type: string }[] }[] = []
  page.on('request', req => {
    if (req.method() === 'POST' && req.url().endsWith('/messages')) messages.push(req.postDataJSON())
  })
  await page.goto('/#token=test-token')
  await expect(page.getByTitle(/^[1-9]\d* models? available$/)).toBeVisible()
  return { messages, box: page.getByLabel('Message', { exact: true }),
    release: (ok = true) => page.evaluate(ok => (window as any).releaseReads(ok), ok) }
}

const image = { name: 'proof.png', mimeType: 'image/png', buffer: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC', 'base64') }

test('Enter sends the selected picture and pasted text together exactly once', async ({ page }) => {
  const { messages, box, release } = await prepare(page)
  await box.fill('Please read both')
  await page.locator('input[type=file][accept]').setInputFiles(image)
  await box.evaluate(el => {
    const data = new DataTransfer()
    data.items.add(new File(['line one'], 'notes.txt', { type: 'text/plain' }))
    el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  })
  await box.press('Enter')
  await page.keyboard.press('Enter')
  await release()
  await expect(page.getByLabel('How this was answered')).toBeVisible()
  expect(messages).toHaveLength(1)
  expect(messages[0].text).toContain('Please read both')
  expect(messages[0].text).toContain('File notes.txt:')
  expect(messages[0].text).toContain('line one')
  expect(messages[0].images).toEqual([{ media_type: 'image/png', data: image.buffer.toString('base64') }])
})

test('Send waits for a text file even with no other message', async ({ page }) => {
  const { messages, release } = await prepare(page)
  await page.locator('input[type=file]:not([accept])').setInputFiles({ name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('text only') })
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await release()
  await expect(page.getByLabel('How this was answered')).toBeVisible()
  expect(messages).toHaveLength(1)
  expect(messages[0].text).toContain('text only')
})

test('a read error keeps the draft and blocks sending until the failed file is removed', async ({ page }) => {
  const { messages, box, release } = await prepare(page)
  await box.fill('Keep this message')
  await page.locator('input[type=file][accept]').setInputFiles(image)
  await box.press('Enter')
  await release(false)
  await expect(page.getByRole('alert')).toContainText('proof.png')
  await expect(box).toHaveValue('Keep this message')
  await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeDisabled()
  await box.press('Enter')
  expect(messages).toHaveLength(0)
  await page.getByRole('button', { name: 'Remove proof.png' }).click()
  await box.press('Enter')
  await expect(page.getByText('You said: Keep this message')).toBeVisible()
  expect(messages).toHaveLength(1)
})

test('leaving a session while a file loads cancels its queued send', async ({ page }) => {
  const { messages, box, release } = await prepare(page)
  await box.fill('First tab')
  await box.press('Enter')
  await expect(page.getByText('You said: First tab')).toBeVisible()
  await box.fill('Waiting for a file')
  await page.locator('input[type=file][accept]').setInputFiles(image)
  await box.press('Enter')
  await page.getByRole('button', { name: 'New tab' }).click()
  await box.fill('Second tab')
  await release()
  await box.press('Enter')
  await expect(page.getByText('You said: Second tab')).toBeVisible()
  expect(messages.map(m => m.text)).toEqual(['First tab', 'Second tab'])
  expect(messages[1].images).toEqual([])
})
