// What every part of the window needs to know: the connection, what it offers, and what is open.
import { createContext, useContext, useState } from 'react'
import type { Agent, Info, Model, Profile, SessionRow, Settings, Skill, ToolRow, Workspace } from './api'

export type Page = 'home' | 'sessions' | 'projects' | 'skills' | 'models' | 'memory' | 'settings' | 'compare' | 'agents' | 'approvals'
export type Tab = 'files' | 'changes' | 'terminal'
export interface State {
  settings: Settings; profile: Profile; remote: boolean
  /** Connected over SSH to xnloom on another computer of the person's own: its folders and its shell are theirs too. */
  ssh: boolean
  /** Your own shell in the folder: on this computer, or on the one reached over SSH. */
  shell: boolean
  info: Info | null; problem: string
  models: Model[]; standard: string; modelProblems: Record<string, string>; skills: Skill[]; tools: ToolRow[]; workspaces: Workspace[]; sessions: SessionRow[]; memoryCount: number | null
  remoteAgents: Agent[]
  page: Page; session: string | null; workspace: Workspace | null; model: string; agent: string
  go: (page: Page) => void; open: (session: string | null) => void
  /** A session in a tab of its own, or beside the pane in front; where it is shown already, it is brought forward there. */
  openTab?: (session: string, beside?: boolean) => void; pickWorkspace: (w: Workspace | null) => void; pickModel: (m: string) => void; pickAgent: (a: string) => void
  connect: (name: string) => void; fail: (e: unknown) => void; draft: string; setDraft: (text: string) => void
  can: (capability: string) => boolean
  /** The folder in use here: the open session's, or the one chosen for the next. */
  folder: Workspace | null
  bench: { tab: Tab; file?: string } | null; openBench: (tab: Tab | null, file?: string) => void
}
export const Shared = createContext<State>(null!)
export const useShared = () => useContext(Shared)

export const ago = (seconds: number) => {
  const s = Date.now() / 1000 - seconds
  if (s < 60) return 'now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  return new Date(seconds * 1000).toLocaleDateString()
}
export const short = (n: number) => n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1000 ? `${(n / 1000).toFixed(n >= 1e4 ? 0 : 1)}k` : String(n)
/** What "auto" stands for here: the model set as the standard, or the choice made for each request. */
export const autoHint = (standard: string) => standard === 'auto' ? 'The best available model for each request' : `Your standard: ${modelTitle(standard)}`
/** "ollama/qwen3-coder:30b" -> "qwen3-coder:30b" */
export const modelTitle = (name: string) => name === 'auto' ? 'Automatic' : name.slice(name.indexOf('/') + 1)

export const TOOL_GROUPS: [string, (t: ToolRow) => boolean][] = [
  ['Shell / Terminal', t => t.kind === 'run'],
  ['File System', t => ['list_files', 'read_file', 'search_files', 'repo_map', 'search_code', 'write_file', 'edit_file'].includes(t.name)],
  ['Git', t => t.name.startsWith('git_') || t.name.startsWith('repo_')],
  ['Web', t => t.name.startsWith('web_')],
  ['MCP', t => t.source.startsWith('mcp')],
]
export function toolGroups(tools: ToolRow[]): [string, ToolRow[]][] {
  const rest = new Set(tools)
  const groups = TOOL_GROUPS.map(([name, fits]): [string, ToolRow[]] => {
    const found = [...rest].filter(fits)
    found.forEach(t => rest.delete(t))
    return [name, found]
  })
  return [...groups, ['System Tools', [...rest]] as [string, ToolRow[]]].filter(([, t]) => t.length)
}

/** A setting of this window only, kept between starts. */
export function useKept<T>(name: string, start: T): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(() => { try { return JSON.parse(localStorage.getItem(name) ?? '') } catch { return start } })
  return [value, next => { setValue(next); localStorage.setItem(name, JSON.stringify(next)) }]
}

export const KEYS: [string, string][] = [
  ['Ctrl+K', 'Commands, sessions and files'], ['Ctrl+N', 'New session'], ['Ctrl+F', 'Search in this session'], ['Ctrl+B', 'Show or hide the menu’s text'],
  ['Ctrl+Shift+B', 'Show or hide the menu'], ['Ctrl+.', 'Show or hide the context'], ['Ctrl+Shift+E', 'Files'], ['Ctrl+Shift+G', 'Changes'], ['Ctrl+J', 'Terminal'],
  ['Ctrl+S', 'Save the open file'], ['Ctrl+,', 'Settings'], ['Ctrl++', 'Make everything larger'], ['Ctrl+−', 'Make everything smaller'], ['Ctrl+0', 'Normal size'],
]

/** Ask for a folder: the system's own dialog in the desktop app, a typed path in a browser. */
export async function askFolder(): Promise<string | null> {
  if (window.__TAURI__) return await window.__TAURI__.core.invoke('pick_folder')
  return prompt('Full path of the folder on this computer')?.trim() || null
}
