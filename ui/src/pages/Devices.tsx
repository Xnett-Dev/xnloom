// Settings > Devices: your phone and other devices that use this harness through Tailscale or your proxy (docs/guide.md, "On your phone").
import qrcode from 'qrcode-generator'
import { Smartphone, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { ApiError, type Device, type Profile, active, isDevice, local, signOut, thisDevice, useData } from '../api'
import { NAME } from '../brand'
import { Field } from '../parts'
import { useShared } from '../state'

interface Pairing { code: string; name: string; expires_at: number; url: string; via: Way }
type Way = 'tailscale' | 'proxy'
interface Address { via: Way; url: string }
interface Tailscale { on: boolean; url: string | null; name: string | null; listening: boolean; served: boolean; funnel: boolean; problem: string | null; code: string | null; note?: string | null }
const WAY: Record<Way, string> = { tailscale: 'Tailscale', proxy: 'your proxy' }
const when = (at: number | null) => at ? new Date(at * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : 'never'

/** A QR code drawn as one SVG path: no picture from elsewhere, nothing the content policy would refuse. */
function Qr({ text }: { text: string }) {
  const path = useMemo(() => {
    const code = qrcode(0, 'M')
    code.addData(text)
    code.make()
    const n = code.getModuleCount()
    let d = ''
    for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (code.isDark(y, x)) d += `M${x + 4} ${y + 4}h1v1h-1z`
    return { d, size: n + 8 }
  }, [text])
  return <svg className="qr" viewBox={`0 0 ${path.size} ${path.size}`} role="img" aria-label="QR code to pair a device" shapeRendering="crispEdges">
    <rect width={path.size} height={path.size} fill="#fff" /><path d={path.d} fill="#000" /></svg>
}

type Client = typeof local

/** Where the devices of a connection are paired: this computer's harness, or yours on another computer reached over SSH (the
 * request goes there through this harness, and arrives there as from that computer itself). A harness reached over https is
 * someone's server, or yours from another device: its devices are paired on its own computer. */
export function devicesOf(profile: Profile): { client: Client; where: string } | null {
  if (profile.url === 'local') return { client: local, where: 'this computer' }
  if (!profile.url.startsWith('ssh://')) return null
  const host = profile.url.slice(6).split('/')[0].split('@').pop()!.replace(/:\d+$/, '')
  return { client: active, where: host || profile.name }
}

export default function Devices() {
  const s = useShared()
  if (isDevice()) return <ThisDevice />
  const own = devicesOf(s.profile)
  if (!own) return <>
    <h3 id="settings-devices">Devices</h3>
    <p className="soft" role="note">You are connected to {s.profile.name}, over https. Phones and other devices are paired with an {NAME} harness you run
      yourself: in {NAME} on the computer it runs on, or from here through an ssh:// connection to it. Switch to Local Harness under Connections to
      pair devices with this computer.</p></>
  return <Paired key={s.profile.name} fail={s.fail} client={own.client} where={own.where} />
}

function ThisDevice() {
  const me = thisDevice()
  return <>
    <h3 id="settings-devices">This device</h3>
    <div className="list"><div className="item"><Smartphone /><div className="grow"><b>{me?.name ?? 'This device'}</b><small>Paired with {NAME} on your computer. No terminal, and no settings that start programs there.</small></div>
      <button className="btn" onClick={() => { if (confirm('Sign this device out? You need a new code from the computer to pair it again.')) signOut() }}>Sign out</button></div></div>
  </>
}

/** The easy way: Tailscale on this computer and the phone gives an https address inside your own tailnet. Never Funnel. */
function UseTailscale({ fail, changed, client }: { fail: (e: unknown) => void; changed: () => void; client: Client }) {
  const { data, reload } = useData<Tailscale>('/devices/tailscale', client)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<{ code: string; message: string } | null>(null)
  const [note, setNote] = useState<string | null>(null)
  if (!data) return null
  const change = (on: boolean, https_port?: number) => {
    setBusy(true); setProblem(null); setNote(null)
    client.post('/devices/tailscale', { on, ...(https_port ? { https_port } : {}) })
      .then((state: Tailscale) => { setNote(state.note ?? null); reload(); changed() },
        (e: unknown) => { if (e instanceof ApiError && e.status === 409) setProblem({ code: e.code, message: e.message }); else fail(e) })
      .finally(() => setBusy(false))
  }
  const shown = problem?.message ?? (data.on || !['not_installed', 'not_running'].includes(data.code ?? '') ? data.problem : null)
  return <div className="tailscale" role="group" aria-label="Tailscale">
    <div className="row"><h4 className="grow">Tailscale</h4>
      {data.on
        ? <button className="btn" disabled={busy} onClick={() => change(false)}>Turn off Tailscale</button>
        : <button className="btn primary" disabled={busy} onClick={() => change(true)}>Use Tailscale</button>}</div>
    {data.on
      ? <p className="soft">Your phone opens <span className="mono">{data.url}</span>, inside your tailnet only.{!data.listening && ' Restart ' + NAME + ' to finish: run xnloom stop, then open ' + NAME + ' again.'}</p>
      : <p className="soft">The easy way: with Tailscale on this computer and on your phone, your phone gets an https address inside your own tailnet. No proxy, DNS or firewall to set up, and never on the public internet.{data.code === 'not_installed' && <> Install Tailscale first: <span className="mono">tailscale.com/download</span>.</>}{data.code === 'not_running' && <> Sign in to Tailscale on this computer first.</>}</p>}
    {shown && <p className="error" role="alert">{shown}</p>}
    {problem?.code === 'port_busy' && <button className="btn" disabled={busy} onClick={() => change(true, 8443)}>Use port 8443</button>}
    {note && <p className="soft" role="status">{note}</p>}
  </div>
}

function Paired({ fail, client, where }: { fail: (e: unknown) => void; client: Client; where: string }) {
  const [waiting, setWaiting] = useState<Pairing | null>(null)
  const [name, setName] = useState('Phone')
  const [via, setVia] = useState<Way | ''>('')
  const [adding, setAdding] = useState(false)
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null)
  const [now, setNow] = useState(() => Date.now() / 1000)
  const { data, error, reload } = useData<{ devices: Device[]; public_url: string | null; enabled: boolean; addresses?: Address[] }>('/devices', client, waiting ? 3000 : 0)
  const before = useMemo(() => new Set(data?.devices.map(d => d.id) ?? []), [waiting])     // the devices there were when the code was made
  const arrived = waiting && data?.devices.find(d => !before.has(d.id))
  useEffect(() => {
    if (!waiting) return
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(timer)
  }, [waiting])
  const title = where === 'this computer' ? 'Devices' : `Devices that use the harness on ${where}`
  if (!data) return error ? <><h3 id="settings-devices">{title}</h3><p className="error" role="alert">Devices cannot be shown: {error}</p></> : null
  const ways = data.addresses ?? (data.public_url ? [{ via: 'proxy' as Way, url: data.public_url }] : [])
  const left = waiting ? Math.max(0, Math.round(waiting.expires_at - now)) : 0
  const start = () => client.post('/devices/pairing', { name: name.trim(), ...(via && ways.length > 1 ? { via } : {}) }).then((p: Pairing) => { setWaiting(p); setAdding(false); setNow(Date.now() / 1000) }, fail)
  const remove = (d: Device) => { if (confirm(`Remove ${d.name}? It is signed out at once.`)) client.remove(`/devices/${d.id}`).then(reload, fail) }
  const rename = () => client.patch(`/devices/${renaming!.id}`, { name: renaming!.name }).then(() => { setRenaming(null); reload() }, fail)
  return <>
    <div className="row"><h3 className="grow" id="settings-devices">{title}</h3>{!waiting && <button className="btn" aria-expanded={adding} onClick={() => setAdding(!adding)}>Add a device</button>}</div>
    <p className="soft">{data.enabled
      ? <>Use {NAME} on your phone, {ways.map((w, i) => <span key={w.via}>{i ? ' or ' : ''}through {WAY[w.via]} at <span className="mono">{w.url}</span></span>)}. A device never gets a terminal, and each one can be removed here at once.</>
      : <>Your phone can use this harness through Tailscale, or through a TLS proxy on your own network or VPN. See “On your phone” in the guide.</>}</p>
    <UseTailscale fail={fail} changed={reload} client={client} />
    {adding && !data.enabled && <div className="note" role="status">
      <p>Before a device can be added, your phone needs a way to reach {NAME} on this computer: either</p>
      <ul><li><b>Tailscale</b>: Use Tailscale, just below, with Tailscale signed in on this computer and on the phone; or</li>
        <li><b>your own TLS proxy</b>: <span className="mono">public_url</span> and <span className="mono">trusted_proxies</span> under <span className="mono">network:</span> in the settings (see “On your phone” in the guide).</li></ul>
      <p>Then Add a device makes a code to scan.</p>
      <button className="btn" onClick={() => setAdding(false)}>Close</button></div>}
    {adding && data.enabled && <form className="form" onSubmit={e => { e.preventDefault(); start() }}>
      <Field label="Name of the device" hint="You can change it after pairing."><input required maxLength={60} value={name} onChange={e => setName(e.target.value)} /></Field>
      {ways.length > 1 && <Field label="Pair through"><select value={via || ways[0].via} onChange={e => setVia(e.target.value as Way)}>
        {ways.map(w => <option key={w.via} value={w.via}>{WAY[w.via][0].toUpperCase() + WAY[w.via].slice(1)}: {w.url}</option>)}</select></Field>}
      <div className="row"><button className="btn primary">Make a code</button><button type="button" className="btn" onClick={() => setAdding(false)}>Cancel</button></div>
    </form>}
    {waiting && <div className="pairing" role="group" aria-label="Pair a device">
      {arrived ? <p role="status"><b>{arrived.name}</b> is paired.</p> : left > 0 ? <>
        <Qr text={waiting.url} />
        <div className="grow">
          <p>Scan the code with the phone’s camera, or open <span className="mono">{waiting.url.split('#')[0]}</span> on it and type:</p>
          <p className="pair-code mono" aria-label="Pairing code">{waiting.code}</p>
          <small className="soft">For one device, for {Math.floor(left / 60)}:{String(left % 60).padStart(2, '0')} more.</small>
        </div></> : <p>The code has run out. Make a new one.</p>}
      <div><button className="btn" onClick={() => { setWaiting(null); reload() }}>{arrived ? 'Done' : 'Close'}</button></div>
    </div>}
    <div className="list">{data.devices.map(d => (
      <div className="item" key={d.id}><Smartphone />
        {renaming?.id === d.id
          ? <form className="grow row" onSubmit={e => { e.preventDefault(); rename() }}><input aria-label="New name" required autoFocus maxLength={60} value={renaming.name} onChange={e => setRenaming({ ...renaming, name: e.target.value })} /><button className="btn primary small">Save</button></form>
          : <button className="grow" title="Rename" onClick={() => setRenaming({ id: d.id, name: d.name })}><b>{d.name}</b><small>Last used {when(d.last_used_at)}{d.last_address ? ` from ${d.last_address}` : ''} · paired {when(d.created_at)}</small></button>}
        <button className="icon" aria-label={`Remove ${d.name}`} title="Remove: it is signed out at once" onClick={() => remove(d)}><Trash2 /></button></div>))}
      {data.enabled && !data.devices.length && <p className="soft">No device is paired.</p>}</div>
  </>
}
