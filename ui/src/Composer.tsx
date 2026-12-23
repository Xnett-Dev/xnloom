import { Brain, ChevronDown, Image, Paperclip, SendHorizontal, Server, SlidersHorizontal, Square, Terminal, X } from 'lucide-react'
import { type ClipboardEvent, useEffect, useRef, useState } from 'react'
import { type Picture, type Session, active, changed, isDevice } from './api'
import { Light } from './App'
import { useLook } from './appearance'
import { Menu } from './parts'
import { askFolder, autoHint, modelTitle, useShared } from './state'
import { NAME } from './brand'

const PICTURES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif']
const MAX_TEXT = 200_000
const MODES: Record<string, string> = { read: 'Read only', ask: 'Ask first', edit: 'Edit freely', auto: 'Automatic' }

const base64 = (file: File) => new Promise<string>((done, fail) => {
  const reader = new FileReader()
  reader.onload = () => done(String(reader.result).split(',')[1])
  reader.onerror = () => fail(reader.error)
  reader.onabort = () => fail(reader.error)
  reader.readAsDataURL(file)
})

type Content = { picture: Picture } | { text: string } | { error: string }
type Attachment = { name: string; read: Promise<Content>; content?: Content }

async function read(file: File): Promise<Content> {
  try {
    if (PICTURES.includes(file.type)) {
      if (file.size > 12 * 2 ** 20) return { error: `${file.name} is larger than 12 MB` }
      return { picture: { media_type: file.type, data: await base64(file) } }
    }
    if (file.size > MAX_TEXT) return { error: `${file.name} is too long to attach. Open its folder as a workspace instead.` }
    const text = await file.text()
    return text.includes('\0') ? { error: `${file.name} is not a text file or a picture` } : { text }
  } catch {
    return { error: `Could not read ${file.name}. Remove it and try again.` }
  }
}

/** The message box. Without a session it starts one; `running` is the task that can be stopped. */
export default function Composer({ session, running }: { session?: Session; running?: string }) {
  const s = useShared()
  const selected = useRef<Attachment[]>([])
  const [attachments, setAttachments] = useState(selected.current)
  const sending = useRef(false)
  const [busy, setBusy] = useState(false)
  const [drop, setDrop] = useState(false)
  const area = useRef<HTMLTextAreaElement>(null)
  const textFile = useRef<HTMLInputElement>(null)
  const pictureFile = useRef<HTMLInputElement>(null)
  const workspace = session ? session.workspace : s.workspace
  const model = session ? session.model ?? 'auto' : s.model
  const agent = session ? session.agent : s.agent
  const agents = s.remote ? s.remoteAgents : s.settings.agents

  const look = useLook()
  // The box grows with the text, up to a third of the window, and fits again when the text size changes.
  useEffect(() => {
    const box = area.current!
    box.style.height = 'auto'
    box.style.height = `${box.scrollHeight + box.offsetHeight - box.clientHeight}px`
  }, [s.draft, look])
  useEffect(() => { if (s.draft) area.current!.focus() }, [s.draft])

  // Register each read immediately. Send may happen before the next render or the preview.
  const select = (files: Attachment[]) => {
    selected.current = files
    setAttachments(files)
  }
  const add = (files: FileList) => {
    if (sending.current) return
    const added = Array.from(files, file => ({ name: file.name, read: read(file) }))
    select([...selected.current, ...added])
    for (const item of added) item.read.then(content => {
      if (selected.current.includes(item)) select(selected.current.map(a => a === item ? { ...a, content } : a))
    })
  }
  const paste = (e: ClipboardEvent) => { if (e.clipboardData.files.length) { e.preventDefault(); add(e.clipboardData.files) } }
  const failed = attachments.some(a => a.content && 'error' in a.content)

  const send = async () => {
    const files = selected.current
    const box = area.current
    if (!box || sending.current || running || failed || (!box.value.trim() && !files.length)) return
    const draft = box.value
    sending.current = true
    setBusy(true)
    try {
      const parts = [draft.trim()]
      const images: Picture[] = []
      for (const file of files) {
        const content = await file.read
        if ('error' in content) return
        if ('picture' in content) images.push(content.picture)
        else parts.push(`File ${file.name}:\n\`\`\`\`\n${content.text}\n\`\`\`\``)
      }
      // Changing session or harness unmounts this box. Never send into its replacement.
      if (area.current !== box) return
      const id = session?.id ?? (await active.post('/sessions', { agent, ...(workspace ? { workspace_id: workspace.id } : {}), ...(model === 'auto' ? {} : { model }) })).id
      if (area.current !== box) return
      await active.post(`/sessions/${id}/messages`, { text: parts.filter(Boolean).join('\n\n'), images })
      changed('/sessions')
      if (area.current !== box) return
      if (box.value === draft) s.setDraft('')
      select([])
      if (!session) s.open(id)
    } catch (e) { s.fail(e) } finally { sending.current = false; setBusy(false) }
  }
  const change = (values: object) => active.patch(`/sessions/${session!.id}`, values).then(() => changed('/sessions'), s.fail)
  const pickModel = (name: string) => session ? change({ model: name }) : s.pickModel(name)
  const pickMode = (mode: string) => active.patch(`/workspaces/${workspace!.id}`, { mode }).then(() => changed('/workspaces', '/sessions'), s.fail)
  const folder = async () => {
    const path = await askFolder()
    if (!path) return
    const opened = await active.post('/workspaces', { path })
    changed('/workspaces')
    if (session) change({ workspace_id: opened.id }); else s.pickWorkspace(opened)
  }

  return (
    <form className={drop ? 'composer drop' : 'composer'} onSubmit={e => { e.preventDefault(); send() }}
      onDragOver={e => { e.preventDefault(); setDrop(true) }} onDragLeave={() => setDrop(false)}
      onDrop={e => { e.preventDefault(); setDrop(false); add(e.dataTransfer.files) }}>
      {attachments.length > 0 && <div className="attached">
        {attachments.map(({ name, content }, i) => <span key={i}>
          {!content && <i className="busy" />}
          {content && 'picture' in content && <img src={`data:${content.picture.media_type};base64,${content.picture.data}`} alt="" />}
          {content && 'error' in content ? <span role="alert" className="error">{content.error}</span> : name}
          <button type="button" disabled={busy} aria-label={`Remove ${name}`} onClick={() => select(selected.current.filter((_, n) => n !== i))}><X /></button>
        </span>)}
      </div>}
      <textarea ref={area} readOnly={busy} rows={1} aria-label="Message" placeholder={`Ask ${NAME} anything…`} value={s.draft} onChange={e => s.setDraft(e.target.value)} onPaste={paste}
        onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send() } }} />
      <div className="tools">
        <Menu trigger={toggle => <button type="button" className="pick" aria-label="Model" onClick={toggle}><Brain /><span className="cut">{modelTitle(model === 'auto' ? s.standard : model)}</span><ChevronDown /></button>}>
          <button type="button" className={model === 'auto' ? 'on' : ''} onClick={() => pickModel('auto')}>{s.standard === 'auto' ? 'Automatic' : 'Standard'}<small>{autoHint(s.standard)}</small></button>
          {s.models.map(m => <button type="button" key={m.name} className={model === m.name ? 'on' : ''} onClick={() => pickModel(m.name)}>{m.id}<small>{m.provider} · {m.local ? 'local' : 'remote service'}</small></button>)}
          {!s.models.length && <button type="button" onClick={() => s.go('models')}>Add a model provider…</button>}
        </Menu>
        <Menu trigger={toggle => <button type="button" className="pick" aria-label="Harness" onClick={toggle}><Server /><Light /><span className="cut">{s.profile.name}</span><ChevronDown /></button>}>
          {s.settings.profiles.map(p => <button type="button" key={p.name} className={p.name === s.profile.name ? 'on' : ''} onClick={() => s.connect(p.name)}>{p.name}<small>{p.url === 'local' ? 'Runs on this computer' : p.url}</small></button>)}
        </Menu>
        <Menu trigger={toggle => <button type="button" className="pick" title="Assistant and folder" aria-label="Assistant and folder" onClick={toggle}><SlidersHorizontal /></button>}>
          <h4>Assistant profile</h4>
          {agents.length > 1
            ? agents.map(a => <button type="button" key={a.name} className={a.name === agent ? 'on' : ''} onClick={() => session ? change({ agent: a.name }) : s.pickAgent(a.name)}>{a.title}</button>)
            : <p className="menu-note dim">{agents[0]?.title ?? agent}</p>}
          {agents.length <= 1 && !s.remote && !isDevice() && <button type="button" onClick={() => s.go('settings')}>New assistant…</button>}
          {s.can('workspaces') && <>
            <h4>Folder it may work in</h4>
            {!session && <button type="button" className={workspace ? '' : 'on'} onClick={() => s.pickWorkspace(null)}>No folder</button>}
            {s.workspaces.map(w => <button type="button" key={w.id} className={w.id === workspace?.id ? 'on' : ''} onClick={() => session ? change({ workspace_id: w.id }) : s.pickWorkspace(w)}>{w.name}<small>{w.path}</small></button>)}
            {!s.remote && !isDevice() && <button type="button" onClick={() => folder().catch(s.fail)}>Open another folder…</button>}
          </>}
        </Menu>
        <span className="grow" />
        <input ref={textFile} type="file" multiple hidden onChange={e => { add(e.target.files!); e.target.value = '' }} />
        <input ref={pictureFile} type="file" multiple hidden accept={PICTURES.join()} onChange={e => { add(e.target.files!); e.target.value = '' }} />
        <button type="button" disabled={busy} className="icon" title="Attach a text file" aria-label="Attach a text file" onClick={() => textFile.current!.click()}><Paperclip /></button>
        {s.can('images') && <button type="button" disabled={busy} className="icon" title="Attach a picture" aria-label="Attach a picture" onClick={() => pictureFile.current!.click()}><Image /></button>}
        {workspace && s.info && <Menu className="menu right" trigger={toggle => <button type="button" className="icon on" title={`Files and commands in ${workspace.name}: ${MODES[workspace.mode] ?? workspace.mode}`} aria-label="Files and commands" onClick={toggle}><Terminal /></button>}>
          <h4>Files and commands in {workspace.name}</h4>
          {Object.entries(s.info.modes).map(([mode, text]) => <button type="button" key={mode} className={mode === workspace.mode ? 'on' : ''} onClick={() => pickMode(mode)}>{MODES[mode] ?? mode}<small>{text}</small></button>)}
        </Menu>}
        {running
          ? <button type="button" className="send stop" title="Stop" aria-label="Stop" onClick={() => active.post(`/tasks/${running}/cancel`).catch(s.fail)}><Square fill="currentColor" /></button>
          : <button className="send" title="Send" aria-label="Send" disabled={busy || failed || !s.info}>{busy ? <i className="busy" /> : <SendHorizontal />}</button>}
      </div>
    </form>
  )
}
