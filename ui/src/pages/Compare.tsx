import { useState } from 'react'
import { type Task, active, changed, useData } from '../api'
import { Text } from '../parts'
import { modelTitle, short, useShared } from '../state'
import { RUNNING, useTask } from '../task'

/** The same question to several models, each in its own session, so any of them can be continued. */
export default function Compare() {
  const s = useShared()
  const [chosen, setChosen] = useState<string[]>([])
  const [text, setText] = useState('')
  const [runs, setRuns] = useState<{ session: string; task: string; model: string }[]>([])
  const start = async () => {
    setRuns([])
    for (const model of chosen) {
      const session = await active.post('/sessions', { title: `${text.trim().slice(0, 50)} (${modelTitle(model)})`, agent: s.agent, model })
      const task = await active.post(`/sessions/${session.id}/messages`, { text })
      setRuns(r => [...r, { session: session.id, task: task.id, model }])
    }
    changed('/sessions')
  }
  return (
    <div className="page wide">
      <header><h1>Compare models</h1></header>
      <form className="form" onSubmit={e => { e.preventDefault(); start().catch(s.fail) }}>
        <textarea className="search" rows={3} required aria-label="Question" placeholder="Ask every chosen model the same question" value={text} onChange={e => setText(e.target.value)} />
        <div className="chips">{s.models.map(m => <label className="check" key={m.name}><input type="checkbox" checked={chosen.includes(m.name)} disabled={!chosen.includes(m.name) && chosen.length >= 4} onChange={e => setChosen(c => e.target.checked ? [...c, m.name] : c.filter(x => x !== m.name))} />{m.id}</label>)}</div>
        <div className="row"><button className="btn primary" disabled={chosen.length < 2}>Compare</button><small className="dim">Two to four models. Models on the same machine share it, so compare speed one at a time.</small></div>
      </form>
      <div className="compare">{runs.map(r => <Answer key={r.task} {...r} />)}</div>
    </div>
  )
}

function Answer({ session, task, model }: { session: string; task: string; model: string }) {
  const s = useShared()
  const { data, reload } = useData<Task>(`/tasks/${task}`)
  const live = useTask(data, reload)
  const running = !live.done && (!data || RUNNING.includes(data.status))
  const usage = live.usage
  return (
    <section>
      <header className="row"><b className="cut grow">{modelTitle(model)}</b>{running ? <i className="busy" /> : <button className="btn" onClick={() => s.open(session)}>Continue</button>}</header>
      {usage && <small className="dim">{short(usage.output_tokens)} tokens{usage.tokens_per_second ? ` · ${usage.tokens_per_second.toFixed(0)} per second` : ''}{usage.first_token_ms ? ` · first word after ${(usage.first_token_ms / 1000).toFixed(1)} s` : ''}</small>}
      <Text text={live.text} />
      {live.done && live.done.status !== 'completed' && <p className="error">{live.done.reason ?? live.done.status}</p>}
    </section>
  )
}
