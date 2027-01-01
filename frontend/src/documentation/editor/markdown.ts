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

/** Text that begins like a heading or a list but is neither: `# 3 on the list`, `1. of 4`. */
function escapeStart(content: JSONContent[]): JSONContent[] {
  const [first, ...rest] = content
  const match = first?.type === 'text' && !first.marks?.length ? /^(#{1,6}|[-+]|\d{1,9}[.)])(?=\s|$)|^(>|~~~)/.exec(first.text ?? '') : null
  if (!match) return content
  const start = match[0]
  const source = /^\d/.test(start) ? `${start.slice(0, -1)}\\${start.slice(-1)}` : `\\${start}`
  const left = first.text!.slice(start.length)
  return [{ type: 'rawInline', attrs: { source } }, ...(left ? [{ ...first, text: left }] : []), ...rest]
}

/**
 * The page as markdown can spell it.
 *
 * A line break is two spaces at the end of a line, which says nothing where no
 * text follows it: there it is written as the tag both readers understand.
 */
function spell(node: JSONContent): JSONContent {
  if (!node.content) return node
  if (node.type === 'codeBlock') {
    // A command box that itself holds a fence needs a longer one around it.
    const text = node.content.map((child) => child.text ?? '').join('')
    const longest = Math.max(0, ...(text.match(/`{3,}/g) ?? []).map((run) => run.length))
    if (!longest) return node
    const fence = '`'.repeat(longest + 1)
    return { type: 'rawBlock', attrs: { source: `${fence}${node.attrs?.language ?? ''}\n${text}\n${fence}` } }
  }
  const inline = node.type === 'paragraph' || node.type === 'heading'
  return {
    ...node,
    content: (inline ? escapeStart(node.content) : node.content).map((child, index, all) => {
      const next = all[index + 1]
      const bare = child.type === 'hardBreak' && inline && (!next || next.type === 'hardBreak' || index === 0 || node.type === 'heading')
      return bare ? { type: 'rawInline', attrs: { source: '<br>' } } : spell(child)
    }),
  }
}

export function toMarkdown(doc: JSONContent): string {
  const text = shared().serialize(spell(doc)).replace(/\s+$/, '')
  return text ? `${text}\n` : ''
}

interface MdNode {
  type: string
  value?: string
  children?: MdNode[]
  [key: string]: unknown
}

type Targets = Map<string, MdNode>

/** Where each `[text][1]` link points: the same link as one written out in place. */
function targets(root: MdNode, found: Targets = new Map()): Targets {
  for (const child of root.children ?? []) {
    if (child.type === 'definition' && !found.has(String(child.identifier))) found.set(String(child.identifier), child)
    targets(child, found)
  }
  return found
}

const inline = (type: string) => ['strong', 'emphasis', 'delete', 'link'].includes(type)

/** The parts of a parsed page that carry meaning, with spelling differences removed. */
function meaning(source: MdNode, links: Targets): unknown {
  let node = source
  if (node.type === 'html' && /^<br\s*\/?>$/i.test(node.value?.trim() ?? '')) return ['break', {}, []]
  const target = /^(?:link|image)Reference$/.test(node.type) ? links.get(String(node.identifier)) : undefined
  if (target) {
    node = { type: node.type.replace('Reference', ''), alt: node.alt, url: target.url, title: target.title, children: node.children }
  }
  if (node.type === 'text') return node.value?.replace(/\s+/g, ' ')
  const children: unknown[] = []
  for (const child of node.children ?? []) {
    if (child.type === 'definition') continue
    const next = meaning(child, links)
    const last = children.length - 1
    // Escapes and soft breaks split text differently; joined, it reads the same.
    if (typeof next === 'string' && typeof children[last] === 'string') children[last] = `${children[last]}${next}`
    else children.push(next)
  }
  const kept = ['value', 'url', 'title', 'alt', 'depth', 'ordered', 'start', 'checked', 'lang', 'meta', 'identifier']
  const facts = Object.fromEntries(kept.filter((key) => node[key] != null).map((key) => [key, node[key]]))
  if (node.type === 'table') facts.align = (node.align as unknown[]).map((side) => side ?? null)
  // Spaces at the ends of a line say nothing; spaces beside a bold word do.
  const edge = (at: number) => (inline(node.type) ? false : !children[at] || (children[at] as unknown[])[0] === 'break')
  const words = children.map((child, at) => {
    if (typeof child !== 'string') return child
    let text = child.replace(/\s+/g, ' ')
    if (edge(at - 1)) text = text.trimStart()
    if (edge(at + 1)) text = text.trimEnd()
    return text
  })
  return [node.type, facts, words.filter((word) => word !== '')]
}

function parsed(markdown: string): string {
  // `[!note]` on its own quoted line reads the same with or without a gap after it.
  const text = markdown.replace(/^(> ?\[![A-Za-z]+\][ \t]*)\n>[ \t]*\n/gm, '$1\n')
  const root = unified().use(remarkParse).use(remarkGfm).parse(text) as unknown as MdNode
  return JSON.stringify(meaning(root, targets(root)))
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
