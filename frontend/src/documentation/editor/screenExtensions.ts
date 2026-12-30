import { ReactNodeViewRenderer } from '@tiptap/react'

import { documentExtensions, LiveBlock, WikiLinkNode } from './extensions'
import { LiveBlockView, WikiLinkView } from './nodeViews'
import { Typing } from './typing'

/** The document model, with live facts and page links drawn as they read on the page. */
export function screenExtensions() {
  return [Typing, ...documentExtensions({
    live: LiveBlock.extend({ addNodeView: () => ReactNodeViewRenderer(LiveBlockView) }),
    link: WikiLinkNode.extend({ addNodeView: () => ReactNodeViewRenderer(WikiLinkView, { as: 'span' }) }),
  })]
}
