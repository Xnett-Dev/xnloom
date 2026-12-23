import { Download, Pencil, Trash2, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { type Fact, active, changed, isDevice, useData } from '../api'
import { Field } from '../parts'
import { useShared } from '../state'
import { NAME } from '../brand'

const SCOPES: Record<string, string> = { user: 'About you, for every assistant', agent: 'For one assistant', workspace: 'For one project', session: 'For one session' }

export default function Memory() {
  const s = useShared()
  const { data, error } = useData<{ memory: Fact[] }>('/memory')
  const [query, setQuery] = useState('')
  const [form, setForm] = useState<{ id?: string; key: string; content: string } | null>(null)
  const file = useRef<HTMLInputElement>(null)
  const done = () => changed('/memory')
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const facts = (data?.memory ?? []).filter(f => words.every(w => `${f.key} ${f.content}`.toLowerCase().includes(w)))
  const save = () => {
    const { id, key, content } = form!
    return (id ? active.patch(`/memory/${id}`, { key, content }) : active.post('/memory', { key, content })).then(() => { setForm(null); done() }, s.fail)
  }
  const download = () => {
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([JSON.stringify(data!.memory, null, 2)], { type: 'application/json' }))
    link.download = 'xnloom-memory.json'
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  }
  const load = async (chosen: File) => {
    const rows = JSON.parse(await chosen.text())
    const answer = await active.post('/memory/import', { memory: Array.isArray(rows) ? rows : rows.memory })
    done()
    if (answer.refused?.length) s.fail(`${answer.saved} saved, ${answer.refused.length} refused`)
  }
  const where = (f: Fact) => f.scope === 'workspace' ? s.workspaces.find(w => w.id === f.scope_id)?.name : f.scope === 'agent' ? f.scope_id : ''
  if (!s.can('memory')) return <div className="page"><header><h1>Memory</h1></header><div className="empty">{s.profile.name} does not show its memory here.</div></div>
  return (
    <div className="page">
      <header><h1 className="grow">Memory</h1>
        {!s.remote && !isDevice() && <><button className="btn" onClick={() => file.current!.click()}><Upload />Import</button><button className="btn" disabled={!data?.memory.length} onClick={download}><Download />Export</button></>}
        <button className="btn primary" onClick={() => setForm({ key: '', content: '' })}>Add a fact</button></header>
      <input ref={file} type="file" hidden accept="application/json,.json" onChange={e => { const f = e.target.files![0]; if (f) load(f).catch(s.fail); e.target.value = '' }} />
      <p>What {NAME} remembers between sessions. Facts that fit a request are sent along to the model that answers it.</p>
      {form && <form className="form" onSubmit={e => { e.preventDefault(); save() }}>
        <Field label="What it is about"><input required maxLength={120} value={form.key} onChange={e => setForm({ ...form, key: e.target.value })} /></Field>
        <Field label="The fact"><textarea required maxLength={4000} rows={3} value={form.content} onChange={e => setForm({ ...form, content: e.target.value })} /></Field>
        <div className="row"><button className="btn primary">Save</button><button type="button" className="btn" onClick={() => setForm(null)}>Cancel</button></div>
      </form>}
      <input className="search" type="search" aria-label="Search memory" placeholder="Search memory" value={query} onChange={e => setQuery(e.target.value)} />
      {error && <p className="error">{error}</p>}
      {Object.entries(SCOPES).map(([scope, title]) => {
        const rows = facts.filter(f => f.scope === scope)
        return rows.length > 0 && <section key={scope}><h3>{title}</h3><div className="list">{rows.map(f => (
          <div className="item" key={f.id}>
            <div className="grow"><b>{f.key}</b><small className="soft">{f.content}</small><small>{[where(f), f.source === 'user' ? 'written by you' : 'saved by the assistant', f.uses ? `used ${f.uses} time${f.uses === 1 ? '' : 's'}` : ''].filter(Boolean).join(' · ')}</small></div>
            <button className="icon" aria-label={`Edit ${f.key}`} title="Edit" onClick={() => setForm({ id: f.id, key: f.key, content: f.content })}><Pencil /></button>
            <button className="icon" aria-label={`Forget ${f.key}`} title="Forget" onClick={() => active.remove(`/memory/${f.id}`).then(done, s.fail)}><Trash2 /></button>
          </div>))}</div></section>
      })}
      {data && !facts.length && <div className="empty">{query ? 'Nothing matches.' : 'Nothing is remembered yet.'}</div>}
    </div>
  )
}
