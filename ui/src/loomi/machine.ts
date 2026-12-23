// Loomi's state, from the events of one task. Pure: no screen, no storage, no clock of its own, so the tests run it as it is
// and tui/src/loomi.rs follows the same rules (tests/loomi_cases.json holds the cases both must pass). Which event gives which
// state and message is written in src/xnloom/loomi.json; only the counting (tools, helpers, open questions) is here.

/** A state and, when the event says more than the state, a message of its own. */
export type Pair = [string, string?]
export interface LoomiSettings {
  mode: 'minimal' | 'loomi' | 'animated'; show: boolean; animations: boolean; welcome: boolean; thinking: boolean; tabs: boolean; background: boolean
  intensity: 'subtle' | 'normal' | 'lively'; reduce_motion: 'system' | 'on' | 'off'; loom_messages: boolean; technical_messages: boolean; size: 'small' | 'medium' | 'large'
}
export interface Spec {
  name: string
  states: Record<string, { visual: string; message: string }>
  visuals: string[]
  completed_ms: number
  events: Record<string, Pair>; tools: Record<string, Pair>; rules: Record<string, Pair>; sessions: Record<string, Pair>; background: Record<string, Pair>
  reserved: string[]
  settings: LoomiSettings
  choices: Record<'mode' | 'intensity' | 'reduce_motion' | 'size', string[]>
  palette: Record<string, string>
}
/** since: when the state began, in seconds on the harness's clock. tools: the assistant's tools that run now; helpers: helpers
 * that run; asking: questions that wait for the person; failed: the last tool failed, so the next model call untangles it. */
export interface Loom { state: string; message: string | null; since: number; tools: string[]; helpers: number; asking: number; failed: boolean; reason: string }
export interface View { state: string; visual: string; message: string; since: number; reason: string }
export interface TaskEvent { type: string; data?: any; at?: number }

export const start = (at = 0): Loom => ({ state: 'idle', message: null, since: at, tools: [], helpers: 0, asking: 0, failed: false, reason: '' })

const set = (loom: Loom, [state, message]: Pair, at: number): Loom =>
  loom.state === state && loom.message === (message ?? null) ? loom : { ...loom, state, message: message ?? null, since: at }

export function step(spec: Spec, loom: Loom, { type, data, at }: TaskEvent): Loom {
  const d = data ?? {}
  const when = at ?? loom.since
  const helper = d.helper !== undefined && d.helper !== null && d.helper !== ''
  const { events, rules } = spec
  switch (type) {
    case 'model_call':
      if (helper) return loom
      return loom.failed ? set({ ...loom, failed: false }, rules.after_failure, when) : set(loom, events.model_call, when)
    case 'delta':
      if (helper) return loom
      if (d.kind === 'text') return set(loom, events['delta.text'], when)
      return loom.state === 'recovery' ? loom : set(loom, events['delta.thinking'], when)
    case 'tool_started': {
      if (helper) return set(loom, rules.helper_tool, when)
      const next = { ...loom, tools: [...loom.tools, String(d.id ?? '')] }
      return set(next, d.check === 'tests' ? rules.tests : spec.tools[d.tool] ?? rules.tool, when)
    }
    case 'tool_finished':
      if (helper) return loom
      return { ...loom, tools: loom.tools.filter(t => t !== String(d.id ?? '')), failed: loom.failed || d.status === 'failed' }
    case 'helper_started': {
      const helpers = loom.helpers + 1
      return set({ ...loom, helpers }, helpers > 1 ? rules.helpers_many : events.helper_started, when)
    }
    case 'helper_finished': {
      const helpers = Math.max(0, loom.helpers - 1)
      return helpers ? { ...loom, helpers } : set({ ...loom, helpers }, rules.helpers_done, when)
    }
    case 'approval': return set({ ...loom, asking: loom.asking + 1 }, events.approval, when)
    case 'approval_done': {
      const asking = Math.max(0, loom.asking - 1)
      return asking ? { ...loom, asking } : set({ ...loom, asking }, events.approval_done, when)
    }
    case 'status': return d.text ? set(loom, events.status, when) : loom
    case 'finished': {
      const key = d.status === 'completed' ? 'finished.completed' : d.status === 'cancelled' ? 'finished.cancelled' : 'finished'
      const [state, message] = events[key]
      return { ...start(when), state, message: message ?? null, reason: key === 'finished' ? String(d.reason ?? '') : '' }
    }
    default: {
      const pair = events[type]
      return pair && !type.includes('.') ? set(loom, pair, when) : loom
    }
  }
}

/** What to show now: "completed" turns into idle after a moment. now: seconds on the harness's clock. */
export function view(spec: Spec, loom: Loom, now: number): View {
  const settled = loom.state === 'completed' && now - loom.since >= spec.completed_ms / 1000
  const state = settled ? 'idle' : loom.state
  const s = spec.states[state]
  return { state, visual: s.visual, message: (settled ? null : loom.message) ?? s.message, since: loom.since, reason: loom.reason }
}

/** A session's state from what the harness says it does now (its row in GET /sessions), or null when it does nothing. */
export function fromSession(spec: Spec, status: string | null | undefined): View | null {
  const pair = status ? spec.sessions[status] : undefined
  if (!pair) return null
  const s = spec.states[pair[0]]
  return { state: pair[0], visual: s.visual, message: pair[1] ?? s.message, since: 0, reason: '' }
}

/** Work of the harness that belongs to no session (a learning worker), when the harness reports it. */
export function fromBackground(spec: Spec, kind: string): View | null {
  const pair = spec.background[kind]
  if (!pair) return null
  const s = spec.states[pair[0]]
  return { state: pair[0], visual: s.visual, message: pair[1] ?? s.message, since: 0, reason: '' }
}

/** Settings as they were kept, with every unknown or missing value replaced by the standard one. */
export function normal(spec: Spec, given: any): LoomiSettings {
  const out: any = { ...spec.settings }
  if (given && typeof given === 'object') for (const [key, standard] of Object.entries(spec.settings)) {
    const value = given[key]
    if (typeof standard === 'boolean' ? typeof value === 'boolean' : (spec.choices as any)[key]?.includes(value)) out[key] = value
  }
  return out
}

/** What the settings mean together. Minimal shows only the technical messages, as before Loomi; Loomi shows the figure still,
 * Animated moves it. Without the loom messages the technical ones are always shown, so the status is never empty. */
export interface Effective { figure: boolean; motion: boolean; loom: boolean; technical: boolean; welcome: boolean; thinking: boolean; tabs: boolean; background: boolean }
export function effective(s: LoomiSettings, systemReduced: boolean): Effective {
  const figure = s.mode !== 'minimal' && s.show
  const loom = s.mode !== 'minimal' && s.loom_messages
  const reduced = s.reduce_motion === 'on' || (s.reduce_motion === 'system' && systemReduced)
  return {
    figure, loom, technical: !loom || s.technical_messages,
    motion: figure && s.mode === 'animated' && s.animations && !reduced,
    welcome: figure && s.welcome, thinking: figure && s.thinking, tabs: figure && s.tabs, background: figure && s.background,
  }
}
