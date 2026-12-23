// The conversation area as tabs, each split into panes: chats (each its own session and model), terminals, files, changes,
// the sessions and the queue. Every pane talks to the harness on its own, so a chat beside the one you type in keeps streaming.
// Closing a tab or a pane only takes it off the screen: the work goes on in the harness, and the session is there to open again.
import { Activity, Columns2, CopyPlus, Ellipsis, ExternalLink, FileDiff, FolderOpen, GripVertical, History, LayoutTemplate, ListTree, Maximize2, MessageSquare, Minimize2, Pin, Plus, Save, SquareTerminal, X } from 'lucide-react'
import { Fragment, Suspense, createContext, lazy, type PointerEvent as Press, type ReactNode, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, type Queue, type SavedLayout, type Workspace, WORKING, active, changed, useData } from './api'
import Chat from './Chat'
import Home from './Home'
import { type Desk, type Node, type Pane, type PaneKind, type Tab, changeTab, chat, closePane, closeTab, isSplit, move, newId, newTab, panes, read, reopen, reorder, replace, resize, sessionsOf, split, swap } from './layout'
import { Menu, Status } from './parts'
import { Loomi, SPEC, fromSession, useLoomi } from './loomi'
import Sessions from './pages/Sessions'
import { Shared, type State, modelTitle, useShared } from './state'
import { Changes, Files } from './Workbench'

const Screen = lazy(() => import('./Shell').then(m => ({ default: m.Screen })))
const KINDS: Record<PaneKind, [string, typeof Plus]> = { chat: ['Chat', MessageSquare], terminal: ['Terminal', SquareTerminal], sessions: ['Sessions', ListTree],
  queue: ['Queue', Activity], files: ['Files', FolderOpen], changes: ['Changes', FileDiff] }
const DRAG = 'application/x-xnloom-pane'

export type Change = (change: (desk: Desk) => Desk) => void
const Now = createContext<Desk>(null!)

/** The tab bar and the panes of the tab in front. Only that tab's panes are drawn: the others are shown again from the harness. */
export default function DeskView({ desk, change }: { desk: Desk; change: Change }) {
  const tab = desk.tabs.find(t => t.id === desk.active) ?? desk.tabs[0]
  const shown = tab.zoom ? panes(tab.root).find(p => p.id === tab.zoom) : null
  const many = panes(tab.root).length > 1
  return (
    <Now.Provider value={desk}><div className="desk">
      <TabBar desk={desk} change={change} />
      <div className="desktree" key={tab.id}>{shown ? <Tile pane={shown} tab={tab} change={change} many={many} /> : <Branch node={tab.root} tab={tab} change={change} many={many} />}</div>
    </div></Now.Provider>
  )
}

function Branch({ node, tab, change, many }: { node: Node; tab: Tab; change: Change; many: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  if (!isSplit(node)) return <Tile pane={node} tab={tab} change={change} many={many} />
  // The divider between two parts moves the share of both; the others keep theirs.
  const press = (at: number) => (e: Press<HTMLDivElement>) => {
    e.preventDefault()
    const grip = e.currentTarget, whole = box.current!.getBoundingClientRect()
    const across = node.split === 'row' ? whole.width : whole.height
    const from = node.split === 'row' ? e.clientX : e.clientY
    const sizes = [...node.sizes]
    grip.setPointerCapture(e.pointerId)
    document.body.classList.add('resizing')
    let now = sizes
    const moved = (m: PointerEvent) => {
      const by = ((node.split === 'row' ? m.clientX : m.clientY) - from) / across
      const pair = sizes[at] + sizes[at + 1]
      const left = Math.min(pair - 0.05, Math.max(0.05, sizes[at] + by))
      now = sizes.map((s, i) => i === at ? left : i === at + 1 ? pair - left : s)
      Array.from(box.current!.children).filter(c => c.classList.contains('cell')).forEach((c, i) => { (c as HTMLElement).style.flexGrow = String(now[i]) })
    }
    const up = () => {
      grip.removeEventListener('pointermove', moved)
      grip.removeEventListener('pointerup', up)
      document.body.classList.remove('resizing')
      change(d => ({ ...d, tabs: d.tabs.map(t => t.id === tab.id ? { ...t, root: resize(t.root, node.id, now) } : t) }))
    }
    grip.addEventListener('pointermove', moved)
    grip.addEventListener('pointerup', up)
  }
  const keys = (at: number) => (e: React.KeyboardEvent) => {
    const step = { ArrowRight: 0.05, ArrowDown: 0.05, ArrowLeft: -0.05, ArrowUp: -0.05 }[e.key]
    if (!step) return
    e.preventDefault()
    const sizes = node.sizes.map((s, i) => i === at ? s + step : i === at + 1 ? s - step : s)
    if (sizes.every(s => s >= 0.05)) change(d => ({ ...d, tabs: d.tabs.map(t => t.id === tab.id ? { ...t, root: resize(t.root, node.id, sizes) } : t) }))
  }
  return (
    <div className={`split split-${node.split}`} ref={box}>
      {node.children.map((child, i) => <Fragment key={child.id}>
        {i > 0 && <div className="divider" role="separator" aria-orientation={node.split === 'row' ? 'vertical' : 'horizontal'} tabIndex={0}
          aria-label="Move the divider" title="Drag to share the room differently" onPointerDown={press(i - 1)} onKeyDown={keys(i - 1)} />}
        <div className="cell" style={{ flexGrow: node.sizes[i] }}><Branch node={child} tab={tab} change={change} many={many} /></div></Fragment>)}
    </div>
  )
}

/** One pane: its own session, model and folder, as the window's shared state for everything inside it. */
function Tile({ pane, tab, change, many }: { pane: Pane; tab: Tab; change: Change; many: boolean }) {
  const s = useShared()
  const desk = useContext(Now)
  const focused = tab.focus === pane.id
  const set = (values: Partial<Pane>) => change(d => ({ ...d, tabs: d.tabs.map(t => ({ ...t, root: replace(t.root, pane.id, p => ({ ...p, ...values })) })) }))
  const row = pane.session ? s.sessions.find(x => x.id === pane.session) : undefined
  const folder = s.workspaces.find(w => w.id === (pane.kind === 'chat' ? (pane.session ? row?.workspace_id : s.workspace?.id) : pane.workspace ?? s.folder?.id)) ?? null
  const scope = useMemo<State>(() => pane.kind !== 'chat' ? { ...s, folder } : {
    ...s, folder, session: pane.session ?? null,
    // A session shown in another pane is brought forward there; any other opens here.
    open: id => { const at = id ? sessionTab(desk, id) : null; if (at && at.pane !== pane.id) s.open(id); else { set({ session: id }); s.go('home') } },
  }, [s, folder, pane.kind, pane.session, desk]) // eslint-disable-line react-hooks/exhaustive-deps
  useAttached(pane.kind === 'chat' ? pane.session ?? null : null)
  const [over, setOver] = useState(false)
  const [Icon] = [KINDS[pane.kind][1]]
  const title = pane.kind === 'chat' ? row?.title ?? (pane.session ? 'Session' : 'New session') : pane.kind === 'terminal' ? `Terminal${folder ? ` · ${folder.name}` : ''}` : KINDS[pane.kind][0]
  const head = many || pane.kind !== 'chat'
  return (
    <div className={`tile${focused && many ? ' focused' : ''}${over ? ' over' : ''}`} data-kind={pane.kind} {...(head ? { role: 'group', 'aria-label': `${KINDS[pane.kind][0]} pane: ${title}` } : {})}
      onMouseDownCapture={() => { if (!focused) change(d => ({ ...d, tabs: d.tabs.map(t => t.id === tab.id ? { ...t, focus: pane.id } : t) })) }}
      onDragOver={e => { if (e.dataTransfer.types.includes(DRAG)) { e.preventDefault(); setOver(true) } }} onDragLeave={() => setOver(false)}
      onDrop={e => { setOver(false); const from = e.dataTransfer.getData(DRAG); if (from && from !== pane.id) { e.preventDefault(); change(d => swap(d, from, pane.id)) } }}>
      {head && <header className="tilehead" draggable onDragStart={e => { e.dataTransfer.setData(DRAG, pane.id); e.dataTransfer.effectAllowed = 'move' }}
        title="Drag onto another pane to swap them, or onto a tab to move it there">
        <GripVertical className="grip-icon" /><Icon />{pane.kind === 'chat' && <Status row={row} />}<span className="cut grow">{title}</span>
        {pane.kind === 'chat' && row?.model && <small className="dim cut">{modelTitle(row.model)}</small>}
        <SplitMenu at={pane} tab={tab} change={change} folder={folder} />
        {many && <button className="icon" aria-label={tab.zoom === pane.id ? 'Back to all panes' : 'Maximise this pane'} title={tab.zoom === pane.id ? 'Back to all panes (Ctrl+Alt+Z)' : 'Maximise this pane (Ctrl+Alt+Z)'}
          onClick={() => change(d => changeTab(d, tab.id, t => ({ ...t, zoom: t.zoom === pane.id ? null : pane.id })))}>{tab.zoom === pane.id ? <Minimize2 /> : <Maximize2 />}</button>}
        <button className="icon" aria-label="Close this pane" title={pane.kind === 'chat' ? 'Close this pane; the session goes on in the harness' : 'Close this pane'} onClick={() => change(d => closePane(d, pane.id))}><X /></button>
      </header>}
      <Shared.Provider value={scope}>
        <div className="scroll tilebody">{body(pane, folder, set)}</div>
      </Shared.Provider>
    </div>
  )
}

function body(pane: Pane, folder: Workspace | null, set: (values: Partial<Pane>) => void): ReactNode {
  switch (pane.kind) {
    case 'chat': return pane.session ? <Chat key={pane.session} /> : <Home />
    case 'terminal': return <TerminalPane pane={pane} folder={folder} set={set} />
    case 'sessions': return <Sessions />
    case 'queue': return <QueueView />
    case 'files': return folder ? <div className="pane"><Files key={folder.id} folder={folder} unsaved={() => {}} /></div> : <NoFolder />
    case 'changes': return folder ? <div className="pane"><Changes key={folder.id} folder={folder} /></div> : <NoFolder />
  }
}

const NoFolder = () => <div className="empty-pane soft">Open a folder in the session beside it first.</div>

/** Which tab and pane show a session, if one does. */
export function sessionTab(desk: Desk, id: string): { tab: string; pane: string } | null {
  for (const tab of desk.tabs) {
    const found = panes(tab.root).find(p => p.kind === 'chat' && p.session === id)
    if (found) return { tab: tab.id, pane: found.id }
  }
  return null
}

/** Open a session: where it is shown already, else in the chat in front (as a single view always did); a new one in a new tab
 * when the chat in front holds a session. */
export function openSession(desk: Desk, id: string | null): Desk {
  if (id) {
    const at = sessionTab(desk, id)
    if (at) return { ...desk, active: at.tab, tabs: desk.tabs.map(t => t.id === at.tab ? { ...t, focus: at.pane, zoom: t.zoom && t.zoom !== at.pane ? null : t.zoom } : t) }
  }
  const tab = desk.tabs.find(t => t.id === desk.active)!
  const focus = panes(tab.root).find(p => p.id === tab.focus)!
  const target = focus.kind === 'chat' ? focus : panes(tab.root).find(p => p.kind === 'chat')
  if (target && (id || !target.session)) return { ...desk, tabs: desk.tabs.map(t => t.id === tab.id ? { ...t, focus: target.id, root: replace(t.root, target.id, p => ({ ...p, session: id })) } : t) }
  const made = newTab(chat(id))
  return { ...desk, tabs: [...desk.tabs, made], active: made.id }
}

export function showSession(desk: Desk, id: string, beside = false): Desk {
  if (sessionTab(desk, id)) return openSession(desk, id)
  if (!beside) { const made = newTab(chat(id)); return { ...desk, tabs: [...desk.tabs, made], active: made.id } }
  const pane = chat(id)
  return changeTab(desk, desk.active, t => ({ ...t, root: split(t.root, t.focus, 'row', pane), focus: pane.id, zoom: null }))
}

/** The id this window gives itself when it attaches to sessions, for as long as the window is open. */
const me = (() => { const kept = sessionStorage.getItem('client-id'); if (kept) return kept; const made = `desktop-${newId('w')}`; sessionStorage.setItem('client-id', made); return made })()

/** While a session is shown, this window counts among its clients; it says so again every 30 s and leaves when it closes. */
function useAttached(session: string | null) {
  const s = useShared()
  const can = s.can('attach')
  useEffect(() => {
    if (!session || !can) return
    const attach = () => active.post(`/sessions/${session}/attach`, { client_id: me, kind: window.__TAURI__ ? 'desktop' : 'web' }).catch(() => {})
    attach()
    const timer = setInterval(attach, 30_000)
    return () => { clearInterval(timer); active.post(`/sessions/${session}/detach`, { client_id: me }).catch(() => {}) }
  }, [session, can])
}

function SplitMenu({ at, tab, change, folder }: { at: Pane; tab: Tab; change: Change; folder: Workspace | null }) {
  const s = useShared()
  const add = (way: 'row' | 'column', kind: PaneKind) => {
    const pane: Pane = { id: newId('pane'), kind, ...(kind === 'chat' ? { session: null } : {}), ...(kind !== 'chat' && folder ? { workspace: folder.id } : {}) }
    change(d => changeTab(d, tab.id, t => ({ ...t, root: split(t.root, at.id, way, pane), focus: pane.id, zoom: null })))
  }
  const kinds = (Object.keys(KINDS) as PaneKind[]).filter(k => k !== 'terminal' || s.shell).filter(k => !['files', 'changes'].includes(k) || s.can(k === 'files' ? 'files' : 'git'))
  return <Menu className="menu down right" trigger={toggle => <button className="icon" aria-label="Split this pane" title="Split this pane" onClick={toggle}><Columns2 /></button>}>
    <small className="menu-title">Beside it</small>
    {kinds.map(k => <button key={`r${k}`} onClick={() => add('row', k)}>{KINDS[k][0]}</button>)}
    <small className="menu-title">Below it</small>
    {kinds.map(k => <button key={`c${k}`} onClick={() => add('column', k)}>{KINDS[k][0]}</button>)}
  </Menu>
}

/** Your own shell on the harness's computer, in a pane. It lives in the harness: closing the pane keeps it, a restart of the harness ends it. */
function TerminalPane({ pane, folder, set }: { pane: Pane; folder: Workspace | null; set: (values: Partial<Pane>) => void }) {
  const s = useShared()
  const [ended, setEnded] = useState('')
  const [row, setRow] = useState<{ host?: string; folder: string } | null>(null)
  useEffect(() => {
    if (!s.shell) return
    if (pane.terminal) {
      active.get('/terminals').then(({ terminals }: { terminals: { id: string; host?: string; folder: string }[] }) => {
        const found = terminals.find(t => t.id === pane.terminal)
        if (found) setRow(found); else setEnded(`This terminal is gone: ${s.info?.name ?? 'the harness'} was started again or it was closed. A terminal does not outlive the harness.`)
      }, s.fail)
    } else if (folder) {
      active.post(`/workspaces/${folder.id}/terminals`, {}).then((made: { id: string; host?: string; folder: string }) => { setRow(made); set({ terminal: made.id, workspace: folder.id }) },
        e => setEnded(e instanceof ApiError ? e.message : String(e)))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pane.terminal, folder?.id, s.shell])
  if (!s.shell) return <div className="empty-pane soft">This harness offers no terminal.</div>
  if (!folder && !pane.terminal) return <NoFolder />
  if (ended) return <div className="empty-pane"><p className="soft">{ended}</p><button className="btn" onClick={() => { setEnded(''); setRow(null); set({ terminal: undefined }) }}>Open a new terminal</button></div>
  return <div className="shells">
    <div className="row shelltabs"><span className="dim cut grow" title={row?.folder}>{row?.host ?? s.info?.name}{row ? ` · ${row.folder}` : ''}</span></div>
    {pane.terminal && <Suspense fallback={<i className="busy" />}><Screen id={pane.terminal} shown ended={() => setEnded('The shell in this terminal has ended.')} /></Suspense>}
  </div>
}

/** What runs and waits now, and why; the files that running tasks hold. */
function QueueView() {
  const s = useShared()
  const { data, error } = useData<Queue>(s.can('queue') ? '/queue' : null, undefined, 2000)
  if (!s.can('queue')) return <div className="empty-pane soft">This harness does not show its queue.</div>
  if (error) return <p className="error page">{error}</p>
  if (!data) return <i className="busy" />
  const limits = data.limits
  return <div className="queue">
    <p className="dim">At most {limits.running || 'any number of'} task{limits.running === 1 ? '' : 's'} at once, {limits.local_model || 'any number'} per local model. {data.terminals} terminal{data.terminals === 1 ? '' : 's'} open.</p>
    <table className="grid"><thead><tr><th>Session</th><th>State</th><th>Model</th><th>Kind</th><th>Why it waits</th></tr></thead><tbody>
      {data.running.map(r => <tr key={r.task_id}><td><button className="link" onClick={() => s.open(r.session_id)}>{r.title}</button></td><td><i className="busy" /> running</td><td>{modelTitle(r.model)}</td><td>{r.priority}</td><td /></tr>)}
      {data.waiting.map(r => <tr key={r.task_id} className="waits"><td><button className="link" onClick={() => s.open(r.session_id)}>{r.title}</button></td><td>queued #{r.position}</td><td>{modelTitle(r.model)}</td><td>{r.priority}</td><td>{r.reason}</td></tr>)}
      {!data.running.length && !data.waiting.length && <tr><td colSpan={5} className="dim">Nothing runs now.</td></tr>}
    </tbody></table>
    {data.files.length > 0 && <><h4>Files held by running tasks</h4>{data.files.map(f => <div className="row" key={f.path}><span className="mono cut grow">{f.path}</span><span className="dim">{f.title}</span></div>)}</>}
  </div>
}

function TabBar({ desk, change }: { desk: Desk; change: Change }) {
  const s = useShared()
  const [naming, setNaming] = useState('')
  const [over, setOver] = useState('')
  const layouts = useData<{ layouts: SavedLayout[] }>(s.can('layouts') ? '/layouts' : null)
  const loomi = useLoomi()
  const tab = desk.tabs.find(t => t.id === desk.active) ?? desk.tabs[0]
  const front = panes(tab.root).find(p => p.id === tab.focus)
  const title = (t: Tab) => {
    const first = panes(t.root).find(p => p.kind === 'chat' && p.session)
    return t.title || (first ? s.sessions.find(x => x.id === first.session)?.title ?? 'Session' : KINDS[panes(t.root)[0].kind][0] === 'Chat' ? 'New session' : KINDS[panes(t.root)[0].kind][0])
  }
  const save = () => {
    const name = prompt('Name of the layout', s.profile.name === 'Local Harness' ? 'My layout' : s.profile.name)?.trim()
    if (name) active.post('/layouts', { name, client: 'desktop', data: desk, sessions: sessionsOf(desk) }).then(() => changed('/layouts'), s.fail)
  }
  const restore = (layout: SavedLayout) => {
    const found = read(layout.data)
    if (!found) return s.fail(new Error(`${layout.name} was saved by another client (${layout.client || 'unknown'}) and has no tabs to show here`))
    change(() => ({ ...found, closed: [] }))     // only what is shown: no session starts work until you send it a message
  }
  const duplicate = async (t: Tab) => {
    const first = panes(t.root).find(p => p.kind === 'chat' && p.session)
    const row = first && s.sessions.find(x => x.id === first.session)
    if (!row) { change(d => { const made = newTab(); return { ...d, tabs: [...d.tabs, made], active: made.id } }); return }
    const made = await active.post('/sessions', { title: `${row.title} (copy)`, agent: row.agent, ...(row.model ? { model: row.model } : {}), ...(row.workspace_id ? { workspace_id: row.workspace_id } : {}),
      ...(row.settings && Object.keys(row.settings).length && s.can('session_settings') ? { settings: Object.fromEntries(Object.entries(row.settings).filter(([k]) => k !== 'worktree')) } : {}) }).catch(s.fail)
    if (made) { changed('/sessions'); change(d => { const tab = newTab(chat(made.id)); return { ...d, tabs: [...d.tabs, tab], active: tab.id } }) }
  }
  const window_ = (t: Tab) => {
    const first = panes(t.root).find(p => p.kind === 'chat' && p.session)
    if (first) { window.open(`${location.pathname}#open=${first.session}`, '_blank'); change(d => closeTab(d, t.id)) }
  }
  return (
    <div className="tabbar" role="tablist" aria-label="Open sessions">
      {desk.tabs.map((t, i) => {
        const chats = panes(t.root).filter(p => p.kind === 'chat' && p.session).map(p => s.sessions.find(x => x.id === p.session))
        const row = chats[0]
        const busy = chats.some(r => r && WORKING.includes(r.status ?? ''))
        const on = t.id === desk.active
        // A session that works behind another tab: Loomi says what it does, from what the harness reports for it.
        const loom = busy && !on && loomi.tabs ? fromSession(SPEC, chats.find(r => r && WORKING.includes(r.status ?? ''))?.status) : null
        return <div key={t.id} className={`tab${on ? ' on' : ''}${busy && !on ? ' working' : ''}${over === t.id ? ' over' : ''}`} draggable={naming !== t.id}
          onDragStart={e => e.dataTransfer.setData('application/x-xnloom-tab', t.id)}
          onDragOver={e => { if (e.dataTransfer.types.includes('application/x-xnloom-tab') || e.dataTransfer.types.includes(DRAG)) { e.preventDefault(); setOver(t.id) } }}
          onDragLeave={() => setOver('')}
          onDrop={e => { setOver(''); const tab = e.dataTransfer.getData('application/x-xnloom-tab'), pane = e.dataTransfer.getData(DRAG); if (tab) change(d => reorder(d, tab, t.id)); else if (pane) change(d => move(d, pane, t.id)) }}>
          {naming === t.id
            ? <input autoFocus className="tabname" aria-label="Name of the tab" defaultValue={title(t)} onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') setNaming('') }}
              onBlur={e => { const name = e.target.value.trim(); change(d => changeTab(d, t.id, x => ({ ...x, title: name && name !== title({ ...x, title: '' }) ? name : undefined }))); setNaming('') }} />
            : <button role="tab" aria-selected={on} title={`${title(t)}${row?.model ? ` · ${modelTitle(row.model)}` : ''}${busy ? ` · ${loom && loomi.loom ? loom.message : 'working'}` : ''} (double-click to rename)`}
              onClick={() => change(d => ({ ...d, active: t.id }))} onDoubleClick={() => setNaming(t.id)}
              onAuxClick={e => { if (e.button === 1) change(d => closeTab(d, t.id)) }}>
              {t.pinned && <Pin className="pinned" />}{loom ? <Loomi visual={loom.visual} place="tab" label={loom.message} /> : <Status row={row} />}<span className="cut">{title(t)}</span>{row?.model && <small>{modelTitle(row.model)}</small>}<kbd hidden>{i + 1}</kbd></button>}
          <Menu className="menu down" trigger={toggle => <button className="icon more" aria-label={`More for ${title(t)}`} onClick={toggle}><Ellipsis /></button>}>
            <button onClick={() => setNaming(t.id)}>Rename</button>
            <button onClick={() => change(d => changeTab(d, t.id, x => ({ ...x, pinned: !x.pinned })))}>{t.pinned ? 'Unpin' : 'Pin'}</button>
            <button onClick={() => duplicate(t)}><CopyPlus />Duplicate: a new session with the same model, folder and settings</button>
            {!window.__TAURI__ && <button onClick={() => window_(t)}><ExternalLink />Move to a new window</button>}
            {!t.pinned && <button onClick={() => change(d => closeTab(d, t.id))}>Close (the work goes on)</button>}
          </Menu>
          {!t.pinned && <button className="icon close" aria-label={`Close ${title(t)}`} title="Close; what it does goes on in the harness" onClick={() => change(d => closeTab(d, t.id))}><X /></button>}
        </div>
      })}
      <button className="icon" aria-label="New tab" title="New tab (Ctrl+Alt+T)" onClick={() => change(d => { const made = newTab(); return { ...d, tabs: [...d.tabs, made], active: made.id } })}><Plus /></button>
      <span className="grow" />
      {front && <SplitMenu at={front} tab={tab} change={change} folder={s.folder} />}
      {desk.closed.length > 0 && <button className="icon" aria-label="Reopen what was closed" title={`Reopen what was closed (Ctrl+Alt+R), ${desk.closed.length} kept`} onClick={() => change(reopen)}><History /></button>}
      {s.can('layouts') && <Menu className="menu down right" trigger={toggle => <button className="icon" aria-label="Layouts" title="Save or restore a layout" onClick={toggle}><LayoutTemplate /></button>}>
        <button onClick={save}><Save />Save this layout…</button>
        {!!layouts.data?.layouts.length && <small className="menu-title">Restore (nothing starts by itself)</small>}
        {layouts.data?.layouts.map(l => <button key={l.id} onClick={() => restore(l)}>{l.name}<small>{l.sessions.length} session{l.sessions.length === 1 ? '' : 's'}{l.client && l.client !== 'desktop' ? ` · from ${l.client}` : ''}</small></button>)}
      </Menu>}
    </div>
  )
}

/** The keys of the tabs and panes. They all use Ctrl+Alt, which the conversation, the editor and the terminal leave alone. */
export function useDeskKeys(desk: Desk, change: Change) {
  useEffect(() => {
    const keys = (e: KeyboardEvent) => {
      if (!e.ctrlKey || !e.altKey || e.metaKey) return
      const tab = desk.tabs.find(t => t.id === desk.active)!
      const at = desk.tabs.indexOf(tab)
      const add = (way: 'row' | 'column') => change(d => changeTab(d, tab.id, t => { const pane = chat(); return { ...t, root: split(t.root, t.focus, way, pane), focus: pane.id, zoom: null } }))
      const act = ({
        t: () => change(d => { const made = newTab(); return { ...d, tabs: [...d.tabs, made], active: made.id } }),
        w: () => change(d => closePane(d, tab.focus)),
        r: () => change(reopen),
        z: () => change(d => changeTab(d, tab.id, t => ({ ...t, zoom: t.zoom ? null : t.focus }))),
        '\\': () => add('row'), '-': () => add('column'),
        pagedown: () => change(d => ({ ...d, active: d.tabs[(at + 1) % d.tabs.length].id })),
        pageup: () => change(d => ({ ...d, active: d.tabs[(at - 1 + d.tabs.length) % d.tabs.length].id })),
      } as Record<string, () => void>)[e.key.toLowerCase()]
      if (act) { e.preventDefault(); act() }
    }
    addEventListener('keydown', keys)
    return () => removeEventListener('keydown', keys)
  }, [desk, change])
}

/** The desk of this window, kept between starts. A session another window asked to show (#open=) gets a tab of its own. */
export function useDesk(): [Desk, Change] {
  const [desk, setDesk] = useState<Desk>(() => {
    let found: Desk | null = null
    try { found = read(JSON.parse(localStorage.getItem('desk') ?? 'null')) } catch { /* a broken copy starts afresh */ }
    found ??= { tabs: [newTab()], active: '', closed: [] }
    if (!found.active) found = { ...found, active: found.tabs[0].id }
    const asked = new URLSearchParams(location.hash.slice(1)).get('open')
    if (asked) { history.replaceState(null, '', location.pathname); found = openSession({ ...found, tabs: [...found.tabs, newTab()], active: '' }, asked) }
    return found
  })
  const change: Change = f => setDesk(d => {
    const next = f(d)
    if (next === d) return d
    const fixed = next.tabs.some(t => t.id === next.active) ? next : { ...next, active: next.tabs[0].id }
    localStorage.setItem('desk', JSON.stringify(fixed))
    return fixed
  })
  return [desk, change]
}

