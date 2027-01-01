import { useState } from 'react'
import { ChevronDown, Lock, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Markdown } from '../markdown/Markdown'
import type { LinkableDevice, LinkableDoc } from '../wikilinks'

/** A page the editor would damage: shown to read, with the text editor a deliberate step away. */
export function LockedPage({ body, docs, devices, liveBlocks, onClose, onAdvanced }: {
  body: string
  docs: LinkableDoc[]
  devices: LinkableDevice[]
  liveBlocks: Record<string, string>
  onClose: () => void
  onAdvanced: () => void
}) {
  const [advanced, setAdvanced] = useState(false)
  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-start gap-3 border-b border-border px-6 py-3" role="status">
        <Lock size={15} className="mt-0.5 shrink-0 text-muted-foreground" aria-hidden />
        <div className="min-w-0 flex-1 text-sm">
          <p className="font-medium">You can read this page, but not edit it here</p>
          <p className="mt-0.5 text-xs text-muted-foreground">
            Part of it is laid out in a way the editor can’t keep, and saving would change or lose that part. Nothing has been changed.
          </p>
          {advanced && (
            <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span>The text editor shows the page with its formatting codes. It keeps everything.</span>
              <Button size="sm" variant="secondary" onClick={onAdvanced} className="cursor-pointer">Open the text editor</Button>
            </div>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="ghost" aria-expanded={advanced} onClick={() => setAdvanced((on) => !on)} className="cursor-pointer gap-1">
            Advanced <ChevronDown size={13} className={advanced ? 'rotate-180' : undefined} />
          </Button>
          <Button size="sm" variant="ghost" onClick={onClose} className="cursor-pointer gap-1"><X size={13} /> Close</Button>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <Markdown body={body} docs={docs} devices={devices} liveBlocks={liveBlocks} className="px-6 pb-16 pt-2 text-sm" />
      </div>
    </div>
  )
}
