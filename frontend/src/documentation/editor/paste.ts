import type { Editor, JSONContent } from '@tiptap/core'

import { parseFrontmatter } from '../frontmatter'
import { toEditor } from './markdown'

/** Marks that start a line, and marks inside one. One of the first kind is enough to be sure. */
const LINE = [
  /^#{1,6} \S/m, /^ {0,3}(?:```|~~~)/m, /^\s*[-*+] \[[ xX]\] /m, /^\s*[-*+] \S.*\n+\s*[-*+] \S/m,
  /^\s*\d+[.)] \S[\s\S]*\n\s*\d+[.)] \S/m, /^\|?.+\|.*\n\s*\|?\s*:?-{2,}:?\s*(?:\||$)/m, /^> ?\S/m,
]
const INLINE = [/\*\*\S[^\n]*?\S?\*\*/, /(?<!!)\[[^\]\n]+\]\((?:https?:|\/|mailto:)[^)\s]+\)/, /(?<!`)`[^`\n]+`(?!`)/]

export function looksLikeMarkdown(text: string): boolean {
  return LINE.some((mark) => mark.test(text)) || INLINE.some((mark) => mark.test(text))
}

/** Whether copied HTML carries formatting, rather than only the colours a code editor puts round plain text. */
export function hasFormatting(html: string): boolean {
  return /<(?:h[1-6]|ul|ol|li|table|strong|b|em|i|a|blockquote|img)[\s>]/i.test(html)
}

/** Put pasted markdown in as formatted text. False when there is none, so the ordinary paste runs. */
export function pasteMarkdown(editor: Editor, text: string, html: string): boolean {
  if (!text || editor.isActive('codeBlock') || editor.isActive('code')) return false
  if (html && hasFormatting(html)) return false
  const source = text.replace(/\r\n?/g, '\n')
  // A whole file copied in brings its settings block; this page has its own.
  const { content } = parseFrontmatter(source)
  if (!looksLikeMarkdown(content)) return false
  let blocks: JSONContent[]
  try {
    blocks = toEditor(content.trim()).content ?? []
    blocks.forEach((block) => editor.schema.nodeFromJSON(block).check())
  } catch {
    return false // something the page cannot hold: better in as plain text than in part
  }
  // A phrase goes into the sentence it was pasted in, not onto a line of its own.
  const only = blocks.length === 1 && blocks[0].type === 'paragraph' ? blocks[0].content : undefined
  return editor.chain().focus().insertContent(only ?? blocks).scrollIntoView().run()
}
