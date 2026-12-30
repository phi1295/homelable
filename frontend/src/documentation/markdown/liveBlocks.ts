import { liveBlockName } from '../liveBlocks'

interface Node {
  type: string
  value?: string
  children?: Node[]
  data?: { hName: string; hProperties: Record<string, unknown> }
}

const NOTE = /^\[!([A-Za-z]+)\][ \t]*(?:\n|$)/

/**
 * Turns the two things markdown has no node for into elements the renderer
 * can draw: a live marker (a comment, which would vanish) and a note box (a
 * quote opening with `[!note]`, which would print the brackets).
 */
export function remarkLiveBlocks() {
  return (tree: Node) => walk(tree)
}

function walk(node: Node): void {
  // A comment is for whoever reads the file, never for whoever reads the page.
  node.children = node.children?.filter((child) => child.type !== 'html' || !/^<!--/.test(child.value ?? '') || liveBlockName(child.value ?? ''))
  for (const child of node.children ?? []) {
    if (child.type === 'html') {
      const name = liveBlockName(child.value ?? '')
      if (name) {
        child.type = 'liveBlock'
        child.children = []
        child.data = { hName: 'live-block', hProperties: { name } }
      } else if (/^<br\s*\/?>$/i.test(child.value ?? '')) {
        // The line break a table cell is written with.
        child.type = 'break'
      }
      continue
    }
    const first = child.type === 'blockquote' ? child.children?.[0] : undefined
    const text = first?.type === 'paragraph' ? first.children?.[0] : undefined
    const note = text?.type === 'text' ? NOTE.exec(text.value ?? '') : null
    if (note && first && text) {
      text.value = (text.value ?? '').slice(note[0].length)
      if (!text.value && first.children?.length === 1) child.children = child.children?.slice(1)
      child.data = { hName: 'aside', hProperties: { dataNote: note[1].toLowerCase() } }
    }
    walk(child)
  }
}

interface Element {
  tagName?: string
  position?: unknown
  children?: Element[]
}

/** A checkbox is drawn by its list item and has no line of its own; a click needs one. */
export function rehypeTaskLines() {
  const visit = (node: Element, item?: Element): void => {
    if (node.tagName === 'input' && item) node.position ??= item.position
    for (const child of node.children ?? []) visit(child, node.tagName === 'li' ? node : item)
  }
  return (tree: Element) => visit(tree)
}
