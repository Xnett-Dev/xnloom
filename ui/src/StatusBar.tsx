import { Activity, Box, Brain, ChevronUp, Database, Gauge, PanelLeft, PanelRight, ShieldCheck, Wrench, Zap } from 'lucide-react'
import { type Activity as Found, type Session, type Task, type Working, WORKING, useData } from './api'
import { Light } from './App'
import { setLook, useLook } from './appearance'
import { Menu } from './parts'
import { modelTitle, short, toolGroups, useShared } from './state'
import { useLive } from './task'
import { Loomi, SPEC, fromBackground, fromSession, useLoomi } from './loomi'
import { useWaiting } from './Inbox'

/** The order in which what sessions do is told, the most pressing first. */
const PRESSING = ['waiting_approval', 'waiting', 'executing', 'learning', 'generating', 'thinking', 'running', 'queued']

/** One line at the bottom, as in an editor: what the window is connected to and what goes on. Parts that do not fit a narrow window
 * are left out (data-p: the higher, the sooner), and all of them are in the menu at its end. */
export default function StatusBar({ context, toggle, hidden, hide }: { context: boolean; toggle: () => void; hidden: boolean; hide: () => void }) {
  const s = useShared()
  const look = useLook()
  const online = !!s.info && !s.problem
  const { data: session } = useData<Session>(s.session ? `/sessions/${s.session}` : null)
  const tasks = useData<{ tasks: Working[] }>(online && s.can('tasks') ? '/tasks' : null, undefined, 4000).data?.tasks ?? []
  const last = (session?.turns as Task[] | undefined)?.at(-1)
  const usage = useLive(l => l?.usage) ?? last?.usage
  const limit = last?.details?.context?.limit ?? usage?.context_limit
  const chosen = session?.model ?? (session ? last?.model : s.model) ?? 'auto'
  const model = modelTitle(chosen === 'auto' ? s.standard : chosen)
  const skills = s.skills.filter(k => k.enabled).length
  const waiting = useWaiting()
  const tools = toolGroups(s.tools)
  const asking = tasks.filter(t => t.status === 'waiting').length
  // Work that goes on out of sight: tasks, helpers, and a learning worker where the harness has one (GET /activity says so).
  const loomi = useLoomi()
  const found = useData<Found>(online && loomi.background && s.can('activity') ? '/activity' : null, undefined, 10_000).data
  const helpers = found?.activity?.helpers ?? 0
  const learning = found?.learning?.engine && found.learning.worker === 'running'
  const pressing = PRESSING.find(p => s.sessions.some(x => x.status === p && WORKING.includes(p)))
  const loom = loomi.background ? fromSession(SPEC, pressing ?? (tasks.length ? 'running' : null)) ?? (learning ? fromBackground(SPEC, 'learning') : null) : null
  const behind = [tasks.length && `${tasks.length} task${tasks.length === 1 ? '' : 's'} running`, asking && `${asking} waiting for you`, helpers && `${helpers} helper${helpers === 1 ? '' : 's'}`,
    learning && 'learning in the background'].filter(Boolean).join(', ')
  const part = limit && usage ? Math.min(100, Math.round(100 * usage.context_tokens / limit)) : null
  const where = s.problem ? `${s.profile.name} does not answer` : s.remote ? s.profile.name : 'Local harness'
  const facts: [string, string][] = [
    ['Harness', s.problem ? `${s.profile.name} does not answer: ${s.problem}` : s.remote ? `Connected to ${s.profile.name} (${s.profile.url})` : 'Runs on this computer'],
    ...(s.info ? [['Version', `${s.info.server} ${s.info.version}`] as [string, string]] : []),
    ...(online ? [
      ['Model', chosen === 'auto' ? `Automatic: ${model}` : model], ['Speed', usage?.tokens_per_second ? `${usage.tokens_per_second.toFixed(0)} tokens/s in the last answer` : 'No answer yet'],
      ['Context', part !== null ? `${part}%: ${short(usage!.context_tokens)} of ${short(limit!)} tokens` : 'Not known yet'], ['Skills', `${skills} active`],
      ['Models', `${s.models.length} available`], ['Tools', tools.map(([group, list]) => `${group} (${list.length})`).join(', ') || 'none'],
      ['Memory', s.can('memory') ? 'On' : 'Not shown by this harness'], ['Running', tasks.length ? `${tasks.length} task${tasks.length === 1 ? '' : 's'}${asking ? `, ${asking} waiting for you` : ''}` : 'Nothing'],
    ] as [string, string][] : []),
  ]
  return (
    <footer className="status" aria-label="Status">
      <button aria-pressed={!hidden} aria-label={hidden ? 'Show the menu' : 'Hide the menu'} title={`${hidden ? 'Show' : 'Hide'} the menu (Ctrl+Shift+B)`} onClick={hide}><PanelLeft /></button>
      <span title={facts[0][1]}><Light /><span className="cut">{where}</span></span>
      {s.info && <span data-p="2" title={facts[1][1]}>v{s.info.version}</span>}
      {online && <>
        <span title={`Model for the next message: ${facts[2][1]}`}><Brain /><span className="cut">{model}</span></span>
        {!!usage?.tokens_per_second && <span data-p="1" title="Speed of the last answer"><Gauge />{usage.tokens_per_second.toFixed(0)} tok/s</span>}
        {part !== null && <span data-p="2" title={`Context used: ${facts[4][1]}`}><span className="fill" role="meter" aria-label="Context used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={part}><i style={{ width: `${part}%` }} className={part > 85 ? 'full' : ''} /></span>{part}%</span>}
        <span data-p="3" title={`${skills} skill${skills === 1 ? '' : 's'} active`}><Zap />{skills}</span>
        <span data-p="1" title={`${s.models.length} model${s.models.length === 1 ? '' : 's'} available`}><Box />{s.models.length}</span>
        <span data-p="3" title={`${s.tools.length} tools: ${facts[7][1]}`}><Wrench />{s.tools.length}</span>
        {s.can('memory') && <span data-p="3" title="Memory is on"><Database />on</span>}
        {!!waiting && <button title={`${waiting} waiting for your decision at ${s.profile.name}`} onClick={() => s.go('approvals')}><ShieldCheck />{waiting} to approve</button>}
        {loom ? <span className="loomi-bar" title={`${loomi.loom ? `${loom.message} ` : ''}${behind}`}><Loomi visual={loom.visual} place="bar" />{tasks.length > 0 && `${tasks.length} running`}{!tasks.length && learning && 'Learning'}</span>
          : tasks.length > 0 && <span title={facts[9][1]}>{asking ? <i className="dot warn" /> : <Activity />}{tasks.length} running</span>}
      </>}
      <span className="gap" />
      {look.zoom !== 1 && <button title="Size of everything; Ctrl+0 for 100%" onClick={() => setLook({ zoom: 1 })}>{Math.round(look.zoom * 100)}%</button>}
      <Menu className="menu right facts" trigger={open => <button aria-label="All of the status" title="All of the status" onClick={open}><ChevronUp /></button>}>
        {facts.map(([k, text]) => <div key={k}><span className="k">{k}</span><span>{text}</span></div>)}
      </Menu>
      <button aria-pressed={context} aria-label={context ? 'Hide the context' : 'Show the context'} title={`${context ? 'Hide' : 'Show'} the context (Ctrl+.)`} onClick={toggle}><PanelRight />{!context && 'Context'}</button>
    </footer>
  )
}
