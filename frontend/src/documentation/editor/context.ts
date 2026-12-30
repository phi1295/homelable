import { createContext, useContext } from 'react'

import type { LiveBlockName } from '../liveBlocks'
import type { LinkableDevice, LinkableDoc } from '../wikilinks'

/** What the nodes drawn inside the page need from the screen around it. */
export interface EditorContext {
  docs: LinkableDoc[]
  devices: LinkableDevice[]
  liveBlocks: Partial<Record<LiveBlockName, string>>
  onEditFacts?: () => void
}

export const EditorScreen = createContext<EditorContext>({ docs: [], devices: [], liveBlocks: {} })
export const useEditorScreen = () => useContext(EditorScreen)
