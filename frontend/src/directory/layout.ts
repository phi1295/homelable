import type { CardField, DirectoryCard, DirectoryDraft, DirectoryGroup, DirectoryLayout } from './types'

/** Where cards go when their group is deleted, and where new finds wait. It cannot be deleted itself. */
export const UNNAMED = 'unnamed'

const FIELDS: CardField[] = ['name', 'description', 'usage', 'icon', 'url']

export function findCard(layout: DirectoryLayout, id: string): { card: DirectoryCard; group: string | null } | null {
  for (const group of layout.groups) {
    const card = group.cards.find((c) => c.id === id)
    if (card) return { card, group: group.id }
  }
  const card = layout.off.find((c) => c.id === id)
  return card ? { card, group: null } : null
}

function without(layout: DirectoryLayout, id: string): DirectoryLayout {
  return {
    ...layout,
    groups: layout.groups.map((g) => (g.cards.some((c) => c.id === id) ? { ...g, cards: g.cards.filter((c) => c.id !== id) } : g)),
    off: layout.off.filter((c) => c.id !== id),
  }
}

/** Put a card in a group, before another card or last. Also how one that is off the page gets onto it. */
export function moveCard(layout: DirectoryLayout, id: string, groupId: string, beforeId: string | null = null): DirectoryLayout {
  const found = findCard(layout, id)
  if (!found || id === beforeId) return layout
  const card = { ...found.card, hidden: false, reason: null }
  const rest = without(layout, id)
  return {
    ...rest,
    groups: rest.groups.map((g) => {
      if (g.id !== groupId) return g
      const at = beforeId ? g.cards.findIndex((c) => c.id === beforeId) : -1
      const cards = [...g.cards]
      cards.splice(at < 0 ? cards.length : at, 0, card)
      return { ...g, cards }
    }),
  }
}

/** One place up or down within its group. */
export function nudgeCard(layout: DirectoryLayout, id: string, by: -1 | 1): DirectoryLayout {
  return {
    ...layout,
    groups: layout.groups.map((g) => {
      const at = g.cards.findIndex((c) => c.id === id)
      return at < 0 ? g : { ...g, cards: swap(g.cards, at, at + by) }
    }),
  }
}

export function nudgeGroup(layout: DirectoryLayout, id: string, by: -1 | 1): DirectoryLayout {
  const at = layout.groups.findIndex((g) => g.id === id)
  return { ...layout, groups: swap(layout.groups, at, at + by) }
}

function swap<T>(items: T[], from: number, to: number): T[] {
  if (to < 0 || to >= items.length) return items
  const out = [...items]
  ;[out[from], out[to]] = [out[to], out[from]]
  return out
}

export function editCard(layout: DirectoryLayout, id: string, changes: Partial<DirectoryCard>): DirectoryLayout {
  const edit = (c: DirectoryCard) => (c.id === id ? { ...c, ...changes } : c)
  return { ...layout, groups: layout.groups.map((g) => ({ ...g, cards: g.cards.map(edit) })), off: layout.off.map(edit) }
}

export function hideCard(layout: DirectoryLayout, id: string): DirectoryLayout {
  const found = findCard(layout, id)
  if (!found) return layout
  const rest = without(layout, id)
  return { ...rest, off: [{ ...found.card, hidden: true, pinned: false, reason: null }, ...rest.off] }
}

export function removeCard(layout: DirectoryLayout, id: string): DirectoryLayout {
  return without(layout, id)
}

export function editGroup(layout: DirectoryLayout, id: string, changes: Partial<DirectoryGroup>): DirectoryLayout {
  return { ...layout, groups: layout.groups.map((g) => (g.id === id ? { ...g, ...changes } : g)) }
}

export function addGroup(layout: DirectoryLayout, id: string): DirectoryLayout {
  const group: DirectoryGroup = { id, name: 'New group', collapsed: false, hidden: false, cards: [] }
  return { ...layout, groups: [...layout.groups, group] }
}

export function deleteGroup(layout: DirectoryLayout, id: string): DirectoryLayout {
  const gone = layout.groups.find((g) => g.id === id)
  if (!gone || id === UNNAMED) return layout
  return {
    ...layout,
    groups: layout.groups
      .filter((g) => g.id !== id)
      .map((g) => (g.id === UNNAMED ? { ...g, cards: [...g.cards, ...gone.cards] } : g)),
  }
}

export function addCard(layout: DirectoryLayout, groupId: string, id: string): DirectoryLayout {
  const card: DirectoryCard = {
    id, kind: 'manual', name: 'New card', description: '', url: '', auto_url: '', usage: '', icon: 'star',
    pinned: false, hidden: false, device: '', note: null, reason: null,
  }
  return { ...layout, groups: layout.groups.map((g) => (g.id === groupId ? { ...g, cards: [...g.cards, card] } : g)) }
}

/**
 * What to send. Only fields that differ from what was loaded go along, so a
 * name a scan refreshed in the meantime is not sent back as if it were typed.
 */
export function toDraft(layout: DirectoryLayout, loaded: DirectoryLayout): DirectoryDraft {
  const send = (card: DirectoryCard) => {
    const base = { id: card.id, kind: card.kind, pinned: card.pinned, hidden: card.hidden }
    if (card.kind === 'manual') {
      return { ...base, name: card.name, description: card.description, usage: card.usage, icon: card.icon, url: card.url }
    }
    const before = findCard(loaded, card.id)?.card
    const edits = Object.fromEntries(FIELDS.filter((f) => before && before[f] !== card[f]).map((f) => [f, card[f]]))
    return Object.keys(edits).length ? { ...base, edits } : base
  }
  // Hidden cards are kept in the last group, so what was typed on them is there when they come back.
  const kept = layout.off.filter((c) => c.hidden).map(send)
  return {
    version: loaded.version,
    title: layout.title,
    welcome: layout.welcome,
    groups: layout.groups.map((g) => ({
      id: g.id, name: g.name, collapsed: g.collapsed, hidden: g.hidden,
      cards: [...g.cards.map(send), ...(g.id === UNNAMED ? kept : [])],
    })),
  }
}
