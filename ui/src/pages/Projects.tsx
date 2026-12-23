import { FolderOpen, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { type Workspace, active, changed, isDevice, local } from '../api'
import { OpenFolder } from '../Folders'
import { Switch } from '../parts'
import { useShared } from '../state'
import { NAME } from '../brand'

export default function Projects() {
  const s = useShared()
  const [open, setOpen] = useState<string | null>(null)
  const change = (w: Workspace, values: object) => active.patch(`/workspaces/${w.id}`, values).then(() => changed('/workspaces'), s.fail)
  const remove = (w: Workspace) => { if (confirm(`Remove ${w.name} from ${NAME}? The folder itself is not touched; what ${NAME} remembers about it is deleted.`)) active.remove(`/workspaces/${w.id}`).then(() => changed('/workspaces', '/memory'), s.fail) }
  if (!s.can('workspaces')) return <div className="page"><header><h1>Projects</h1></header><div className="empty">{s.profile.name} does not work in folders from here.</div></div>
  return (
    <div className="page">
      <header><h1 className="grow">Projects</h1><OpenFolder opened={w => setOpen(w.id)} /></header>
      <p>A project is a folder the assistant may work in. It reaches nothing outside it, and you decide what it may do without asking.{s.info && ` ${s.info.sandbox}`}</p>
      {!s.remote && !isDevice() && s.can('check_tests') && s.settings && <div className="form">
        <Switch label="Run the tests before the answer" hint="When the assistant changed files, the project's tests run in the sandbox before it answers, as the folder allows commands. When they fail, it gets one chance to fix them." value={s.settings.check_tests !== false} set={check_tests => local.patch('/settings', { check_tests }).then(() => changed('/settings'), s.fail)} />
      </div>}
      <div className="list">
        {s.workspaces.map(w => (
          <div className="item wrap" key={w.id}>
            <button className="grow" aria-expanded={open === w.id} onClick={() => setOpen(open === w.id ? null : w.id)}><b>{w.name}</b><small className="mono">{w.path}</small></button>
            <button className="btn" onClick={() => { s.pickWorkspace(w); s.open(null) }}><FolderOpen />Work here</button>
            {!isDevice() && <button className="icon" aria-label={`Remove ${w.name}`} title="Remove" onClick={() => remove(w)}><Trash2 /></button>}
            {open === w.id && s.info && <div className="form">
              <fieldset className="plain"><legend>What it may do</legend>
                {Object.entries(s.info.modes).map(([mode, text]) => <label className="check" key={mode}><input type="radio" name={w.id} checked={w.mode === mode} onChange={() => change(w, { mode })} /><span>{text}</span></label>)}
              </fieldset>
              <Switch label="Commands may use the network" hint="Off, a command cannot send anything out of this computer." value={w.network} set={network => change(w, { network })} />
              {w.rules.length > 0 && <div><span className="soft">Always allowed here</span>{w.rules.map(r => <div className="row" key={r}><code className="grow">{r}</code><button className="btn" onClick={() => change(w, { rules: w.rules.filter(x => x !== r) })}>Remove</button></div>)}</div>}
            </div>}
          </div>
        ))}
      </div>
      {!s.workspaces.length && <div className="empty">No folders yet.</div>}
    </div>
  )
}
