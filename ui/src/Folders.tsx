// Opening a folder to work in: on this computer, or on another one that the window reaches over SSH.
import { ChevronDown, CornerLeftUp, Folder, X } from 'lucide-react'
import { type FormEvent, useEffect, useState } from 'react'
import { type Workspace, active, changed, isDevice, local } from './api'
import { Field, Menu } from './parts'
import { askFolder, useShared } from './state'
import { NAME } from './brand'

/** Set when the window connects over SSH to open a folder there: the folders of that computer are shown once it answers. */
let chooseNext = false
/** The page a new window starts on: Projects when it was connected to choose a folder there. */
export const firstPage = () => chooseNext ? 'projects' as const : 'home' as const

const hostOf = (address: string) => address.replace(/^ssh:\/\//, '').replace(/^[^@]*@/, '').replace(/:\d+$/, '')

/** "Open a folder": the folder is made a project and handed to `opened`. */
export function OpenFolder({ opened }: { opened: (w: Workspace) => unknown }) {
  const s = useShared()
  const [asking, ask] = useState<'folders' | 'ssh' | null>(null)
  // Folders are listed by the server: on a computer reached over SSH, and in a browser, which has no folder dialog of its own.
  const listed = s.can('folders') && (s.remote || !window.__TAURI__)
  useEffect(() => {
    if (!s.info || !chooseNext) return
    chooseNext = false
    if (listed) ask('folders')
  }, [s.info, listed])
  const open = async (path: string) => {
    const made: Workspace = await active.post('/workspaces', { path })
    changed('/workspaces', '/sessions')
    ask(null)
    await opened(made)
  }
  const here = async () => {
    if (listed) return ask('folders')
    const path = await askFolder()
    if (path) await open(path)
  }
  const connect = (name: string) => { chooseNext = true; s.connect(name) }
  if ((s.remote && !s.ssh) || isDevice()) return null     // a device works in the folders opened on the computer
  const others = s.settings.profiles.filter(p => p.url.startsWith('ssh://') && p.name !== s.profile.name)
  return <>
    {s.remote
      ? <button className="btn primary" onClick={here}>Open a folder</button>
      : <Menu className="menu down right" trigger={toggle => <button className="btn primary" aria-haspopup="menu" onClick={toggle}>Open a folder<ChevronDown /></button>}>
        <button onClick={() => here().catch(s.fail)}>On this computer…</button>
        {others.map(p => <button key={p.name} onClick={() => connect(p.name)}>On {p.name}…<small>{p.url.slice(6)}, over SSH</small></button>)}
        <button onClick={() => ask('ssh')}>On another computer…<small>Over SSH, with your own keys</small></button>
      </Menu>}
    {asking === 'folders' && <Choose close={() => ask(null)} open={path => open(path).catch(s.fail)} />}
    {asking === 'ssh' && <Reach close={() => ask(null)} connect={connect} />}
  </>
}

interface Listing { path: string; parent: string | null; home: string; folders: string[]; more: number }

/** The folders of the computer the window is connected to, to choose one. */
function Choose({ close, open }: { close: () => void; open: (path: string) => void }) {
  const s = useShared()
  const [list, setList] = useState<Listing | null>(null)
  const [typed, setTyped] = useState('')
  const [problem, setProblem] = useState('')
  const go = (path?: string) => active.get(`/folders${path ? `?path=${encodeURIComponent(path)}` : ''}`).then(
    (found: Listing) => { setList(found); setTyped(found.path); setProblem('') }, (e: Error) => setProblem(e.message))
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { go() }, [])
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') close() }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  }, [close])
  const into = (name: string) => go(`${list!.path.replace(/\/$/, '')}/${name}`)
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!list) return
    if (typed.trim() && typed.trim() !== list.path) go(typed.trim())
    else open(list.path)
  }
  const where = s.ssh ? hostOf(s.profile.url) : 'this computer'
  return (
    <div className="veil" onMouseDown={close}>
      <form className="picker" role="dialog" aria-modal="true" aria-label={`Choose a folder on ${where}`} onMouseDown={e => e.stopPropagation()} onSubmit={submit}>
        <div className="row"><b className="grow">A folder on {where}</b><button type="button" className="icon" aria-label="Close" onClick={close}><X /></button></div>
        <div className="field"><input aria-label="Folder" autoFocus spellCheck={false} className="mono" value={typed} onChange={e => setTyped(e.target.value)} placeholder="/full/path/of/a/folder" /></div>
        <div className="places" role="group" aria-label="Folders in it">
          {list?.parent && <button type="button" onClick={() => go(list.parent!)}><CornerLeftUp />Up</button>}
          {list?.folders.map(name => <button type="button" key={name} onClick={() => into(name)}><Folder />{name}</button>)}
          {list && !list.folders.length && <p className="dim">No folders in here.</p>}
          {!!list?.more && <p className="dim">And {list.more} more: type the path of the one you want.</p>}
          {!list && !problem && <p className="dim">Looking…</p>}
        </div>
        {problem && <p className="error">{problem}</p>}
        <div className="row"><small className="dim grow">The assistant works only inside the folder you open.</small>
          <button type="button" className="btn" onClick={close}>Cancel</button><button className="btn primary" disabled={!list}>{typed.trim() && typed.trim() !== list?.path ? 'Go there' : 'Open this folder'}</button></div>
      </form>
    </div>
  )
}

/** A computer reached over SSH, with your own keys: xnloom runs there and works in its folders. */
function Reach({ close, connect }: { close: () => void; connect: (name: string) => void }) {
  const s = useShared()
  const [computer, setComputer] = useState('')
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const address = computer.trim().replace(/^ssh:\/\//, '')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    const called = name.trim() || hostOf(address)
    setBusy(true)
    local.put(`/settings/profiles/${encodeURIComponent(called)}`, { url: `ssh://${address}` })
      .then(() => { changed('/settings'); connect(called) }, e => { setBusy(false); s.fail(e) })
  }
  return (
    <div className="veil" onMouseDown={close}>
      <form className="picker" role="dialog" aria-modal="true" aria-label="Open a folder on another computer" onMouseDown={e => e.stopPropagation()} onSubmit={submit}>
        <div className="row"><b className="grow">A folder on another computer</b><button type="button" className="icon" aria-label="Close" onClick={close}><X /></button></div>
        <p className="soft">{NAME} connects with SSH and your own keys, as <code>ssh</code> does, and starts {NAME} there when it is not running. The conversation, the files and the commands are then on that computer.</p>
        <Field label="Computer" hint="As you give it to ssh: you@computer, or a name from ~/.ssh/config. Add :port for another port.">
          <input autoFocus required spellCheck={false} className="mono" placeholder="you@computer" value={computer} onChange={e => setComputer(e.target.value)} /></Field>
        <Field label="Name" hint={`How it is called in ${NAME}.`}><input spellCheck={false} placeholder={hostOf(address) || 'computer'} value={name} onChange={e => setName(e.target.value)} /></Field>
        <div className="row"><small className="dim grow">{NAME} must be installed there. No password is asked or kept.</small>
          <button type="button" className="btn" onClick={close}>Cancel</button><button className="btn primary" disabled={busy || !address}>{busy ? 'Connecting…' : 'Connect'}</button></div>
      </form>
    </div>
  )
}
