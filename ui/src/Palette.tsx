import { useEffect, useMemo, useRef, useState } from 'react'
import { active } from './api'
import { KEYS, autoHint, modelTitle, useShared } from './state'

interface Item { title: string; hint: string; run: () => void }

/** Everything by name: commands, sessions, models and the folder's files. */
export default function Palette({ close, more }: { close: () => void; more: [string, string, () => void][] }) {
  const s = useShared()
  const [query, setQuery] = useState('')
  const [at, setAt] = useState(0)
  const [files, setFiles] = useState<string[]>([])
  const list = useRef<HTMLDivElement>(null)
  const folder = s.can('files') ? s.folder : null
  useEffect(() => {
    if (!folder || query.trim().length < 2) { setFiles([]); return }
    let late = false
    const timer = setTimeout(() => active.get(`/workspaces/${folder.id}/files?q=${encodeURIComponent(query.trim())}`).then(d => { if (!late) setFiles(d.files.slice(0, 12)) }, () => {}), 120)
    return () => { late = true; clearTimeout(timer) }
  }, [query, folder])
  const items = useMemo(() => {
    const key = (text: string) => KEYS.find(k => k[1] === text)?.[0] ?? ''
    const commands: Item[] = [
      { title: 'New session', hint: key('New session'), run: () => s.open(null) },
      ...more.map(([title, text, run]) => ({ title, hint: key(text), run })),
      ...(['sessions', 'projects', 'skills', 'models', 'memory', 'compare', 'settings'] as const).map(page => ({ title: `Go to ${page === 'compare' ? 'compare models' : page}`, hint: page === 'settings' ? 'Ctrl+,' : '', run: () => s.go(page) })),
      ...s.settings.profiles.filter(p => p.name !== s.profile.name).map(p => ({ title: `Connect to ${p.name}`, hint: 'Harness', run: () => s.connect(p.name) })),
    ]
    const words = query.toLowerCase().split(/\s+/).filter(Boolean)
    const fits = (i: Item) => words.every(w => `${i.title} ${i.hint}`.toLowerCase().includes(w))
    const sessions = s.sessions.map(x => ({ title: x.title, hint: 'Session', run: () => s.open(x.id) }))
    const pick = (name: string) => s.session ? active.patch(`/sessions/${s.session}`, { model: name }).catch(s.fail) : s.pickModel(name)
    const models = words.length ? [{ title: 'Use the automatic model', hint: autoHint(s.standard), run: () => pick('auto') }, ...s.models.map(m => ({ title: `Use ${modelTitle(m.name)}`, hint: m.local ? 'Model, local' : 'Model, remote', run: () => pick(m.name) }))] : []
    return [...commands.filter(fits), ...files.map(f => ({ title: f, hint: 'File', run: () => s.openBench('files', f) })), ...sessions.filter(fits).slice(0, words.length ? 12 : 6), ...models.filter(fits).slice(0, 8)]
  }, [query, files, s, more])
  useEffect(() => setAt(0), [query])
  useEffect(() => { list.current?.children[at]?.scrollIntoView({ block: 'nearest' }) }, [at])
  const run = (item?: Item) => { if (item) { close(); item.run() } }
  return (
    <div className="veil" onMouseDown={e => { if (e.target === e.currentTarget) close() }}>
      <div className="palette" role="dialog" aria-label="Commands">
        <input autoFocus role="combobox" aria-expanded aria-controls="palette" aria-activedescendant={`p${at}`} aria-label="Command, session or file" placeholder={folder ? `Command, session, or a file in ${folder.name}` : 'Command, session or model'} value={query} onChange={e => setQuery(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Escape') close()
            else if (e.key === 'ArrowDown') { e.preventDefault(); setAt(Math.min(at + 1, items.length - 1)) }
            else if (e.key === 'ArrowUp') { e.preventDefault(); setAt(Math.max(at - 1, 0)) }
            else if (e.key === 'Enter') { e.preventDefault(); run(items[at]) }
          }} />
        <div id="palette" role="listbox" ref={list}>{items.map((item, i) => <button key={i} id={`p${i}`} role="option" aria-selected={i === at} className={i === at ? 'on' : ''} onMouseMove={() => setAt(i)} onClick={() => run(item)}><span className="cut grow">{item.title}</span><small>{item.hint}</small></button>)}</div>
        {!items.length && <p className="dim">Nothing matches.</p>}
      </div>
    </div>
  )
}
