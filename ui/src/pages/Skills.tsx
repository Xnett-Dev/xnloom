import { ChevronDown, ChevronRight, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { type Skill, active, changed, isDevice, useData } from '../api'
import { Field, Text } from '../parts'
import { useShared } from '../state'

export default function Skills() {
  const s = useShared()
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState('')
  const [source, setSource] = useState('')
  const [adding, setAdding] = useState(false)
  const [busy, setBusy] = useState(false)
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const shown = s.skills.filter(k => words.every(w => `${k.name} ${k.description}`.toLowerCase().includes(w)))
  const install = () => {
    setBusy(true)
    active.post('/skills', { source }).then(() => { setSource(''); setAdding(false); changed('/skills') }, s.fail).finally(() => setBusy(false))
  }
  const [said, setSaid] = useState('')
  const update = () => {
    setBusy(true)
    active.post('/skills/update', {}).then(({ updated }: { updated: { name: string; before: string | null; after: string | null; error?: string }[] }) => {
      changed('/skills')
      const failed = updated.filter(u => u.error)
      const news = updated.filter(u => !u.error && u.before !== u.after)
      const told = updated.length ? (news.length ? `Updated: ${news.map(u => `${u.name} ${u.after ?? ''}`.trim()).join(', ')}.` : failed.length ? '' : 'Every skill is up to date.') : 'No skill has a source to be fetched from again.'
      setSaid([told, ...failed.map(u => `${u.name} was not updated: ${u.error}`)].filter(Boolean).join(' '))
    }, s.fail).finally(() => setBusy(false))
  }
  const facts = (k: Skill) => [k.label && `v${k.label}`, k.author && `by ${k.author}`, k.license, k.permissions?.length && `needs ${k.permissions.join(', ')}`,
    k.requires?.length && `builds on ${k.requires.join(', ')}`, k.dependencies?.length && `uses ${k.dependencies.join(', ')}`].filter(Boolean).join(' · ')
  const remove = (k: Skill) => { if (confirm(`Delete the skill ${k.name}?`)) active.remove(`/skills/${k.name}`).then(() => changed('/skills'), s.fail) }
  return (
    <div className="page">
      <header><h1 className="grow">Skills</h1>{!s.remote && !isDevice() && <><button className="btn" disabled={busy} onClick={update} title="Fetch the skills again from where they came from">Update</button><button className="btn primary" onClick={() => setAdding(!adding)}>Add skills</button></>}</header>
      {said && <p className="note" role="status">{said}</p>}
      <p>A skill is a working procedure the assistant follows when a request fits it. It cannot give itself new permissions.</p>
      {adding && <form className="form" onSubmit={e => { e.preventDefault(); install() }}>
        <Field label="From" hint="A folder or .zip on this computer, or the address of a Git repository. Read a skill before you trust it: it tells the assistant what to do."><input required value={source} onChange={e => setSource(e.target.value)} placeholder="https://github.com/…" /></Field>
        <div><button className="btn primary" disabled={busy}>{busy && <i className="busy" />}Add</button></div>
      </form>}
      <input className="search" type="search" aria-label="Search skills" placeholder="Search skills" value={query} onChange={e => setQuery(e.target.value)} />
      <div className="list">
        {shown.map(k => (
          <div className="item wrap" key={k.name}>
            {open === k.name ? <ChevronDown /> : <ChevronRight />}
            <button className="grow" aria-expanded={open === k.name} onClick={() => setOpen(open === k.name ? '' : k.name)}><b>{k.name}</b><small>{k.error ? <span className="error">{k.error}</span> : k.description}</small>{facts(k) && <small className="dim">{facts(k)}</small>}{!!k.missing?.length && <small className="error">Missing: {k.missing.join(', ')}</small>}</button>
            <span className="badge">{k.source}</span>
            {!s.remote && !isDevice() && <input type="checkbox" role="switch" aria-label={`Use ${k.name}`} checked={k.enabled} disabled={!!k.error} onChange={e => active.patch(`/skills/${k.name}`, { enabled: e.target.checked }).then(() => changed('/skills'), s.fail)} />}
            {!s.remote && !isDevice() && k.source !== 'built-in' && <button className="icon" aria-label={`Delete ${k.name}`} title="Delete" onClick={() => remove(k)}><Trash2 /></button>}
            {open === k.name && <Body name={k.name} />}
          </div>
        ))}
      </div>
      {!shown.length && <div className="empty">{query ? 'Nothing matches.' : 'No skills yet.'}</div>}
    </div>
  )
}

function Body({ name }: { name: string }) {
  const { data, error } = useData<{ body?: string; files?: Record<string, string>; warnings?: string[] }>(`/skills/${encodeURIComponent(name)}`)
  return <div className="open">
    {error && <p className="error">{error}</p>}
    {data?.warnings?.map((w, i) => <p className="note" key={i}>{w}</p>)}
    {data && <Text text={data.body ?? ''} />}
    {Object.entries(data?.files ?? {}).map(([file, text]) => <details key={file}><summary className="mono">{file}</summary><pre className="out">{text}</pre></details>)}
  </div>
}
