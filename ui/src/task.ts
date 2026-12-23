// One running task as the screen shows it, built from its events.
import { startTransition, useEffect, useState, useSyncExternalStore } from 'react'
import { type Approval, type Details, type Made, type Measured, type PlanStep, type Task, type TaskEvent, type Usage, follow } from './api'
import { SPEC, start, step } from './loomi'
import type { Loom } from './loomi/machine'

export interface Step { id: string; tool: string; helper?: string; arguments: any; status?: string; output?: string; ms?: number; live?: string; at?: number }
/** The model call that runs now, in ms on the harness's clock. first and last: when the first and the latest text came; pieces:
 * how many pieces the model server has streamed, of which base came with the first text. */
export interface Calling { model: string; provider: string; at: number; first: number | null; last: number; base: number; pieces: number }
/** calls: the measured model calls; began: the first event; skew: how far this computer's clock is ahead of the harness's, at most. */
/** One thing the harness did, as the status card shows it. tool: the step it belongs to; a phase without one ends when the next begins. */
export interface Phase { text: string; detail?: string; at: number; end?: number; failed?: boolean; tool?: string }
export interface Live { phases: Phase[]; agent: string; calls: Measured[]; call: Calling | null; began: number; skew: number | null; text: string; thinking: string; steps: Step[]; approvals: Approval[]; notes: string[]; usage: Usage | null; details: Details; model: string; now: string; done: any | null; plan: PlanStep[] | null; helpers: { name: string; request: string; status: string }[]; images: Made[]
  /** Loomi's state for this task, from the same events (loomi/machine.ts). */
  loom: Loom }
const empty: Live = { loom: start(), images: [], phases: [], agent: '', calls: [], call: null, began: 0, skew: null, plan: null, helpers: [], text: '', thinking: '', steps: [], approvals: [], notes: [], usage: null, details: {}, model: '', now: '', done: null }

const cut = (text: string, most = 60) => text.length > most ? text.slice(0, most - 1) + '…' : text
const host = (url: string) => { try { return new URL(url).host } catch { return url } }

/** What a tool call does, in a few words. */
export function doing(tool: string, a: any): string {
  a = a && typeof a === 'object' ? a : {}
  switch (tool) {
    case 'web_search': return a.query ? `Searching the web for “${cut(String(a.query), 50)}”` : 'Searching the web'
    case 'web_fetch': return a.url ? `Reading ${host(String(a.url))}` : 'Reading a web page'
    case 'read_file': return a.path ? `Reading ${cut(String(a.path))}` : 'Reading a file'
    case 'list_files': return `Looking through ${cut(String(a.path ?? '.'))}`
    case 'search_files': return a.query ? `Searching the files for “${cut(String(a.query), 40)}”` : 'Searching the files'
    case 'repo_map': return a.path && a.path !== '.' ? `Outlining ${cut(String(a.path))}` : 'Outlining the project'
    case 'search_code': return a.query ? `Searching the code for “${cut(String(a.query), 40)}”` : 'Searching the code'
    case 'diagnostics': return 'Checking the code for problems'
    case 'write_file': case 'edit_file': return a.path ? `Changing ${cut(String(a.path))}` : 'Changing a file'
    case 'run_command': return a.command ? `Running ${cut(String(a.command), 50)}` : 'Running a command'
    case 'git_status': return 'Checking what changed'
    case 'git_diff': return 'Reading the changes'
    case 'git_log': return 'Reading the history'
    case 'git_commit': return 'Committing the changes'
    case 'search_memory': return 'Searching memory'
    case 'remember': return 'Remembering'
    case 'read_skill': return a.name ? `Reading the skill ${cut(String(a.name), 40)}` : 'Reading a skill'
    case 'delegate': return 'Handing work to a helper'
    case 'generate_image': return 'Making a picture'
    case 'edit_image': return a.image && !String(a.image).startsWith('attached') ? `Changing ${cut(String(a.image))}` : 'Changing the picture'
    case 'update_plan': return 'Planning'
    default: return `Using ${tool.replace(/_/g, ' ')}`
  }
}

/** Starts a phase: the one before it ends now, unless it is a tool that still runs. */
function begin(live: Live, at: number, text: string, more: Partial<Phase> = {}): Live {
  const open = live.phases.findLast(p => p.end === undefined && !p.tool)
  if (open && open.text === text && !more.tool) return live
  const phases = live.phases.map(p => p.end === undefined && !p.tool ? { ...p, end: at } : p)
  return { ...live, phases: [...phases, { text, at, ...more }].slice(-200) }
}
const end = (live: Live, at: number, which: (p: Phase) => boolean, failed?: boolean): Live =>
  ({ ...live, phases: live.phases.map(p => p.end === undefined && which(p) ? { ...p, end: at, ...(failed ? { failed } : {}) } : p) })

/** The phases follow what the harness reports; the rest of the screen reads the same events in `apply`. */
function phase(live: Live, { type, data }: TaskEvent, at: number): Live {
  switch (type) {
    case 'started': return begin(live, at, 'Choosing the model')
    case 'routed': return begin(live, at, 'Reading memory and skills', { detail: [data.model, data.reason].filter(Boolean).join(' · ') })
    case 'context': {
      // What was found for the request, as steps of their own under the one that found it.
      const ended = end(live, at, p => !p.tool)
      const skills = data.skills?.length ?? 0, memory = data.memory?.length ?? 0
      const found = [skills && `Loaded ${skills} relevant skill${skills === 1 ? '' : 's'}`, memory && `Retrieved ${memory} memory ${memory === 1 ? 'entry' : 'entries'}`].filter(Boolean) as string[]
      return found.length ? { ...ended, phases: [...ended.phases, ...found.map(text => ({ text, at, end: at }))].slice(-200) } : ended
    }
    case 'model_call': return data.helper ? live : begin(live, at, `Asking ${data.model}`)
    case 'delta': return data.helper ? live : begin(live, at, data.kind === 'text' ? 'Writing the answer' : 'Thinking')
    case 'measured': return data.helper ? live : end(live, at, p => !p.tool)
    case 'tool_started': return data.helper ? live : begin(live, at, doing(data.tool, data.arguments), { tool: data.id })
    case 'tool_finished': return data.helper ? live : end(live, at, p => p.tool === data.id, data.status !== 'executed')
    case 'approval': return begin(live, at, 'Waiting for your answer')
    case 'approval_done': return end(live, at, p => !p.tool)
    case 'status': return data.text ? begin(live, at, data.text) : live
    case 'fallback': return begin(live, at, 'Switching to another model', { detail: data.reason })
    case 'retry': return begin(live, at, 'Trying again', { detail: data.reason })
    case 'compacted': return begin(live, at, 'Shortening older results')
    case 'finished': return end(live, at, () => true)
    default: return live
  }
}

export function apply(live: Live, event: TaskEvent): Live {
  const next = { ...change(live, event), loom: step(SPEC, live.loom, { ...event, at: event.at ?? Date.now() / 1000 }) }
  return phase(next, event, event.at === undefined ? Date.now() : event.at * 1000)
}

function change(live: Live, { type, data, at: sent }: TaskEvent): Live {
  // Times stay on the harness's clock; the smallest difference to this one seen so far turns them into now (see `clock`).
  const at = sent === undefined ? Date.now() : sent * 1000
  const skew = Math.min(live.skew ?? Infinity, Date.now() - at)
  if (skew !== live.skew || !live.began) live = { ...live, skew, began: live.began || at }
  switch (type) {
    case 'delta': {
      const pieces = data.pieces ?? 1, c = live.call
      const call = c && (c.first === null ? { ...c, first: at, last: at, base: pieces, pieces } : { ...c, last: at, pieces: c.pieces + pieces })
      return data.kind === 'text' ? { ...live, call, text: live.text + data.text } : { ...live, call, thinking: live.thinking + data.text }
    }
    case 'model_call': return data.helper ? live : { ...live, call: { model: data.model, provider: data.provider, at, first: null, last: at, base: 0, pieces: 0 } }
    case 'measured': return data.id && live.calls.some(c => c.id === data.id) ? live   // a harness may send one again after a lost connection
      : { ...live, calls: [...live.calls, data], call: data.helper ? live.call : null }
    case 'started': return { ...live, agent: data.agent ?? '' }
    case 'discard': return { ...live, text: '' }
    case 'routed': return { ...live, model: data.model, details: { ...live.details, routing: data } }
    case 'context': return { ...live, details: { ...live.details, ...data } }
    case 'tool_started': return { ...live, text: live.text && !live.text.endsWith('\n\n') ? live.text + '\n\n' : live.text, steps: [...live.steps, { id: (data.helper ?? '') + data.id, tool: data.tool, helper: data.helper, arguments: data.arguments, at }] }
    case 'tool_finished': return { ...live, steps: live.steps.map(s => s.id === (data.helper ?? '') + data.id && !s.status ? { ...s, status: data.status, output: data.output, ms: data.ms } : s) }
    case 'output': {
      const at = live.steps.findLastIndex(s => !s.status && s.tool === 'run_command')
      return at < 0 ? live : { ...live, steps: live.steps.map((s, i) => i === at ? { ...s, live: ((s.live ?? '') + data.text).slice(-20_000) } : s) }
    }
    case 'plan': return { ...live, plan: data.steps }
    case 'image_saved': return { ...live, images: [...live.images, data] }
    case 'helper_started': return { ...live, helpers: [...live.helpers, { name: data.helper, request: data.request, status: 'running' }] }
    case 'helper_finished': return { ...live, helpers: live.helpers.map(h => h.name === data.helper && h.status === 'running' ? { ...h, status: data.status } : h) }
    case 'status': return { ...live, now: data.text }
    case 'approval': return { ...live, approvals: [...live.approvals.filter(a => a.id !== data.approval.id), data.approval] }
    case 'approval_done': return { ...live, approvals: live.approvals.filter(a => a.id !== data.id) }
    case 'usage': return { ...live, usage: data }
    case 'retry': case 'fallback': return { ...live, notes: [...live.notes, data.reason] }
    case 'compacted': return { ...live, notes: [...live.notes, 'Older results were shortened to fit the model’s context.'] }
    case 'answer_check': return data.check === 'tests' ? { ...live, notes: [...live.notes, data.what] } : live
    case 'finished': return { ...live, call: null, approvals: data.approvals ?? [], now: '', done: data, text: data.answer ?? live.text, usage: data.usage ?? live.usage, details: { ...live.details, ...data.details } }
    default: return live
  }
}

export const RUNNING = ['queued', 'running', 'waiting']

export function useTask(task: Task | null, finished: () => void): Live {
  const [current, setCurrent] = useState<{ id?: string; live: Live }>({ live: empty })
  useEffect(() => {
    setCurrent({ id: task?.id, live: empty })
    if (!task) return
    const stop = new AbortController()
    // Events come faster than the screen draws: they are collected and shown once per frame.
    let pending: TaskEvent[] = []
    let frame = 0
    const show = () => { frame = 0; const events = pending; pending = []; setCurrent(c => c.id === task.id ? { id: c.id, live: events.reduce(apply, c.live) } : c) }
    follow(task.id, event => {
      pending.push(event)
      frame ||= requestAnimationFrame(show)
      if (event.type === 'finished') { cancelAnimationFrame(frame); startTransition(show); finished() }     // not urgent: see useData
    }, stop.signal)
    return () => { stop.abort(); cancelAnimationFrame(frame) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task?.id])
  return current.id === task?.id ? current.live : empty
}

// The running task of the open session, for the parts of the window that show a little of it. They draw again only when their part changes.
let shown: Live | null = null
const told = new Set<() => void>()
export function publish(live: Live | null): void { shown = live; told.forEach(tell => tell()) }
const subscribe = (tell: () => void) => { told.add(tell); return () => { told.delete(tell) } }
export const useLive = <T,>(pick: (live: Live | null) => T): T => useSyncExternalStore(subscribe, () => pick(shown))
/** Now on the harness's clock, in ms. */
export const clock = (skew: number | null | undefined) => Date.now() - (skew ?? 0)
