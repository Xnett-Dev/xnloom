// Tabs, and in each a tree of splits with panes at its leaves: what the window shows, kept between starts and saved as a
// layout in the harness. Only plain data, changed by the pure functions below, so that it is easy to test and to keep.

export type PaneKind = 'chat' | 'terminal' | 'sessions' | 'queue' | 'files' | 'changes'
/** A chat pane holds a session (null: a new one, not started yet); a terminal its id on the harness and the folder it is in. */
export interface Pane { id: string; kind: PaneKind; session?: string | null; terminal?: string; workspace?: string | null }
export interface Split { id: string; split: 'row' | 'column'; sizes: number[]; children: Node[] }
export type Node = Pane | Split
export interface Tab { id: string; title?: string; root: Node; focus: string; zoom?: string | null; pinned?: boolean }
export interface Desk { tabs: Tab[]; active: string; closed: Closed[] }
/** What was closed, to bring it back: a whole tab, or one pane of a tab. */
export type Closed = { tab: Tab } | { pane: Pane; from: string }

let made = 0
export const newId = (what: string) => `${what}-${Date.now().toString(36)}-${(made++).toString(36)}`
export const isSplit = (node: Node): node is Split => 'split' in node
export const chat = (session: string | null = null): Pane => ({ id: newId('pane'), kind: 'chat', session })
export const newTab = (pane: Pane = chat()): Tab => ({ id: newId('tab'), root: pane, focus: pane.id })
export const start = (): Desk => { const tab = newTab(); return { tabs: [tab], active: tab.id, closed: [] } }
const CLOSED_KEPT = 20

/** Every pane of a tree, in reading order. */
export function panes(node: Node): Pane[] {
  return isSplit(node) ? node.children.flatMap(panes) : [node]
}

export function findPane(desk: Desk, id: string): { tab: Tab; pane: Pane } | null {
  for (const tab of desk.tabs) {
    const pane = panes(tab.root).find(p => p.id === id)
    if (pane) return { tab, pane }
  }
  return null
}

function map(node: Node, change: (node: Node) => Node | null): Node | null {
  const changed = change(node)
  if (changed !== node || !isSplit(node)) return changed
  const children = node.children.map(c => map(c, change))
  if (children.every((c, i) => c === node.children[i])) return node
  const kept = children.flatMap((c, i) => c ? [[c, node.sizes[i]] as const] : [])
  if (!kept.length) return null
  if (kept.length === 1) return kept[0][0]       // a split of one is that one
  const sum = kept.reduce((n, [, s]) => n + s, 0)
  return { ...node, children: kept.map(([c]) => c), sizes: kept.map(([, s]) => s / sum) }
}

/** The pane split in two: the new one beside it (row: to the right, column: below), or before it. */
export function split(root: Node, at: string, way: 'row' | 'column', pane: Pane, before = false): Node {
  return map(root, node => {
    if (isSplit(node) || node.id !== at) return node
    return { id: newId('split'), split: way, sizes: [0.5, 0.5], children: before ? [pane, node] : [node, pane] }
  }) ?? pane
}

/** The tree without the pane; null when it was the last. */
export function remove(root: Node, id: string): Node | null {
  return map(root, node => !isSplit(node) && node.id === id ? null : node)
}

export function replace(root: Node, id: string, change: (pane: Pane) => Pane): Node {
  return map(root, node => !isSplit(node) && node.id === id ? change(node) : node)!
}

/** New sizes of a split's parts, as shares; each keeps at least a tenth. */
export function resize(root: Node, id: string, sizes: number[]): Node {
  const sum = sizes.reduce((a, b) => a + b, 0)
  const fair = sizes.map(s => Math.max(0.1, s / sum))
  const total = fair.reduce((a, b) => a + b, 0)
  return map(root, node => isSplit(node) && node.id === id && sizes.length === node.children.length ? { ...node, sizes: fair.map(s => s / total) } : node)!
}

/** Two panes change places, in one tree or across tabs. */
export function swap(desk: Desk, a: string, b: string): Desk {
  const one = findPane(desk, a)?.pane, two = findPane(desk, b)?.pane
  if (!one || !two || a === b) return desk
  return { ...desk, tabs: desk.tabs.map(t => ({ ...t, root: replace(replace(t.root, a, () => ({ ...two, id: '\u0000' })), b, () => one) })).map(t => ({ ...t, root: replace(t.root, '\u0000', () => two) })) }
}

/** A pane taken out of its tab and put beside the focused pane of another (a tab left empty is closed). */
export function move(desk: Desk, id: string, to: string): Desk {
  const found = findPane(desk, id)
  const target = desk.tabs.find(t => t.id === to)
  if (!found || !target || found.tab.id === to) return desk
  const tabs = desk.tabs.flatMap(t => {
    if (t.id === found.tab.id) {
      const root = remove(t.root, id)
      return root ? [{ ...t, root, focus: t.focus === id ? panes(root)[0].id : t.focus, zoom: t.zoom === id ? null : t.zoom }] : []
    }
    if (t.id === to) return [{ ...t, root: split(t.root, t.focus, 'row', found.pane), focus: id, zoom: null }]
    return [t]
  })
  return { ...desk, tabs, active: to }
}

export function closePane(desk: Desk, id: string): Desk {
  const found = findPane(desk, id)
  if (!found) return desk
  const root = remove(found.tab.root, id)
  if (!root) return closeTab(desk, found.tab.id)
  const tabs = desk.tabs.map(t => t.id === found.tab.id ? { ...t, root, focus: t.focus === id ? panes(root)[0].id : t.focus, zoom: t.zoom === id ? null : t.zoom } : t)
  return { ...desk, tabs, closed: [{ pane: found.pane, from: found.tab.id }, ...desk.closed].slice(0, CLOSED_KEPT) }
}

/** Closing a tab only takes it off the screen: what its sessions do goes on in the harness. A pinned tab stays. */
export function closeTab(desk: Desk, id: string): Desk {
  const at = desk.tabs.findIndex(t => t.id === id)
  if (at < 0 || desk.tabs[at].pinned) return desk
  const tabs = desk.tabs.filter(t => t.id !== id)
  const closed = [{ tab: desk.tabs[at] }, ...desk.closed].slice(0, CLOSED_KEPT)
  if (!tabs.length) { const tab = newTab(); return { tabs: [tab], active: tab.id, closed } }
  return { tabs, closed, active: desk.active === id ? tabs[Math.min(at, tabs.length - 1)].id : desk.active }
}

export function reopen(desk: Desk): Desk {
  const [last, ...rest] = desk.closed
  if (!last) return desk
  if ('tab' in last) return { tabs: [...desk.tabs, last.tab], active: last.tab.id, closed: rest }
  const home = desk.tabs.find(t => t.id === last.from)
  if (!home) { const tab = newTab(last.pane); return { tabs: [...desk.tabs, tab], active: tab.id, closed: rest } }
  return { ...desk, active: home.id, closed: rest, tabs: desk.tabs.map(t => t.id === home.id ? { ...t, root: split(t.root, t.focus, 'row', last.pane), focus: last.pane.id } : t) }
}

/** Tabs in a new order: the dragged one put where another is. Pinned tabs stay before the others. */
export function reorder(desk: Desk, id: string, before: string): Desk {
  const tab = desk.tabs.find(t => t.id === id)
  if (!tab || id === before) return desk
  const rest = desk.tabs.filter(t => t.id !== id)
  const at = rest.findIndex(t => t.id === before)
  rest.splice(at < 0 ? rest.length : at, 0, tab)
  return { ...desk, tabs: [...rest.filter(t => t.pinned), ...rest.filter(t => !t.pinned)] }
}

export function changeTab(desk: Desk, id: string, change: (tab: Tab) => Tab): Desk {
  const tabs = desk.tabs.map(t => t.id === id ? change(t) : t)
  return { ...desk, tabs: [...tabs.filter(t => t.pinned), ...tabs.filter(t => !t.pinned)] }
}

/** The sessions a desk shows, each once. */
export function sessionsOf(desk: Desk): string[] {
  return [...new Set(desk.tabs.flatMap(t => panes(t.root)).flatMap(p => p.kind === 'chat' && p.session ? [p.session] : []))]
}

/** A kept or saved desk, checked: anything that does not fit is left out rather than breaking the window. */
export function read(value: unknown): Desk | null {
  const good = (node: any): boolean => node && typeof node.id === 'string' && (Array.isArray(node.children)
    ? (node.split === 'row' || node.split === 'column') && node.children.length > 1 && node.children.every(good) && Array.isArray(node.sizes) && node.sizes.length === node.children.length
    : ['chat', 'terminal', 'sessions', 'queue', 'files', 'changes'].includes(node.kind))
  const desk = value as Desk
  if (!desk || !Array.isArray(desk.tabs) || !desk.tabs.length) return null
  const tabs = desk.tabs.filter(t => t && typeof t.id === 'string' && good(t.root)).map(t => panes(t.root).some(p => p.id === t.focus) ? t : { ...t, focus: panes(t.root)[0].id })
  if (!tabs.length) return null
  return { tabs, active: tabs.some(t => t.id === desk.active) ? desk.active : tabs[0].id, closed: Array.isArray(desk.closed) ? desk.closed.slice(0, CLOSED_KEPT) : [] }
}
