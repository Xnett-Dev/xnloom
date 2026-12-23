import { Archive, ArchiveRestore, Columns2, ExternalLink, Pin, SlidersHorizontal, Square, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { type SessionRow, type SessionSettings, WORKING, active, changed, useData } from '../api'
import { Field, Status, Switch } from '../parts'
import { ago, modelTitle, short, useShared } from '../state'

type Sort = 'activity' | 'name' | 'status' | 'tokens' | 'cost'
const SORTS: Record<Sort, (a: SessionRow, b: SessionRow) => number> = {
  activity: (a, b) => b.updated_at - a.updated_at,
  name: (a, b) => a.title.localeCompare(b.title),
  status: (a, b) => Number(WORKING.includes(b.status ?? '')) - Number(WORKING.includes(a.status ?? '')) || b.updated_at - a.updated_at,
  tokens: (a, b) => (b.usage?.output_tokens ?? 0) + (b.usage?.input_tokens ?? 0) - (a.usage?.output_tokens ?? 0) - (a.usage?.input_tokens ?? 0),
  cost: (a, b) => (b.usage?.cost ?? 0) - (a.usage?.cost ?? 0),
}
const dollars = (n: number) => n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`

/** The session manager: every session the harness keeps, what each does now, who has it open and what it used; the working ones
 * stand out. Opening one never starts anything. */
export default function Sessions() {
  const s = useShared()
  const [typed, setTyped] = useState('')
  const [query, setQuery] = useState('')
  const [archived, setArchived] = useState(false)
  const [only, setOnly] = useState<'all' | 'working' | 'idle'>('all')
  const [sort, setSort] = useState<Sort>('activity')
  const [editing, setEditing] = useState<string | null>(null)
  useEffect(() => { const t = setTimeout(() => setQuery(typed.trim()), 250); return () => clearTimeout(t) }, [typed])
  const path = `/sessions?q=${encodeURIComponent(query)}${archived ? '&archived=1' : ''}`
  const { data, error, reload } = useData<{ sessions: SessionRow[] }>(path)
  const working = data?.sessions.some(r => WORKING.includes(r.status ?? ''))
  useEffect(() => { if (working) { const timer = setInterval(() => { if (!document.hidden) reload() }, 3000); return () => clearInterval(timer) } }, [working, reload])
  const change = (id: string, values: object) => active.patch(`/sessions/${id}`, values).then(() => changed('/sessions'), s.fail)
  const remove = (row: SessionRow) => { if (confirm(`Delete “${row.title}”? It cannot be brought back.`)) active.remove(`/sessions/${row.id}`).then(() => changed('/sessions'), s.fail) }
  const stop = (row: SessionRow) => row.task_id && active.post(`/tasks/${row.task_id}/cancel`).then(() => changed('/sessions'), s.fail)
  const rows = (data?.sessions ?? []).filter(r => only === 'all' || (only === 'working') === WORKING.includes(r.status ?? '')).sort(SORTS[sort])
  const detailed = (data?.sessions ?? []).some(r => r.status !== undefined)
  return (
    <div className="page wide sessions">
      <header><h1 className="grow">Sessions</h1><button className="btn" onClick={() => setArchived(!archived)}>{archived ? 'Show current' : 'Show archived'}</button><button className="btn primary" onClick={() => s.open(null)}>New session</button></header>
      <div className="row filters">
        <input className="search grow" type="search" aria-label="Search sessions" placeholder="Search titles, questions and answers" value={typed} onChange={e => setTyped(e.target.value)} />
        {detailed && <select aria-label="Show" value={only} onChange={e => setOnly(e.target.value as typeof only)}><option value="all">All</option><option value="working">Working now</option><option value="idle">Not working</option></select>}
        <select aria-label="Sort by" value={sort} onChange={e => setSort(e.target.value as Sort)}><option value="activity">Last activity</option><option value="name">Name</option>{detailed && <><option value="status">Working first</option><option value="tokens">Tokens</option><option value="cost">Cost</option></>}</select>
      </div>
      {error && <p className="error">{error}</p>}
      {editing && data?.sessions.find(r => r.id === editing) && <Settings row={data.sessions.find(r => r.id === editing)!} close={() => setEditing(null)} />}
      <div className="manager" role="table" aria-label="Sessions">
        {rows.length > 0 && <div className="mrow head" role="row"><span /><span>Name</span><span>Model</span><span>Folder</span><span>Status</span><span title="Tokens per second of its last model call">tok/s</span><span>Tokens</span><span>Cost</span><span title="Windows and terminals that have it open">Open in</span><span>Last activity</span><span /></div>}
        {rows.map(row => {
          const busy = WORKING.includes(row.status ?? '')
          const folder = row.workspace_id ? s.workspaces.find(w => w.id === row.workspace_id) : undefined
          const provider = row.model?.split('/')[0]
          return (
            <div className={`mrow${busy ? ' working' : ''}`} role="row" key={row.id}>
              <Status row={row} />
              <button className="name" onClick={() => s.open(row.id)} title={row.title}><b className="cut">{row.title}</b><small>{row.turns} message{row.turns === 1 ? '' : 's'}</small></button>
              <span className="cut" title={row.model ?? 'Chosen for each request'}>{row.model ? modelTitle(row.model) : 'Automatic'}{provider && <small> · {provider}</small>}</span>
              <span className="cut" title={folder?.path}>{folder?.name ?? ''}{row.settings?.worktree && <small> · {row.settings.worktree.branch}</small>}</span>
              <span className="cut" title={row.queue ?? undefined}>{(row.status ?? row.last_status ?? (row.turns ? '' : 'empty')).replaceAll('_', ' ')}{row.queue && <small> · {row.queue}</small>}</span>
              <span>{row.usage?.tokens_per_second ? row.usage.tokens_per_second.toFixed(0) : ''}</span>
              <span>{row.usage && row.usage.input_tokens + row.usage.output_tokens ? short(row.usage.input_tokens + row.usage.output_tokens) : ''}</span>
              <span>{row.usage?.cost != null ? dollars(row.usage.cost) : ''}</span>
              <span className="cut" title={row.clients?.map(c => `${c.kind}${c.name ? ` (${c.name})` : ''}`).join(', ')}>{row.clients?.length ? row.clients.map(c => c.kind).join(', ') : ''}</span>
              <span>{ago(row.updated_at)}</span>
              <span className="acts">
                {busy && row.task_id && <button className="icon" aria-label={`Stop ${row.title}`} title="Stop what it does now" onClick={() => stop(row)}><Square /></button>}
                {s.openTab && <button className="icon" aria-label="Open in a new tab" title="Open in a new tab" onClick={() => s.openTab!(row.id)}><ExternalLink /></button>}
                {s.openTab && <button className="icon" aria-label="Open beside" title="Open beside the pane in front" onClick={() => s.openTab!(row.id, true)}><Columns2 /></button>}
                {s.can('session_settings') && <button className={editing === row.id ? 'icon on' : 'icon'} aria-label="Settings" title="Settings of this session" onClick={() => setEditing(editing === row.id ? null : row.id)}><SlidersHorizontal /></button>}
                <button className={row.pinned ? 'icon on' : 'icon'} aria-label={row.pinned ? 'Unpin' : 'Pin'} title={row.pinned ? 'Unpin' : 'Pin'} onClick={() => change(row.id, { pinned: !row.pinned })}><Pin /></button>
                <button className="icon" aria-label={archived ? 'Restore' : 'Archive'} title={archived ? 'Restore' : 'Archive'} onClick={() => change(row.id, { archived: !archived })}>{archived ? <ArchiveRestore /> : <Archive />}</button>
                {s.can('delete_session') && <button className="icon" aria-label="Delete" title="Delete" onClick={() => remove(row)}><Trash2 /></button>}
              </span>
            </div>
          )
        })}
      </div>
      {data && !rows.length && <div className="empty">{query ? 'Nothing matches.' : archived ? 'No archived sessions.' : only !== 'all' ? 'None of them.' : 'No sessions yet.'}</div>}
    </div>
  )
}

/** What one session does differently from the others: kept with the session, used from its next message on. */
function Settings({ row, close }: { row: SessionRow; close: () => void }) {
  const s = useShared()
  const [values, setValues] = useState<SessionSettings>(row.settings ?? {})
  const [branch, setBranch] = useState('')
  const [busy, setBusy] = useState(false)
  const modes = s.info?.modes ?? {}
  const save = () => {
    const { worktree: _, ...kept } = values
    const settings = Object.fromEntries(Object.entries(kept).filter(([, v]) => v !== undefined && v !== ''))
    active.patch(`/sessions/${row.id}`, { settings }).then(() => { changed('/sessions'); close() }, s.fail)
  }
  const worktree = () => {
    setBusy(true)
    active.post(`/sessions/${row.id}/worktree`, branch.trim() ? { branch: branch.trim() } : {})
      .then(() => { changed('/sessions'); changed('/workspaces'); close() }, s.fail).finally(() => setBusy(false))
  }
  return (
    <section className="panel session-settings" aria-label={`Settings of ${row.title}`}>
      <h3>Settings of {row.title}</h3>
      <Field label="Instructions for this session" hint="Added to the assistant's own, for this session only.">
        <textarea rows={3} value={values.instructions ?? ''} onChange={e => setValues({ ...values, instructions: e.target.value })} />
      </Field>
      <Switch label="Memory" hint="Off: this session neither reads nor adds to what is remembered." value={values.memory !== false} set={on => setValues({ ...values, memory: on ? undefined : false })} />
      {Object.keys(modes).length > 0 && <Field label="Permission mode" hint="Instead of the folder's mode, for this session only.">
        <select value={values.mode ?? ''} onChange={e => setValues({ ...values, mode: e.target.value || undefined })}>
          <option value="">The folder's own</option>
          {Object.entries(modes).map(([name, text]) => <option key={name} value={name}>{name}: {text}</option>)}
        </select>
      </Field>}
      <div className="row"><button className="btn primary" onClick={save}>Save</button><button className="btn" onClick={close}>Cancel</button></div>
      {s.can('worktree') && row.workspace_id && !row.settings?.worktree && <>
        <h3>Own worktree</h3>
        <p className="soft">The same Git repository on a branch of its own, in a folder of its own: two sessions then never change each other's files.</p>
        <div className="row"><input aria-label="Branch" placeholder={`xnloom/${row.id.slice(0, 8)}`} value={branch} onChange={e => setBranch(e.target.value)} /><button className="btn" disabled={busy} onClick={worktree}>Make a worktree</button></div>
      </>}
      {row.settings?.worktree && <p className="soft">Works in its own worktree on the branch {row.settings.worktree.branch}, in {row.settings.worktree.path}.</p>}
    </section>
  )
}
