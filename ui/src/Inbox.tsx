import { Check, ExternalLink, ShieldAlert, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import { type InboxItem, type InboxResult, active, changed, useData } from './api'
import { useShared } from './state'

// What waits for your decision at a harness that has its own approvals inbox (capability inbox, such as Ops Center): the
// Approvals page, and the card a chat answer shows. Only your click decides; the harness checks each item as on its own page.

const RISK: Record<string, string> = { low: 'green', medium: 'amber', high: 'red', critical: 'red' }

function ago(at: number | null): string {
  if (!at) return ''
  const s = Math.max(0, Date.now() / 1000 - at)
  return s < 60 ? 'just now' : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`
}


/** Text written by others as shown on an approval: format, control and separator characters (bidi overrides, zero-width
 * and other default-ignorable characters, the Braille blank, line separators, spaces other than U+0020, also above
 * U+FFFF) become visible \\u escapes, so they cannot disguise what is approved. */
const HIDDEN = /[\p{Cf}\p{Zl}\p{Zp}\p{Default_Ignorable_Code_Point}\u2800\u0000-\u0008\u000b-\u001f\u007f-\u009f]|[^\P{Zs} ]/gu
export const visible = (text: string | null | undefined) => (text ?? '').replace(HIDDEN, c => {
  const cp = c.codePointAt(0)!
  return cp > 0xffff ? `\\u{${cp.toString(16)}}` : `\\u${cp.toString(16).padStart(4, '0')}`
})
/** The harness's own serialisation of the arguments: canonical JSON, printable ASCII only, not empty. */
export const printable = (t: unknown): t is string => typeof t === 'string' && /^[\n\t\x20-\x7e]*$/.test(t) && t.trim() !== ''
/** The arguments as shown: the harness's text verbatim when it is printable ASCII; otherwise escaped JSON, and then the item
 * is not approved here (see `approvable`): JSON.stringify of parsed JSON can differ from what runs (big integers, duplicate keys). */
const argumentsText = (i: InboxItem) => printable(i.arguments_text) ? visible(i.arguments_text)
  : i.arguments != null ? visible(JSON.stringify(i.arguments, null, 2)) : i.arguments_text != null ? visible(JSON.stringify(i.arguments_text)) : null
/** Approved here only when there are no arguments at all, or they come as the harness's own printable text. */
const approvable = (i: InboxItem) => i.can_approve && ((i.arguments == null && i.arguments_text == null) || printable(i.arguments_text))
const decidable = (i: InboxItem) => approvable(i) || i.can_reject
const path = (keys: string[] | null, session?: string | null) => {
  const q = new URLSearchParams()
  if (keys) q.set('keys', keys.join(','))
  if (session) q.set('session', session)
  return `/inbox${q.toString() ? `?${q}` : ''}`
}

/** How many items wait for your decision, asked every 30 seconds; null where the harness has no inbox. */
export function useWaiting(): number | null {
  const s = useShared()
  const { data } = useData<{ total: number }>(s.can('inbox') && !s.problem ? '/inbox' : null, undefined, 30_000)
  return s.can('inbox') ? data?.total ?? null : null
}

/** The list with checkboxes and the buttons. `keys`: the items a chat answer showed; null: everything that waits. */
export function InboxList({ keys, session, compact }: { keys: string[] | null; session?: string | null; compact?: boolean }) {
  const s = useShared()
  const { data, error } = useData<{ items: InboxItem[]; total: number }>(path(keys, session))
  const items = useMemo(() => data?.items ?? [], [data])
  const [unpicked, setUnpicked] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState<string[] | null>(null)
  const [results, setResults] = useState<InboxResult[] | null>(null)
  const byKey = useMemo(() => new Map(items.map(i => [i.key, i])), [items])
  const chosen = items.filter(i => decidable(i) && !unpicked.has(i.key)).map(i => i.key)
  const able = (decision: 'approve' | 'reject', ks: string[]) => ks.filter(k => decision === 'approve' ? (byKey.get(k) && approvable(byKey.get(k)!)) : byKey.get(k)?.can_reject)

  const send = async (decision: 'approve' | 'reject', ks: string[], confirm: boolean) => {
    setBusy(true)
    setAsking(null)
    try {
      // The fingerprint of each item as shown: an item that changed since answers 409 and is listed again.
      const fingerprints = Object.fromEntries(ks.map(k => [k, byKey.get(k)?.fp ?? '']))
      const answer = await active.post('/inbox/decide', { keys: ks, decision, confirm, fingerprints })
      setResults(answer.results)
      changed('/inbox')
    } catch (e) { s.fail(e) } finally { setBusy(false) }
  }
  const start = (decision: 'approve' | 'reject', wanted: string[]) => {
    const ks = able(decision, wanted)
    if (!ks.length) return
    // Approving an item of high risk asks once more, here, before anything is sent.
    if (decision === 'approve' && ks.some(k => byKey.get(k)?.confirm)) return setAsking(ks)
    void send(decision, ks, false)
  }
  const toggle = (k: string) => setUnpicked(u => { const n = new Set(u); if (n.has(k)) n.delete(k); else n.add(k); return n })

  const all = able('approve', items.map(i => i.key))
  const failed = (results ?? []).filter(r => !r.ok)
  const done = (results ?? []).length - failed.length
  const risky = (asking ?? []).map(k => byKey.get(k)).filter((i): i is InboxItem => !!i?.confirm)
  return (
    <div className={compact ? 'inbox compact' : 'inbox'}>
      {error && <p className="error">{error}</p>}
      {!data && !error && <p className="dim">Loading what waits…</p>}
      {results && <div role="status" className="inbox-results">
        {done > 0 && <p><span className="badge green">Done</span> {done} decided.</p>}
        {failed.map(r => <p key={r.key}><span className="badge red">Not decided</span> {r.title ?? r.key}: {r.message || `status ${r.status}`}</p>)}
      </div>}
      {data && !items.length && <p className="dim">{keys ? 'Nothing from this list waits any more.' : 'Nothing waits for your decision.'}</p>}
      {items.length > 0 && <ul className="inbox-items">
        {items.map(i => {
          const id = `inbox-${i.key.replace(/[^\w-]/g, '_')}`
          return <li key={i.key}>
            <input id={id} type="checkbox" checked={decidable(i) && !unpicked.has(i.key)} disabled={!decidable(i) || busy} onChange={() => toggle(i.key)}
              aria-label={`Choose ${i.title}`} className={decidable(i) ? '' : 'hidden-box'} />
            <div className="grow">
              <label htmlFor={id}>{visible(i.title)}</label>
              <div className="inbox-meta">
                <span className="badge">{i.source_label}</span>
                {i.risk && <span className={`badge ${RISK[i.risk] ?? ''}`}>{i.level ? `L${i.level} · ` : ''}{i.risk} risk</span>}
                {i.confirm && <span className="badge red">Needs a second confirmation</span>}
                {i.here && <span className="badge green">Asked in this conversation</span>}
                {i.code && <code>{i.code}</code>}
                {i.requested_by && <span className="dim">by {i.requested_by}</span>}
                {i.at && <span className="dim">{ago(i.at)}</span>}
              </div>
              {i.detail && <p className={approvable(i) ? 'dim whole' : 'dim clip'}>{visible(i.detail)}</p>}
              {/* What is approved comes first and uncut: every argument; the agent's own reason after it, apart from it. */}
              {argumentsText(i) != null && <pre className={approvable(i) ? 'inbox-args' : 'inbox-args capped'} aria-label="Exact arguments">{argumentsText(i)}</pre>}
              {i.reason && <p className="dim whole"><b>Reason given:</b> {visible(i.reason)}</p>}
              {!decidable(i) && <p className="dim">{i.note || 'Decide it on its own page.'}{i.open && <> <ExternalLink /> {s.profile.name}: {i.open}</>}</p>}
            </div>
          </li>
        })}
      </ul>}
      {asking && <div role="alertdialog" aria-label="Confirm high-risk approval" className="inbox-confirm">
        <p>{risky.length === 1 ? 'This item is' : `${risky.length} of these items are`} high risk or need an admin’s level:</p>
        <ul>{risky.map(i => <li key={i.key}>{visible(i.title)}</li>)}</ul>
        <footer><button className="btn danger" disabled={busy} onClick={() => void send('approve', asking, true)}><Check />Yes, approve {asking.length}</button>
          <button className="btn" disabled={busy} onClick={() => setAsking(null)}>Cancel</button></footer>
      </div>}
      {items.some(decidable) && !asking && <footer>
        <button className="btn primary" disabled={busy || !able('approve', chosen).length} onClick={() => start('approve', chosen)}><Check />Approve selected ({able('approve', chosen).length})</button>
        <button className="btn" disabled={busy || !able('reject', chosen).length} onClick={() => start('reject', chosen)}><X />Reject selected ({able('reject', chosen).length})</button>
        {all.length > 1 && <button className="btn" disabled={busy} onClick={() => start('approve', all)}>Approve all {all.length}</button>}
      </footer>}
    </div>
  )
}

/** The card of a chat answer that offers decisions (details.approval_card). */
export function InboxCard({ keys, session }: { keys: string[]; session?: string | null }) {
  return <section className="approval inbox-card" aria-label="Waiting for your decision">
    <div className="row"><ShieldAlert color="var(--amber)" /><b>Waiting for your decision</b></div>
    <InboxList keys={keys} session={session} compact />
  </section>
}

/** The Approvals page: everything that waits at the connected harness. */
export default function Approvals() {
  const s = useShared()
  if (!s.can('inbox')) return <div className="page"><header><h1>Approvals</h1></header><div className="empty">{s.profile.name} answers its questions in the chat.</div></div>
  return <div className="page">
    <header><h1 className="grow">Approvals</h1></header>
    <p>What waits for your decision at {s.profile.name}. Only your click decides; {s.profile.name} checks each item as on its own page.</p>
    <InboxList keys={null} />
  </div>
}
