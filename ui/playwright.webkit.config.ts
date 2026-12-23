import { defineConfig } from '@playwright/test'

// The same tests in WebKit, the engine of the desktop window on Linux (WebKitGTK). Run by webkit.sh, which starts the server.
export default defineConfig({
  testDir: 'tests', workers: 1, reporter: 'line', timeout: 45_000, outputDir: 'test-results/webkit',
  use: { baseURL: 'http://127.0.0.1:8917', viewport: { width: 1672, height: 941 }, serviceWorkers: 'block', browserName: 'webkit' },
})
