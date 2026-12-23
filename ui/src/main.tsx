import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { start } from './api'
import { apply, zoomKeys } from './appearance'
import '@fontsource-variable/inter'
import '@fontsource-variable/jetbrains-mono'
import '@fontsource-variable/space-grotesk'
import './styles.css'

apply()
addEventListener('keydown', zoomKeys, { capture: true })
start().finally(() => createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>))
// In a browser (not the desktop app's window) a service worker keeps the app shell, so xnloom can be added to a phone's home
// screen and opens at once. It keeps nothing the harness answers (public/sw.js).
if (!window.__TAURI__ && 'serviceWorker' in navigator && isSecureContext) navigator.serviceWorker.register('sw.js', { scope: './' }).catch(() => {})
