export interface DirectoryCard {
  id: string
  kind: 'service' | 'device' | 'manual'
  name: string
  description: string
  /** Where Open leads. Empty when there is nothing to open. */
  url: string
  /** The link Homelable would choose by itself. */
  auto_url: string
  usage: string
  icon: string
  pinned: boolean
  hidden: boolean
  device: string
  /** Something to know about it, such as not having been seen for two weeks. */
  note: string | null
  /** Why it is not on the page, when it is not. */
  reason: string | null
}

export interface DirectoryGroup {
  id: string
  name: string
  collapsed: boolean
  hidden: boolean
  cards: DirectoryCard[]
}

export interface DirectoryLayout {
  version: string
  title: string
  welcome: string
  arranged: boolean
  can_undo: boolean
  groups: DirectoryGroup[]
  off: DirectoryCard[]
  icons: Record<string, { label: string; svg: string }>
}

export type CardField = 'name' | 'description' | 'usage' | 'icon' | 'url'

interface SentCard extends Partial<Record<CardField, string>> {
  id: string
  kind: DirectoryCard['kind']
  pinned: boolean
  hidden: boolean
  edits?: Partial<Record<CardField, string>>
}

/** The page as it is sent to be saved or previewed. */
export interface DirectoryDraft {
  version: string
  title: string
  welcome: string
  groups: (Omit<DirectoryGroup, 'cards'> & { cards: SentCard[] })[]
}
