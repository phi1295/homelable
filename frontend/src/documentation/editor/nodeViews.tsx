import { NodeViewWrapper, type NodeViewProps } from '@tiptap/react'

import { LivePanel } from '../components/LivePanel'
import type { LiveBlockName } from '../liveBlocks'
import { linkLabel, parseWikiLink, resolveWikiLink } from '../wikilinks'
import { useEditorScreen } from './context'

export function LiveBlockView({ node, selected }: NodeViewProps) {
  const { liveBlocks, onEditFacts } = useEditorScreen()
  const name = node.attrs.name as LiveBlockName
  return (
    <NodeViewWrapper contentEditable={false} data-drag-handle>
      <LivePanel name={name} facts={liveBlocks[name]} onEdit={onEditFacts} selected={selected} />
    </NodeViewWrapper>
  )
}

export function WikiLinkView({ node, selected }: NodeViewProps) {
  const { docs, devices } = useEditorScreen()
  const link = parseWikiLink(String(node.attrs.inner))
  const target = link ? resolveWikiLink(link, docs, devices) : null
  return (
    <NodeViewWrapper as="span" className="doc-link" data-missing={!target || undefined} data-selected={selected || undefined}>
      {link ? linkLabel(link, target, docs) : String(node.attrs.inner)}
    </NodeViewWrapper>
  )
}
