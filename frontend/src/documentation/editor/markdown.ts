import { MarkdownManager } from '@tiptap/markdown'
import type { JSONContent } from '@tiptap/core'
import remarkGfm from 'remark-gfm'
import remarkParse from 'remark-parse'
import { unified } from 'unified'

import { documentExtensions } from './extensions'

let manager: MarkdownManager | null = null

function shared(): MarkdownManager {
  manager ??= new MarkdownManager({ extensions: documentExtensions() })
  return manager
}

/** A line wrapped in the file is one line on the page; left in, typing near it would break it for real. */
function unwrap(node: JSONContent): JSONContent {
  if (node.type === 'codeBlock') return node
  if (node.type === 'text') return { ...node, text: node.text?.replace(/[ \t]*\r?\n[ \t]*/g, ' ') }
  return node.content ? { ...node, content: node.content.map(unwrap) } : node
}

export function toEditor(markdown: string): JSONContent {
  const doc = unwrap(shared().parse(markdown))
  return doc.content?.length ? doc : { type: 'doc', content: [{ type: 'paragraph' }] }
}

export function toMarkdown(doc: JSONContent): string {
  const text = shared().serialize(doc).replace(/\s+$/, '')
  return text ? `${text}\n` : ''
}

interface MdNode {
  type: string
  value?: string
  children?: MdNode[]
  [key: string]: unknown
}

/** The parts of a parsed page that carry meaning, with spelling differences removed. */
function meaning(node: MdNode): unknown {
  if (node.type === 'text') return node.value?.replace(/\s+/g, ' ')
  const children: unknown[] = []
  for (const child of node.children ?? []) {
    const next = meaning(child)
    const last = children.length - 1
    // Escapes and soft breaks split text differently; joined, it reads the same.
    if (typeof next === 'string' && typeof children[last] === 'string') children[last] = `${children[last]}${next}`
    else children.push(next)
  }
  const kept = ['value', 'url', 'alt', 'depth', 'ordered', 'start', 'checked', 'lang', 'meta', 'identifier']
  const facts = Object.fromEntries(kept.filter((key) => node[key] != null).map((key) => [key, node[key]]))
  if (node.type === 'table') facts.align = (node.align as unknown[]).map((side) => side ?? null)
  return [node.type, facts, children.map((c) => (typeof c === 'string' ? c.replace(/\s+/g, ' ').trim() : c)).filter((c) => c !== '')]
}

function parsed(markdown: string): string {
  // `[!note]` on its own quoted line reads the same with or without a gap after it.
  const text = markdown.replace(/^(> ?\[![A-Za-z]+\][ \t]*)\n>[ \t]*\n/gm, '$1\n')
  return JSON.stringify(meaning(unified().use(remarkParse).use(remarkGfm).parse(text) as unknown as MdNode))
}

/**
 * Whether the visual editor can hold this page without losing anything.
 *
 * Checked by doing it: read the page in, write it out, and compare what the two
 * *mean*. A page that would lose something is opened as text instead.
 */
export function canEditVisually(markdown: string): boolean {
  try {
    return parsed(markdown) === parsed(toMarkdown(toEditor(markdown)))
  } catch {
    return false
  }
}
