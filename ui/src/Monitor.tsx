import { ChevronDown, RefreshCw, SlidersHorizontal } from 'lucide-react'
import { type ReactNode, useEffect, useState } from 'react'
import { type Activity, type Health, type Improvements, type Inference, type Metrics, type SessionRow, active, local, useData } from './api'
import { NAME } from './brand'
import { Menu, Status } from './parts'
import { type Page, ago, short, useKept, useShared } from './state'
import { useLive } from './task'

/* The monitor under the connection in the sidebar: what the computers do, what the harness does, how fast the model answers,
 * what the harness learns and the health of its parts. Every figure is measured or counted by the harness (GET /activity,
 * GET /metrics) or, for the round trip, by this window; what nobody measures is left out, never estimated. Each computer has
 * its own group, so figures of different machines are never mixed. It asks only while it is shown and the window is seen. */

const SECTIONS: [string, string][] = [['resources', 'System resources'], ['activity', 'Harness activity'], ['sessions', 'Session activity'], ['performance', 'Model performance'],
  ['learning', 'Self-learning'], ['health', 'System health']]
const MEASURES: [string, string][] = [['cpu', 'CPU'], ['ram', 'RAM'], ['gpu', 'GPU'], ['vram', 'GPU memory'], ['temperature', 'Temperature'],
  ['power', 'Power'], ['disk', 'Disk'], ['uptime', 'Uptime'], ['latency', 'Round trip']]
const HEALTH: Record<string, [string, Page | null]> = {
  connection: ['Connection', 'settings'], harness: ['Harness', null], memory: ['Memory engine', 'memory'], providers: ['Model providers', 'settings'],
  router: ['Semantic router', 'models'], skills: ['Skill engine', 'skills'], tools: ['Tool engine', 'settings'], mcp: ['MCP', 'settings'], learning: ['Learning engine', null],
}
const TONE: Record<Health, string> = { ok: '', degraded: 'warn', failed: 'bad', off: 'off' }
const WORD: Record<Health, string> = { ok: 'healthy', degraded: 'degraded', failed: 'failed', off: 'off' }

const gb = (n: number) => `${(n / 2 ** 30).toFixed(1)} GB`
const pct = (used?: number | null, total?: number | null) => used != null && total ? 100 * used / total : null
const pace = (n: number) => n >= 100 ? n.toFixed(0) : n.toFixed(1)
const ms = (n: number) => n < 10 ? `${n.toFixed(1)} ms` : n < 1000 ? `${Math.round(n)} ms` : `${(n / 1000).toFixed(1)} s`
const dollars = (n: number) => n === 0 ? '$0' : n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`
const lasted = (s: number) => s < 3600 ? `${Math.floor(s / 60)} min` : s < 86400 ? `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min`
  : `${Math.floor(s / 86400)} d ${Math.floor(s % 86400 / 3600)} h`
const until = (at: number) => { const s = at - Date.now() / 1000; return s <= 60 ? 'within a minute' : s < 3600 ? `in ${Math.round(s / 60)} min` : `in ${Math.round(s / 3600)} h` }

type Fold = { folded: string[]; fold: (name: string) => void }

function Section({ name, title, aside, tone, children, fold }: { name: string; title: string; aside?: ReactNode; tone?: string; children: ReactNode; fold: Fold }) {
  const closed = fold.folded.includes(name)
  return <section className={closed ? 'mon-part folded' : 'mon-part'} aria-label={title}>
    <h4><button aria-expanded={!closed} onClick={() => fold.fold(name)}><span>{title}</span>{aside !== undefined && <span className={`aside ${tone ?? ''}`}>{aside}</span>}<ChevronDown /></button></h4>
    {!closed && <div>{children}</div>}
  </section>
}

/** A share as a thin bar, its figure at the right; the exact amounts on hover. */
function Bar({ name, value, text, title }: { name: string; value: number; text?: string; title?: string }) {
  return <div className="mon-bar" title={title}><span>{name}</span><b>{text ?? `${Math.round(value)}%`}</b>
    <i role="meter" aria-label={name} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value)}><b className={value > 90 ? 'full' : ''} style={{ width: `${Math.min(100, value)}%` }} /></i></div>
}

/** One figure; when it leads somewhere, a click opens that. */
function Row({ name, value, go, tone, title }: { name: string; value: ReactNode; go?: () => void; tone?: string; title?: string }) {
  const inner = <><span>{name}</span><b className={tone}>{value}</b></>
  return go ? <button className="mon-row" title={title} onClick={go}>{inner}</button> : <div className="mon-row" title={title}>{inner}</div>
}

/** What one computer measures of itself: its own group, so figures of different machines never mix. */
function Machine({ title, m, show }: { title: string; m: Metrics; show: (key: string) => boolean }) {
  const gpu = m.gpus.find(g => g.percent !== null) ?? m.gpus[0]
  const ram = pct(m.memory_used, m.memory_total), vram = pct(gpu?.memory_used, gpu?.memory_total), disk = pct(m.disk_used, m.disk_total)
  return <div className="mon-group">
    <small className="mon-host cut" title={title}>{title}</small>
    {show('cpu') && m.cpu != null && <Bar name="CPU" value={m.cpu} />}
    {show('ram') && ram !== null && <Bar name="RAM" value={ram} title={`${gb(m.memory_used!)} of ${gb(m.memory_total!)} in use`} />}
    {show('gpu') && gpu?.percent != null && <Bar name="GPU" value={gpu.percent} title={gpu.name} />}
    {show('vram') && vram !== null && <Bar name="GPU memory" value={vram} title={`${gb(gpu!.memory_used!)} of ${gb(gpu!.memory_total!)}, by every program`} />}
    {show('temperature') && gpu?.temperature != null && <Row name="GPU temperature" value={`${Math.round(gpu.temperature)} °C`} />}
    {show('power') && gpu?.power != null && <Row name="GPU power" value={`${Math.round(gpu.power)} W`} />}
    {show('disk') && disk !== null && <Bar name="Disk" value={disk} title={`${gb(m.disk_used!)} of ${gb(m.disk_total!)} used on the disk with ${NAME}'s data`} />}
    {show('uptime') && m.uptime != null && <Row name="Uptime" value={lasted(m.uptime)} />}
  </div>
}

/** A model server as the harness measured it: the memory its models take, and its GPU where the harness has a sample. */
function Server({ n, show }: { n: Inference; show: (key: string) => boolean }) {
  const s = useShared()
  const memory = n.unified ? 'Unified memory' : 'Model memory'
  const share = pct(n.memory_used, n.memory_total)
  return <div className="mon-group">
    <small className="mon-host cut" title={n.name ?? n.host}>Inference · {n.host}</small>
    {show('gpu') && n.percent != null && <Bar name="GPU" value={n.percent} title={n.name ?? undefined} />}
    {show('vram') && n.memory_used != null && (share !== null ? <Bar name={memory} value={share} title={`${gb(n.memory_used)} of ${gb(n.memory_total!)}`} />
      : <Row name={memory} value={gb(n.memory_used)} title="What the loaded models take of the server's memory" />)}
    {show('temperature') && n.temperature != null && <Row name="GPU temperature" value={`${Math.round(n.temperature)} °C`} />}
    {show('power') && n.power != null && <Row name="Power" value={`${Math.round(n.power)} W`} />}
    {n.models && n.models.length > 0 && <Row name="Models loaded" value={n.models.length} title={n.models.join(', ')} go={() => s.go('models')} />}
  </div>
}

/** The speed of the latest measured model calls, oldest first, and the pace of the one that streams now. */
function Spark({ points, now }: { points: [number, number][]; now: number | null }) {
  const [at, setAt] = useState<number | null>(null)
  const values = [...points.map(p => p[1]), ...(now ? [now] : [])]
  if (values.length < 2) return null
  const top = Math.max(...values) * 1.1 || 1
  const x = (i: number) => 100 * i / (values.length - 1)
  const y = (v: number) => 30 - 26 * v / top - 2
  const label = at === null ? `the last ${points.length} calls` : at >= points.length ? `now ≈ ${pace(values[at])} tok/s` : `${pace(values[at])} tok/s, ${ago(points[at][0])}`
  return <div className="mon-spark">
    <svg viewBox="0 0 100 30" preserveAspectRatio="none" role="img" aria-label={`Speed of the last ${points.length} model calls: ${pace(Math.min(...values))} to ${pace(Math.max(...values))} tokens per second`}
      onMouseMove={e => { const r = e.currentTarget.getBoundingClientRect(); setAt(Math.round((e.clientX - r.left) / r.width * (values.length - 1))) }} onMouseLeave={() => setAt(null)}>
      <polyline points={values.map((v, i) => `${x(i).toFixed(2)},${y(v).toFixed(2)}`).join(' ')} />
    </svg>
    {at !== null && <i style={{ left: `${x(at)}%`, top: `${100 * y(values[at]) / 30}%` }} />}
    <small>{label}</small>
  </div>
}

function Steps({ name, found }: { name: string; found?: Improvements | null }) {
  if (!found) return null
  return <div className="mon-row mon-steps" title="Proposed: found, not yet tried. Tested: tried and checked. Active: in use.">
    <span>{name}</span><b className="proposed">{found.proposed} proposed</b>{found.tested !== null && <b className="tested">{found.tested} tested</b>}<b className="active">{found.active} active</b></div>
}

export default function Monitor({ showContext }: { showContext: () => void }) {
  const s = useShared()
  const [hidden, setHidden] = useKept<string[]>('monitor-hidden', [])
  const [folded, setFolded] = useKept<string[]>('monitor-folded', [])
  const [open, setOpen] = useState('')
  const fold: Fold = { folded, fold: name => setFolded(folded.includes(name) ? folded.filter(f => f !== name) : [...folded, name]) }
  const show = (key: string) => !hidden.includes(key)
  const opened = (key: string) => show(key) && !folded.includes(key)
  const { data: here } = useData<Metrics>(opened('resources') ? '/metrics' : null, local, 3000)
  const can = s.can('activity')
  const wanted = can && ['resources', 'activity', 'sessions', 'performance', 'learning', 'health'].some(opened)
  const { data: found, reload } = useData<Activity>(wanted ? '/activity' : null, active, 5000)
  const [trip, setTrip] = useState<number | null>(null)
  const measureTrip = show('latency') && (opened('resources') || opened('health'))
  useEffect(() => {
    if (!measureTrip) return
    let gone = false
    const ask = () => {
      if (document.hidden) return
      const began = performance.now()
      active.get('/info').then(() => { if (!gone) setTrip(performance.now() - began) }, () => { if (!gone) setTrip(null) })
    }
    ask()
    const timer = setInterval(ask, 10_000)
    return () => { gone = true; clearInterval(timer) }
  }, [measureTrip, s.profile.name])
  // The pace of the call that streams now, rounded, so that the monitor draws again only when the figure changes.
  const live = useLive(l => { const c = l?.call; return c && c.first !== null && c.last - c.first > 250 ? Math.round(10 * (c.pieces - c.base) / ((c.last - c.first) / 1000)) / 10 : c ? 0 : null })
  const work = found?.activity, today = found?.today, learning = found?.learning
  const speeds = found?.speeds ?? []
  const last = speeds.at(-1)?.[1] ?? null
  const health = [{ key: 'connection', state: (s.problem ? 'failed' : s.info ? 'ok' : 'off') as Health,
    detail: s.problem || (s.info ? `${s.remote ? `Connected to ${s.profile.name}` : 'The harness on this computer answers'}${trip !== null ? `, in ${ms(trip)}` : ''}` : 'Connecting…') },
  ...(found?.health ?? [])]
  const worst = health.some(h => h.state === 'failed') ? 'failed' : health.some(h => h.state === 'degraded') ? 'degraded' : 'ok'
  const sessions = work?.sessions ?? s.sessions.length
  return (
    <div className="monitor" aria-label="Monitor">
      <div className="mon-head"><span>Monitor</span>
        <Menu className="menu down right" trigger={toggle => <button className="icon" aria-label="Choose what the monitor shows" title="Choose what the monitor shows" onClick={toggle}><SlidersHorizontal /></button>}>
          <div onClick={e => e.stopPropagation()}>
            <small className="menu-title">Sections</small>
            {SECTIONS.map(([key, title]) => <label className="check pickpart" key={key}><input type="checkbox" checked={show(key)} onChange={() => setHidden(show(key) ? [...hidden, key] : hidden.filter(h => h !== key))} />{title}</label>)}
            <small className="menu-title">Measurements</small>
            {MEASURES.map(([key, title]) => <label className="check pickpart" key={key}><input type="checkbox" checked={show(key)} onChange={() => setHidden(show(key) ? [...hidden, key] : hidden.filter(h => h !== key))} />{title}</label>)}
          </div>
        </Menu>
      </div>

      {show('resources') && <Section name="resources" title="System resources" fold={fold}>
        {here && <Machine title={s.remote ? 'This computer' : 'This computer · harness'} m={here} show={show} />}
        {s.remote && found?.resources && <Machine title={`Harness · ${found.host ?? s.profile.name}`} m={found.resources} show={show} />}
        {found?.inference?.map(n => <Server key={n.host} n={n} show={show} />)}
        {show('latency') && trip !== null && <Row name={s.remote ? `Round trip to ${s.profile.name}` : 'Round trip to the harness'} value={ms(trip)} title="Measured by this window, every 10 seconds" />}
      </Section>}

      {show('activity') && <Section name="activity" title="Harness activity" aside={work?.running ? <><i className="busy" />{work.running}</> : undefined} fold={fold}>
        {work?.active_sessions !== undefined ? <Row name="Active sessions" value={`${work.active_sessions} of ${sessions}`} go={() => s.go('sessions')} /> : <Row name="Sessions" value={sessions} go={() => s.go('sessions')} />}
        {work?.running !== undefined && <Row name="Running tasks" value={work.running} go={showContext} title="Shown under Running now, in the context" />}
        {work?.helpers !== undefined && <Row name="Background helpers" value={work.helpers} go={showContext} title="Helpers that read or search for a running task" />}
        {work?.agents !== undefined && <Row name="Active assistants" value={work.agents} go={showContext} />}
        {work?.queued !== undefined && <Row name="Queued tasks" value={work.queued} go={showContext} />}
        {work?.waiting ? <Row name="Waiting for you" value={work.waiting} tone="warn" go={showContext} /> : null}
        <Row name={work?.models_loaded != null ? 'Models loaded' : 'Models available'} value={work?.models_loaded != null ? `${work.models_loaded} / ${work.models ?? s.models.length}` : work?.models ?? s.models.length} go={() => s.go('models')} />
        {work?.tools_today != null && <Row name="Tool runs today" value={work.tools_failed_today ? <>{work.tools_today} <span className="bad">· {work.tools_failed_today} failed</span></> : work.tools_today} go={showContext} />}
        {work?.tools_today == null && <Row name="Tools" value={s.tools.length} go={showContext} />}
        {work?.mcp_servers ? <Row name="MCP connections" value={`${work.mcp_connected} / ${work.mcp_servers}`} tone={work.mcp_connected! < work.mcp_servers ? 'warn' : undefined} go={() => s.go('settings')} /> : null}
      </Section>}

      {show('sessions') && found?.sessions && <Section name="sessions" title="Session activity" fold={fold}
        aside={found.sessions.running ? <><i className="dot work" />{found.sessions.running} running</> : found.sessions.queued ? `${found.sessions.queued} queued` : undefined}>
        {found.sessions.rows.map(r => <button key={r.id} className="mon-session" title={`${r.title}: ${r.status.replaceAll('_', ' ')}${r.queue ? `, ${r.queue}` : ''}${r.clients.length ? `; open in ${r.clients.map(c => c.kind).join(', ')}` : ''}`}
          onClick={() => s.openTab ? s.openTab(r.id) : s.open(r.id)}>
          <Status row={{ status: r.status, queue: r.queue } as SessionRow} /><span>{r.title}</span><small>{r.queue ? 'queued' : r.status.replaceAll('_', ' ')}{r.helpers ? ` · ${r.helpers} helper${r.helpers === 1 ? '' : 's'}` : ''}</small></button>)}
        {!found.sessions.rows.length && <span className="dim">No session works or is open now.</span>}
        <Row name="Running sessions" value={found.sessions.running} go={() => s.go('sessions')} />
        <Row name="Queued" value={found.sessions.queued} tone={found.sessions.queued ? 'warn' : undefined} go={() => s.go('sessions')} title="Waiting for a model or for the limit of tasks at once" />
        {found.sessions.background > 0 && <Row name="Background tasks" value={found.sessions.background} />}
        <Row name="Terminal sessions" value={found.sessions.terminals} />
        <Row name="Attached clients" value={found.sessions.clients} title="Windows, terminal interfaces and command lines that have a session open" />
        {learning?.engine && <Row name="Learning workers" value={learning.worker === 'running' ? 1 : 0} />}
      </Section>}

      {show('performance') && <Section name="performance" title="Model performance" aside={live !== null ? (live ? 'live' : 'waiting') : undefined} tone={live ? 'ok' : undefined} fold={fold}>
        {live || last !== null ? <button className="mon-big" title={live ? 'The pace of the answer that streams now' : 'The speed of the last measured model call'} onClick={showContext}>
          <b>{pace(live || last!)}</b><small>tok/s {live ? 'now' : 'last call'}</small></button> : <span className="dim">{today?.calls ? 'No speed was measured yet: the model server sent too little to time.' : 'Shown after the first answer.'}</span>}
        <Spark points={speeds} now={live || null} />
        {found?.average_tps != null && <Row name="Usual speed" value={`${pace(found.average_tps)} tok/s`} title={`The middle of the last ${Math.min(50, speeds.length)} measured calls`} go={showContext} />}
        {today && <Row name="Tokens generated today" value={short(today.output_tokens)} title={`${today.input_tokens} in, ${today.output_tokens} out`} />}
        {today && <Row name="Model requests today" value={today.failed ? <>{today.calls} <span className="bad">· {today.failed} failed</span></> : today.calls} />}
        {today && today.remote_calls > 0 && <Row name="API cost today" value={today.cost === null ? 'not priced' : today.unpriced_calls ? `${dollars(today.cost)} + ${today.unpriced_calls} unpriced` : dollars(today.cost)} title={`${today.remote_calls} calls to remote services`} go={() => s.go('settings')} />}
      </Section>}

      {show('learning') && learning && <Section name="learning" title="Self-learning" fold={fold}
        aside={!learning.engine ? 'not here' : learning.enabled ? <><i className="dot" />Enabled</> : 'Off'} tone={learning.engine && learning.enabled ? 'ok' : undefined}>
        {!learning.engine && <span className="dim">This harness has no learning worker. It keeps what it is told to remember and the skills you add.</span>}
        {learning.engine && learning.worker && <Row name="Learning worker" value={learning.worker === 'running' ? <><i className="busy" />Learning</> : learning.worker === 'idle' ? 'Idle' : 'Off'} />}
        {learning.facts != null && <Row name={learning.engine ? 'Learned facts' : 'Remembered facts'} value={learning.facts_24h ? `${learning.facts} (+${learning.facts_24h} today)` : learning.facts} go={() => s.go('memory')} />}
        {learning.experiences != null && <Row name="Stored experiences" value={learning.experiences} />}
        {learning.personal_skills != null && <Row name="Personal skills" value={learning.personal_skills} go={() => s.go('skills')} />}
        <Steps name="Skills" found={learning.improvements?.skills} />
        <Steps name="Tools" found={learning.improvements?.tools} />
        <Steps name="Model profiles" found={learning.improvements?.profiles} />
        {learning.last_run_at != null && <Row name="Last learning run" value={ago(learning.last_run_at)} />}
        {learning.next_run_at != null && learning.enabled && <Row name="Next learning run" value={until(learning.next_run_at)} />}
      </Section>}

      {show('health') && <Section name="health" title="System health" aside={WORD[worst]} tone={TONE[worst] || 'ok'} fold={fold}>
        {health.map(h => {
          const [title, page] = HEALTH[h.key] ?? [h.key, null]
          return <div key={h.key} className="mon-health">
            <button className="mon-row" aria-expanded={open === h.key} onClick={() => setOpen(open === h.key ? '' : h.key)} title={h.detail}>
              <i className={`dot ${TONE[h.state]}`} /><span>{title}</span>{h.state !== 'ok' && <b className={TONE[h.state]}>{WORD[h.state]}</b>}</button>
            {open === h.key && <p className="mon-detail">{h.detail}{page && h.state !== 'ok' && h.state !== 'off' && <> <button className="link" onClick={() => s.go(page)}>Open {page}</button></>}</p>}
          </div>
        })}
      </Section>}

      <div className="mon-foot"><span className="cut" title={found?.host}>{found?.version ? `Harness ${found.version}` : s.info ? `${s.info.server ?? 'Harness'} ${s.info.version}` : ''}</span>
        <button className="icon" aria-label="Measure again now" title="Measure again now" onClick={reload}><RefreshCw /></button></div>
    </div>
  )
}
