import { defineConfig } from '@playwright/test'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const port = 8917
const python = process.env.XNLOOM_PYTHON ?? '../.venv/bin/python'
// The server's folder, made here and told to the tests (and to the workers, which inherit it); the server removes it at the end.
const home = process.env.XNLOOM_UI_HOME ??= mkdtempSync(join(tmpdir(), 'xnloom-ui-'))
export default defineConfig({
  testDir: 'tests', workers: 1, reporter: 'line', timeout: 30_000,
  use: { baseURL: `http://127.0.0.1:${port}`, viewport: { width: 1672, height: 941 }, serviceWorkers: 'block' },
  webServer: { command: `PYTHONPATH=../src:../tests ${python} ../tests/ui_server.py ${port} ${home}`, url: `http://127.0.0.1:${port}/`, reuseExistingServer: false,
    gracefulShutdown: { signal: 'SIGTERM', timeout: 5_000 } },     // so the server removes its folder
})
