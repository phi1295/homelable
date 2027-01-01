import { Node, type AnyExtension, type JSONContent } from '@tiptap/core'
import Image from '@tiptap/extension-image'
import { OrderedList, TaskItem, TaskList } from '@tiptap/extension-list'
import { TableKit } from '@tiptap/extension-table'
import StarterKit from '@tiptap/starter-kit'

import { LIVE_BLOCKS, liveBlockName, liveMarker, type LiveBlockName } from '../liveBlocks'

/**
 * What a page can hold, as the visual editor knows it.
 *
 * A page is still stored as markdown — search, history, links, export and the
 * git backup all read it — so every node here says how it is read from
 * markdown and how it is written back. Anything markdown can hold that has no
 * node of its own is carried through untouched as a "raw" node.
 */

const LIVE = Object.keys(LIVE_BLOCKS).join('|')

export const LiveBlock = Node.create({
  name: 'liveBlock',
  group: 'block',
  atom: true,
  draggable: true,
  addAttributes: () => ({ name: { default: 'device-info' } }),
  parseHTML: () => [{ tag: 'div[data-live-block]', getAttrs: (el) => ({ name: el.getAttribute('data-live-block') }) }],
  renderHTML: ({ node }) => ['div', { 'data-live-block': node.attrs.name }],
  markdownTokenizer: {
    name: 'liveBlock',
    level: 'block',
    start: (src) => src.indexOf('<!-- live:'),
    tokenize: (src) => {
      const match = new RegExp(`^[ \\t]*<!-- live:(?:${LIVE}) -->[ \\t]*(?:\\n+|$)`).exec(src)
      return match ? { type: 'liveBlock', raw: match[0], text: match[0].trim() } : undefined
    },
  },
  parseMarkdown: (token) => ({ type: 'liveBlock', attrs: { name: liveBlockName(token.text ?? '') } }),
  renderMarkdown: (node: JSONContent) => liveMarker(node.attrs?.name as LiveBlockName),
})

export const WikiLinkNode = Node.create({
  name: 'wikiLink',
  group: 'inline',
  inline: true,
  atom: true,
  addAttributes: () => ({ inner: { default: '' } }),
  parseHTML: () => [{ tag: 'span[data-wiki-link]', getAttrs: (el) => ({ inner: el.getAttribute('data-wiki-link') }) }],
  renderHTML: ({ node }) => ['span', { 'data-wiki-link': node.attrs.inner }, node.attrs.inner],
  markdownTokenizer: {
    name: 'wikiLink',
    level: 'inline',
    start: (src) => src.indexOf('[['),
    tokenize: (src) => {
      const match = /^\[\[([^\]\n]+)\]\]/.exec(src)
      return match ? { type: 'wikiLink', raw: match[0], text: match[1] } : undefined
    },
  },
  parseMarkdown: (token) => ({ type: 'wikiLink', attrs: { inner: token.text } }),
  renderMarkdown: (node: JSONContent) => `[[${node.attrs?.inner}]]`,
})

/**
 * Where a paragraph gives way to a block of ours. Asked with the paragraph's
 * first letter cut off, so a match at the very start is the middle of a line.
 */
function lineStart(src: string, pattern: RegExp): number {
  const at = src.search(pattern)
  return at < 0 ? -1 : at + 1
}

export const NOTE_KINDS = [
  { id: 'note', label: 'Note' },
  { id: 'tip', label: 'Tip' },
  { id: 'important', label: 'Important' },
  { id: 'warning', label: 'Warning' },
  { id: 'caution', label: 'Caution' },
] as const

export const NoteBox = Node.create({
  name: 'noteBox',
  group: 'block',
  content: 'block+',
  defining: true,
  addAttributes: () => ({ kind: { default: 'note' } }),
  parseHTML: () => [{ tag: 'div[data-note]', getAttrs: (el) => ({ kind: el.getAttribute('data-note') }) }],
  renderHTML: ({ node }) => [
    'div',
    { 'data-note': String(node.attrs.kind), 'data-kind': String(node.attrs.kind).toLowerCase(), class: 'note-box' },
    0,
  ],
  markdownTokenizer: {
    name: 'noteBox',
    level: 'block',
    start: (src) => lineStart(src, /\n> ?\[!/),
    tokenize: (src, _tokens, lexer) => {
      const match = /^> ?\[!([A-Za-z]+)\][ \t]*(?:\n|$)((?:>[^\n]*(?:\n|$))*)\n*/.exec(src)
      if (!match) return undefined
      const inner = match[2].replace(/^> ?/gm, '').trim()
      return { type: 'noteBox', raw: match[0], text: match[1], tokens: inner ? lexer.blockTokens(inner) : [] }
    },
  },
  parseMarkdown: (token, helpers) => {
    const content = helpers.parseChildren(token.tokens ?? [])
    return { type: 'noteBox', attrs: { kind: token.text }, content: content.length ? content : [{ type: 'paragraph' }] }
  },
  renderMarkdown: (node: JSONContent, helpers) => {
    const inner = helpers.renderChildren(node.content ?? [], '\n\n')
    const quoted = inner.split('\n').map((line: string) => (line ? `> ${line}` : '>')).join('\n')
    return `> [!${node.attrs?.kind}]\n${quoted}`
  },
})

/**
 * Numbered lists, read by the same code as every other list.
 *
 * The extension's own reader takes one space too few off the lines inside an
 * item, so a command in step 2 of a guide came back with a space before it.
 */
export const NumberedList = OrderedList.extend({
  markdownTokenizer: { name: 'orderedList', level: 'block', start: () => -1, tokenize: () => undefined },
  parseMarkdown: (token, helpers) => {
    if (token.type !== 'list' || !token.ordered) return []
    const start = Number(token.start || 1)
    return {
      type: 'orderedList',
      ...(start === 1 ? {} : { attrs: { start } }),
      content: helpers.parseChildren(token.items ?? []),
    }
  },
})

/** What a kept piece of source is called on the page; nobody is shown the source itself. */
function rawLabel(source: string): string {
  const note = /^\[\^([^\]\n]+)\](:?)/.exec(source)
  if (note) return note[2] ? `Footnote ${note[1]}: ${source.slice(note[0].length).trim()}` : note[1]
  const shown = source.replace(/<!--[\s\S]*?-->/g, '').replace(/<\/?[A-Za-z][^>]*>/g, ' ').replace(/\s+/g, ' ').trim()
  return shown || 'Hidden note, kept as it is'
}

/** Markup the page does not show — a hidden comment, a stray tag — kept exactly as written. */
export const RawBlock = Node.create({
  name: 'rawBlock',
  group: 'block',
  atom: true,
  addAttributes: () => ({ source: { default: '' } }),
  parseHTML: () => [{ tag: 'div[data-raw]', getAttrs: (el) => ({ source: el.getAttribute('data-raw') }) }],
  renderHTML: ({ node }) => [
    'div',
    { 'data-raw': node.attrs.source, class: 'raw-block', title: 'Kept as it is' },
    rawLabel(String(node.attrs.source)),
  ],
  markdownTokenizer: {
    name: 'rawBlock',
    level: 'block',
    start: (src) => lineStart(src, /\n(?:<|\[\^)/),
    tokenize: (src) => {
      if (new RegExp(`^[ \\t]*<!-- live:(?:${LIVE}) -->[ \\t]*(?:\\n|$)`).test(src)) return undefined
      const match =
        /^\[\^[^\]\n]+\]:[^\n]*(?:\n(?:[ \t]{2,}[^\n]+|\n+[ ]{4}[^\n]+|(?!\[\^|[ \t]*(?:\n|$))[^\n]+))*(?:\n+|$)/.exec(src) ??
        /^<!--[\s\S]*?-->[^\n]*(?:\n+|$)/.exec(src) ??
        /^<(?!https?:|mailto:|[^\s>]+@)[A-Za-z/?!][^\n]*(?:\n(?![ \t]*(?:\n|$))[^\n]*)*(?:\n+|$)/.exec(src)
      return match ? { type: 'rawBlock', raw: match[0], text: match[0].trimEnd() } : undefined
    },
  },
  parseMarkdown: (token) => ({ type: 'rawBlock', attrs: { source: token.text } }),
  renderMarkdown: (node: JSONContent) => String(node.attrs?.source ?? ''),
})

export const RawInline = Node.create({
  name: 'rawInline',
  group: 'inline',
  inline: true,
  atom: true,
  addAttributes: () => ({ source: { default: '' } }),
  parseHTML: () => [{ tag: 'span[data-raw], sup[data-raw]', getAttrs: (el) => ({ source: el.getAttribute('data-raw') }) }],
  renderHTML: ({ node }) => {
    const source = String(node.attrs.source)
    if (source.startsWith('[^')) return ['sup', { 'data-raw': source, class: 'raw-inline', title: 'Footnote' }, rawLabel(source)]
    return ['span', { 'data-raw': source, class: 'raw-inline' }, source]
  },
  markdownTokenizer: {
    name: 'rawInline',
    level: 'inline',
    start: (src) => src.search(/<|\[\^/),
    tokenize: (src) => {
      const match =
        /^\[\^[^\]\s]+\](?!:)/.exec(src) ?? /^<!--[\s\S]*?-->/.exec(src) ?? /^<(?!https?:|mailto:|[^\s>]+@|br\s*\/?>)\/?[A-Za-z][^>\n]*>/i.exec(src)
      return match ? { type: 'rawInline', raw: match[0], text: match[0] } : undefined
    },
  },
  parseMarkdown: (token) => ({ type: 'rawInline', attrs: { source: token.text } }),
  renderMarkdown: (node: JSONContent) => String(node.attrs?.source ?? ''),
})

/** The set without anything that needs a browser, so reading and writing can be tested alone. */
export function documentExtensions({ live = LiveBlock, link = WikiLinkNode }: { live?: Node; link?: Node } = {}): AnyExtension[] {
  return [
    // Markdown has no underline, so the editor does not offer one it would lose.
    StarterKit.configure({ underline: false, orderedList: false, trailingNode: false, link: { openOnClick: false, defaultProtocol: 'https' } }),
    NumberedList,
    TableKit.configure({ table: { resizable: false } }),
    TaskList,
    TaskItem.configure({ nested: true }),
    Image,
    live,
    link,
    NoteBox,
    RawBlock,
    RawInline,
  ]
}
