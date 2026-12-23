import { Check, ChevronDown, ChevronRight, ChevronUp, Circle, CircleDot, Download, FileDiff, FolderOpen, GitBranch, ImageIcon, Info, ListChecks, Pencil, Pin, Play, RotateCcw, Search, ShieldQuestion, Square, Terminal, Undo2, Users, Wrench, X } from 'lucide-react'
import { type CSSProperties, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { type Action, type Approval, type Change, type Made, type OpenFile, type Picture, type PlanStep, type Session, type Task, type TestCheck, active, changed, useData } from './api'
import Composer from './Composer'
import { CopyButton, Counts, Diff, Text } from './parts'
import { modelTitle, short, useShared } from './state'
import { type Live, RUNNING, type Step, clock, publish, useTask } from './task'
import { NAME } from './brand'
import { Loomi, SIZES, SPEC, useLoomi, view } from './loomi'
import { InboxCard } from './Inbox'

export default function Chat() {
  const s = useShared()
  const { data: session, error, reload } = useData<Session>(`/sessions/${s.session}`)
  const turns: Task[] = session?.turns ?? []
  const last = turns.at(-1)
  const live = useTask(last && RUNNING.includes(last.status) ? last : null, () => changed('/sessions', '/memory', '/workspaces'))
  const running = last && RUNNING.includes(last.status) && !live.done ? last.id : undefined
  const end = useRef<HTMLDivElement>(null)
  const room = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const [finding, setFinding] = useState(false)
  // The task that has just ended well: Loomi says so for a moment under it.
  const [woven, setWoven] = useState<string | null>(null)
  // A refresh can deliver the final state before the stream. Observe both, once per turn.
  // Opening a session with an already completed answer must not replay the notification.
  const seen = useRef<{ session: string; id?: string; status?: string } | null>(null)
  const status = last && RUNNING.includes(last.status) ? live.done?.status ?? last.status : last?.status
  useEffect(() => {
    if (!session) return
    const previous = seen.current
    const id = last?.id
    if (previous?.session === session.id && id && status === 'completed' &&
        (id !== previous.id || previous.status !== 'completed')) setWoven(id)
    seen.current = { session: session.id, id, status }
  }, [session, last?.id, status])
  useEffect(() => { publish(running ? live : null); return () => publish(null) }, [live, running])
  useEffect(() => {
    const keys = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'f' && !(e.target as Element).closest?.('.editor, .shell')) { e.preventDefault(); setFinding(true) } }
    addEventListener('keydown', keys)
    return () => removeEventListener('keydown', keys)
  }, [])

  // The view stays at the newest content while the reader is there, whatever grows or shrinks (steps, the status card, the
  // answer, the composer): the scroll box is put at its end after every change of size, before it is painted. Scrolling up
  // leaves the reader where they are until they come back down. Only this box is scrolled, never the panes around it.
  useEffect(() => {
    const chat = end.current?.parentElement, box = chat?.closest<HTMLElement>('.scroll'), space = room.current
    const dock = space?.nextElementSibling
    if (!chat || !box || !space || !dock) return
    // A scroll event comes a frame later, when more may have come since. So only a move up is the reader's own and lets go,
    // and the reader is back at the bottom where the bottom was before the newest change as well as where it is now.
    let was = box.scrollTop, edge = box.scrollHeight - box.clientHeight, before = edge
    // How tall the conversation is without the room below it. When that shrinks at the end (the status card gives way to the
    // answer's buttons), the room takes its place and closes in a moment, so that the text slides down instead of jumping.
    // The room is outside what is watched: its own changes are not news.
    const holds = () => box.scrollHeight - space.getBoundingClientRect().height
    let held = holds()
    const still = matchMedia('(prefers-reduced-motion: reduce)')
    const pin = () => {
      const now = holds(), drop = held - now
      held = now
      // A resize can arrive before the scroll event. Leave an upward scroll alone, except for layout clamping.
      if (drop <= 0 && box.scrollTop < Math.min(was, box.scrollHeight - box.clientHeight) - 1) follow.current = false
      if (follow.current) {
        if (drop > 2 && drop < box.clientHeight / 2 && box.scrollHeight - drop > box.clientHeight && !still.matches) {
          space.style.transition = 'none'
          space.style.height = `${space.getBoundingClientRect().height + drop}px`
          void space.offsetHeight
          space.style.transition = 'height .25s ease-out'
          space.style.height = '0px'
        }
        if (box.scrollHeight - box.scrollTop - box.clientHeight > 1) { box.scrollTop = box.scrollHeight; was = box.scrollTop }
      }
      before = edge
      edge = box.scrollHeight - box.clientHeight
    }
    const look = () => {
      const bottom = Math.min(edge - before < box.clientHeight / 2 ? before : edge, box.scrollHeight - box.clientHeight)
      // A pending event from the last automatic scroll must not undo an upward wheel gesture.
      if (box.scrollTop >= bottom - 24) {
        if (box.scrollTop > was) follow.current = true
      } else if (box.scrollTop < was - 1) follow.current = false
      was = box.scrollTop
    }
    const wheel = (e: WheelEvent) => {
      if (e.ctrlKey || e.defaultPrevented || !e.deltaY) return
      // An inner editor or result can consume the wheel without scrolling the conversation.
      for (let el = e.target as Element | null; el && el !== box; el = el.parentElement) {
        if (el.scrollHeight > el.clientHeight && /^(auto|scroll)$/.test(getComputedStyle(el).overflowY)
          && (e.deltaY < 0 ? el.scrollTop > 0 : el.scrollTop + el.clientHeight < el.scrollHeight)) return
      }
      if (e.deltaY < 0 && box.scrollTop > 0) follow.current = false
      // WebKit may deliver the scroll event several resizes later. Remember reaching the current end.
      else if (e.deltaMode === WheelEvent.DOM_DELTA_PIXEL && box.scrollTop + e.deltaY >= box.scrollHeight - box.clientHeight) {
        follow.current = true
      }
    }
    const watcher = new ResizeObserver(pin)
    for (const part of [chat, dock, box]) watcher.observe(part)
    box.addEventListener('scroll', look, { passive: true })
    box.addEventListener('wheel', wheel, { passive: true })
    return () => { watcher.disconnect(); box.removeEventListener('scroll', look); box.removeEventListener('wheel', wheel) }
  }, [session === null])
  useLayoutEffect(() => {
    follow.current = true
    // Finish the previous answer's slide before placing the new message.
    if (room.current) {
      room.current.style.transition = 'none'
      room.current.style.height = '0px'
    }
    const box = end.current?.closest('.scroll')
    if (box) box.scrollTop = box.scrollHeight
  }, [last?.id])

  // What was allowed after an answer runs on its own; its result is looked up until it is there.
  const working = turns.some(t => t.actions?.some(a => ['approved', 'executing'].includes(a.status)))
  useEffect(() => { if (working) { const timer = setInterval(reload, 3000); return () => clearInterval(timer) } }, [working, reload])

  if (error && !session) return <div className="page"><p className="error">{error}</p></div>
  if (!session) return <div className="page"><i className="busy" /></div>
  const change = (values: object) => active.patch(`/sessions/${session.id}`, values).then(() => changed('/sessions'), s.fail)
  const say = (text: string) => active.post(`/sessions/${session.id}/messages`, { text }).then(reload, s.fail)
  const bench = (tab: 'files' | 'changes' | 'terminal', title: string, Icon: typeof Search) => <button className={s.bench?.tab === tab ? 'icon on' : 'icon'} title={title} aria-label={title} aria-pressed={s.bench?.tab === tab} onClick={() => s.openBench(s.bench?.tab === tab ? null : tab)}><Icon /></button>
  const again = (turn: Task, text?: string) => active.post(`/sessions/${session.id}/messages`, { replace: turn.id, ...(text ? { text } : {}) }).then(reload, s.fail)

  return (
    <div className="conversation">
      <div className="chathead">
        <input key={session.title} defaultValue={session.title} aria-label="Title" onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }}
          onBlur={e => { const title = e.target.value.trim(); if (title && title !== session.title) change({ title }); else e.target.value = session.title }} />
        {session.workspace && <span className="badge">{session.workspace.name}</span>}
        {s.can('files') && bench('files', 'Files', FolderOpen)}{s.can('git') && bench('changes', 'Changes', GitBranch)}{s.can('terminal') && !s.remote && bench('terminal', 'Terminal', Terminal)}
        <button className="icon" title="Search in this session (Ctrl+F)" aria-label="Search in this session" onClick={() => setFinding(!finding)}><Search /></button>
        <button className={session.pinned ? 'icon on' : 'icon'} title={session.pinned ? 'Unpin' : 'Pin'} aria-label={session.pinned ? 'Unpin' : 'Pin'} onClick={() => change({ pinned: !session.pinned })}><Pin /></button>
      </div>
      {finding && <Find close={() => setFinding(false)} again={`${session.id}${turns.length}`} />}
      <div className="chat">
        {turns.map(turn => <Turn key={turn.id} turn={turn} reload={reload} sessionId={session.id} last={turn.id === last?.id} woven={turn.id === woven} workspace={session.workspace?.id} say={running ? undefined : say} go={turn.id === last?.id && !running ? () => say('Continue from where you stopped, in the language we have used.') : undefined} live={turn.id === last?.id && RUNNING.includes(turn.status) ? live : null} change={running ? undefined : text => again(turn, text)} />)}
        <div ref={end} />
      </div>
      <div ref={room} aria-hidden />
      <div className="dock sticky"><Composer session={session} running={running} /></div>
    </div>
  )
}

const ENDED: Record<string, string> = { partial: 'Not complete', failed: 'Failed', cancelled: 'Stopped', interrupted: `Interrupted: ${NAME} was closed while this ran` }

const MARK = 'found'
/** Search in what the session shows. Every place is marked, and one after the other is brought into view. */
function Find({ close, again }: { close: () => void; again: string }) {
  const [query, setQuery] = useState('')
  const [places, setPlaces] = useState<Range[]>([])
  const [at, setAt] = useState(0)
  useEffect(() => {
    const found: Range[] = []
    const wanted = query.toLowerCase()
    const walk = document.createTreeWalker(document.querySelector('.chat')!, NodeFilter.SHOW_TEXT)
    while (wanted && walk.nextNode() && found.length < 2000) {
      const text = walk.currentNode.nodeValue!.toLowerCase()
      for (let i = text.indexOf(wanted); i >= 0; i = text.indexOf(wanted, i + wanted.length)) {
        const range = document.createRange()
        range.setStart(walk.currentNode, i)
        range.setEnd(walk.currentNode, Math.min(i + wanted.length, walk.currentNode.nodeValue!.length))
        found.push(range)
      }
    }
    setPlaces(found)
    setAt(0)
  }, [query, again])
  const here = places[at]
  useEffect(() => {
    const marks = (CSS as any).highlights     // older web views do not have it; the place is then only brought into view
    marks?.set(MARK, new (window as any).Highlight(...places))
    marks?.set(`${MARK}-here`, new (window as any).Highlight(...(here ? [here] : [])))
    here?.startContainer.parentElement?.scrollIntoView({ block: 'center' })
    return () => { marks?.delete(MARK); marks?.delete(`${MARK}-here`) }
  }, [places, here])
  const step = (by: number) => places.length && setAt((at + by + places.length) % places.length)
  return <div className="find" role="search"><input autoFocus aria-label="Search in this session" placeholder="Search in this session" value={query} onChange={e => setQuery(e.target.value)} onKeyDown={e => { if (e.key === 'Escape') close(); if (e.key === 'Enter') { e.preventDefault(); step(e.shiftKey ? -1 : 1) } }} />
    <span className="dim" role="status">{query && (places.length ? `${at + 1} of ${places.length}` : 'Not found')}</span>
    <button className="icon" aria-label="The one before" onClick={() => step(-1)}><ChevronUp /></button><button className="icon" aria-label="The next one" onClick={() => step(1)}><ChevronDown /></button><button className="icon" aria-label="Close the search" onClick={close}><X /></button></div>
}

function Turn({ turn, live, reload, change, go, workspace, say, last, woven, sessionId }: { turn: Task; live: Live | null; reload: () => void; change?: (text?: string) => void; go?: () => void; workspace?: string; say?: (text: string) => void; last?: boolean; woven?: boolean; sessionId?: string }) {
  const s = useShared()
  const loomi = useLoomi()
  const [edit, setEdit] = useState<string | null>(null)
  const [more, setMore] = useState(false)
  const status = live?.done?.status ?? turn.status
  const running = RUNNING.includes(status)
  const answer = live ? live.text : turn.answer ?? ''
  const details = live?.done ? live.details : live ? live.details : turn.details ?? {}
  const usage = live?.usage ?? turn.usage
  const model = live?.model || turn.model
  const reason = live?.done?.reason ?? turn.reason
  const approvals = live ? live.approvals : turn.approvals ?? []
  const outcome = details.outcome
  const plan = live?.plan ?? details.plan
  const hasSteps = live ? live.steps.length : details.tools?.length
  const made = live ? live.images : details.images ?? []
  const making = running && live ? live.steps.filter(x => PICTURE_TOOLS.includes(x.tool) && !x.status && !x.helper) : []
  const wrote = !live && s.can('undo') && details.tools?.some(t => ['write_file', 'edit_file'].includes(t.tool) && t.status === 'executed')
  return (
    <div className="turn">
      {edit === null
        ? <div className="ask">{turn.images.map((p, i) => <Attached key={i} picture={p} />)}{turn.request}</div>
        : <form className="form" onSubmit={e => { e.preventDefault(); if (edit.trim()) { change?.(edit); setEdit(null) } }}>
            <textarea className="search" rows={4} autoFocus aria-label="Edit the message" value={edit} onChange={e => setEdit(e.target.value)} />
            <div className="row"><button className="btn primary">Send again</button><button type="button" className="btn" onClick={() => setEdit(null)}>Cancel</button><small className="dim">What followed this message is replaced.</small></div>
          </form>}
      {live && live.thinking && running && !answer && <div className="thinking">{live.thinking.slice(-3000)}</div>}
      {!!plan?.length && <Plan steps={plan} running={running} />}
      {!!hasSteps && <Steps turn={turn} live={live} running={running} />}
      {live?.notes.map((n, i) => <p className="note" key={i}>{n}</p>)}
      {making.map(x => <Making key={x.id} step={x} task={turn.id} skew={live?.skew} />)}
      {made.length > 0 && <Pictures made={made} workspace={workspace} say={running ? undefined : say} />}
      {answer && <Text text={answer} />}
      {turn.actions?.map(a => <Done key={a.id} action={a} />)}
      {!live && !!turn.helpers?.length && <Helpers helpers={turn.helpers} />}
      {wrote && <Changed task={turn.id} />}
      {approvals.map(a => <Ask key={a.id} approval={a} answered={running ? undefined : reload} />)}
      {!running && details.approval_card && s.can('inbox') && <InboxCard keys={details.approval_card.keys} session={sessionId} />}
      {running && (live ? <Status task={turn.id} live={live} model={model ?? ''} waiting={!!approvals.length} /> : <p className="row dim" role="status"><i className="busy" />{status === 'queued' ? 'Waiting for its turn' : 'Working'}{model && ` · ${modelTitle(model)}`}</p>)}
      {!running && last && loomi.loom && ENDED[status] && status !== 'cancelled' && <p className="loomi-line error" role="status">{loomi.figure && <Loomi visual="error" place="chat" />}{SPEC.states.error.message}</p>}
      {!running && ENDED[status] && <p className={status === 'failed' ? 'error' : 'note'}>{ENDED[status]}{reason && reason !== 'Stopped by you' ? `: ${reason}` : ''}</p>}
      {!running && outcome && <p className="dim" title={outcome.verification === 'tests_passed' ? 'Project tests check the change. They may cover only part of the request.' : undefined}>
        {outcome.answer === 'answered' ? 'Model answered' : outcome.answer === 'partial' ? 'Partial model answer' : 'No model answer'}
        {' · '}
        {outcome.verification === 'tests_passed' ? 'Project tests passed' : outcome.verification === 'tests_failed' ? 'Project tests failed' : 'Task unverified'}
      </p>}
      {!running && <div className="acts">
        {answer && <CopyButton text={answer} label="Copy the answer" />}
        {go && ENDED[status] && <button className="btn" onClick={go}><Play />Continue</button>}
        {change && <button className="icon" title="Answer again" aria-label="Answer again" onClick={() => change()}><RotateCcw /></button>}
        {change && <button className="icon" title="Edit the message" aria-label="Edit the message" onClick={() => setEdit(turn.request)}><Pencil /></button>}
        <button className="icon" title="How this was answered" aria-label="How this was answered" aria-expanded={more} onClick={() => setMore(!more)}><Info /></button>
        {woven && (loomi.figure || loomi.loom) && <Woven />}
        {model && <span className="meta" title="Model and speed of this answer"><b>{modelTitle(model)}</b>{usage && <span>· {short(usage.output_tokens)} tokens</span>}{usage?.tokens_per_second ? <span>· {usage.tokens_per_second.toFixed(0)} tokens/s</span> : null}</span>}
      </div>}
      {more && <div className="panel"><div className="facts">
        <div><span className="k">Core</span><span title={details.core?.sha256}>{details.core ? `${details.core.version} · ${details.core.sha256.slice(0, 12)}` : 'Not recorded'}</span></div>
        {details.routing && <div><span className="k">Model</span><span>{details.routing.model} ({details.routing.reason})</span></div>}
        {details.where && <div><span className="k">Runs on</span><span>Model: {details.where.model}. Tools: {details.where.tools}.</span></div>}
        {usage && <div><span className="k">Tokens</span><span>{short(usage.input_tokens)} in, {short(usage.output_tokens)} out{usage.first_token_ms ? `, first word after ${(usage.first_token_ms / 1000).toFixed(1)} s` : ''}</span></div>}
        {!!details.skills?.length && <div><span className="k">Skills</span><span>{details.skills.join(', ')}</span></div>}
        {!!details.memory?.length && <div><span className="k">Memory</span><span>{details.memory.length} fact{details.memory.length === 1 ? '' : 's'} used</span></div>}
        {details.checks?.tests && <div><span className="k">Tests</span><span>{tested(details.checks.tests)}</span></div>}
      </div></div>}
    </div>
  )
}

function Plan({ steps, running }: { steps: PlanStep[]; running: boolean }) {
  const done = steps.filter(x => x.status === 'done').length
  return <section className="plan" aria-label="Plan"><header><ListChecks />Plan<span className="dim">{done} of {steps.length} done</span></header>
    {steps.map((x, i) => <div key={i} className={x.status}>{x.status === 'done' ? <Check /> : x.status === 'active' ? running ? <i className="busy" /> : <CircleDot /> : <Circle />}<span>{x.text}</span></div>)}</section>
}

/** What each helper was asked and what it found. */
function Helpers({ helpers }: { helpers: NonNullable<Task['helpers']> }) {
  const [open, setOpen] = useState('')
  return <div className="steps"><div className="row stephead"><Users />{helpers.length} helper{helpers.length === 1 ? '' : 's'}</div>{helpers.map(h => <div className="step" key={h.id}>
    <button aria-expanded={open === h.id} onClick={() => setOpen(open === h.id ? '' : h.id)}>{h.status === 'completed' ? <Check color="var(--green)" /> : <X color="var(--red)" />}<span className="cut grow">{h.request}</span></button>
    {open === h.id && <div><p className="soft">{h.request}</p><Text text={h.answer || 'No answer.'} /></div>}</div>)}</div>
}

/** The files the turn changed, with the way back. */
function Changed({ task }: { task: string }) {
  const s = useShared()
  const { data, reload } = useData<{ changes: Change[] }>(`/tasks/${task}/changes`)
  const [open, setOpen] = useState('')
  const files = data?.changes ?? []
  if (!files.length) return null
  const here = files.filter(f => f.state === 'here')
  const undo = (paths: string[]) => { if (confirm(`Put ${paths.length === 1 ? paths[0] : `${paths.length} files`} back as before this answer?`)) active.post(`/tasks/${task}/undo`, { paths }).then(() => { reload(); changed('/workspaces') }, s.fail) }
  return <div className="steps changed" role="group" aria-label="Changed files"><div className="row stephead"><FileDiff /><span className="grow">{files.length} file{files.length === 1 ? '' : 's'} changed <Counts added={files.reduce((n, f) => n + f.added, 0)} removed={files.reduce((n, f) => n + f.removed, 0)} /></span>
    {here.length > 1 && <button className="btn" onClick={() => undo(here.map(f => f.path))}><Undo2 />Undo all</button>}</div>
    {files.map(f => <div className="step" key={f.path}><div className="row"><button className="row grow" aria-expanded={open === f.path} onClick={() => setOpen(open === f.path ? '' : f.path)}>{open === f.path ? <ChevronDown /> : <ChevronRight />}<span className="cut mono">{f.path}</span>{f.created && <span className="badge">new</span>}<Counts added={f.added} removed={f.removed} />{f.state !== 'here' && <span className="dim">{f.state === 'undone' ? 'put back' : 'changed since'}</span>}</button>
      {s.can('files') && !(f.created && f.state === 'undone') && <button className="btn" onClick={() => s.openBench('files', f.path)}>Open</button>}{f.state === 'here' && <button className="btn" aria-label={`Undo ${f.path}`} onClick={() => undo([f.path])}><Undo2 />Undo</button>}</div>
      {open === f.path && <div><Diff text={f.diff} /></div>}</div>)}
  </div>
}

const PICTURE_TOOLS = ['generate_image', 'edit_image']
const clockTime = (ms: number) => { const s = Math.max(0, Math.floor(ms / 1000)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` }
const bytes = (n: number) => n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} kB`

/** A picture that is being made: what was asked, how long it has taken, and the way to stop it. It can take minutes. */
function Making({ step, task, skew }: { step: Step; task: string; skew?: number | null }) {
  const s = useShared()
  const [, tick] = useState(0)
  useEffect(() => { const timer = setInterval(() => tick(n => n + 1), 1000); return () => clearInterval(timer) }, [])
  const a = step.arguments ?? {}
  const what = step.tool === 'edit_image' ? 'Changing the picture' : `Making ${a.n > 1 ? `${a.n} pictures` : 'a picture'}`
  return <div className="picture-card making" role="status" aria-label={what}>
    <div className="preview"><i className="busy" /></div>
    <div className="about"><b>{what}</b><span className="dim">{step.at ? clockTime(clock(skew) - step.at) : ''} · this can take minutes</span>
      <p className="soft cut-lines">{String(a.prompt ?? a.instruction ?? '')}</p>
      <div className="acts"><button className="btn" onClick={() => active.post(`/tasks/${task}/cancel`).catch(s.fail)}><Square />Stop</button></div></div>
  </div>
}

/** The pictures a turn made, each with its preview and the ways on: open it, save it, change it or make it again. */
function Pictures({ made, workspace, say }: { made: Made[]; workspace?: string; say?: (text: string) => void }) {
  return <>{made.map((m, i) => <div className="pictures" role="group" aria-label={m.op === 'edit' ? 'Changed pictures' : 'Made pictures'} key={i}>
    {m.images.map(p => <PictureCard key={p.path} picture={p} made={m} workspace={workspace} say={say} />)}</div>)}</>
}

function PictureCard({ picture, made, workspace, say }: { picture: Made['images'][number]; made: Made; workspace?: string; say?: (text: string) => void }) {
  const s = useShared()
  const { data, error } = useData<OpenFile>(workspace ? `/workspaces/${workspace}/file?path=${encodeURIComponent(picture.path)}` : null)
  const url = data?.data && data.media_type ? `data:${data.media_type};base64,${data.data}` : null
  const name = picture.path.split('/').pop()!
  const again = made.op === 'edit' ? `Change ${made.source && !made.source.startsWith('attached') ? made.source : 'the picture'} again in the same way: ${made.prompt}`
    : `Make the picture again with the same prompt: ${made.prompt}`
  return <figure className="picture-card">
    <div className="preview">{url ? <img src={url} alt={made.prompt} /> : error ? <span className="dim"><ImageIcon />Not found: it may have been moved or put back</span> : <i className="busy" />}</div>
    <figcaption className="about"><span className="mono cut" title={picture.path}>{picture.path}</span>
      <span className="dim">{[bytes(picture.bytes), picture.width && `${picture.width}×${picture.height}`, `${Math.round(made.seconds)} s`].filter(Boolean).join(' · ')}</span>
      <div className="acts">
        {s.can('files') && workspace && <button className="btn" onClick={() => s.openBench('files', picture.path)}><FolderOpen />Open</button>}
        {url && <a className="btn" href={url} download={name}><Download />Save</a>}
        {say && <button className="btn" onClick={() => s.setDraft(`Edit ${picture.path}: `)}><Pencil />Edit this</button>}
        {say && <button className="btn" onClick={() => say(again)}><RotateCcw />Regenerate</button>}
      </div></figcaption>
  </figure>
}

/** A picture in a message. A remote harness gives its id, and the picture is fetched when it is shown. */
function Attached({ picture }: { picture: Picture }) {
  const { data } = useData<Picture>(picture.data || !picture.id ? null : `/images/${picture.id}`)
  const shown = picture.data ? picture : data
  return shown?.data ? <img src={`data:${shown.media_type};base64,${shown.data}`} alt={picture.name ?? 'Attached picture'} /> : <span className="badge">{picture.name ?? 'Picture'}</span>
}

const OUTCOME: Record<string, string> = { approved: 'allowed, starting', executing: 'running', executed: 'done', failed: 'failed', rejected: 'not allowed', expired: 'not answered in time' }

function Done({ action }: { action: Action }) {
  return <div className="steps"><div className="step">
    <div className="row">{['approved', 'executing'].includes(action.status) ? <i className="busy" /> : action.status === 'executed' ? <Check color="var(--green)" /> : <X color="var(--red)" />}
      <span>{action.tool.replaceAll('_', ' ')}</span><span className="dim">{OUTCOME[action.status] ?? action.status}</span></div>
    {action.result && <pre className="out">{action.result}</pre>}
  </div></div>
}

/** Keep the same disclosure and rows when the session refresh replaces the live turn. */
function Steps({ turn, live, running }: { turn: Task; live: Live | null; running: boolean }) {
  const [shown, setShown] = useState<boolean | null>(null)
  // A session refresh can replace the live rows before the final event arrives. Preserve only the reader's choices.
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set())
  const toggle = (key: string) => {
    setShown(true)
    setExpanded(previous => {
      const next = new Set(previous)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }
  const visible = shown ?? running
  const [saved, setSaved] = useState<Step[]>()
  const history = useTask(!live && visible && !saved ? turn : null, () => {})
  const source = live ?? history
  // Only keep completed steps the reader opened. Older turns are fetched on first use.
  useEffect(() => {
    if (visible && source.done) setSaved(source.steps)
  }, [visible, source.done, source.steps])
  const tools = turn.details?.tools?.filter(t => t.tool !== 'update_plan') ?? []
  const recorded = saved ?? (source.done ? source.steps : undefined)
  // A harness may drop the details of old steps; their names are kept with the task.
  const steps = recorded?.length === 0
    ? tools.map((t, i) => ({ id: String(i), tool: t.tool, status: t.status, arguments: {} }))
    : (saved ?? source.steps).filter(x => x.tool !== 'update_plan')
  const count = live ? steps.length : tools.length
  if (!count) return null
  return (
    <div className="steps">
      <button aria-expanded={visible} onClick={() => setShown(!visible)}>{visible ? <ChevronDown /> : <ChevronRight />}{count} step{count === 1 ? '' : 's'}</button>
      {visible && steps.map((step, i) => {
        const key = `${i}:${step.id}`
        return <StepRow key={key} step={step} running={running} open={expanded.has(key)} toggle={() => toggle(key)} />
      })}
    </div>
  )
}

const about = (a: any) => String(a?.command ?? a?.path ?? a?.query ?? a?.url ?? a?.name ?? a?.key ?? a?.pattern ?? '')

function StepRow({ step, running, open, toggle }: { step: Step; running: boolean; open: boolean; toggle: () => void }) {
  const body = step.output ?? step.live
  const text = typeof body === 'string' ? body : body === undefined ? '' : JSON.stringify(body, null, 2)
  const show = open || (!step.status && running && !!step.live)
  return (
    <div className="step">
      <button aria-expanded={show} onClick={toggle}>
        {step.status ? step.status === 'executed' ? <Check color="var(--green)" /> : <X color="var(--red)" /> : running ? <i className="busy" /> : <Wrench />}
        <span>{step.helper && <span className="dim">{step.helper} · </span>}{step.tool.replaceAll('_', ' ')}</span><span className="cut mono dim grow">{about(step.arguments)}</span>
        {step.ms !== undefined && <span className="dim">{step.ms < 1000 ? `${Math.round(step.ms)} ms` : `${(step.ms / 1000).toFixed(1)} s`}</span>}
      </button>
      {show && <div>{open && <pre className="out">{JSON.stringify(step.arguments, null, 2)}</pre>}{text && <pre className="out">{text}</pre>}</div>}
    </div>
  )
}

export function Ask({ approval, answered }: { approval: Approval; answered?: () => void }) {
  const s = useShared()
  const [note, setNote] = useState('')
  const [sent, setSent] = useState(false)
  const answer = (decision: string) => { setSent(true); active.post(`/approvals/${approval.id}`, { decision, note }).then(() => answered?.()).catch(e => { setSent(false); s.fail(e) }) }
  const command = approval.arguments.command
  return (
    <section className="approval" aria-label="Approval">
      <div className="row"><ShieldQuestion color="var(--amber)" /><b>{approval.tool.replaceAll('_', ' ')}</b><span className="dim">on {approval.where}{approval.source !== 'xnloom' && approval.source !== 'builtin' ? ` · ${approval.source}` : ''}</span></div>
      <p>{approval.reason}</p>
      {approval.preview?.diff ? <Diff text={approval.preview.diff} /> : <pre className="out">{typeof command === 'string' ? command : JSON.stringify(approval.arguments, null, 2)}</pre>}
      <input className="search" placeholder="What to do instead (sent with “No”)" aria-label="What to do instead" value={note} onChange={e => setNote(e.target.value)} />
      <footer>
        <button className="btn primary" disabled={sent} onClick={() => answer('allow')}>Yes, once</button>
        {approval.rule && <button className="btn" disabled={sent} onClick={() => answer('always')}>Always in this folder: <code>{approval.rule}</code></button>}
        <button className="btn danger" disabled={sent} onClick={() => answer('deny')}>No</button>
      </footer>
    </section>
  )
}

const seconds = (ms: number) => ms < 60_000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.floor(ms / 60_000)}m ${Math.floor(ms / 1000) % 60}s`

/** What the harness does right now, how long it has done it, and, opened, every step so far with its time. */
// Which tasks' cards are open. Kept outside the card, so that it stays open when the card is drawn anew while the task runs.
const opened = new Set<string>()

/** Loomi says for a moment that the answer is complete. It is laid over the end of the row, so nothing moves when it goes. */
function Woven() {
  const loomi = useLoomi()
  const [on, setOn] = useState(true)
  useEffect(() => { const timer = setTimeout(() => setOn(false), SPEC.completed_ms); return () => clearTimeout(timer) }, [])
  return on ? <span className="loomi-moment" data-motion={loomi.motion ? 'on' : 'off'}>{loomi.figure && <Loomi visual="completed" place="chat" />}{loomi.loom && SPEC.states.completed.message}</span> : null
}

function Status({ task, live, model, waiting }: { task: string; live: Live; model: string; waiting: boolean }) {
  const loomi = useLoomi()
  const [open, setShown] = useState(() => opened.has(task))
  const setOpen = (on: boolean) => { if (on) opened.add(task); else opened.delete(task); setShown(on) }
  const [, tick] = useState(0)
  useEffect(() => { const t = setInterval(() => tick(n => n + 1), 200); return () => clearInterval(t) }, [])
  const now = clock(live.skew)
  const phases = live.phases
  const current = phases.findLast(p => p.end === undefined && !p.tool) ?? phases.findLast(p => p.end === undefined)
  const text = waiting ? 'Waiting for your answer' : current?.text || live.now || (phases.length ? 'Working' : 'Starting')
  const since = current?.at ?? phases.at(-1)?.end ?? live.began
  const c = live.call
  const pace = c && c.first !== null && c.last - c.first > 250 ? Math.round((c.pieces - c.base) / ((c.last - c.first) / 1000)) : null
  const skills = live.details.skills?.length ?? 0, tools = live.steps.length
  const who = [live.agent, model && modelTitle(model), pace && `${pace} tok/s`, skills && `${skills} skill${skills === 1 ? '' : 's'}`, tools && `${tools} tool${tools === 1 ? '' : 's'}`].filter(Boolean).join(' · ')
  // Loomi's line over the technical one: the same events, said the loom's way (loomi/machine.ts).
  const loom = view(SPEC, live.loom, now / 1000)
  const shown = waiting ? { visual: SPEC.states.waiting.visual, message: SPEC.states.waiting.message } : loom
  return (
    <div className={`status-card${loomi.loom ? ' loom' : ''}`} role="status" aria-live="polite" data-loomi={loom.state}
      style={{ '--lead': loomi.thinking ? `calc(${SIZES.chat[loomi.settings.size]}px * var(--zoom))` : '8px' } as CSSProperties}>
      <button className="status-head" aria-expanded={open} aria-label={open ? 'Hide the steps' : 'Show the steps'} onClick={() => setOpen(!open)}>
        {loomi.thinking ? <Loomi visual={shown.visual} place="chat" /> : <i className="pulse" aria-hidden />}
        <span className="status-text">{loomi.loom ? <span className="loom-text">{shown.message}</span> : text}</span>
        {since > 0 && <span className="status-time">{seconds(Math.max(0, now - since))}</span>}
        <ChevronDown className={open ? 'turned' : ''} aria-hidden />
      </button>
      {loomi.loom && loomi.technical && <div className="status-tech">{text}</div>}
      {who && <div className="status-who dim">{who}</div>}
      {open && <ol className="status-steps">
        {phases.map((p, i) => <li key={i} className={p.failed ? 'failed' : p.end === undefined ? 'now' : ''}>
          <span>{p.end === undefined ? <i className="busy" /> : p.failed ? <X aria-label="failed" /> : <Check aria-hidden />}</span>
          <span className="status-step" title={p.detail}>{p.text}{p.detail && <small className="dim"> {p.detail}</small>}</span>
          <span className="status-time">{seconds((p.end ?? now) - p.at)}</span>
        </li>)}
        {live.began > 0 && <li className="total"><span /><span className="dim">In all</span><span className="status-time">{seconds(now - live.began)}</span></li>}
      </ol>}
    </div>
  )
}

/** The project's tests as they were run before the answer, in one sentence. */
export function tested(t: TestCheck): string {
  const command = t.command ? `\u201c${t.command}\u201d` : ''
  switch (t.status) {
    case 'passed': return `Pass${t.fixed ? ' after one fix' : ''}: ${command}${t.by === 'assistant' ? ', run by the assistant after its last change' : t.seconds !== undefined ? `, ${t.seconds} s` : ''}.`
    case 'failed': return `Fail: ${command} ended with ${t.exit_code}.`
    case 'not_run': return `Not run: ${t.reason ?? ''}`
    case 'unfinished': return `Did not finish: ${t.reason ?? ''}`
    case 'none': return 'No tests were found in this project.'
    default: return t.status
  }
}
