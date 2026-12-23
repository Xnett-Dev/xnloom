// Loomi's rules without a window: the cases the terminal interface passes too (tests/loomi_cases.json), and what may be said.
import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { type Spec, effective, fromSession, normal, start, step, view } from '../src/loomi/machine'

const read = (path: string) => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'))
const SPEC: Spec = read('../../src/xnloom/loomi.json')
const CASES = read('../../tests/loomi_cases.json')

test('the same events give the same state and message as in the terminal', () => {
  for (const c of CASES.tasks) {
    let loom = start()
    c.events.forEach((e: any, i: number) => { loom = step(SPEC, loom, { ...e, at: i }) })
    const shown = view(SPEC, loom, c.now ?? c.events.length - 1)
    expect([shown.state, shown.message], c.name).toEqual([c.state, c.message])
    if (c.reason !== undefined) expect(loom.reason, c.name).toBe(c.reason)
  }
  for (const c of CASES.sessions) {
    const shown = fromSession(SPEC, c.status)
    expect([shown?.state ?? null, shown?.message ?? null], c.status).toEqual([c.state, c.message])
  }
})

test('each task has its own state, and the same events give the same state again', () => {
  const run = (events: any[]) => events.reduce((l, e, i) => step(SPEC, l, { ...e, at: i }), start())
  const a = run([{ type: 'model_call', data: {} }, { type: 'tool_started', data: { id: '1', tool: 'read_file' } }])
  const b = run([{ type: 'approval', data: { approval: { id: 'x' } } }])
  expect([view(SPEC, a, 1).state, view(SPEC, b, 0).state]).toEqual(['tool', 'waiting'])
  expect(run([{ type: 'model_call', data: {} }, { type: 'tool_started', data: { id: '1', tool: 'read_file' } }])).toEqual(a)
})

test('a message of its own only comes with the event that is meant by it', () => {
  // Every message that can be shown is the state's own or one the spec ties to an event or tool; the reserved ones never.
  const own = new Set(Object.values(SPEC.states).map(s => s.message))
  const tied = new Set([...Object.values(SPEC.events), ...Object.values(SPEC.tools), ...Object.values(SPEC.rules), ...Object.values(SPEC.sessions), ...Object.values(SPEC.background)]
    .map(p => p[1]).filter(Boolean) as string[])
  const seen = new Set<string>()
  for (const c of CASES.tasks) {
    let loom = start()
    c.events.forEach((e: any, i: number) => { loom = step(SPEC, loom, { ...e, at: i }); seen.add(view(SPEC, loom, i).message) })
  }
  for (const message of seen) expect(own.has(message) || tied.has(message), message).toBe(true)
  for (const message of SPEC.reserved) expect(seen.has(message), message).toBe(false)
  // The plain events of a model call never give a message of a particular activity.
  for (const type of ['model_call', 'status']) expect(view(SPEC, step(SPEC, start(), { type, data: { text: 'x' }, at: 0 }), 0).message).toBe('Looming...')
  expect(SPEC.states.thinking.message).toBe('Looming...')
  // Every state's look has an SVG file and terminal frames.
  for (const s of Object.values(SPEC.states)) expect(SPEC.visuals).toContain(s.visual)
})

test('the settings mean the same as in the terminal, and unknown values become the standard', () => {
  for (const c of CASES.settings) {
    const e = effective(normal(SPEC, c.given), c.system_reduced)
    for (const [key, want] of Object.entries(c.effective)) expect((e as any)[key], `${c.name}: ${key}`).toBe(want)
  }
  expect(normal(SPEC, { mode: 'loomi', size: 'enormous', show: 'no' })).toEqual({ ...SPEC.settings, mode: 'loomi' })
  expect(normal(SPEC, null)).toEqual(SPEC.settings)
})
