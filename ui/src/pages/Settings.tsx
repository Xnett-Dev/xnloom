import { Trash2 } from 'lucide-react'
import { Fragment, useState } from 'react'
import { type Agent, changed, isDevice, local, useData } from '../api'
import { DENSITIES, LIMITS, type Look, THEMES, type Theme, resetLook, setLook, useLook } from '../appearance'
import { Field, Switch } from '../parts'
import { KEYS, modelTitle, useShared } from '../state'
import { NAME } from '../brand'
import Devices from './Devices'
import { addProvider } from './Models'
import LoomiSection from '../loomi/Settings'

/** The parts of this page, in their order, for the index at its top. */
const PARTS: [string, string][] = [['appearance', 'Appearance'], ['loomi', 'Loomi'], ['devices', 'Devices'], ['connections', 'Connections'], ['assistants', 'Assistants'],
  ['tool-servers', 'Tool servers'], ['web-search', 'Web search'], ['pictures', 'Pictures'], ['keyboard', 'Keyboard']]

const slug = (title: string) => title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60)

export default function Settings() {
  const s = useShared()
  const device = isDevice()     // another device of yours: what starts programs on the computer is changed there only
  const { data: mcp } = useData<{ servers: { name: string; status: string; error: string | null; tools: string[] }[] }>('/mcp', local, 10_000)
  const [agent, setAgent] = useState<Agent | null>(null)
  const [profile, setProfile] = useState<{ name: string; url: string; user: string; secret: string } | null>(null)
  const [server, setServer] = useState<{ name: string; where: string; secret: string } | null>(null)
  const [search, setSearch] = useState({ service: s.settings.search ?? '', url: s.settings.search_url ?? '', key: '' })
  const [tried, setTried] = useState('')
  const services = s.settings.search_services ?? []
  const chosen = services.find(x => x.name === search.service)
  const saveSearch = () => local.patch('/settings', { search: search.service, ...(chosen?.needs_address ? { search_url: search.url.trim() } : {}), ...(search.key ? { search_key: search.key } : {}) })
    .then(() => { setSearch({ ...search, key: '' }); setTried(''); done() }, s.fail)
  const trySearch = () => {
    setTried('Searching…')
    local.post('/search', { query: `${NAME} AI harness` }).then(
      (r: { service: string; results: { title: string }[] }) => setTried(`${r.service} found ${r.results.length} ${r.results.length === 1 ? 'page' : 'pages'}${r.results[0] ? `, first: ${r.results[0].title}` : ''}.`),
      (e: Error) => setTried(e.message))
  }
  const done = () => changed('/settings', '/mcp', '/tools', '/models')
  const put = (kind: string, name: string, row: object, after: () => void) => local.put(`/settings/${kind}/${encodeURIComponent(name)}`, row).then(() => { after(); done() }, s.fail)
  const remove = (kind: string, name: string, what: string) => { if (confirm(`Remove ${what}?`)) local.remove(`/settings/${kind}/${encodeURIComponent(name)}`).then(done, s.fail) }
  const ssh = !!profile?.url.trim().startsWith('ssh://')
  const saveProfile = () => {
    const { name, url, user, secret } = ssh ? { ...profile!, user: '', secret: '' } : profile!
    if (!user) return put('profiles', name, { url, ...(secret ? { secret } : {}) }, () => setProfile(null))
    local.post(`/settings/profiles/${encodeURIComponent(name)}/login`, { url, user, password: secret }).then(() => { setProfile(null); done() }, s.fail)
  }
  const saveServer = () => {
    const { name, where, secret } = server!
    const address = /^https?:/.test(where.trim())
    put('mcp', name, { ...(address ? { url: where.trim() } : { command: where.trim().split(/\s+/) }), ...(secret ? { secret } : {}) }, () => setServer(null))
  }
  return (
    <div className="page">
      <header><h1>Settings</h1></header>
      <nav className="toc" aria-label="Parts of the settings">{PARTS.filter(([id]) => !(device && ['web-search', 'pictures'].includes(id)) && !(id === 'pictures' && !s.can('image_tools'))).map(([id, title], i) =>
        <Fragment key={id}>{i > 0 && <span className="dim" aria-hidden> · </span>}<button type="button" className="link" onClick={() => document.getElementById(`settings-${id}`)?.scrollIntoView({ block: 'start', behavior: 'smooth' })}>{title}</button></Fragment>)}</nav>

      <Appearance />
      <LoomiSection />

      <Devices />

      <div className="row"><h3 className="grow" id="settings-connections">Connections</h3>{!device && <button className="btn" onClick={() => setProfile(profile ? null : { name: '', url: '', user: '', secret: '' })}>Add a connection</button>}</div>
      <p className="soft">Use a harness on another machine, with its models, memory and tools. This computer’s own stays as it is.</p>
      {!device && !s.remote && <div className="row"><p className="soft grow">To use OpenAI, Claude, Gemini or another AI service directly, add it as a model provider.</p>
        <button className="btn" onClick={() => addProvider(s.go)}>Add a model provider</button></div>}
      {profile && <form className="form" onSubmit={e => { e.preventDefault(); saveProfile() }}>
        <div className="two"><Field label="Name"><input required value={profile.name} onChange={e => setProfile({ ...profile, name: e.target.value })} /></Field>
          <Field label="Address" hint={ssh ? `${NAME} on that computer, over SSH with your own keys. It is started there when it is not running.` : `Or ssh://you@computer for ${NAME} on a computer you reach with SSH.`}><input required type="url" placeholder="https://harness.example.org" value={profile.url} onChange={e => setProfile({ ...profile, url: e.target.value })} /></Field></div>
        {!ssh && <div className="two"><Field label="User name" hint="Leave it empty to use an access token made in that harness."><input autoComplete="off" value={profile.user} onChange={e => setProfile({ ...profile, user: e.target.value })} /></Field>
          <Field label={profile.user ? 'Password' : 'Access token'} hint={profile.user ? 'Used once to sign in, and not kept.' : 'Kept in your system’s keyring when there is one.'}><input type="password" autoComplete="off" required={!!profile.user} value={profile.secret} onChange={e => setProfile({ ...profile, secret: e.target.value })} /></Field></div>}
        <div><button className="btn primary">{profile.user ? 'Sign in' : 'Save'}</button></div>
      </form>}
      <div className="list">{s.settings.profiles.map(p => (
        <div className="item" key={p.name}><div className="grow"><b>{p.name}</b><small>{p.url === 'local' ? 'This computer' : p.user ? `${p.user} at ${p.url}` : p.url}</small></div>
          {p.user && !device && <button className="btn" onClick={() => setProfile({ name: p.name, url: p.url, user: p.user!, secret: '' })}>Sign in again</button>}
          {p.url !== 'local' && (!device && p.name === s.profile.name && (s.info?.channels?.length ?? 0) > 1
            ? <select aria-label={`Harness of ${p.name}`} title="Which of its harnesses answers" value={p.channel} onChange={e => put('profiles', p.name, { url: p.url, user: p.user, channel: e.target.value }, () => changed('/info'))}>{s.info!.channels!.map(c => <option key={c} value={c}>{c}</option>)}</select>
            : p.channel !== 'stable' && <span className="badge amber" title={p.name === s.profile.name ? 'This harness has no such channel; its own answers' : undefined}>{p.channel}</span>)}
          {p.name === s.profile.name ? <span className="badge green">In use</span> : <button className="btn" onClick={() => s.connect(p.name)}>Use</button>}
          {p.url !== 'local' && !device && <button className="icon" aria-label={`Remove ${p.name}`} title="Remove" onClick={() => remove('profiles', p.name, `${p.name} and its token`)}><Trash2 /></button>}</div>))}</div>

      <div className="row"><h3 className="grow" id="settings-assistants">Assistants on this computer</h3>{!device && <button className="btn" onClick={() => setAgent({ name: '', title: '', instructions: '', model: 'auto', local_only: false, tools: null })}>New assistant</button>}</div>
      {agent && <form className="form" onSubmit={e => { e.preventDefault(); const { name, ...row } = agent; put('agents', name || slug(agent.title), row, () => setAgent(null)) }}>
        <div className="two"><Field label="Name"><input required value={agent.title} onChange={e => setAgent({ ...agent, title: e.target.value })} /></Field>
          <Field label="Model"><select value={agent.model} onChange={e => setAgent({ ...agent, model: e.target.value })}><option value="auto">Automatic</option>{agent.model !== 'auto' && !s.models.some(m => m.name === agent.model) && <option value={agent.model}>{agent.model}</option>}{!s.remote && s.models.map(m => <option key={m.name} value={m.name}>{modelTitle(m.name)}</option>)}</select></Field></div>
        <Field label="Personality and instructions"><textarea rows={5} value={agent.instructions} onChange={e => setAgent({ ...agent, instructions: e.target.value })} /></Field>
        <Switch label="Only local models" hint="Its conversations are never sent to a remote service." value={agent.local_only} set={local_only => setAgent({ ...agent, local_only })} />
        <div className="row"><button className="btn primary">Save</button><button type="button" className="btn" onClick={() => setAgent(null)}>Cancel</button></div>
      </form>}
      <div className="list">{s.settings.agents.map(a => (
        <div className="item" key={a.name}><button className="grow" disabled={device} onClick={() => setAgent(a)}><b>{a.title}</b><small className="cut">{a.instructions || 'No special instructions'}</small></button>{a.local_only && <span className="badge green">Local only</span>}
          {s.settings.agents.length > 1 && !device && <button className="icon" aria-label={`Remove ${a.title}`} title="Remove" onClick={() => remove('agents', a.name, a.title)}><Trash2 /></button>}</div>))}</div>

      <div className="row"><h3 className="grow" id="settings-tool-servers">Tool servers (MCP)</h3>{!device && <button className="btn" onClick={() => setServer(server ? null : { name: '', where: '', secret: '' })}>Add a server</button>}</div>
      {server && <form className="form" onSubmit={e => { e.preventDefault(); saveServer() }}>
        <div className="two"><Field label="Name"><input required pattern="[a-z0-9][a-z0-9._\-]*" title="Lower-case letters, digits, dots and dashes" value={server.name} onChange={e => setServer({ ...server, name: e.target.value })} /></Field>
          <Field label="Command or address" hint="A command runs on this computer with your rights: add only servers you trust."><input required value={server.where} onChange={e => setServer({ ...server, where: e.target.value })} placeholder="npx some-server, or https://…/mcp" /></Field></div>
        <Field label="Token (if it needs one)"><input type="password" autoComplete="off" value={server.secret} onChange={e => setServer({ ...server, secret: e.target.value })} /></Field>
        <div><button className="btn primary">Save</button></div>
      </form>}
      <div className="list">{s.settings.mcp.map(m => {
        const now = mcp?.servers.find(x => x.name === m.name)
        return <div className="item" key={m.name}><div className="grow"><b>{m.name}</b><small className="mono">{m.url ?? m.command.join(' ')}</small>{now?.error && <small className="error">{now.error}</small>}</div>
          <span className={now?.status === 'connected' ? 'badge green' : now?.error ? 'badge red' : 'badge'}>{now?.status === 'connected' ? `${now.tools.length} tools` : now?.status ?? 'off'}</span>
          {!device && <button className="icon" aria-label={`Remove ${m.name}`} title="Remove" onClick={() => remove('mcp', m.name, m.name)}><Trash2 /></button>}</div>
      })}</div>

      {!device && <><h3 id="settings-web-search">Web search</h3>
      <p className="soft">The assistant searches only with the service you choose here. Without one, it can still open pages you name.</p>
      <form className="form" onSubmit={e => { e.preventDefault(); saveSearch() }}>
        <div className="two"><Field label="Service" hint={chosen ? `${chosen.note[0].toUpperCase()}${chosen.note.slice(1)}.` : 'No web search.'}>
          <select aria-label="Search service" value={search.service} onChange={e => { setSearch({ ...search, service: e.target.value, key: '' }); setTried('') }}>
            <option value="">None</option>{services.map(x => <option key={x.name} value={x.name}>{x.label}</option>)}</select></Field>
          {chosen?.needs_address && <Field label="SearXNG address" hint="Its JSON format must be on: search: formats: [html, json] in settings.yml."><input required type="url" value={search.url} onChange={e => setSearch({ ...search, url: e.target.value })} placeholder="http://localhost:8888" /></Field>}
          {chosen?.needs_key && <Field label="API key" hint={`${chosen.has_key ? 'A key is stored; give a new one to replace it.' : `Get one at ${chosen.keys}.`} Your searches go to ${chosen.sends_to}.`}>
            <input type="password" autoComplete="off" required={!chosen.has_key} value={search.key} onChange={e => setSearch({ ...search, key: e.target.value })} /></Field>}</div>
        <div className="row"><button className="btn primary">Save</button>
          {s.settings.search && !s.settings.search_problem && search.service === s.settings.search && <button type="button" className="btn" onClick={trySearch}>Try it</button>}
          {tried && <small aria-live="polite">{tried}</small>}</div>
        {s.settings.search && s.settings.search_problem && <small className="error">{s.settings.search_problem}</small>}
      </form></>}

      {!device && s.can('image_tools') && <ImageModel />}

      <h3 id="settings-keyboard">Keyboard</h3>
      <div className="form keys">{KEYS.map(([key, what]) => <Fragment key={key}><kbd>{key}</kbd><span>{what}</span></Fragment>)}</div>
    </div>
  )
}

/** Which model makes and changes pictures, or none. Any server with the OpenAI images API will do. */
function ImageModel() {
  const s = useShared()
  const { data } = useData<{ model: string | null; problem: string | null; found: string[]; seconds: number }>('/image-models', local)
  const [model, setModel] = useState<string | null>(null)
  const [seconds, setSeconds] = useState<number | null>(null)
  const chosen = model ?? s.settings.image_model ?? ''
  const save = () => local.patch('/settings', { image_model: chosen.trim(), image_seconds: seconds ?? s.settings.image_seconds ?? 900 })
    .then(() => { setModel(null); setSeconds(null); changed('/settings', '/image-models', '/tools') }, s.fail)
  return <><h3 id="settings-pictures">Pictures</h3>
    <p className="soft">The assistant makes and changes pictures with the model you choose here, and saves them in the open folder under images/. Any server with the OpenAI images API works: add it as a provider first.</p>
    <form className="form" onSubmit={e => { e.preventDefault(); save() }}>
      <div className="two"><Field label="Image model" hint={data?.found.length ? `Found: ${data.found.join(', ')}.` : 'provider/model, for example images/gpt-image-1. Empty: no pictures.'}>
        <input aria-label="Image model" list="image-models" placeholder="Off" value={chosen} onChange={e => setModel(e.target.value)} />
        <datalist id="image-models">{[...(data?.found ?? []), ...s.models.map(m => m.name).filter(n => !data?.found.includes(n))].map(n => <option key={n} value={n} />)}</datalist></Field>
        <Field label="Longest wait, seconds" hint="One picture on your own hardware can take minutes, more when the server is busy."><input type="number" min={30} max={3600} value={seconds ?? s.settings.image_seconds ?? 900} onChange={e => setSeconds(Number(e.target.value))} /></Field></div>
      <div className="row"><button className="btn primary">Save</button>{s.settings.image_model && <button type="button" className="btn" onClick={() => { setModel(''); local.patch('/settings', { image_model: '' }).then(() => { setModel(null); changed('/settings', '/image-models', '/tools') }, s.fail) }}>Turn off</button>}</div>
      {s.settings.image_model && s.settings.image_problem && <small className="error">{s.settings.image_problem}</small>}
    </form></>
}

const SIZES: [keyof Look & ('ui' | 'chat' | 'code' | 'side' | 'context'), string, string][] = [
  ['ui', 'Interface text', 'px'], ['chat', 'Chat text', 'px'], ['code', 'Code and terminal text', 'px'], ['side', 'Width of the menu', 'px'], ['context', 'Width of the context', 'px'],
]

/** How this window looks. Kept on this computer only, so every computer can have its own. */
function Appearance() {
  const look = useLook()
  return <>
    <div className="row"><h3 className="grow" id="settings-appearance">Appearance</h3><button className="btn" onClick={resetLook}>Reset appearance</button></div>
    <p className="soft">Kept on this computer. Ctrl with + or − makes everything larger or smaller, and Ctrl+0 gives 100% back; on a Mac, use Cmd.</p>
    <div className="form look">
      <div className="field"><span>Density</span><div className="segments" role="group" aria-label="Density">{DENSITIES.map(([name, title]) =>
        <button type="button" key={name} aria-pressed={look.density === name} onClick={() => setLook({ density: name })}>{title}</button>)}</div></div>
      <Field label="Theme"><select value={look.theme} onChange={e => setLook({ theme: e.target.value as Theme })}>{THEMES.map(([name, title]) => <option key={name} value={name}>{title}</option>)}</select></Field>
      <Field label="Size of everything"><div className="row"><input className="grow" type="range" aria-label="Size of everything" min={LIMITS.zoom[0] * 100} max={LIMITS.zoom[1] * 100} step={10}
        value={Math.round(look.zoom * 100)} onChange={e => setLook({ zoom: Number(e.target.value) / 100 })} /><output>{Math.round(look.zoom * 100)}%</output></div></Field>
      {SIZES.map(([name, title, unit]) => <Field key={name} label={title}><div className="row"><input className="grow" type="range" aria-label={title} min={LIMITS[name][0]} max={LIMITS[name][1]} step={name === 'side' || name === 'context' ? 8 : 1}
        value={look[name]} onChange={e => setLook({ [name]: Number(e.target.value) })} /><output>{look[name]} {unit}</output></div></Field>)}
    </div>
  </>
}
