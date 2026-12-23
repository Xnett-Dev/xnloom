import hljs from 'highlight.js/lib/common'
import { Check, Copy } from 'lucide-react'
import { type ReactNode, memo, useEffect, useRef, useState } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { type SessionRow, WORKING } from './api'

/** A button with a menu under or over it. It closes on a choice, a click elsewhere and Escape. */
export function Menu({ trigger, children, className = 'menu' }: { trigger: (toggle: () => void) => ReactNode; children: ReactNode; className?: string }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    addEventListener('mousedown', away)
    addEventListener('keydown', key)
    return () => { removeEventListener('mousedown', away); removeEventListener('keydown', key) }
  }, [open])
  return <div className="anchor" ref={box}>{trigger(() => setOpen(o => !o))}{open && <div className={className} onClick={() => setOpen(false)}>{children}</div>}</div>
}

export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [done, setDone] = useState(false)
  return <button className="icon" title={label} aria-label={label} onClick={() => navigator.clipboard.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1500) })}>{done ? <Check /> : <Copy />}</button>
}

function Code({ text, language }: { text: string; language: string }) {
  const known = language && hljs.getLanguage(language)
  return (
    <div className="code">
      <header><span>{language || 'text'}</span><CopyButton text={text} label="Copy the code" /></header>
      {known ? <pre><code dangerouslySetInnerHTML={{ __html: hljs.highlight(text, { language }).value }} /></pre> : <pre><code>{text}</code></pre>}
    </div>
  )
}

const schemes = /^(https?:|mailto:|#)/i
/** Model text. Raw HTML is shown as text, links open outside, and pictures are links: loading one would tell its server that you read this. */
export const Text = memo(({ text }: { text: string }) => (
  <div className="md">
    <Markdown remarkPlugins={[remarkGfm]} components={{
      a: ({ href, children }) => schemes.test(href ?? '') ? <a href={href} target="_blank" rel="noreferrer noopener" onClick={e => { if (window.__TAURI__) { e.preventDefault(); window.__TAURI__.core.invoke('open_link', { url: href }) } }}>{children}</a> : <>{children}</>,
      img: ({ src, alt }) => <a href={String(src)} target="_blank" rel="noreferrer noopener">{alt || 'picture'}</a>,
      pre: ({ children }) => <>{children}</>,
      code: ({ className, children }) => {
        const body = String(children)
        return className || body.includes('\n') ? <Code text={body.replace(/\n$/, '')} language={/language-([\w+-]+)/.exec(className ?? '')?.[1] ?? ''} /> : <code>{children}</code>
      },
    }}>{text}</Markdown>
  </div>
))

export function Diff({ text }: { text: string }) {
  return <pre className="out diff">{text.replace(/\n$/, '').split('\n').map((l, i) => <span key={i} className={/^(\+\+\+|---) /.test(l) ? 'file' : l.startsWith('@@') ? 'at' : l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : undefined}>{l}{'\n'}</span>)}</pre>
}

/** Opens a page in the user's own browser, also from the desktop app. */
export const openPage = (url: string) => { if (window.__TAURI__) window.__TAURI__.core.invoke('open_link', { url }); else window.open(url, '_blank', 'noopener') }

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>
}

export function Switch({ label, hint, value, set }: { label: string; hint?: string; value: boolean; set: (on: boolean) => void }) {
  return <label className="check"><input type="checkbox" checked={value} onChange={e => set(e.target.checked)} /><span>{label}{hint && <small>{hint}</small>}</span></label>
}

/** A line of numbers, and a diff that opens. */
export const Counts = ({ added, removed }: { added: number; removed: number }) => <span className="counts"><b>+{added}</b> <i>−{removed}</i></span>

/** A dot for what a session does: blue while the harness works on it, amber when it asks you, red when its last turn failed. */
export function Status({ row }: { row?: SessionRow }) {
  const status = row?.status ?? row?.last_status ?? 'idle'
  const tone = status === 'waiting_approval' || status === 'waiting' ? 'warn' : status === 'failed' ? 'bad' : WORKING.includes(status) ? 'work' : 'off'
  return <i className={`dot ${tone}`} title={(row?.queue ? `${status.replace('_', ' ')}: ${row.queue}` : status.replace('_', ' '))} role="img" aria-label={status.replace('_', ' ')} />
}
