import { useMemo, type ReactNode } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Pencil, Radio } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { ServiceInfo } from '@/types'
import { LIVE_BLOCKS, type LiveBlockName } from '../liveBlocks'

interface Props {
  name: LiveBlockName
  /** The current facts as markdown. Undefined when the host has none to show. */
  facts: string | undefined
  /** Opens the device's own form — the one place these facts are edited. */
  onEdit?: () => void
  selected?: boolean
  onOpenDoc?: (docId: string) => void
  onOpenService?: (service: Partial<ServiceInfo>) => void
}

const outsideLink = ({ children, href }: { children?: ReactNode; href?: string }) => (
  <a href={href} target="_blank" rel="noreferrer" className="text-primary underline underline-offset-2 hover:no-underline">
    {children}
  </a>
)

function serviceRef(value: string): Partial<ServiceInfo> {
  try {
    return JSON.parse(decodeURIComponent(value)) as Partial<ServiceInfo>
  } catch {
    return {}
  }
}

const components: Components = {
  table: ({ children }) => <table className="w-full border-collapse text-xs">{children}</table>,
  // The two-column tables carry an empty header row; it would only be a gap.
  th: ({ children }) =>
    children ? (
      <th className="border-b border-border px-3 py-1.5 text-start font-medium text-muted-foreground">{children}</th>
    ) : null,
  td: ({ children }) => <td className="border-b border-border/60 px-3 py-1.5 align-top break-words">{children}</td>,
  p: ({ children }) => <p className="px-3 py-1.5 text-xs">{children}</p>,
  ul: ({ children }) => <ul className="list-disc py-1.5 ps-8 text-xs">{children}</ul>,
  ol: ({ children }) => <ol className="list-decimal py-1.5 ps-8 text-xs">{children}</ol>,
  code: ({ children }) => <code className="font-mono text-[0.95em]">{children}</code>,
}

/** Facts read from the device now. Not text: they are changed on the device, never here. */
export function LivePanel({ name, facts, onEdit, selected, onOpenDoc, onOpenService }: Props) {
  const linked = useMemo<Components>(
    () => ({
      ...components,
      a: (props) => {
        const [, kind, value] = /^#(doc|service)=(.+)$/.exec(props.href ?? '') ?? []
        if (!kind) return outsideLink(props)
        const open = kind === 'doc' ? onOpenDoc && (() => onOpenDoc(value)) : onOpenService && (() => onOpenService(serviceRef(value)))
        if (!open) return <>{props.children}</>
        return (
          <button type="button" onClick={open} className="cursor-pointer text-start text-primary underline underline-offset-2 hover:no-underline">
            {props.children}
          </button>
        )
      },
    }),
    [onOpenDoc, onOpenService],
  )
  const block = LIVE_BLOCKS[name]
  return (
    <section
      aria-label={`${block.title}, live from the device`}
      className={cn('my-4 overflow-hidden rounded-lg border border-border bg-muted/20', selected && 'ring-2 ring-primary')}
    >
      <header className="flex items-center gap-1.5 border-b border-border bg-muted/40 px-3 py-1">
        <Radio size={12} className="text-[var(--status-online,#39d353)]" aria-hidden />
        <span className="text-xs font-medium">{block.title}</span>
        <span className="text-[10px] text-muted-foreground">live from the device</span>
        {onEdit && (
          <Button size="xs" variant="ghost" onClick={onEdit} className="ml-auto cursor-pointer gap-1">
            <Pencil size={11} /> Edit
          </Button>
        )}
      </header>
      <div className="overflow-x-auto">
        {facts ? (
          <ReactMarkdown remarkPlugins={[remarkGfm]} components={linked}>
            {facts}
          </ReactMarkdown>
        ) : (
          <p className="px-3 py-2 text-xs text-muted-foreground">
            {facts === undefined ? 'The current facts are shown on the page itself.' : block.empty}
          </p>
        )}
      </div>
    </section>
  )
}
