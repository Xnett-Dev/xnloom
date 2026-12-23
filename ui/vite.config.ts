import react from '@vitejs/plugin-react'
import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'

// The brand (name, tagline, maker) comes from the one file the Python package, the terminal interface and the desktop window read too.
const brand = JSON.parse(readFileSync(new URL('../src/xnloom/brand.json', import.meta.url), 'utf8'))
// Loomi's states and messages: the same file the terminal interface reads (ui/src/loomi, tui/src/loomi.rs).
const loomi = JSON.parse(readFileSync(new URL('../src/xnloom/loomi.json', import.meta.url), 'utf8'))

// The web app's manifest, for a phone that adds xnloom to its home screen. Every address in it is relative to the manifest, so
// it works at https://host/ and behind a proxy at https://host/xnloom/ alike.
const manifest = {
  id: './', name: brand.name, short_name: brand.name, description: `${brand.byline}. ${brand.description}`,
  start_url: './', scope: './', display: 'standalone', orientation: 'any',
  background_color: brand.colors.background, theme_color: brand.colors.background,
  icons: [
    { src: 'icons/icon-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
    { src: 'icons/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
    { src: 'icons/maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
    { src: 'logo.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any' },
  ],
}

// The same files are served by `xnloom serve` and bundled into the desktop app. Fonts are always files of their own: the
// server's content policy loads fonts from itself only, not from data: addresses. base './': every file is asked for relative
// to the page, so the pages work wherever a proxy puts them.
export default defineConfig({
  base: './',
  plugins: [react(),
    { name: 'brand', transformIndexHtml: html => html.replace(/%brand\.([\w.]+)%/g, (_, key: string) => key.split('.').reduce((o, k) => o[k], brand)) },
    { name: 'manifest', generateBundle() { this.emitFile({ type: 'asset', fileName: 'manifest.webmanifest', source: JSON.stringify(manifest, null, 1) }) } }],
  define: { __BRAND__: JSON.stringify(brand), __LOOMI__: JSON.stringify(loomi) },
  build: { outDir: '../src/xnloom/server/ui', emptyOutDir: true, chunkSizeWarningLimit: 900, assetsInlineLimit: file => file.endsWith('.woff2') ? false : undefined },
})
