import { parseFrontmatter, tagsOf } from './frontmatter'
import { LIVE_BLOCKS, liveBlockName } from './liveBlocks'

/**
 * A page's stored text as words, for the places that show a line of it rather
 * than the finished page: search results, links here, and what a save changed.
 */

const SETTINGS: Record<string, string> = { title: 'Title', criticality: 'Importance', review_every: 'Review every' }

/** One line without its marks. Empty when the line held nothing but marks. */
export function plainLine(line: string): string {
  const live = liveBlockName(line)
  if (live) return `[${LIVE_BLOCKS[live].title}: current facts]`
  const text = line
    .replace(/<!--.*?-->/g, '')
    .replace(/^\s*(```|~~~).*$/, '')
    .replace(/^\s*\|?(\s*:?-+:?\s*\|)+(\s*:?-+:?)?\s*$/, '')
    .replace(/^\s*(?:>\s?)+/, '')
    .replace(/^\[!([A-Za-z]+)\]\s*$/, (_all, kind: string) => `${kind[0].toUpperCase()}${kind.slice(1).toLowerCase()}:`)
    .replace(/^\s*#{1,6}\s+/, '')
    .replace(/^(\s*)[-*+]\s+\[( |x)\]\s+/i, (_all, pad: string, mark: string) => `${pad}${mark === ' ' ? '☐' : '☑'} `)
    .replace(/^(\s*)[-*+]\s+/, '$1• ')
    .replace(/^\[\^([^\]]+)\]:\s*/, 'Footnote $1: ')
    .replace(/\[\^([^\]\s]+)\]/g, ' ($1)')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, (_all, alt: string) => `[Picture${alt ? `: ${alt}` : ''}]`)
    .replace(/\[\[(?:[^\]|]*\|)?([^\]|]*)\]\]/g, (_all, label: string) => label.replace(/^(?:doc|device):/, ''))
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/<br\s*\/?>/gi, ' ')
    .replace(/(\*\*|__|~~)(?=\S)(.+?)\1/g, '$2')
    .replace(/(^|[^\w*])\*(?=\S)([^*]+)\*/g, '$1$2')
    .replace(/`([^`]+)`/g, '$1')
  const cells = /^\s*\|.*\|\s*$/.test(text)
    ? text.trim().slice(1, -1).split(/(?<!\\)\|/).map((cell) => cell.trim()).filter(Boolean).join('  ·  ')
    : text
  return cells.replace(/\\([\\`*_{}[\]()#+\-.!|<>~])/g, '$1').trimEnd()
}

/** A whole page as lines of words, its settings first. Commands are left exactly as written. */
export function plainPage(body: string): string {
  const { data, content } = parseFrontmatter(body)
  const settings = Object.entries(SETTINGS).filter(([key]) => data[key]).map(([key, label]) => `${label}: ${String(data[key])}`)
  const tags = tagsOf(data)
  if (tags.length) settings.push(`Tags: ${tags.join(', ')}`)
  let fence: string | null = null
  const lines: string[] = []
  for (const line of content.split('\n')) {
    const mark = /^\s*(```|~~~)/.exec(line)?.[1]
    if (mark && (fence === null || fence === mark)) fence = fence === null ? mark : null
    else if (fence !== null) lines.push(line)
    else {
      const plain = plainLine(line)
      // A line of nothing but marks is not a line to the reader.
      if (plain || !line.trim()) lines.push(plain)
    }
  }
  return [...settings, ...lines].join('\n').replace(/\n{3,}/g, '\n\n').trim()
}
