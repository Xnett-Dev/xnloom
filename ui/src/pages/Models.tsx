import { Trash2 } from 'lucide-react'
import { useState } from 'react'
import { type Info, type Provider, changed, isDevice, local, useData } from '../api'
import { Field, Switch, openPage } from '../parts'
import { modelTitle, short, useShared } from '../state'
import { NAME } from '../brand'

const blank = { name: '', kind: 'ollama', base_url: '', secret: '', context: '' }
type Found = { kind: string; base_url: string; label: string; models: number; examples: string[] }
type Profile = { name: string; title: string; version: string; origin: string; context: number | null; sampling: Record<string, number>; prompt: string; source: string }
type Profiles = { profiles: Profile[]; sources: { source: string; version: string | null; profiles: number }[]; problems: string[]; models: Record<string, string> }

/** Elsewhere (Settings) a button opens Models with the form to add a provider already open. */
let addNext = false
export const addProvider = (go: (page: 'models') => void) => { addNext = true; go('models') }

export default function Models() {
  const s = useShared()
  const manager = !s.remote && !isDevice()     // providers are set up on the computer itself
  const [form, setForm] = useState<typeof blank | null>(() => { const open = addNext && manager; addNext = false; return open ? blank : null })
  const [tested, setTested] = useState<Record<string, string>>({})
  const [link, setLink] = useState('')
  const kinds = useData<Info>('/info', local).data?.provider_kinds ?? {}
  const done = () => changed('/settings', '/models')
  const settings = (values: object) => local.patch('/settings', values).then(done, s.fail)
  /** The user signs in in the browser; this asks until it is finished there. */
  const signIn = async (name: string) => {
    const path = `/settings/providers/${name}/sign-in`
    const tell = (text: string, url = '') => { setTested(t => ({ ...t, [name]: text })); setLink(url) }
    const { url } = await local.post(path, {})
    openPage(url)
    tell('Continue in your browser.', url)
    for (;;) {
      await new Promise(r => setTimeout(r, 1000))
      const now = await local.get(path)
      if (now.state === 'waiting') continue
      tell(now.state === 'done' ? 'Signed in' : `Not signed in: ${now.problem}`)
      done()
      return
    }
  }
  const save = async () => {
    if (!form) return
    const old = s.settings.providers.find(p => p.name === form.name)
    const { notice } = await local.put(`/settings/providers/${form.name}`, { kind: form.kind, base_url: form.base_url.trim() || null, context: Number(form.context) || 0, enabled: old?.enabled ?? true, local: old?.kind === form.kind && (old.base_url ?? '') === form.base_url.trim() ? old.local : null, ...(form.secret ? { secret: form.secret } : {}) })
    setForm(null)
    done()
    if (notice) s.fail(notice)
    if (kinds[form.kind]?.sign_in) signIn(form.name).catch(s.fail); else test(form.name)
  }
  const test = async (name: string) => {
    setTested(t => ({ ...t, [name]: 'Asking…' }))
    const answer = await local.post(`/settings/providers/${name}/test`).catch(e => ({ ok: false, problem: e.message }))
    setTested(t => ({ ...t, [name]: answer.ok ? `Answers with ${answer.models.length} model${answer.models.length === 1 ? '' : 's'}` : answer.problem }))
  }
  const toggle = (p: Provider) => local.put(`/settings/providers/${p.name}`, { kind: p.kind, base_url: p.base_url, context: p.context, local: p.local, enabled: !p.enabled }).then(done, s.fail)
  const remove = (p: Provider) => { if (confirm(kinds[p.kind]?.sign_in ? `Sign out of ${p.name} and remove it?` : `Remove ${p.name} and its stored key?`)) local.remove(`/settings/providers/${p.name}`).then(r => { done(); if (r.notice) s.fail(r.notice) }, s.fail) }
  // Model servers already running on the harness's computer that are not added yet. Asked again after every change.
  const found = useData<{ found: Found[] }>(!manager ? null : '/settings/providers/found', local).data?.found ?? []
  const adopt = (f: Found) => {
    const base = f.kind === 'openai-compatible' ? f.label.split(' ')[0].toLowerCase() : f.kind
    let name = base
    for (let n = 2; s.settings.providers.some(p => p.name === name); n++) name = `${base}-${n}`
    local.put(`/settings/providers/${name}`, { kind: f.kind, base_url: f.base_url }).then(() => { done(); changed('/settings/providers/found'); test(name) }, s.fail)
  }
  const kind = form && kinds[form.kind]
  const profiles = useData<Profiles>(!manager ? null : '/profiles', local).data
  const [source, setSource] = useState<string | null>(null)
  const profileDone = () => changed('/profiles', '/models')
  const install = () => source && local.post('/profiles', { source: source.trim() }).then(() => { setSource(null); profileDone() }, s.fail)
  const refetch = () => local.post('/profiles/update', {}).then(profileDone, s.fail)
  const [allProfiles, setAllProfiles] = useState(false)
  const usedBy = (p: Profile) => Object.entries(profiles?.models ?? {}).filter(([, label]) => label === `${p.name} ${p.version}`).map(([m]) => m)
  // The profiles of the models you have come first; the others are there when asked for.
  const inUse = (profiles?.profiles ?? []).filter(p => usedBy(p).length > 0)
  const shownProfiles = allProfiles || !inUse.length ? profiles?.profiles ?? [] : inUse
  const hiddenProfiles = (profiles?.profiles.length ?? 0) - shownProfiles.length
  const drop = (from: string) => { if (confirm(`Remove the profiles installed from ${from}?`)) local.post('/profiles/remove', { source: from }).then(profileDone, s.fail) }
  return (
    <div className="page">
      <header><h1 className="grow">Models</h1><button className="btn" onClick={() => s.go('compare')}>Compare models</button>{manager && <button className="btn primary" onClick={() => setForm(form ? null : blank)}>Add a provider</button>}</header>
      <p>{s.remote ? `These are the models ${s.profile.name} offers. It decides how they are run.` : 'Use models on this computer, on your own network or from a service. Conversations go only to the model that answers.'}</p>
      {manager && form && <form className="form" onSubmit={e => { e.preventDefault(); save().catch(s.fail) }}>
        <div className="two">
          <Field label="Kind"><select value={form.kind} onChange={e => setForm({ ...form, kind: e.target.value })}>{Object.entries(kinds).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</select></Field>
          <Field label="Name"><input required pattern="[a-z0-9][a-z0-9._\-]*" title="Lower-case letters, digits, dots and dashes" value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder={form.kind} /></Field>
          {kind?.sign_in ? <p className="soft">Uses the plan you already pay for, with the limits it has. You can set a limit for {NAME} in <a href="https://chatgpt.com/settings/usage" onClick={e => { e.preventDefault(); openPage('https://chatgpt.com/settings/usage') }}>ChatGPT’s settings</a>. Conversations with these models go to OpenAI.</p> : <>
          <Field label="Address"><input type="url" required={!kind?.base_url} value={form.base_url} onChange={e => setForm({ ...form, base_url: e.target.value })} placeholder={kind?.base_url ?? 'http://…/v1'} /></Field>
          <Field label={kind?.needs_key ? 'API key' : 'API key (if it needs one)'} hint="Kept in your system’s keyring when there is one."><input type="password" autoComplete="off" value={form.secret} onChange={e => setForm({ ...form, secret: e.target.value })} /></Field></>}
          <Field label="Context window" hint="Tokens. Empty: what the server says."><input type="number" min={0} value={form.context} onChange={e => setForm({ ...form, context: e.target.value })} /></Field>
        </div>
        <div className="row"><button className="btn primary">{kind?.sign_in ? 'Continue with ChatGPT' : 'Save and test'}</button><button type="button" className="btn" onClick={() => setForm(null)}>Cancel</button></div>
      </form>}
      {link && <p>If no page opened, <a href={link} onClick={e => { e.preventDefault(); openPage(link) }}>open the sign-in page</a>.</p>}
      {manager && found.length > 0 && <section className="found" aria-label="Found on this computer"><h3>Found on this computer</h3>
        <div className="list">{found.map(f => <div className="item" key={f.base_url}><div className="grow"><b>{f.label}</b><small>{f.base_url} · {f.models} model{f.models === 1 ? '' : 's'}{f.examples.length > 0 && `: ${f.examples.slice(0, 3).join(', ')}`}</small></div>
          <span className="badge green">Local</span><button className="btn primary" onClick={() => adopt(f)}>Add</button></div>)}</div></section>}
      {manager && <div className="list">
        {s.settings.providers.map(p => (
          <div className="item" key={p.name}>
            <button className="grow" onClick={() => setForm({ name: p.name, kind: p.kind, base_url: p.base_url ?? '', secret: '', context: p.context ? String(p.context) : '' })}><b>{p.name}</b>
              <small>{kinds[p.kind]?.label ?? p.kind} · {p.base_url ?? kinds[p.kind]?.base_url}{p.has_key && (kinds[p.kind]?.sign_in ? ' · signed in' : ' · key stored')}</small>
              {s.modelProblems[p.name] && <small className="error">{s.modelProblems[p.name]}</small>}{tested[p.name] && <small className="soft">{tested[p.name]}</small>}</button>
            <span className={p.is_local ? 'badge green' : 'badge'}>{p.is_local ? 'Local' : 'Remote service'}</span>
            {kinds[p.kind]?.sign_in && <button className="btn" onClick={() => signIn(p.name).catch(s.fail)}>{p.has_key ? 'Sign in again' : 'Sign in'}</button>}
            <button className="btn" onClick={() => test(p.name)}>Test</button>
            <input type="checkbox" role="switch" aria-label={`Use ${p.name}`} checked={p.enabled} onChange={() => toggle(p)} />
            <button className="icon" aria-label={`Remove ${p.name}`} title="Remove" onClick={() => remove(p)}><Trash2 /></button>
          </div>
        ))}
        {!s.settings.providers.length && !form && <div className="empty">No model provider yet.<button className="btn primary" onClick={() => setForm(blank)}>Add one</button></div>}
      </div>}
      <h3>Available now</h3>
      <div className="list">
        {s.models.map(m => (
          <div className="item" key={m.name}>
            <div className="grow"><b>{m.id}</b><small>{m.provider}{m.context && ` · ${short(m.context)} context`}{m.vision && ' · sees pictures'}{m.tools === false && ' · no tools'}{m.tokens_per_second && ` · ${m.tokens_per_second.toFixed(0)} tokens/s`}{m.price && !m.local && ` · $${m.price[0]} in, $${m.price[1]} out per million tokens`}{m.success !== null && ` · ${Math.round(m.success * 100)} % of your tasks completed`}{m.cached ? ` · ${Math.round(m.cached * 100)} % of input from its prompt cache` : ''}</small></div>
            <span className={m.local ? 'badge green' : 'badge'}>{m.local ? 'Local' : 'Remote service'}</span>
            <button className="btn" onClick={() => { s.pickModel(m.name); s.open(null) }}>Use</button>
          </div>
        ))}
        {!s.models.length && <div className="empty">No model answers right now.</div>}
      </div>
      {profiles && <section aria-label="Model profiles"><div className="row heading"><h3 className="grow">Model profiles</h3>
          {profiles.sources.length > 0 && <button className="btn" onClick={refetch} title="Fetch the installed profiles again from where they came from">Update</button>}
          <button className="btn" onClick={() => setSource(source === null ? '' : null)}>Add profiles</button></div>
        <p className="soft">What is known to work best with each family of models: the window it was trained for and the sampling its publisher recommends, sent only to models on your own hardware. They are updated apart from {NAME}.</p>
        {source !== null && <form className="form" onSubmit={e => { e.preventDefault(); install() }}>
          <Field label="From" hint="A folder, or the https address of a Git repository."><input required value={source} onChange={e => setSource(e.target.value)} placeholder="https://github.com/…" /></Field>
          <div><button className="btn primary">Install</button></div></form>}
        <div className="list">{shownProfiles.map(p => {
          const using = usedBy(p)
          return <div className="item" key={p.name}><div className="grow"><b>{p.title}</b><small>{p.version}{p.context && ` · ${short(p.context)} context`}{Object.keys(p.sampling).length > 0 && ` · ${Object.entries(p.sampling).map(([k, v]) => `${k} ${v}`).join(', ')}`}{using.length > 0 && ` · used by ${using.join(', ')}`}</small></div>
            <span className="badge">{p.origin === 'built-in' ? 'Built in' : 'Installed'}</span></div>
        })}
          {hiddenProfiles > 0 && <button className="item more" onClick={() => setAllProfiles(true)}>Show all {profiles.profiles.length} profiles</button>}
          {profiles.sources.map(f => <div className="item" key={f.source}><div className="grow"><b>{f.source}</b><small>{f.profiles} profile{f.profiles === 1 ? '' : 's'}{f.version && ` · ${f.version}`}</small></div>
            <button className="icon" aria-label={`Remove the profiles from ${f.source}`} title="Remove" onClick={() => drop(f.source)}><Trash2 /></button></div>)}
          {profiles.problems.map(p => <div className="item" key={p}><small className="error">Not used: {p}</small></div>)}
          {!profiles.profiles.length && <div className="empty">No model profiles.</div>}</div></section>}
      {manager && <><h3>Choosing a model</h3>
        <div className="form">
          <Field label="For new sessions" hint="Automatic looks at what the request needs and how well each model has done on yours."><select value={s.settings.default_model} onChange={e => settings({ default_model: e.target.value })}><option value="auto">Automatic</option>{s.models.map(m => <option key={m.name} value={m.name}>{modelTitle(m.name)} ({m.provider})</option>)}</select></Field>
          <Switch label="Only local models" hint="Nothing is sent to a remote service, also when you ask for one of its models." value={s.settings.local_only} set={local_only => settings({ local_only })} />
          <Switch label="Prefer local models" value={s.settings.prefer_local} set={prefer_local => settings({ prefer_local })} />
          <Field label="Most a remote model may cost" hint="Dollars per million tokens, for the automatic choice. Empty: no limit. Prices come from the provider when it gives them."><input type="number" min={0} step="0.1" defaultValue={s.settings.max_cost ?? ''} onBlur={e => { const v = e.target.value.trim(); if (v !== String(s.settings.max_cost ?? '')) settings({ max_cost: v === '' ? null : Number(v) }) }} /></Field>
        </div></>}
    </div>
  )
}
