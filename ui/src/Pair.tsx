// The first page on another device of yours (a phone): it is paired with a code made on the computer xnloom runs on.
import { useState } from 'react'
import { pair, pairing } from './api'
import { Logo, Wordmark } from './art'
import { NAME } from './brand'
import { Field } from './parts'

/** A name the person will recognise in the list of devices on the computer. */
function guessName(): string {
  const agent = navigator.userAgent
  return /iPhone/.test(agent) ? 'iPhone' : /iPad|Macintosh.*Mobile/.test(agent) ? 'iPad' : /Android.*Mobile/.test(agent) ? 'Android phone'
    : /Android/.test(agent) ? 'Android tablet' : 'Browser'
}

/** On an iPhone, Safari and the app on the home screen keep their data apart: pair in the app, not in Safari. */
const inSafariOnIos = () => /iPhone|iPad/.test(navigator.userAgent) && !(navigator as { standalone?: boolean }).standalone && !matchMedia('(display-mode: standalone)').matches

export default function Pair() {
  const asked = pairing()
  const [code, setCode] = useState(asked.code)
  const [name, setName] = useState(guessName)
  const [problem, setProblem] = useState('')
  const [busy, setBusy] = useState(false)
  const send = () => {
    setBusy(true)
    setProblem('')
    pair(code, name).then(() => location.reload(), (e: Error) => { setProblem(e.message); setBusy(false) })
  }
  return (
    <div className="pair">
      <div className="hero-logo"><Logo /></div>
      <h1><Wordmark /></h1>
      {asked.signedOut && <p className="notice" role="status">This device was signed out. Pair it again to go on.</p>}
      <p>Pair this device with {NAME} on your computer. There, open Settings, then <b>Devices</b>, and choose <b>Add a device</b>: scan its QR code, or type its code here.</p>
      {inSafariOnIos() && <p className="soft">To keep {NAME} on your home screen, add it first (Share, then Add to Home Screen) and pair it there: the app on the home screen does not see what Safari keeps.</p>}
      <form className="form" onSubmit={e => { e.preventDefault(); send() }}>
        <Field label="Code" hint="Eight letters and digits, valid for ten minutes and for one device.">
          <input className="code-input" required autoFocus={!asked.code} autoComplete="one-time-code" autoCapitalize="characters" spellCheck={false}
            inputMode="text" placeholder="ABCD-EFGH" value={code} onChange={e => setCode(e.target.value)} />
        </Field>
        <Field label="Name of this device" hint="How the computer lists it, so you can remove it later.">
          <input required maxLength={60} value={name} onChange={e => setName(e.target.value)} />
        </Field>
        <button className="btn primary" disabled={busy}>{busy ? 'Pairing…' : 'Pair this device'}</button>
        {problem && <p className="error" role="alert">{problem}</p>}
      </form>
    </div>
  )
}
