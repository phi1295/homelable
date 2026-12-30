/**
 * Live facts: a page holds `<!-- live:services -->`, and the current facts are
 * shown in its place. Mirrors `backend/app/services/doc_live.py`.
 */

export const LIVE_BLOCKS = {
  'device-info': { title: 'Device details', hint: 'Name, address, OS and vendor', empty: 'Nothing recorded yet.' },
  services: { title: 'Services', hint: 'What runs here, with ports and links', empty: 'No services recorded yet.' },
  hardware: { title: 'Hardware', hint: 'CPU, memory and disk', empty: 'No hardware recorded yet.' },
  network: { title: 'Network', hint: 'Subnet and what it connects to', empty: 'Nothing recorded yet.' },
  rack: { title: 'Location', hint: 'Rack and zone', empty: 'Not placed in a rack or zone.' },
  notes: { title: 'Notes', hint: 'The notes kept with the device', empty: 'No notes yet.' },
  service: { title: 'Service', hint: 'What it is, its address and whether it runs', empty: 'Nothing recorded yet.' },
  'service-commands': { title: 'Commands', hint: 'Start, stop and restart it', empty: 'No commands known for this one.' },
  properties: { title: 'Properties', hint: 'Your custom properties', empty: 'No custom properties.' },
} as const

export type LiveBlockName = keyof typeof LIVE_BLOCKS

/** Links that only mean something inside the app. */
const APP_LINK = /\[([^\]\n]*)\]\(#(?:doc|service)=[^)\s]*\)/g

const MARKER = /^[ \t]*<!-- live:([a-z-]+) -->[ \t]*$/

export function liveBlockName(source: string): LiveBlockName | null {
  const name = MARKER.exec(source.trim())?.[1]
  return name && Object.hasOwn(LIVE_BLOCKS, name) ? (name as LiveBlockName) : null
}

export function liveMarker(name: LiveBlockName): string {
  return `<!-- live:${name} -->`
}

/** The body as a file that reads on its own: the facts written after each marker. */
export function expandLive(body: string, blocks: Record<string, string> = {}): string {
  let fence: string | null = null
  return body
    .split('\n')
    .map((line) => {
      const fenced = /^\s*(```|~~~)/.exec(line)?.[1]
      if (fenced) fence = fence === null ? fenced : fence === fenced ? null : fence
      const name = fence === null ? liveBlockName(line) : null
      if (!name || !(name in blocks)) return line
      return `${line}\n\n${(blocks[name] || '_Nothing recorded._').replace(APP_LINK, '$1')}\n\n<!-- /live:${name} -->`
    })
    .join('\n')
}
