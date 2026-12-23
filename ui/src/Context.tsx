import { Brain, ChevronDown, ChevronRight, ChevronsRight, Database, Folder, FolderOpen, Gauge, GitBranch, MessageSquare, Server, SlidersHorizontal, Terminal, User, Users } from 'lucide-react'
import { type ReactNode, useEffect, useState } from 'react'
import { type Approval, type Git, type Metrics, type Session, type Task, type Usage, type Working, active, changed, local, useData } from './api'
import { Light } from './App'
import { CopyButton, Menu } from './parts'
import { modelTitle, short, toolGroups, useKept, useShared } from './state'
import { clock, useLive } from './task'
import { NAME } from './brand'
import { AgentsPart } from './Agents'

const bytes = (n: number) => n < 2 ** 20 ? `${Math.ceil(n / 1024)} kB` : `${(n / 2 ** 20).toFixed(0)} MB`
const gb = (n: number) => `${(n / 2 ** 30).toFixed(1)} GB`
const ms = (n: number) => n < 1000 ? `${Math.round(n)} ms` : n < 60_000 ? `${(n / 1000).toFixed(1)} s` : `${Math.floor(n / 60_000)} min ${Math.round(n / 1000) % 60} s`
const pace = (n: number) => n >= 100 ? n.toFixed(0) : n.toFixed(1)
const dollars = (n: number) => n === 0 ? '$0' : n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`
const SOURCE = { server: 'Measured by the model server', client: `Measured by ${NAME}, between the first and the last piece of the answer` }

const PARTS: [string, string][] = [['harness', 'Harness'], ['work', 'Running now'], ['model', 'Model'], ['usage', 'Performance'], ['agents', 'Agents'],
  ['project', 'Workspace'], ['tools', 'Tools'], ['skills', 'Skills'], ['memory', 'Memory']]

type Fold = { folded: string[]; fold: (name: string) => void }

/** A section that folds; which are folded is kept between starts. */
function Part({ name, title, aside, tone, children, folded, fold }: { name: string; title: string; aside?: ReactNode; tone?: string; children: ReactNode } & Fold) {
  const closed = folded.includes(name)
  return <section className={closed ? 'part folded' : 'part'} aria-label={title}>
    <h3><button aria-expanded={!closed} onClick={() => fold(name)}><ChevronDown />{title}{aside !== undefined && <span className={`aside${tone ? ` ${tone}` : ''}`}>{aside}</span>}</button></h3>
    {!closed && <div>{children}</div>}
  </section>
}

/** One figure: its name, its value and, on hover, how it was measured. */
function Stat({ label, value, unit, title, tone }: { label: string; value: ReactNode; unit?: string; title?: string; tone?: string }) {
  return <div title={title}><small>{label}</small><b className={tone}>{value}{unit && <small> {unit}</small>}</b></div>
}

/** How fast the model answers, as it was measured: by the model server where it reports its own times, else by xnloom's clock.
 * While a call runs, its pace is counted from the pieces that stream in and marked "live"; the measurement replaces it when the
 * call ends. Nothing is estimated: what nobody measured says so. It draws on its own, so the chat does not draw again for it. */
function Performance({ fold, last, usage, limit, remote }: { fold: Fold; last?: Task; usage?: Usage | null; limit?: number | null; remote: boolean }) {
  const running = useLive(l => l !== null)
  const liveCalls = useLive(l => l?.calls)
  const going = useLive(l => l?.call)
  const skew = useLive(l => l?.skew)
  const began = useLive(l => l?.began)
  const liveWhere = useLive(l => l?.details.where?.model)
  const livePrepare = useLive(l => l?.details.prepare_ms)
  const [, tick] = useState(0)
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => tick(n => n + 1), 500)
    return () => clearInterval(timer)
  }, [running])
  const calls = (running ? liveCalls : last?.details?.calls) ?? []
  const call = calls.filter(c => !c.helper).at(-1)
  const where = (running ? liveWhere : last?.details?.where?.model) ?? call?.where
  // The GPU of this computer says something only when the model runs on it, in Standalone Mode.
  const here = !remote && where === 'this computer'
  const metrics = useData<Metrics>(running && here && !fold.folded.includes('usage') ? '/metrics' : null, local, 2000).data
  const gpu = (here && running ? metrics?.gpus.find(g => g.percent !== null) : undefined) ?? call?.gpu
  const t = clock(skew)
  const part = limit && usage ? Math.min(100, 100 * usage.context_tokens / limit) : null
  const streamed = going?.first != null && going.last - going.first > 250 ? (going.pieces - going.base) / ((going.last - going.first) / 1000) : null
  const harness = (running ? livePrepare : last?.details?.prepare_ms) ?? null
  const own = harness === null ? null : harness + calls.filter(c => !c.helper).reduce((sum, c) => sum + (c.harness_ms ?? 0), 0)
  const priced = calls.filter(c => c.cost !== undefined)
  const unpriced = calls.filter(c => !c.local && c.cost === undefined && c.status === 'ok').length
  const cost = priced.reduce((sum, c) => sum + c.cost!, 0)
  const failed = call?.status === 'error'
  const speed = going ? streamed : call?.gen_tps ?? (calls.length ? null : usage?.tokens_per_second ?? null)
  const aside = failed && !going ? 'failed' : speed ? `${going ? '≈ ' : ''}${pace(speed)} tok/s` : going ? 'waiting' : undefined
  const name = going ? `${going.provider}/${going.model}` : call ? `${call.provider}/${call.model}` : last?.model
  const time = running && began ? t - began : last?.details?.total_ms
  return <Part name="usage" title="Performance" aside={aside} tone={failed && !going ? 'bad' : undefined} {...fold}>
    {name && <div className="facts"><div title={where ?? undefined}><Gauge /><b className="cut">{modelTitle(name)}</b>{where && <span className="k cut">{where}</span>}</div></div>}
    {usage || calls.length || going ? <div className="stats">
      {going ? <Stat label={streamed ? 'Speed, live' : 'Speed'} value={streamed ? `≈ ${pace(streamed)}` : '…'} unit={streamed ? 'tok/s' : undefined}
        title={streamed ? 'Live: the pieces the model server streams per second, usually one token each. The measured speed replaces it when the call ends.' : 'Waiting for the first token'} />
        : <Stat label="Speed" value={speed ? pace(speed) : '—'} unit={speed ? 'tok/s' : undefined}
          title={call ? call.gen_source ? SOURCE[call.gen_source] : 'Not measured: the call failed or sent no text' : 'Measured over the whole answer'} />}
      <Stat label="Usual" value={call?.average_tps ? pace(call.average_tps) : '—'} unit={call?.average_tps ? 'tok/s' : undefined}
        title={call?.average_tps ? `The middle speed of this model's last ${call.average_of} calls` : 'No measured calls of this model yet'} />
      {going && going.first === null ? <Stat label="First token" value={ms(t - going.at)} unit="so far" title="Waiting for the model's first token" />
        : <Stat label="First token" value={going?.first != null ? ms(going.first - going.at) : call?.ttft_ms != null ? ms(call.ttft_ms) : '—'}
          title={`From the request to the model to its first token, by ${NAME}'s clock`} />}
      <Stat label="Prompt" value={!going && call?.prompt_tps ? pace(call.prompt_tps) : '—'} unit={!going && call?.prompt_tps ? 'tok/s' : undefined}
        title={!going && call?.prompt_tps ? `The model server read the prompt in ${ms(call.prompt_ms!)}` : 'Reported by the model server when the call ends; not every server does'} />
      <Stat label="Tokens in / out" value={usage ? `${short(usage.input_tokens)} / ${short(usage.output_tokens)}` : '—'}
        title={usage ? `This answer: ${usage.input_tokens} in${usage.cached_tokens ? ` (${usage.cached_tokens} from the cache)` : ''}, ${usage.output_tokens} out` : undefined} />
      <Stat label="Time" value={time ? ms(time) : '—'} unit={running ? 'so far' : undefined}
        title={`The whole answer, from the request on${own !== null ? `. ${NAME}'s own work: ${ms(own)} (routing, memory and skills, and between the calls; tools and questions left out)` : ''}`} />
      {!going && call?.load_ms ? <Stat label="Model load" value={ms(call.load_ms)} title="The model server loaded the model before it answered" /> : null}
      {own !== null && <Stat label={NAME} value={ms(own)} title={`${NAME}'s own work in this answer: routing, memory and skills before the first call, and its work between calls. Tools, questions and the model are left out.`} />}
      {gpu && gpu.percent !== null && <Stat label="GPU" value={`${Math.round(gpu.percent)}%`} title={`${gpu.name ?? 'GPU'}${call?.gpu?.host ? ` on ${call.gpu.host}` : ''}`} />}
      {gpu?.memory_used && gpu.memory_total ? <Stat label="VRAM" value={`${(gpu.memory_used / 2 ** 30).toFixed(1)} / ${gb(gpu.memory_total)}`} title="The GPU's memory in use, by every program" /> : null}
      {!gpu && call?.vram !== undefined && <Stat label="Model in VRAM" value={gb(call.vram)} unit={call.size ? `${Math.round(100 * call.vram / call.size)}%` : undefined}
        title="How much of the model the model server holds in the GPU's memory; the rest runs on the CPU" />}
      {calls.length > 0 && <Stat label="Cost" value={unpriced && !priced.length ? 'not known' : calls.every(c => c.local) ? 'free' : dollars(cost)}
        unit={calls.every(c => c.local) ? 'local' : unpriced && priced.length ? '+ unknown' : undefined}
        title={calls.every(c => c.local) ? 'The model runs on your own hardware' : unpriced ? 'No price is set for a model used here: Settings > Models' : 'From the tokens and the price per million tokens'} />}
    </div> : <span className="dim">Shown after the first answer.</span>}
    {part !== null && usage && <div className="meter" title={`${usage.context_tokens} of ${limit} tokens of the model's context`}>
      <small>Context</small><span className="num">{short(usage.context_tokens)} / {short(limit!)}</span>
      <div className="fill" role="meter" aria-label="Context used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(part)}><i style={{ width: `${part}%` }} className={part > 95 ? 'over' : part > 85 ? 'full' : ''} /></div></div>}
  </Part>
}

/** What goes on now, in every session: tasks, questions that wait for you, and helpers. Nothing is shown when nothing does. */
function Work(fold: Fold) {
  const s = useShared()
  const tasks = useData<{ tasks: Working[] }>(s.can('tasks') ? '/tasks' : null, undefined, 4000).data?.tasks ?? []
  const questions = useData<{ approvals: (Approval & { task_id: string })[] }>(s.can('approvals') ? '/approvals' : null, undefined, 4000).data?.approvals ?? []
  const helpers = useLive(l => l?.helpers)?.filter(h => h.status === 'running') ?? []
  if (!tasks.length && !questions.length) return null
  return <Part name="work" title="Running now" aside={questions.length ? `${questions.length} to answer` : tasks.length} tone={questions.length ? 'warn' : undefined} {...fold}>
    <div className="facts">{tasks.map(t => <button key={t.id} onClick={() => s.open(t.session_id)}>{t.status === 'waiting' ? <i className="dot warn" /> : <i className="busy" />}<span className="cut grow">{t.title}</span><span className="k">{t.status === 'waiting' ? 'asks you' : t.status === 'queued' ? 'waits' : ''}</span></button>)}
      {!tasks.length && questions.map(q => <div key={q.id}><i className="dot warn" /><span className="cut">{q.tool.replaceAll('_', ' ')}: {q.reason}</span></div>)}
      {helpers.map(h => <div key={h.name}><Users /><span className="k">{h.name}:</span><span className="cut">{h.request}</span></div>)}</div>
  </Part>
}

function Project(fold: Fold) {
  const s = useShared()
  const git = useData<Git>(s.folder && s.can('git') ? `/workspaces/${s.folder.id}/git` : null).data
  if (!s.can('workspaces')) return null
  const count = (git?.files?.length ?? 0) + (git?.more ?? 0)
  return <Part name="project" title="Workspace" aside={s.folder ? undefined : 'none'} {...fold}>
    {s.folder ? <div className="facts"><div title={s.folder.path}><Folder /><b className="cut">{s.folder.name}</b></div>
      {s.can('files') && <button onClick={() => s.openBench('files')}><FolderOpen />Files</button>}
      {git?.repository && <button onClick={() => s.openBench('changes')}><GitBranch /><span className="cut">{git.branch}</span><span className="k">{count ? `${count} changed` : 'nothing changed'}</span></button>}
      {s.shell && <button onClick={() => s.openBench('terminal')}><Terminal />Terminal</button>}</div>
      : <div className="facts"><span className="dim">No folder is open. The assistant then works without files.</span><button onClick={() => s.go('projects')}><FolderOpen />Choose a folder</button></div>}
  </Part>
}

function Agents(fold: Fold & { session?: Session }) {
  const s = useShared()
  const agents = s.remote ? s.remoteAgents : s.settings.agents
  const now = fold.session ? fold.session.agent : s.agent
  if (!agents.length) return null
  const pick = (name: string) => fold.session ? active.patch(`/sessions/${fold.session.id}`, { agent: name }).then(() => changed('/sessions'), s.fail) : s.pickAgent(name)
  return <Part name="agents" title="Assistants" aside={agents.length} {...fold}>
    <div className="agents">{agents.map(a => <button key={a.name} className={a.name === now ? 'on' : ''} aria-pressed={a.name === now} title={a.instructions || a.title} onClick={() => pick(a.name)}><i className="dot" /><span className="cut">{a.title}</span></button>)}</div>
  </Part>
}

export default function Context({ close }: { close: () => void }) {
  const s = useShared()
  const [open, setOpen] = useState('')
  const { data: session } = useData<Session>(s.session ? `/sessions/${s.session}` : null)
  const memory = useData<{ memory: unknown[]; size?: number }>(s.can('memory') ? '/memory' : null).data
  const last = (session?.turns as Task[] | undefined)?.at(-1)
  const chosen = session?.model ?? (session ? last?.model : s.model) ?? 'auto'
  const name = chosen === 'auto' ? s.standard : chosen
  const model = s.models.find(m => m.name === name)
  const size = /(\d+(?:\.\d+)?)b\b/i.exec(name)?.[1]
  const precision = /\b(bf16|fp16|q\d(?:_\w+)*|iq\d\w*|int8|int4)\b/i.exec(name)?.[1]
  const groups = toolGroups(s.tools)
  const workspace = session ? session.workspace : s.workspace
  const now = useLive(l => l?.usage)
  const usage = now ?? last?.usage
  const limit = last?.details?.context?.limit ?? usage?.context_limit
  const used = useLive(l => l?.details.skills) ?? last?.details?.skills ?? []
  const routing = useLive(l => l?.details.routing) ?? last?.details?.routing
  const skills = s.skills.filter(k => k.enabled).length
  const [hidden, setHidden] = useKept<string[]>('context-hidden', [])
  const [folded, setFolded] = useKept<string[]>('context-folded', [])
  const fold: Fold = { folded, fold: name => setFolded(folded.includes(name) ? folded.filter(f => f !== name) : [...folded, name]) }
  const show = (name: string) => !hidden.includes(name)
  return (
    <aside className="context" aria-label="Context">
      <header>Context<span className="grow" />
        <Menu className="menu down right" trigger={toggle => <button className="icon" aria-label="Choose what is shown" title="Choose what is shown" onClick={toggle}><SlidersHorizontal /></button>}>
          <div onClick={e => e.stopPropagation()}>{PARTS.map(([name, title]) => <label className="check pickpart" key={name}><input type="checkbox" checked={show(name)} onChange={() => setHidden(show(name) ? [...hidden, name] : hidden.filter(h => h !== name))} />{title}</label>)}</div>
        </Menu>
        <button className="icon" aria-label="Hide the context" title="Hide (Ctrl+.)" onClick={close}><ChevronsRight /></button></header>
      <Menu className="menu down" trigger={toggle => (
        <button className="mode" onClick={toggle}><span className="grow"><b><Light />{s.remote ? 'Connected Mode' : 'Standalone Mode'}</b><small className="cut">{s.ssh ? `${NAME} on ${s.profile.name}, over SSH` : s.remote ? `Using the harness of ${s.profile.name}` : 'Everything runs on this computer'}</small></span><ChevronDown /></button>
      )}>
        {s.settings.profiles.map(p => <button key={p.name} className={p.name === s.profile.name ? 'on' : ''} onClick={() => s.connect(p.name)}>{p.name}<small>{p.url === 'local' ? 'This computer' : p.url}</small></button>)}
        <button onClick={() => s.go('settings')}>Add a connection…</button>
      </Menu>
      {show('harness') && <Part name="harness" title="Harness" aside={s.problem ? 'Offline' : s.info ? 'Online' : 'Connecting'} tone={s.problem ? 'bad' : s.info ? 'ok' : undefined} {...fold}>
        <div className="facts">
          <div><Server /><span className="cut">{s.profile.name}</span></div>
          {s.remote && <div><span className="k">Address:</span><span className="cut grow">{s.profile.url}</span><CopyButton text={s.profile.url} label="Copy the address" /></div>}
          {s.info?.user && <div><User /><span className="k">User:</span><span>{s.info.user}</span></div>}
          {s.info && <div><span className="k">Version:</span><span className="cut">{s.info.version}</span></div>}
          {s.info && <div><span className="k">Core</span><span className="cut" title={s.info.core?.sha256}>{s.info.core ? `${s.info.core.version} · ${s.info.core.sha256.slice(0, 12)}` : 'Not reported'}</span></div>}
          {s.problem && <p className="error">{s.problem}</p>}
        </div>
      </Part>}
      {show('work') && <Work {...fold} />}
      {show('model') && <Part name="model" title="Model" aside={model ? model.local ? 'local' : 'remote' : undefined} {...fold}>
        <button className="row" title="All models" onClick={() => s.go('models')}><Brain /><b className="cut">{name === 'auto' ? 'Automatic' : modelTitle(name)}</b></button>
        {name === 'auto' && <span className="dim">The best available for each request</span>}
        {model && <div className="chips">{size && <span>{size}B</span>}{precision && <span>{precision.toUpperCase()}</span>}{model.context && <span>{short(model.context)} context</span>}{model.vision && <span>sees pictures</span>}</div>}
        {routing && <span className="dim" title={routing.reason}>{routing.reason}</span>}
      </Part>}
      {show('usage') && <Performance fold={fold} last={last} usage={usage} limit={limit} remote={!!s.remote} />}
      {show('agents') && (s.can('agents_live') ? <AgentsPart session={session ?? undefined} Part={Part} fold={fold} /> : <Agents session={session ?? undefined} {...fold} />)}
      {show('project') && <Project {...fold} />}
      {show('tools') && <Part name="tools" title="Tools" aside={`${s.tools.length}`} {...fold}>
        <div className="facts">
          {groups.map(([group, tools]) => <div key={group} style={{ display: 'block' }}>
            <button className="toolrow" aria-expanded={open === group} onClick={() => setOpen(open === group ? '' : group)}><i className="dot" />{group}{group === 'MCP' && ` (${new Set(tools.map(t => t.source)).size})`}<ChevronRight /></button>
            {open === group && <div className="sub">{tools.map(t => t.name.replaceAll('_', ' ')).join(', ')}{!workspace && ['Shell / Terminal', 'File System', 'Git'].includes(group) && s.can('workspaces') && '. Used when a folder is open.'}</div>}
          </div>)}
          {!groups.length && <span className="dim">No tools.</span>}
        </div>
      </Part>}
      {show('skills') && <Part name="skills" title="Skills" aside={`${skills} active`} {...fold}>
        {used.length ? <div className="chips">{used.map(name => <span key={name} className="blue">{name}</span>)}</div> : <span className="dim">None used in this answer.</span>}
      </Part>}
      {show('memory') && s.can('memory') && <Part name="memory" title="Memory" aside="on" tone="ok" {...fold}>
        <div className="facts">
          <div><Folder /><span className="k">Workspace:</span><span className="cut">{workspace?.name ?? 'none open'}</span></div>
          <div><MessageSquare /><span className="k">Sessions:</span><span>{s.sessions.length}{s.sessions.length === 100 && '+'}</span></div>
          <button onClick={() => s.go('memory')}><Brain /><span className="k">Long-term:</span><span>{memory ? `${memory.memory.length} fact${memory.memory.length === 1 ? '' : 's'}` : '…'}</span></button>
          {memory?.size !== undefined && <div><Database /><span className="k">Size:</span><span>{bytes(memory.size)}</span></div>}
        </div>
      </Part>}
    </aside>
  )
}
