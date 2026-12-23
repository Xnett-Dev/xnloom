// Loomi in the window: its settings (kept on this computer, like the appearance), the figure, and what pauses its motion.
// One spec for the app and the terminal (src/xnloom/loomi.json, put here by vite.config.ts); the rules are in machine.ts.
import { type CSSProperties, useEffect, useId, useRef, useSyncExternalStore } from 'react'
import { type Effective, type LoomiSettings, type Spec, effective, normal } from './machine'
import './loomi.css'

declare const __LOOMI__: Spec
export const SPEC: Spec = __LOOMI__
export { fromBackground, fromSession, start, step, view } from './machine'

const KEY = 'loomi'
const told = new Set<() => void>()
const tell = () => told.forEach(f => f())
const reduced = typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce)') : null

function kept(): LoomiSettings {
  try { return normal(SPEC, JSON.parse(localStorage.getItem(KEY) ?? '{}')) } catch { return { ...SPEC.settings } }
}
let settings = kept()
let shown = effective(settings, !!reduced?.matches)
const update = () => { shown = effective(settings, !!reduced?.matches); tell() }
reduced?.addEventListener('change', update)

export function setLoomi(change: Partial<LoomiSettings>): void {
  settings = normal(SPEC, { ...settings, ...change })
  localStorage.setItem(KEY, JSON.stringify(settings))
  update()
}
export function resetLoomi(): void { localStorage.removeItem(KEY); settings = { ...SPEC.settings }; update() }
const subscribe = (f: () => void) => { told.add(f); return () => { told.delete(f) } }
export const useLoomiSettings = () => useSyncExternalStore(subscribe, () => settings)
export const useLoomi = (): Effective & { settings: LoomiSettings } => {
  const s = useLoomiSettings()
  const e = useSyncExternalStore(subscribe, () => shown)
  return { ...e, settings: s }
}

// A hidden window moves nothing: one attribute on <html> pauses every figure at once.
if (typeof document !== 'undefined') {
  const hidden = () => document.documentElement.toggleAttribute('data-loomi-paused', document.hidden)
  document.addEventListener('visibilitychange', hidden)
  hidden()
}
// A figure out of view is paused too; one observer watches all of them.
const watcher = typeof IntersectionObserver === 'function'
  ? new IntersectionObserver(entries => entries.forEach(e => e.target.classList.toggle('lm-off', !e.isIntersecting))) : null

/** Sizes in CSS pixels at 100 %, for each place and the size chosen in the settings. */
export const SIZES: Record<'welcome' | 'chat' | 'tab' | 'bar', Record<LoomiSettings['size'], number>> = {
  welcome: { small: 56, medium: 72, large: 96 }, chat: { small: 14, medium: 17, large: 21 }, tab: { small: 12, medium: 14, large: 16 }, bar: { small: 13, medium: 14, large: 16 },
}
const CYCLE = 9600       // every duration of loomi.css divides it

/** The figure. visual: one of SPEC.visuals. hero: with its shadow, as on the welcome screen. label: what it says to a screen
 * reader; without one it is decoration, because the text beside it says the same. */
export function Loomi({ visual, place, hero = false, label }: { visual: string; place: keyof typeof SIZES; hero?: boolean; label?: string }) {
  const look = useLoomi()
  const id = useId().replace(/[^a-zA-Z0-9]/g, '')
  const ref = useRef<SVGSVGElement>(null)
  const delay = useRef(`-${Math.round(performance.now() % CYCLE)}ms`)
  useEffect(() => {
    const svg = ref.current
    if (!svg || !watcher || !look.motion) return
    watcher.observe(svg)
    return () => watcher.unobserve(svg)
  }, [look.motion])
  const px = SIZES[place][look.settings.size]
  const style = { '--lm-delay': delay.current, width: `calc(${px}px * var(--zoom))`, height: `calc(${hero ? px * 190 / 180 : px}px * var(--zoom))` } as CSSProperties
  const p = SPEC.palette
  return (
    <svg ref={ref} className={`loomi loomi-${place}`} data-visual={visual} data-motion={look.motion ? 'on' : 'off'} data-intensity={look.settings.intensity} style={style}
      viewBox={hero ? '-90 -86 180 190' : '-74 -74 148 148'} {...(label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': true })}>
      <defs>
        <linearGradient id={`${id}g`} x1="0" y1="1" x2="1" y2="0"><stop offset="0" stopColor={p.blue} /><stop offset=".55" stopColor={p.mid} /><stop offset="1" stopColor={p.light} /></linearGradient>
        <radialGradient id={`${id}e`}><stop offset="0" stopColor="#0d2340" /><stop offset="1" stopColor={p.well} /></radialGradient>
      </defs>
      {hero && <ellipse className="lm-shadow" cx="0" cy="96" rx="46" ry="5" fill={p.mid} fillOpacity=".18" />}
      <g className="lm-float">
        <g className="lm-bars"><g transform="rotate(45)">
          <rect x="-21" y="-78" width="42" height="156" rx="20" fill={`url(#${id}g)`} />
          <rect x="-78" y="-21" width="156" height="42" rx="20" fill={`url(#${id}g)`} />
          <path d="M-10 -71V-30M-70 -10H-30" stroke={p.pupil} strokeWidth="2" strokeLinecap="round" opacity=".4" />
        </g></g>
        <circle className="lm-ring" r="32" fill={p.deep} stroke={p.accent} strokeWidth="2" />
        <circle className="lm-arc" r="32" fill="none" stroke={p.pupil} strokeWidth="3" strokeLinecap="round" strokeDasharray="34 167" />
        <circle r="26" fill={`url(#${id}e)`} />
        <g className="lm-eye">
          <ellipse className="lm-pupil" rx="8" ry="13" fill={p.pupil} />
          <path className="lm-happy" d="M-11 5Q0 -9 11 5" fill="none" stroke={p.pupil} strokeWidth="5" strokeLinecap="round" />
          <path className="lm-flat" d="M-10 2H10" stroke={p.pupil} strokeWidth="5" strokeLinecap="round" />
          <g className="lm-dots" fill={p.pupil}><circle cx="-7" r="4" /><circle cx="7" r="4" /></g>
        </g>
      </g>
    </svg>
  )
}
