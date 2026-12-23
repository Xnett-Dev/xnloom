// The agents of the harness at work (capability agents_live): a part of the context and a page of its own. Rows come from the
// harness, xnloom's own assistants or another harness's agents; nothing here is made up when the harness does not say it.
import { ChevronDown, ExternalLink, LayoutList, MessageSquare } from 'lucide-react'
import { type ComponentType, type ReactNode, useEffect, useMemo, useState } from 'react'
import { type AgentDetail, type LiveAgent, type LiveAgents, type Session, WORKING, active, changed } from './api'
import { modelTitle, useShared } from './state'
import { useLive } from './task'

export const STATE_WORDS: Record<string, string> = { idle: 'Ready', queued: 'Queued', working: 'Working', waiting: 'Waits for you', failed: 'Failed', off: 'Off' }
const BUSY = ['working', 'waiting', 'queued']
const NAME_OF = (profile: string) => profile === 'Local Harness' ? 'The harness' : profile
type PartOf = ComponentType<{ name: string; title: string; aside?: ReactNode; tone?: string; children: ReactNode; folded: string[]; fold: (name: string) => void }>
/** Rows shown in the context before "more": the busy ones always, the rest up to this many. */
const SHOWN = 6

/** A duration in words: 12 s, 4 min, 1 h 5 min. */
export function since(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} s`
  if (s < 3600) return `${Math.floor(s / 60)} min`
  return `${Math.floor(s / 3600)} h${s % 3600 >= 60 ? ` ${Math.floor((s % 3600) / 60)} min` : ''}`
}

/** Asked again soon while something works (or `hurry` says work may start), seldom when all are idle, and later after each
 * failure, up to a minute. Not while the window is hidden. A new `nudge` asks at once. skew: how far this computer's clock is
 * ahead of the harness's. */
export function usePolled<T extends { at: number }>(path: string | null, quick: (data: T) => boolean, hurry = false, nudge = ''): { data: T | null; error: string; skew: number } {
  const [found, setFound] = useState<{ data: T | null; error: string; skew: number; path: string | null }>({ data: null, error: '', skew: 0, path })
  useEffect(() => {
    if (path === null) return
    let stop = false
    let timer = 0
    let pause = 0
    const look = async () => {
      if (document.hidden) { timer = window.setTimeout(look, 1000); return }
      try {
        const data = await active.get(path) as T
        if (stop) return
        pause = 0
        setFound({ data, error: '', skew: Date.now() - data.at * 1000, path })
        timer = window.setTimeout(look, quick(data) || hurry ? 2000 : 8000)
      } catch (e) {
        if (stop) return
        pause = Math.min(pause ? pause * 2 : 4000, 60_000)
        setFound(f => ({ ...f, error: e instanceof Error ? e.message : String(e), path }))
        timer = window.setTimeout(look, pause)
      }
    }
    look()
    return () => { stop = true; clearTimeout(timer) }
  }, [path, quick, hurry, nudge])
  return found.path === path ? found : { data: null, error: '', skew: 0 }
}

const busy = (d: LiveAgents) => d.agents.some(a => BUSY.includes(a.state))
const detailBusy = (d: AgentDetail) => BUSY.includes(d.state)

/** Rows of the harness's agents, asked often while one works or a session here does. */
export function useAgents(enabled: boolean) {
  const s = useShared()
  const chatting = useLive(l => l !== null && l.done === null)
  const hurry = chatting || s.sessions.some(x => WORKING.includes(x.status ?? ''))
  return usePolled<LiveAgents>(enabled ? '/agents/live' : null, busy, hurry)
}

/** Seconds on the harness's clock; re-drawn every second while `ticking`. */
function useNow(skew: number, ticking: boolean): number {
  const [, tick] = useState(0)
  useEffect(() => {
    if (!ticking) return
    const timer = setInterval(() => tick(n => n + 1), 1000)
    return () => clearInterval(timer)
  }, [ticking])
  return (Date.now() - skew) / 1000
}

export function StateMark({ state }: { state: string }) {
  return state === 'working' ? <i className="busy" aria-hidden /> : <i className={`dot ${state}`} aria-hidden />
}

/** What the agent does now, in a few words. */
export function doingNow(a: LiveAgent): string {
  if (a.state === 'failed') return a.problem ?? 'The last task failed'
  if (a.state === 'waiting') return a.step?.kind === 'question' ? a.step.text : a.task ? `Waits for you: ${a.task.title}` : 'Waits for you'
  if (a.state === 'queued') return a.task ? `Queued: ${a.task.title}` : `${a.queued} queued`
  if (a.state === 'working') return a.step?.text ?? a.task?.title ?? 'Working'
  return a.state === 'off' ? 'Off' : ''
}

/** Opens the task's session here, when the harness serves it as one of the person's sessions. */
function OpenTask({ session, label = 'Open' }: { session: string | null; label?: string }) {
  const s = useShared()
  if (!session) return null
  return <button className="btn small" onClick={() => s.open(session)} title="Open the session of this task"><ExternalLink />{label}</button>
}

/** The agent's task, its time, model and steps, as the harness reports them. */
function Detail({ agent, compact }: { agent: LiveAgent; compact?: boolean }) {
  const s = useShared()
  // Asked again at once when the row says the agent started, moved on or ended.
  const nudge = `${agent.state}:${agent.task?.id ?? ''}:${agent.step?.at ?? ''}`
  const { data, error, skew } = usePolled<AgentDetail>(`/agents/live/${encodeURIComponent(agent.name)}`, detailBusy, BUSY.includes(agent.state), nudge)
  const d = data ?? { ...agent, steps: [], recent: [], at: 0 }
  const now = useNow(skew, d.state === 'working' || d.state === 'waiting')
  const chat = s.remote ? s.remoteAgents : s.settings.agents
  const canChat = chat.some(c => c.name === agent.name)
  const steps = compact ? d.steps.slice(-5) : d.steps
  const last = d.recent[0]
  return <div className="agent-detail">
    {d.description && <p className="soft">{d.description}</p>}
    {d.task ? <div className="agent-task">
      <div className="row"><span className="k">{d.task.status === 'queued' ? 'Queued' : 'Task'}</span><span className="grow" /><span className="num k" title="Since it started">{d.task.started_at ? since(now - d.task.started_at) : ''}</span></div>
      <b title={d.task.title}>{d.task.title}</b>
      {d.task.session_id && <div className="row"><OpenTask session={d.task.session_id} /></div>}
    </div> : BUSY.includes(d.state) ? <div className="agent-task">
      <span className="k">Now</span>
      <b title={d.step?.text}>{d.step?.text ?? STATE_WORDS[d.state]}</b>
      <span className="dim">{NAME_OF(s.profile.name)} says what it does, but gives no task you can open.</span>
    </div> : last ? <div className="agent-task">
      <div className="row"><span className="k">Last task</span><span className="grow" /><span className={`k ${last.status === 'failed' ? 'bad' : ''}`}>{last.status}</span></div>
      <span className="cut" title={last.title}>{last.title}</span>
      {last.session_id && <div className="row"><OpenTask session={last.session_id} /></div>}
    </div> : <span className="dim">No task yet.</span>}
    <div className="facts">
      {d.model && <div><span className="k">Model</span><span className="cut" title={d.model}>{modelTitle(d.model)}</span></div>}
      {(d.running > 0 || d.queued > 0) && <div><span className="k">Tasks</span><span>{d.running} running{d.queued ? `, ${d.queued} queued` : ''}</span></div>}
      {d.problem && <div className="error">{d.problem}</div>}
    </div>
    {steps.length > 0 && <ol className="agent-steps" aria-label="Steps">
      {steps.map((x, i) => <li key={i} className={x.kind}><span className="cut" title={x.text}>{x.text}</span>{x.at && <span className="k num" title={`${since(now - x.at)} ago`}>{since(now - x.at)}</span>}</li>)}
    </ol>}
    {!compact && d.recent.length > 0 && <>
      <h4>Earlier tasks</h4>
      <div className="list">{d.recent.map(t => <div className="item" key={t.id}><i className={`dot ${t.status === 'failed' ? 'failed' : 'idle'}`} /><span className="grow cut" title={t.title}>{t.title}</span><span className="k">{t.status}</span><OpenTask session={t.session_id} /></div>)}</div>
    </>}
    {canChat && <div className="row"><UseAgent name={agent.name} /></div>}
    {error && <span className="error">{error}</span>}
  </div>
}

/** Chat with this agent: in the session that is open, or in the next new one. */
function UseAgent({ name }: { name: string }) {
  const s = useShared()
  const session = s.sessions.find(x => x.id === s.session)
  const now = session ? session.agent : s.agent
  if (now === name) return <span className="k"><MessageSquare /> In use {session ? 'in this session' : 'for new sessions'}</span>
  const pick = () => session ? active.patch(`/sessions/${session.id}`, { agent: name }).then(() => changed('/sessions'), s.fail) : s.pickAgent(name)
  return <button className="btn small" onClick={pick}><MessageSquare />{session ? 'Use in this session' : 'Use for new sessions'}</button>
}

function Row({ agent, open, toggle, now, inUse }: { agent: LiveAgent; open: boolean; toggle: () => void; now: number; inUse: boolean }) {
  const doing = doingNow(agent)
  const time = BUSY.includes(agent.state) && agent.task?.started_at ? since(now - agent.task.started_at) : ''
  return <div className={`agent-row ${agent.state}${open ? ' open' : ''}`}>
    <button aria-expanded={open} onClick={toggle} title={`${agent.title}: ${STATE_WORDS[agent.state] ?? agent.state}`}>
      <StateMark state={agent.state} />
      <span className="grow agent-text"><span className="agent-name"><b className="cut">{agent.title}</b>{inUse && <small className="in-use">in use</small>}</span>{doing && <small className="cut">{doing}</small>}</span>
      {time ? <span className="k num">{time}</span> : <span className="k agent-state">{STATE_WORDS[agent.state] ?? agent.state}</span>}
      <ChevronDown className="chev" />
    </button>
    {open && <Detail agent={agent} compact />}
  </div>
}

/** The part of the context: the agents with what each does now. A click shows its task and steps. */
export function AgentsPart({ session, Part, fold }: { session?: Session; Part: PartOf; fold: { folded: string[]; fold: (name: string) => void } }) {
  const s = useShared()
  const { data, error, skew } = useAgents(true)
  const [open, setOpen] = useState('')
  const [all, setAll] = useState(false)
  const rows = data?.agents ?? []
  const working = rows.filter(a => BUSY.includes(a.state)).length
  const now = useNow(skew, working > 0)
  const inUse = session ? session.agent : s.agent
  const shown = useMemo(() => all ? rows : rows.filter((a, i) => BUSY.includes(a.state) || a.state === 'failed' || a.name === open || i < SHOWN), [rows, all, open])
  const waiting = rows.some(a => a.state === 'waiting')
  const aside = !data ? (error ? 'offline' : '…') : working ? `${working} working` : rows.length
  return <Part name="agents" title="Agents" aside={aside} tone={waiting ? 'warn' : working ? 'ok' : error && !data ? 'bad' : undefined} {...fold}>
    <div className="agent-list">
      {shown.map(a => <Row key={a.name} agent={a} open={open === a.name} toggle={() => setOpen(open === a.name ? '' : a.name)} now={now} inUse={a.name === inUse} />)}
      {!rows.length && data && <span className="dim">This harness has no agents.</span>}
      {error && data && <span className="dim" title={error}>Not updated: {error}</span>}
    </div>
    <div className="row agent-more">
      {rows.length > shown.length && <button className="link" onClick={() => setAll(true)}>{rows.length - shown.length} more</button>}
      {all && rows.length > SHOWN && <button className="link" onClick={() => setAll(false)}>Fewer</button>}
      <span className="grow" />
      <button className="link" onClick={() => s.go('agents')}><LayoutList />All agents</button>
    </div>
  </Part>
}

/** The page: every agent, and the one chosen with its task, steps and earlier tasks. */
export function AgentsPage() {
  const s = useShared()
  const { data, error, skew } = useAgents(s.can('agents_live'))
  const rows = data?.agents ?? []
  const [chosen, choose] = useState('')
  const now = useNow(skew, rows.some(a => BUSY.includes(a.state)))
  const picked = rows.find(a => a.name === chosen) ?? rows.find(a => BUSY.includes(a.state)) ?? rows[0]
  const counts = Object.entries(STATE_WORDS).map(([state, word]) => [word, rows.filter(a => a.state === state).length] as const).filter(([, n]) => n)
  if (!s.can('agents_live')) return <div className="page"><header><h1>Agents</h1></header><div className="empty">{s.profile.name} does not tell which agents it has.</div></div>
  return <div className="page wide agents-page">
    <header><h1 className="grow">Agents</h1><span className="dim">{counts.map(([w, n]) => `${n} ${w.toLowerCase()}`).join(' · ')}</span></header>
    <p>The agents of {s.profile.name} and what each does now. A task you start shows here when the harness gives it to an agent.</p>
    {error && <p className="error">{data ? `Not updated: ${error}` : error}</p>}
    {!data && !error && <div className="empty">Asking {s.profile.name}…</div>}
    {data && !rows.length && <div className="empty">This harness has no agents.</div>}
    {rows.length > 0 && <div className="agents-split">
      <div className="list" role="listbox" aria-label="Agents">
        {rows.map(a => <button key={a.name} role="option" aria-selected={picked?.name === a.name} className={`item agent-item ${a.state}${picked?.name === a.name ? ' on' : ''}`} onClick={() => choose(a.name)}>
          <StateMark state={a.state} />
          <span className="grow"><b className="cut">{a.title}</b><small className="cut">{doingNow(a) || a.description || STATE_WORDS[a.state]}</small></span>
          <span className="k num">{BUSY.includes(a.state) && a.task?.started_at ? since(now - a.task.started_at) : STATE_WORDS[a.state]}</span>
        </button>)}
      </div>
      {picked && <section className="agent-pane" aria-label={picked.title}>
        <header className="row"><StateMark state={picked.state} /><h3 className="grow">{picked.title}</h3><span className="k">{STATE_WORDS[picked.state]}</span></header>
        <Detail key={picked.name} agent={picked} />
      </section>}
    </div>}
  </div>
}
