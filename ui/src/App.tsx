import { Box, ChevronDown, ChevronsLeft, ChevronsRight, Database, Folder, Layers, ShieldCheck, Menu as MenuIcon, MessageSquarePlus, Minus, Settings as Gear, Square, X, Zap } from 'lucide-react'
import { type PointerEvent as Press, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Pair from './Pair'
import Palette from './Palette'
import Workbench from './Workbench'
import { type Agent, type Info, type Model, type SessionRow, type Settings, type Skill, type ToolRow, type Workspace, WORKING, changed, isDevice, local, unpaired, use, useData } from './api'
import { LIMITS, LOOK, getLook, setLook, useLook } from './appearance'
import { Logo, Mountain, Wordmark } from './art'
import { BRAND } from './brand'
import Compare from './pages/Compare'
import { AgentsPage } from './Agents'
import DeskView, { openSession, showSession, useDesk, useDeskKeys } from './Desk'
import { panes } from './layout'
import Context from './Context'
import Monitor from './Monitor'
import { firstPage } from './Folders'
import Home from './Home'
import Approvals, { useWaiting } from './Inbox'
import { Menu } from './parts'
import Memory from './pages/Memory'
import Models from './pages/Models'
import Projects from './pages/Projects'
import Sessions from './pages/Sessions'
import SettingsPage from './pages/Settings'
import Skills from './pages/Skills'
import { type Page, Shared, type State, type Tab, useKept, useShared } from './state'
import StatusBar from './StatusBar'

const NAV: [Page, string, typeof Layers][] = [['sessions', 'Sessions', Layers], ['projects', 'Projects', Folder], ['skills', 'Skills', Zap], ['models', 'Models', Box], ['memory', 'Memory', Database], ['settings', 'Settings', Gear]]
/** Below this width the context and the workbench lie over the conversation instead of beside it. */
const WIDE = 1100

export default function App() {
  return unpaired() ? <Pair /> : <Harness />
}

function Harness() {
  const { data: settings, error } = useData<Settings>('/settings', local)
  if (!settings) return <div className="home start"><div className="hero-logo"><Logo /></div><h1><Wordmark /></h1><p>{error ? <span className="error">{error}. {window.__TAURI__ ? `Start the app again, or run “${BRAND.command} doctor” in a terminal.` : isDevice() ? `Is this device on your network or VPN? Open ${BRAND.name} again once it is.` : `Open the address that “${BRAND.command} serve” shows.`}</span> : 'Starting…'}</p></div>
  const profile = settings.profiles.find(p => p.name === settings.profile) ?? settings.profiles[0]
  use(profile)
  // A new key starts everything afresh: nothing from one harness stays on screen under another's name.
  return <Window key={profile.name + profile.url} settings={settings} />
}

function Window({ settings }: { settings: Settings }) {
  const profile = settings.profiles.find(p => p.name === settings.profile) ?? settings.profiles[0]
  const remote = profile.url !== 'local'
  const ssh = profile.url.startsWith('ssh://')
  const { data: info, error: problem } = useData<Info>('/info', undefined, 15_000)
  const online = info && !problem
  const skills = useData<{ skills: Skill[] }>(online ? '/skills' : null)
  const workspaces = useData<{ workspaces: Workspace[] }>(online ? '/workspaces' : null)
  // Asked often while a session works somewhere, so that the dots of the tabs and the session manager follow it.
  const [busy, setBusy] = useState(false)
  const sessions = useData<{ sessions: SessionRow[] }>(online ? '/sessions' : null, undefined, busy ? 3000 : 20_000)
  useEffect(() => setBusy(!!sessions.data?.sessions.some(x => WORKING.includes(x.status ?? ''))), [sessions.data])
  const memory = useData<{ memory: unknown[] }>(online ? '/memory' : null)
  const agents = useData<{ agents: Agent[] }>(online && remote ? '/agents' : null)
  const [page, setPage] = useState<Page>(firstPage)
  const [desk, change] = useDesk()
  useDeskKeys(desk, change)
  // The session of the chat in front: the context, the status bar and the workbench show that one.
  const tab = desk.tabs.find(t => t.id === desk.active) ?? desk.tabs[0]
  const inFront = panes(tab.root).find(x => x.id === tab.focus)
  const session = (inFront?.kind === 'chat' ? inFront : panes(tab.root).find(x => x.kind === 'chat'))?.session ?? null
  const [workspaceId, setWorkspace] = useState<string | null>(null)
  const [model, pickModel] = useState('auto')
  const [agent, pickAgent] = useState(remote ? '' : settings.agents[0].name)
  // A remote harness may give each assistant its own models and tools: ask for those of the one in use.
  const inUse = (session && sessions.data?.sessions.find(x => x.id === session)?.agent) || agent || agents.data?.agents[0]?.name || ''
  const of = `?agent=${encodeURIComponent(inUse)}`
  const models = useData<{ models: Model[]; problems: Record<string, string>; default?: string }>(online && (!remote || inUse) ? `/models${of}` : null, undefined, 60_000)
  const tools = useData<{ tools: ToolRow[] }>(online && (!remote || inUse) ? `/tools${of}` : null)
  const [draft, setDraft] = useState('')
  const [toast, setToast] = useState('')
  const [side, setSide] = useState(false)
  // The context is kept shown or hidden between starts; a small window starts without it, since there it covers the conversation.
  const [contextKept, keepContext] = useKept('context-shown', true)
  const [context, showContext] = useState(() => contextKept && window.innerWidth > WIDE)
  const setContext = useCallback((shown: boolean) => { showContext(shown); if (window.innerWidth > WIDE) keepContext(shown) }, [keepContext])
  const [rail, setRail] = useKept('rail', false)
  const [hidden, setHidden] = useKept('menu-hidden', false)
  const [bench, setBench] = useState<State['bench']>(null)
  const [palette, setPalette] = useState(false)
  const fail = useCallback((e: unknown) => setToast(e instanceof Error ? e.message : String(e)), [])

  // The open session's folder. A session that was just made is not in the list yet; it has the folder it was started in.
  const row = session ? sessions.data?.sessions.find(x => x.id === session) : undefined
  const folder = workspaces.data?.workspaces.find(w => w.id === (row ? row.workspace_id : workspaceId)) ?? null
  const openBench = useCallback((tab: Tab | null, file?: string) => setBench(b => tab ? { tab, file: file ?? b?.file } : null), [])

  const state = useMemo<State>(() => ({
    folder, bench, openBench,
    settings, profile, remote, ssh, shell: !!info?.capabilities.includes('terminal') && (!remote || ssh), info, problem, page, session, model, agent: agent || agents.data?.agents[0]?.name || '', remoteAgents: agents.data?.agents ?? [], draft, setDraft, pickModel, pickAgent: a => { pickAgent(a); if (remote) pickModel('auto') }, fail,
    models: (models.data?.models ?? []).filter(m => !m.embeddings), standard: models.data?.default ?? 'auto', modelProblems: models.data?.problems ?? {},
    skills: skills.data?.skills ?? [], tools: tools.data?.tools ?? [], workspaces: workspaces.data?.workspaces ?? [], sessions: sessions.data?.sessions ?? [],
    memoryCount: memory.data?.memory.length ?? null, workspace: workspaces.data?.workspaces.find(w => w.id === workspaceId) ?? null,
    go: p => { setPage(p); setSide(false) },
    open: id => { change(d => openSession(d, id)); setPage('home'); setSide(false) },
    openTab: (id, beside) => { change(d => showSession(d, id, beside)); setPage('home'); setSide(false) },
    pickWorkspace: w => { setWorkspace(w?.id ?? null); changed('/workspaces') },
    connect: name => { local.patch('/settings', { profile: name }).then(() => changed('/settings'), fail) },
    can: c => info?.capabilities.includes(c) ?? false,
  }), [settings, profile, remote, ssh, info, problem, page, session, model, agent, draft, fail, models.data, skills.data, tools.data, workspaces.data, sessions.data, memory.data, agents.data, workspaceId, folder, bench, openBench, change])
  // A harness that was started again has ended what ran and closed its terminals; a lost connection has not. started_at tells them apart.
  const began = useRef<number | undefined>(undefined)
  useEffect(() => {
    const now = info?.started_at
    if (now && began.current && now !== began.current) setToast(`${profile.name === 'Local Harness' ? 'The harness' : profile.name} was started again: answers that were running were interrupted, and its terminals were closed.`)
    if (now) began.current = now
  }, [info?.started_at, profile.name])

  const more = useMemo<[string, string, () => void][]>(() => [
    ...(state.can('files') ? [['Show files', 'Files', () => openBench('files')], ['Show changes', 'Changes', () => openBench('changes')]] as [string, string, () => void][] : []),
    ...(state.shell ? [['Show the terminal', 'Terminal', () => openBench('terminal')]] as [string, string, () => void][] : []),
    [context ? 'Hide the context' : 'Show the context', 'Show or hide the context', () => setContext(!context)],
    [rail ? 'Show the menu’s text' : 'Hide the menu’s text', 'Show or hide the menu’s text', () => setRail(!rail)],
    [hidden ? 'Show the menu' : 'Hide the menu', 'Show or hide the menu', () => setHidden(!hidden)],
    ['Make everything larger', 'Make everything larger', () => setLook({ zoom: getLook().zoom + 0.1 })],
    ['Make everything smaller', 'Make everything smaller', () => setLook({ zoom: getLook().zoom - 0.1 })],
    ['Normal size', 'Normal size', () => setLook({ zoom: 1 })],
    ['Appearance', 'Settings', () => state.go('settings')],
  ], [state, context, setContext, rail, setRail, hidden, setHidden, openBench])
  useEffect(() => {
    const keys = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return
      const key = e.key.toLowerCase()
      const inside = (e.target as Element | null)?.closest?.('.shell, .editor')      // these have their own use for most of them
      const bench = (tab: Tab, able: boolean) => able ? () => openBench(state.bench?.tab === tab ? null : tab) : undefined
      const act = e.shiftKey
        ? { e: bench('files', state.can('files')), g: bench('changes', state.can('git')), b: () => setHidden(!hidden) }[key]
        : inside ? undefined
          : { n: () => state.open(null), ',': () => state.go('settings'), k: () => setPalette(p => !p), b: () => { setRail(!rail); setHidden(false) }, '.': () => setContext(!context), j: bench('terminal', state.shell) }[key]
      if (act) { e.preventDefault(); act() }
    }
    addEventListener('keydown', keys)
    return () => removeEventListener('keydown', keys)
  }, [state, rail, setRail, hidden, setHidden, context, setContext, openBench])

  const Body = { home: Home, sessions: Sessions, projects: Projects, skills: Skills, models: Models, memory: Memory, settings: SettingsPage, compare: Compare, agents: AgentsPage, approvals: Approvals }[page]
  const shownContext = context && !bench
  return (
    <Shared.Provider value={state}>
      <div className="app">
        {window.__TAURI__ ? <TitleBar /> : <div />}
        <div className={`body${shownContext ? '' : ' narrow'}${rail ? ' rail' : ''}${hidden ? ' noside' : ''}${bench ? ' benched' : ''}`}>
          <Side open={side} rail={rail} fold={() => setRail(!rail)} showContext={() => setContext(true)} />
          <Grip which="side" />
          <main className="main" onClick={() => setSide(false)}>
            <div>
              <div className="row only-small topbar"><button className="icon" aria-label="Open the menu" onClick={e => { e.stopPropagation(); setSide(true) }}><MenuIcon /></button><Wordmark /></div>
            </div>
            {page === 'home' ? <DeskView desk={desk} change={change} /> : <div className="scroll"><Body key={page} /></div>}
          </main>
          {bench && <Workbench />}
          {shownContext && <><Context close={() => setContext(false)} /><Grip which="context" /></>}
        </div>
        <StatusBar context={shownContext} toggle={() => { setContext(bench ? true : !context); setBench(null) }} hidden={hidden} hide={() => setHidden(!hidden)} />
      </div>
      {palette && <Palette close={() => setPalette(false)} more={more} />}
      {toast && <div className="toast" role="alert"><span>{toast}</span><button className="icon" aria-label="Close" onClick={() => setToast('')}><X /></button></div>}
    </Shared.Provider>
  )
}

/** The edge of a panel, to make it wider or narrower: dragged, or with the arrow keys. A double-click gives the standard width back. */
function Grip({ which }: { which: 'side' | 'context' }) {
  const look = useLook()
  const [on, setOn] = useState(false)
  const [low, high] = LIMITS[which]
  const set = (width: number) => setLook(which === 'side' ? { side: width } : { context: width })
  const press = (e: Press<HTMLDivElement>) => {
    e.preventDefault()
    const grip = e.currentTarget
    grip.setPointerCapture(e.pointerId)
    const from = e.clientX, width = look[which], way = which === 'side' ? 1 : -1
    let now = width
    setOn(true)
    document.body.classList.add('resizing')
    const move = (m: PointerEvent) => {
      now = Math.round(Math.min(high, Math.max(low, width + way * (m.clientX - from) / look.zoom)))
      document.documentElement.style.setProperty(`--w-${which}`, `${now}px`)
    }
    const up = () => {
      grip.removeEventListener('pointermove', move)
      grip.removeEventListener('pointerup', up)
      grip.removeEventListener('pointercancel', up)
      document.body.classList.remove('resizing')
      setOn(false)
      set(now)
    }
    grip.addEventListener('pointermove', move)
    grip.addEventListener('pointerup', up)
    grip.addEventListener('pointercancel', up)
  }
  return <div className={`grip ${which}-grip${on ? ' on' : ''}`} role="separator" aria-orientation="vertical" tabIndex={0}
    aria-label={which === 'side' ? 'Width of the menu' : 'Width of the context'} aria-valuemin={low} aria-valuemax={high} aria-valuenow={look[which]}
    title="Drag to change the width, double-click for the standard width" onPointerDown={press} onDoubleClick={() => set(LOOK[which])}
    onKeyDown={e => { const step = e.key === 'ArrowRight' ? 16 : e.key === 'ArrowLeft' ? -16 : 0; if (step) { e.preventDefault(); set(look[which] + (which === 'side' ? step : -step)) } }} />
}

function TitleBar() {
  const win = window.__TAURI__.window.getCurrentWindow()
  return (
    <div className="titlebar" data-tauri-drag-region onDoubleClick={() => win.toggleMaximize()}>
      <Logo /><span data-tauri-drag-region className="grow"><Wordmark part="desktop" /></span>
      <button aria-label="Minimise" onClick={() => win.minimize()}><Minus /></button>
      <button aria-label="Maximise" onClick={() => win.toggleMaximize()}><Square /></button>
      <button aria-label="Close" className="close" onClick={() => win.close()}><X /></button>
    </div>
  )
}

function Side({ open, rail, fold, showContext }: { open: boolean; rail: boolean; fold: () => void; showContext: () => void }) {
  const s = useShared()
  const waiting = useWaiting()
  return (
    <nav className={open ? 'side open' : 'side'} aria-label="Main">
      <div className="brand" title={BRAND.byline}><Logo /><Wordmark /></div>
      <button className="nav new" title="New session (Ctrl+N)" onClick={() => s.open(null)}><MessageSquarePlus /><span className="grow">New session</span><kbd>Ctrl+N</kbd></button>
      {NAV.map(([page, title, Icon]) => (
        <button key={page} className={s.page === page ? 'nav on' : 'nav'} aria-current={s.page === page ? 'page' : undefined} title={title} onClick={() => s.go(page)}><Icon /><span>{title}</span></button>
      ))}
      {waiting !== null && <button className={s.page === 'approvals' ? 'nav on' : 'nav'} aria-current={s.page === 'approvals' ? 'page' : undefined}
        title={`Approvals: ${waiting} waiting for you`} onClick={() => s.go('approvals')}><ShieldCheck /><span className="grow">Approvals</span>{waiting > 0 && <span className="count" aria-label={`${waiting} waiting`}>{waiting}</span>}</button>}
      <hr />
      <Menu className="menu down" trigger={toggle => (
        <button className="conn" title={s.remote ? `Connected to ${s.profile.name}` : 'Running on this computer'} onClick={toggle}><Light /><b>{s.remote ? 'Connected:' : 'Running:'}</b><span className="cut grow">{s.remote ? s.profile.name : 'Locally'}</span><ChevronDown /></button>
      )}>
        {s.settings.profiles.map(p => <button key={p.name} className={p.name === s.profile.name ? 'on' : ''} onClick={() => s.connect(p.name)}>{p.name}<small>{p.url === 'local' ? 'This computer' : p.url}{p.channel !== 'stable' && ` · ${p.channel}`}</small></button>)}
        <button onClick={() => s.go('settings')}>Add a connection…</button>
      </Menu>
      {!rail && <Monitor showContext={showContext} />}
      <div className="maker" title={BRAND.byline}><Mountain /><b>{BRAND.company.toUpperCase()}</b>
        <button className="icon" aria-pressed={rail} aria-label={rail ? 'Show the menu’s text' : 'Hide the menu’s text'} title={`${rail ? 'Show' : 'Hide'} the menu’s text (Ctrl+B)`} onClick={fold}>{rail ? <ChevronsRight /> : <ChevronsLeft />}</button></div>
    </nav>
  )
}

export function Light() {
  const s = useShared()
  return <i className={s.problem ? 'dot bad' : s.info ? 'dot' : 'dot off'} />
}
