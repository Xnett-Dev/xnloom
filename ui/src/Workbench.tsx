import { ChevronDown, ChevronRight, File, FilePlus, Folder, FolderOpen, GitBranch, Lock, RefreshCw, Save, Terminal as Prompt, X } from 'lucide-react'
import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, type Entry, type Git, type OpenFile, type Workspace, active, changed, isDevice, useData } from './api'
import { Diff, Text } from './parts'
import { OpenFolder } from './Folders'
import { type Tab, useShared } from './state'

// Loaded when they are first used: most conversations need neither.
const Editor = lazy(() => import('./Editor'))
const Shell = lazy(() => import('./Shell'))
const at = (w: Workspace, what: string, path?: string) => `/workspaces/${w.id}/${what}${path === undefined ? '' : `?path=${encodeURIComponent(path)}`}`
const wait = <div className="empty-pane"><i className="busy" /></div>

/** Files, changes and a terminal beside the conversation. */
export default function Workbench() {
  const s = useShared()
  const tab = s.bench!.tab
  const [unsaved, setUnsaved] = useState('')
  // Unsaved text is never thrown away because the conversation moved to another folder.
  const [folder, setFolder] = useState(s.folder)
  useEffect(() => { if (!unsaved) setFolder(s.folder) }, [s.folder, unsaved])
  const [seen, setSeen] = useState<Tab[]>([tab])
  useEffect(() => setSeen(all => all.includes(tab) ? all : [...all, tab]), [tab])
  const tabs: [Tab, string, typeof File, boolean][] = [['files', 'Files', FolderOpen, s.can('files')], ['changes', 'Changes', GitBranch, s.can('git')], ['terminal', 'Terminal', Prompt, s.shell]]
  const chosen = async (opened: Workspace) => {
    if (s.session) await active.patch(`/sessions/${s.session}`, { workspace_id: opened.id })
    else s.pickWorkspace(opened)
    changed('/workspaces', '/sessions')
  }
  return (
    <section className="bench" aria-label="Workbench">
      <header className="tabs" role="tablist">
        {tabs.filter(t => t[3]).map(([name, title, Icon]) => <button key={name} role="tab" aria-selected={tab === name} className={tab === name ? 'on' : ''} onClick={() => s.openBench(name)}><Icon />{title}{name === 'files' && unsaved && <i className="dot warn" title="Not saved" />}</button>)}
        <span className="grow" />{folder && <span className="cut dim" title={folder.path}>{folder.name}</span>}
        <button className="icon" aria-label="Close the workbench" title="Close" onClick={() => { if (!unsaved || confirm(`Close without saving ${unsaved}?`)) s.openBench(null) }}><X /></button>
      </header>
      {folder && s.folder?.id !== folder.id && <p className="note bar">{unsaved} in {folder.name} is not saved. The conversation is {s.folder ? `in ${s.folder.name}` : 'not in a folder'}.</p>}
      {!folder && <div className="empty-pane"><p className="soft">{s.remote && !s.ssh ? 'Choose a folder for this conversation first.' : 'Open the folder you want to work in.'}</p><OpenFolder opened={w => chosen(w).catch(s.fail)} /></div>}
      {folder && seen.includes('files') && <div className="pane" hidden={tab !== 'files'}><Files key={folder.id} folder={folder} unsaved={setUnsaved} /></div>}
      {folder && seen.includes('changes') && <div className="pane" hidden={tab !== 'changes'}><Changes key={folder.id} folder={folder} /></div>}
      {folder && seen.includes('terminal') && <div className="pane" hidden={tab !== 'terminal'}><Suspense fallback={wait}><Shell key={folder.id} folder={folder} shown={tab === 'terminal'} /></Suspense></div>}
    </section>
  )
}

export function Files({ folder, unsaved }: { folder: Workspace; unsaved: (path: string) => void }) {
  const s = useShared()
  const [file, setFile] = useState(s.bench?.file ?? '')
  const dirty = useRef('')
  const mark = useCallback((path: string) => { dirty.current = path; unsaved(path) }, [unsaved])
  useEffect(() => () => unsaved(''), [unsaved])
  const pick = (path: string) => { if (path !== file && (!dirty.current || confirm(`Leave ${dirty.current} without saving it?`))) { mark(''); setFile(path) } }
  const asked = s.bench?.file
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (asked) pick(asked) }, [asked])
  const create = () => {
    const path = prompt('Name of the new file, with its folder', file.includes('/') ? file.slice(0, file.lastIndexOf('/') + 1) : '')?.trim()
    if (path) active.put(at(folder, 'file'), { path, text: '' }).then(() => { changed(at(folder, 'files')); pick(path) }, s.fail)
  }
  return (
    <>
      <div className="tree">
        <div className="row"><span className="grow cut dim">{folder.name}</span><button className="icon" aria-label="New file" title="New file" onClick={create}><FilePlus /></button><button className="icon" aria-label="Read the files again" title="Read again" onClick={() => changed(at(folder, 'file'))}><RefreshCw /></button></div>
        <Branch folder={folder} path="" chosen={file} pick={pick} depth={0} />
      </div>
      <div className="paper">{file ? <Opened key={file} folder={folder} path={file} dirty={mark} /> : <div className="empty-pane soft">Choose a file.</div>}</div>
    </>
  )
}

function Branch({ folder, path, chosen, pick, depth }: { folder: Workspace; path: string; chosen: string; pick: (path: string) => void; depth: number }) {
  const { data, error } = useData<{ entries: Entry[] }>(at(folder, 'files', path))
  const [open, setOpen] = useState<string[]>([])
  useEffect(() => { const next = data?.entries.find(e => e.kind === 'folder' && chosen.startsWith(`${e.path}/`)); if (next) setOpen(all => all.includes(next.path) ? all : [...all, next.path]) }, [chosen, data])
  if (error) return <p className="error">{error}</p>
  return <>{data?.entries.map(e => {
    const shown = open.includes(e.path)
    return <div key={e.path}>
      <button className={`leaf${e.path === chosen ? ' on' : ''}${e.generated ? ' faded' : ''}`} style={{ paddingLeft: `calc(${depth} * var(--s4) + var(--s1))` }} disabled={e.kind === 'closed'} title={e.kind === 'closed' ? `${e.name} leads out of this folder` : e.path}
        aria-expanded={e.kind === 'folder' ? shown : undefined} onClick={() => e.kind === 'folder' ? setOpen(shown ? open.filter(p => p !== e.path) : [...open, e.path]) : pick(e.path)}>
        {e.kind === 'folder' ? <>{shown ? <ChevronDown /> : <ChevronRight />}<Folder /></> : <><i />{e.kind === 'closed' ? <Lock /> : <File />}</>}<span className="cut">{e.name}</span>
      </button>
      {shown && <Branch folder={folder} path={e.path} chosen={chosen} pick={pick} depth={depth + 1} />}
    </div>
  })}</>
}

const kb = (n: number) => n < 1024 ? `${n} bytes` : n < 2 ** 20 ? `${(n / 1024).toFixed(0)} kB` : `${(n / 2 ** 20).toFixed(1)} MB`

function Opened({ folder, path, dirty }: { folder: Workspace; path: string; dirty: (path: string) => void }) {
  const s = useShared()
  const { data: disk, error } = useData<OpenFile>(at(folder, 'file', path))
  const [base, setBase] = useState<OpenFile | null>(null)     // the file as it was last read or saved here
  const [text, setText] = useState<string | null>(null)       // what is in the editor, when it differs
  const [loads, setLoads] = useState(0)                       // counts what came from the disk: only that fills the editor anew
  const old = useRef<OpenFile | null>(null)                   // the last answer from the disk that has been dealt with
  const [problem, setProblem] = useState('')
  const [preview, setPreview] = useState(false)
  useEffect(() => {
    if (!disk || disk === old.current || text !== null) return
    old.current = disk
    if (!base || disk.version !== base.version || disk.data !== base.data) { setBase(disk); setLoads(n => n + 1) }
  }, [disk, text, base])
  const edit = useCallback((now: string | null) => { setText(now); dirty(now === null ? '' : path) }, [dirty, path])
  const latest = useRef('')
  const save = async (over?: string) => {
    if (text === null) return
    try {
      const done = await active.put(at(folder, 'file'), { path, text, version: over ?? base!.version })
      old.current = disk
      setBase({ ...base!, text, version: done.version })
      edit(latest.current === text ? null : latest.current)     // what was typed meanwhile is still to be saved
      setProblem('')
      changed(`/workspaces/${folder.id}`)
    } catch (e) { if (e instanceof ApiError && e.code === 'conflict') setProblem(e.message); else s.fail(e) }
  }
  const take = () => active.get(at(folder, 'file', path)).then(now => { old.current = disk; setBase(now); setLoads(n => n + 1); edit(null); setProblem('') }, s.fail)
  const moved = text !== null && disk?.version && disk !== old.current && disk.version !== base?.version
  if (error && !base) return <div className="empty-pane error">{error}</div>
  if (!base) return wait
  const markdown = /\.(md|markdown)$/i.test(path)
  const picture = base.media_type && base.data
  return (
    <>
      <header className="row filehead"><span className="mono cut grow" title={path}>{path}</span>
        {(markdown || (picture && base.text !== undefined)) && <button className="btn" aria-pressed={preview} onClick={() => setPreview(!preview)}>{preview ? 'Edit' : 'Preview'}</button>}
        {base.text !== undefined && <button className="btn primary" disabled={text === null} onClick={() => save()}><Save />Save</button>}</header>
      {(problem || moved) && <p className="note bar">{problem || `${path} was changed on disk since you opened it`}. <button className="btn" onClick={take}>Take the one on disk</button> <button className="btn" onClick={() => active.get(at(folder, 'file', path)).then(now => save(now.version), s.fail)}>Save mine over it</button></p>}
      {base.why ? <div className="empty-pane soft">{kb(base.size)}, {base.why}.</div>
        : picture && (preview || base.text === undefined) ? <div className="picture"><img src={`data:${base.media_type};base64,${base.data}`} alt={path} /><small className="dim">{kb(base.size)}</small></div>
          : preview ? <div className="scroll page"><Text text={text ?? base.text!} /></div>
            : <Suspense fallback={wait}><Editor key={loads} path={path} text={base.text!} changed={now => { latest.current = now; edit(now === base.text ? null : now) }} save={() => save()} /></Suspense>}
    </>
  )
}

export function Changes({ folder }: { folder: Workspace }) {
  const s = useShared()
  const { data: git, error, reload } = useData<Git>(at(folder, 'git'))
  const [file, setFile] = useState('')
  const [left, setLeft] = useState<string[]>([])      // files that are not taken along
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const files = git?.files ?? []
  const chosen = files.find(f => f.path === file)?.path ?? files[0]?.path
  const diff = useData<{ diff: string }>(chosen ? at(folder, 'git/diff', chosen) : null)
  if (error) return <div className="empty-pane error">{error}</div>
  if (!git) return wait
  if (!git.repository) return <div className="empty-pane soft">This folder is not a Git repository.</div>
  const take = files.filter(f => !left.includes(f.path)).map(f => f.path)
  const commit = () => { setBusy(true); active.post(at(folder, 'git/commit'), { message, paths: take }).then(() => { setMessage(''); changed(`/workspaces/${folder.id}`) }, s.fail).finally(() => setBusy(false)) }
  return (
    <>
      <div className="tree wide">
        <div className="row"><GitBranch /><b className="cut grow">{git.branch}</b>{!!git.ahead && <span className="badge" title={`Not sent to ${git.upstream}`}>{git.ahead} ahead</span>}{!!git.behind && <span className="badge amber">{git.behind} behind</span>}<button className="icon" aria-label="Look again" title="Look again" onClick={reload}><RefreshCw /></button></div>
        {files.map(f => <div className={f.path === chosen ? 'leaf on' : 'leaf'} key={f.path}><input type="checkbox" aria-label={`Take ${f.path} along`} checked={!left.includes(f.path)} onChange={e => setLeft(e.target.checked ? left.filter(p => p !== f.path) : [...left, f.path])} /><button className="cut grow" title={f.path} onClick={() => setFile(f.path)}>{f.path}</button><small className={f.state === 'deleted' || f.state === 'conflict' ? 'error' : 'dim'}>{f.state}</small></div>)}
        {!files.length && <p className="soft">Nothing has changed since the last commit.</p>}
        {!!git.more && <p className="dim">and {git.more} more</p>}
        {files.length > 0 && !isDevice() && <form className="commit" onSubmit={e => { e.preventDefault(); commit() }}><textarea className="search" rows={2} aria-label="What the change does" placeholder="What the change does" value={message} onChange={e => setMessage(e.target.value)} /><button className="btn primary" disabled={busy || !message.trim() || !take.length}>Commit {take.length} file{take.length === 1 ? '' : 's'}</button></form>}
        {!!git.log?.length && <><h4>Latest commits</h4>{git.log.map(c => <div className="commitrow" key={c.id} title={`${c.author}, ${new Date(Number(c.at) * 1000).toLocaleString()}`}><code>{c.id}</code><span className="cut">{c.title}</span></div>)}</>}
      </div>
      <div className="paper">{chosen && <header className="row filehead"><span className="mono cut grow">{chosen}</span><button className="btn" onClick={() => s.openBench('files', chosen)}>Open</button></header>}
        {diff.error ? <div className="empty-pane error">{diff.error}</div> : diff.data && chosen ? <div className="scroll"><Diff text={diff.data.diff || 'No difference in the text.'} /></div> : <div className="empty-pane" />}</div>
    </>
  )
}
