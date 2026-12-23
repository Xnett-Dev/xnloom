import '@xterm/xterm/css/xterm.css'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import { Plus, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { type Workspace, active, watch } from './api'
import { useLook } from './appearance'
import { useShared } from './state'

interface Row { id: string; workspace_id: string; exit_code: number | null }

/** Your own shell in the folder. It belongs to the xnloom server whose folder it is (this computer's, or one reached over SSH), so it goes on when the window is closed. */
export default function Shell({ folder, shown }: { folder: Workspace; shown: boolean }) {
  const s = useShared()
  const [rows, setRows] = useState<Row[] | null>(null)
  const [at, setAt] = useState('')
  const add = () => active.post(`/workspaces/${folder.id}/terminals`).then((made: Row) => { setRows(all => [...all ?? [], made]); setAt(made.id) }, s.fail)
  const begun = useRef(false)
  useEffect(() => {
    if (begun.current) return
    begun.current = true
    active.get('/terminals').then(({ terminals }: { terminals: Row[] }) => {
      const mine = terminals.filter(t => t.workspace_id === folder.id)
      if (!mine.length) return add()
      setRows(mine)
      setAt(mine.at(-1)!.id)
    }, s.fail)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const close = (id: string) => {
    active.remove(`/terminals/${id}`).catch(() => {})
    const rest = rows!.filter(r => r.id !== id)
    setRows(rest)
    if (at === id) setAt(rest.at(-1)?.id ?? '')
  }
  return (
    <div className="shells">
      <div className="row shelltabs">{rows?.map((r, i) => <span key={r.id} className={r.id === at ? 'on' : ''}><button onClick={() => setAt(r.id)}>Terminal {i + 1}</button><button aria-label={`Close terminal ${i + 1}`} onClick={() => close(r.id)}><X /></button></span>)}
        <button className="icon" aria-label="New terminal" title="New terminal" onClick={add}><Plus /></button><span className="grow" /><small className="dim">Your own shell. The assistant does not see it.</small></div>
      {rows?.map(r => <Screen key={r.id} id={r.id} shown={shown && r.id === at} ended={() => close(r.id)} />)}
    </div>
  )
}

/** A colour of the interface in a form the terminal understands. */
function colour(name: string): string {
  const probe = document.body.appendChild(document.createElement('i'))
  probe.style.color = `var(--${name})`
  const found = getComputedStyle(probe).color
  probe.remove()
  return found
}
const FONT = '"JetBrains Mono Variable", "JetBrains Mono", "Cascadia Code", "DejaVu Sans Mono", monospace'
/** The terminal's colours, from the theme in use. */
const colours = () => ({ background: colour('sunken'), foreground: colour('text'), cursor: colour('sky'), selectionBackground: colour('line-2'), red: colour('red'), green: colour('green'), yellow: colour('amber'), blue: colour('sky'), brightBlack: colour('dim') })

export function Screen({ id, shown, ended }: { id: string; shown: boolean; ended: () => void }) {
  const box = useRef<HTMLDivElement>(null)
  const look = useLook()
  const screen = useRef<Terminal | null>(null)
  const fit = useRef(() => {})
  const focus = useRef(() => {})
  useEffect(() => {
    const term = new Terminal({ cursorBlink: true, scrollback: 5000, fontSize: Math.round(look.code * look.zoom), fontFamily: FONT, theme: colours() })
    screen.current = term
    const size = new FitAddon()
    term.loadAddon(size)
    term.open(box.current!)
    const stop = new AbortController()
    // The letters are measured again once the font has loaded, so the columns fit.
    document.fonts?.load(`${term.options.fontSize}px "JetBrains Mono Variable"`).then(() => {
      if (stop.signal.aborted) return
      term.options.fontFamily = 'monospace'
      term.options.fontFamily = FONT
      fit.current()
    }, () => {})
    // What is typed is sent in order, and in one piece when the last is still on its way.
    let typed = ''
    let sending = false
    const send = async () => {
      if (sending) return
      sending = true
      while (typed && !stop.signal.aborted) { const text = typed; typed = ''; await active.post(`/terminals/${id}`, { text }).catch(() => {}) }
      sending = false
    }
    term.onData(text => { typed += text; send() })
    term.onResize(({ cols, rows }) => active.post(`/terminals/${id}`, { columns: cols, rows }).catch(() => {}))
    term.attachCustomKeyEventHandler(e => {
      if (e.type !== 'keydown' || !e.ctrlKey || !e.shiftKey) return true
      if (e.key.toLowerCase() === 'c') { e.preventDefault(); navigator.clipboard.writeText(term.getSelection()); return false }
      return !['e', 'g'].includes(e.key.toLowerCase())
    })
    watch(id, bytes => term.write(bytes), () => ended(), stop.signal)
    fit.current = () => { if (box.current?.offsetWidth) size.fit() }
    focus.current = () => term.focus()
    const watcher = new ResizeObserver(() => fit.current())
    watcher.observe(box.current!)
    return () => { stop.abort(); watcher.disconnect(); screen.current = null; term.dispose() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])
  useEffect(() => { if (shown) { fit.current(); focus.current() } }, [shown])
  // The text size, the zoom and the theme are followed while it runs.
  useEffect(() => {
    const term = screen.current
    if (!term) return
    term.options.fontSize = Math.round(look.code * look.zoom)
    term.options.theme = colours()
    fit.current()
  }, [look])
  return <div className="shell" ref={box} hidden={!shown} />
}
