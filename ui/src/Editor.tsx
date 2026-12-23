import { HighlightStyle, LanguageDescription, syntaxHighlighting } from '@codemirror/language'
import { languages } from '@codemirror/language-data'
import { Compartment, EditorState } from '@codemirror/state'
import { EditorView, keymap } from '@codemirror/view'
import { tags as t } from '@lezer/highlight'
import { basicSetup } from 'codemirror'
import { useEffect, useRef } from 'react'

const look = EditorView.theme({
  '&': { height: '100%', backgroundColor: 'var(--sunken)', color: 'var(--text)', fontSize: 'var(--fs-code)' },
  '.cm-scroller': { fontFamily: 'var(--mono)', lineHeight: '1.5' },
  '.cm-gutters': { backgroundColor: 'var(--sunken)', color: 'var(--dim)', border: 'none' },
  '.cm-activeLine, .cm-activeLineGutter': { backgroundColor: 'color-mix(in srgb, var(--raised) 60%, transparent)' },
  '.cm-cursor': { borderLeftColor: 'var(--sky)' },
  '&.cm-focused': { outline: 'none' },
  '&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground': { backgroundColor: 'color-mix(in srgb, var(--blue) 35%, transparent)' },
  '.cm-selectionMatch': { backgroundColor: 'color-mix(in srgb, var(--blue) 18%, transparent)' },
  '.cm-panels, .cm-tooltip': { backgroundColor: 'var(--menu)', color: 'var(--text)', borderColor: 'var(--line-2)' },
  '.cm-tooltip-autocomplete > ul > li[aria-selected]': { backgroundColor: 'var(--tint)', color: 'var(--text)' },
  '.cm-textfield': { backgroundColor: 'var(--sunken)', border: '1px solid var(--line-2)' }, '.cm-button': { backgroundImage: 'none', backgroundColor: 'var(--raised)', border: '1px solid var(--line-2)' },
  '.cm-searchMatch': { backgroundColor: 'color-mix(in srgb, var(--amber) 35%, transparent)' }, '.cm-foldPlaceholder': { backgroundColor: 'var(--raised)', border: 'none', color: 'var(--soft)' },
}, { dark: true })
const colours = syntaxHighlighting(HighlightStyle.define([
  { tag: [t.keyword, t.operatorKeyword, t.modifier, t.standard(t.name), t.tagName], color: 'var(--sky)' }, { tag: [t.string, t.special(t.string), t.attributeName, t.propertyName], color: 'var(--code-str)' },
  { tag: [t.number, t.bool, t.null, t.atom], color: 'var(--code-num)' }, { tag: [t.comment, t.meta], color: 'var(--dim)' }, { tag: [t.function(t.variableName), t.definition(t.variableName), t.heading, t.className, t.typeName], color: 'var(--code-fn)' },
  { tag: t.link, color: 'var(--sky)', textDecoration: 'underline' }, { tag: t.strong, fontWeight: 'bold' }, { tag: t.emphasis, fontStyle: 'italic' },
]))

/** `text` is what it starts with; a new `key` starts it again. */
export default function Editor({ path, text, changed, save }: { path: string; text: string; changed: (text: string) => void; save: () => void }) {
  const box = useRef<HTMLDivElement>(null)
  const now = useRef({ changed, save })
  now.current = { changed, save }
  useEffect(() => {
    const language = new Compartment()
    // The file keeps its own line ends. One that mixes them shows the odd ones instead of changing them.
    const ends = /\r\n/.test(text) && !/[^\r]\n|^\n/.test(text) ? '\r\n' : '\n'
    const view = new EditorView({
      parent: box.current!,
      state: EditorState.create({ doc: text, extensions: [
        keymap.of([{ key: 'Mod-s', preventDefault: true, run: () => { now.current.save(); return true } }]), basicSetup, look, colours, language.of([]), EditorState.lineSeparator.of(ends),
        EditorView.contentAttributes.of({ 'aria-label': `Text of ${path}` }),
        EditorView.updateListener.of(u => { if (u.docChanged) now.current.changed(u.state.sliceDoc()) }),
      ] }),
    })
    let gone = false
    LanguageDescription.matchFilename(languages, path.slice(path.lastIndexOf('/') + 1))?.load().then(found => { if (!gone) view.dispatch({ effects: language.reconfigure(found) }) }, () => {})
    view.focus()
    return () => { gone = true; view.destroy() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  return <div className="editor" ref={box} />
}
