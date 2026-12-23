// How the window looks: density, text sizes, theme, zoom and the widths of the side panels. Kept on this computer only.
// Every size in styles.css is computed from the custom properties set here, so nothing else needs to know about them.
import { useSyncExternalStore } from 'react'
import { NAME } from './brand'

export type Density = 'compact' | 'comfortable' | 'spacious'
export type Theme = 'black' | 'dark' | 'light' | 'system'
export interface Look { density: Density; ui: number; chat: number; code: number; theme: Theme; zoom: number; side: number; context: number }

export const LOOK: Look = { density: 'compact', ui: 13, chat: 14, code: 13, theme: 'black', zoom: 1, side: 208, context: 288 }
export const LIMITS: Record<'ui' | 'chat' | 'code' | 'zoom' | 'side' | 'context', [number, number]> = {
  ui: [11, 18], chat: [12, 22], code: [10, 20], zoom: [0.7, 1.6], side: [168, 360], context: [240, 480],
}
export const DENSITIES: [Density, string][] = [['compact', 'Compact'], ['comfortable', 'Comfortable'], ['spacious', 'Spacious']]
export const THEMES: [Theme, string][] = [['black', `${NAME} black`], ['dark', 'Dark'], ['light', 'Light'], ['system', 'System']]
/** Spacing and the height of controls, for each density. */
const SPACE: Record<Density, [number, number]> = { compact: [1, 1], comfortable: [1.25, 1.1], spacious: [1.5, 1.2] }

const KEY = 'appearance'
const clamp = (value: unknown, [low, high]: [number, number], fallback: number) =>
  typeof value === 'number' && Number.isFinite(value) ? Math.round(Math.min(high, Math.max(low, value)) * 100) / 100 : fallback

function normal(given: Partial<Look>): Look {
  return {
    density: given.density && given.density in SPACE ? given.density : LOOK.density,
    theme: THEMES.some(([t]) => t === given.theme) ? given.theme! : LOOK.theme,
    ui: clamp(given.ui, LIMITS.ui, LOOK.ui), chat: clamp(given.chat, LIMITS.chat, LOOK.chat), code: clamp(given.code, LIMITS.code, LOOK.code),
    zoom: clamp(given.zoom, LIMITS.zoom, LOOK.zoom), side: clamp(given.side, LIMITS.side, LOOK.side), context: clamp(given.context, LIMITS.context, LOOK.context),
  }
}

function kept(): Look {
  try { return normal(JSON.parse(localStorage.getItem(KEY) ?? '{}') ?? {}) } catch { return { ...LOOK } }
}

let look = kept()
const told = new Set<() => void>()
const light = typeof matchMedia === 'function' ? matchMedia('(prefers-color-scheme: light)') : null

/** The theme in use: System follows the computer, dark there being xnloom black. */
export const shownTheme = (l: Look = look): Exclude<Theme, 'system'> => l.theme === 'system' ? light?.matches ? 'light' : 'black' : l.theme

export function apply(l: Look = look): void {
  const root = document.documentElement
  const [space, tall] = SPACE[l.density]
  const set = (name: string, value: string) => root.style.setProperty(name, value)
  set('--ui', `${l.ui}px`); set('--chat', `${l.chat}px`); set('--code', `${l.code}px`); set('--zoom', String(l.zoom))
  set('--space', String(space)); set('--tall', String(tall)); set('--w-side', `${l.side}px`); set('--w-context', `${l.context}px`)
  root.dataset.theme = shownTheme(l)
  root.dataset.density = l.density
  root.style.colorScheme = shownTheme(l) === 'light' ? 'light' : 'dark'
  // A phone colours its status bar (Android) and the app's frame like the page.
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', getComputedStyle(root).getPropertyValue('--bg').trim() || '#0a0a0a')
}

const tell = () => told.forEach(f => f())
export function setLook(change: Partial<Look>): void {
  look = normal({ ...look, ...change })
  localStorage.setItem(KEY, JSON.stringify(look))
  apply()
  tell()
}
export function resetLook(): void {
  localStorage.removeItem(KEY)
  look = { ...LOOK }
  apply()
  tell()
}
export const getLook = () => look
export const useLook = () => useSyncExternalStore(f => { told.add(f); return () => told.delete(f) }, () => look)
light?.addEventListener('change', () => { if (look.theme === 'system') { apply(); tell() } })

/** Ctrl (Cmd on a Mac) with +, - and 0, as in a browser. Caught before anything else, the terminal included. */
export function zoomKeys(e: KeyboardEvent): void {
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return
  const step = ['+', '='].includes(e.key) || e.code === 'NumpadAdd' ? 0.1 : ['-', '_'].includes(e.key) || e.code === 'NumpadSubtract' ? -0.1 : 0
  if (step) setLook({ zoom: look.zoom + step })
  else if (e.key === '0' || e.code === 'Numpad0') setLook({ zoom: 1 })
  else return
  e.preventDefault()
  e.stopPropagation()
}
