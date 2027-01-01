import { describe, expect, it } from 'vitest'
import { addCard, addGroup, deleteGroup, editCard, hideCard, moveCard, nudgeCard, nudgeGroup, toDraft, UNNAMED } from '../layout'
import type { DirectoryCard, DirectoryLayout } from '../types'

export const card = (id: string, extra: Partial<DirectoryCard> = {}): DirectoryCard => ({
  id, kind: 'service', name: id, description: '', url: `https://${id}.example`, auto_url: `https://${id}.example`, usage: '', icon: 'tv',
  pinned: false, hidden: false, device: 'pi', note: null, reason: null, ...extra,
})

export const layout = (): DirectoryLayout => ({
  version: 'v1', title: 'Directory', welcome: '', arranged: true, can_undo: true,
  groups: [
    { id: 'a', name: 'Everyday', collapsed: false, hidden: false, cards: [card('one'), card('two'), card('three')] },
    { id: 'b', name: 'Gadgets', collapsed: false, hidden: false, cards: [] },
    { id: UNNAMED, name: 'Needs a name', collapsed: false, hidden: true, cards: [] },
  ],
  off: [card('worker', { reason: 'Works in the background', url: '' }), card('old', { hidden: true })],
  icons: { tv: { label: 'TV', svg: '<path d="M0 0"/>' }, 'app-window': { label: 'App', svg: '' } },
})

const order = (l: DirectoryLayout, id = 'a') => l.groups.find((g) => g.id === id)!.cards.map((c) => c.id)

describe('arranging the directory', () => {
  it('moves cards within and between groups', () => {
    expect(order(moveCard(layout(), 'three', 'a', 'one'))).toEqual(['three', 'one', 'two'])
    const moved = moveCard(layout(), 'one', 'b')
    expect([order(moved), order(moved, 'b')]).toEqual([['two', 'three'], ['one']])
    expect(order(moveCard(layout(), 'one', 'a', 'one'))).toEqual(['one', 'two', 'three'])
    expect(order(nudgeCard(layout(), 'two', -1))).toEqual(['two', 'one', 'three'])
    expect(order(nudgeCard(layout(), 'one', -1))).toEqual(['one', 'two', 'three'])
  })

  it('brings on what was off the page, and hides what was on it', () => {
    const added = moveCard(moveCard(layout(), 'worker', 'b'), 'old', 'b')
    expect(added.groups[1].cards.map((c) => [c.id, c.hidden, c.reason])).toEqual([['worker', false, null], ['old', false, null]])
    expect(added.off).toEqual([])
    const hidden = hideCard(layout(), 'one')
    expect([order(hidden), hidden.off[0].id, hidden.off[0].hidden]).toEqual([['two', 'three'], 'one', true])
  })

  it('loses no card when its group is deleted, and keeps the group for new finds', () => {
    const left = deleteGroup(layout(), 'a')
    expect(left.groups.map((g) => g.id)).toEqual(['b', UNNAMED])
    expect(order(left, UNNAMED)).toEqual(['one', 'two', 'three'])
    expect(deleteGroup(layout(), UNNAMED).groups).toHaveLength(3)
    expect(nudgeGroup(addGroup(layout(), 'n'), 'n', -1).groups.map((g) => g.id)).toEqual(['a', 'b', 'n', UNNAMED])
  })

  it('sends only what was changed by hand', () => {
    const loaded = layout()
    const edited = addCard(editCard(editCard(loaded, 'one', { name: 'Uno', pinned: true }), 'two', { url: '' }), 'b', 'mine')
    const draft = toDraft(edited, loaded)
    expect(draft.groups[0].cards).toEqual([
      { id: 'one', kind: 'service', pinned: true, hidden: false, edits: { name: 'Uno' } },
      { id: 'two', kind: 'service', pinned: false, hidden: false, edits: { url: '' } },
      { id: 'three', kind: 'service', pinned: false, hidden: false },
    ])
    expect(draft.groups[1].cards[0]).toMatchObject({ kind: 'manual', name: 'New card', url: '' })
    // Hidden cards go along; what merely has no card does not.
    expect(draft.groups[2].cards.map((c) => [c.id, c.hidden])).toEqual([['old', true]])
  })
})
