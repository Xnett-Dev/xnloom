// Settings > Appearance > Loomi: where the figure is shown, how it moves and what the status says. Kept on this computer.
import { useState } from 'react'
import { Field, Switch } from '../parts'
import { Loomi, SPEC, resetLoomi, setLoomi, useLoomi } from '.'
import type { LoomiSettings } from './machine'

const MODES: [LoomiSettings['mode'], string, string][] = [
  ['minimal', 'Minimal', 'Only the technical messages, as before Loomi.'],
  ['loomi', 'Loomi', 'Loomi and its messages, standing still.'],
  ['animated', 'Animated', 'Loomi moves with what the harness does.'],
]
const INTENSITY: [LoomiSettings['intensity'], string][] = [['subtle', 'Subtle'], ['normal', 'Normal'], ['lively', 'Lively']]
const SIZE: [LoomiSettings['size'], string][] = [['small', 'Small'], ['medium', 'Medium'], ['large', 'Large']]
const MOTION: [LoomiSettings['reduce_motion'], string][] = [['system', 'As the system asks'], ['on', 'Always'], ['off', 'Never']]
/** The looks of the preview, with the state whose message each shows. */
const LOOKS: [string, string, string][] = [['idle', 'Idle', 'idle'], ['thinking', 'Thinking', 'thinking'], ['working', 'Working', 'tool'], ['learning', 'Learning', 'learning'],
  ['completed', 'Done', 'completed'], ['waiting', 'Waiting', 'waiting'], ['error', 'Error', 'error']]

function Segments<T extends string>({ label, value, choices, set, disabled, hint }: { label: string; value: T; choices: [T, string][]; set: (v: T) => void; disabled?: boolean; hint?: string }) {
  return <div className="field"><span>{label}</span><div className="segments" role="group" aria-label={label}>{choices.map(([name, title]) =>
    <button type="button" key={name} disabled={disabled} aria-pressed={value === name} onClick={() => set(name)}>{title}</button>)}</div>{hint && <small>{hint}</small>}</div>
}

export default function LoomiSection() {
  const look = useLoomi()
  const s = look.settings
  const [shown, setShown] = useState('thinking')
  const off = s.mode === 'minimal'
  const state = LOOKS.find(l => l[0] === shown)![2]
  return <>
    <div className="row"><h3 className="grow" id="settings-loomi">{SPEC.name}</h3><button className="btn" onClick={resetLoomi}>Reset {SPEC.name}</button></div>
    <p className="soft">{SPEC.name} shows the harness at work: how it weaves models, memory, skills, tools and helpers together. It follows what the harness really does,
      and is not an assistant of its own. Kept on this computer; the terminal interface has the same settings in config.yaml.</p>
    <div className="loomi-settings">
      <div className="form look">
        <Segments label="Mode" value={s.mode} choices={MODES.map(([m, t]) => [m, t])} set={mode => setLoomi({ mode })} hint={MODES.find(m => m[0] === s.mode)![2]} />
        <Segments label="Mascot size" value={s.size} choices={SIZE} set={size => setLoomi({ size })} disabled={off} />
        <Switch label={`Show ${SPEC.name}`} value={s.show} set={show => setLoomi({ show })} />
        <Switch label="Enable animations" hint={s.mode !== 'animated' ? 'Moves in the Animated mode only.' : undefined} value={s.animations} set={animations => setLoomi({ animations })} />
        <Switch label="Show on the welcome screen" value={s.welcome} set={welcome => setLoomi({ welcome })} />
        <Switch label="Show during thinking" hint="Beside the status of the answer that runs." value={s.thinking} set={thinking => setLoomi({ thinking })} />
        <Switch label="Show in session tabs" hint="For sessions that work behind another tab." value={s.tabs} set={tabs => setLoomi({ tabs })} />
        <Switch label="Show during background work" hint="Tasks, helpers and learning in the status bar." value={s.background} set={background => setLoomi({ background })} />
        <Switch label="Loom-inspired status messages" hint={`“${SPEC.states.thinking.message}”, “${SPEC.states.context.message}”`} value={s.loom_messages} set={loom_messages => setLoomi({ loom_messages })} />
        <Switch label="Technical status messages" hint={s.loom_messages ? 'Under the loom-inspired line: “Asking …”, “Reading …”.' : 'Always shown while the loom-inspired ones are off.'} value={s.technical_messages} set={technical_messages => setLoomi({ technical_messages })} />
        <Segments label="Animation intensity" value={s.intensity} choices={INTENSITY} set={intensity => setLoomi({ intensity })} disabled={off} />
        <Field label="Reduce motion" hint={look.motion ? undefined : 'Loomi stands still now.'}>
          <select value={s.reduce_motion} onChange={e => setLoomi({ reduce_motion: e.target.value as LoomiSettings['reduce_motion'] })}>{MOTION.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></Field>
      </div>
      <figure className="loomi-preview" aria-label={`${SPEC.name} preview`}>
        {look.figure ? <Loomi visual={shown} place="welcome" hero /> : <i className="pulse" aria-hidden />}
        <figcaption>{look.loom ? SPEC.states[state].message : 'Technical messages only'}</figcaption>
        <div className="segments" role="group" aria-label="Preview state">{LOOKS.map(([v, title]) =>
          <button type="button" key={v} aria-pressed={shown === v} onClick={() => setShown(v)}>{title}</button>)}</div>
      </figure>
    </div>
  </>
}
