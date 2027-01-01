import { useEffect, useState } from 'react'
import { ExternalLink } from 'lucide-react'
import { toast } from 'sonner'

import { directoryApi, DIRECTORY_URL, documentsApi } from '@/api/client'
import type { DirectoryGroup } from '@/directory/types'
import { cn } from '@/lib/utils'
import { NotSaved, withSecrets } from '../secrets'
import { useDocsStore } from '../store'
import type { Doc } from '../types'

/** The one place a page is opened to visitors, or closed again. */
export function GuideBar({ doc }: { doc: Doc }) {
  const replaceDoc = useDocsStore((s) => s.replaceDoc)
  const [busy, setBusy] = useState(false)
  const [groups, setGroups] = useState<DirectoryGroup[]>([])
  const on = Boolean(doc.is_guide)

  useEffect(() => {
    if (!on) return
    let current = true
    directoryApi.layout().then(({ data }) => current && setGroups(data.groups)).catch(() => {})
    return () => { current = false }
  }, [on])

  async function change(next: { on: boolean; card?: string | null }) {
    setBusy(true)
    try {
      const { data } = await withSecrets((secrets) =>
        documentsApi.setGuide(doc.id, { ...next, ...(secrets === 'not' && { secrets }) }),
      )
      replaceDoc(data)
      if (next.on !== on) toast.success(next.on ? 'Visitors can read this page now' : 'This page is private again')
    } catch (error) {
      if (!(error instanceof NotSaved)) toast.error('Could not change that')
    } finally {
      setBusy(false)
    }
  }

  const own = doc.device_id || doc.facts_device_id
  return (
    <div className="flex min-h-10 flex-wrap items-center gap-x-4 gap-y-1.5 border-b border-border px-6 py-1.5 text-xs">
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-label="Guide"
        disabled={busy}
        onClick={() => void change({ on: !on })}
        className="flex cursor-pointer items-center gap-2 disabled:opacity-60"
      >
        <span className={cn('flex h-4 w-7 items-center rounded-full p-0.5 transition-colors', on ? 'bg-primary' : 'bg-muted-foreground/40')}>
          <span className={cn('size-3 rounded-full bg-white transition-transform', on && 'translate-x-3')} />
        </span>
        <span className="font-medium">Guide</span>
      </button>
      <span className="text-muted-foreground">
        {on ? 'Anyone at home can read this page without signing in.' : 'Only you can read this page.'}
      </span>
      {on && (
        <>
          <label className="flex items-center gap-1.5">
            <span className="text-muted-foreground">Shown with</span>
            <select
              value={doc.guide_card?.id ?? ''}
              disabled={busy}
              onChange={(event) => void change({ on: true, card: event.target.value || null })}
              className="max-w-48 cursor-pointer rounded border border-border bg-background px-1.5 py-1"
            >
              <option value="">{own ? 'Its own card' : 'No card, under Guides'}</option>
              {groups.filter((group) => group.cards.length > 0).map((group) => (
                <optgroup key={group.id} label={group.name}>
                  {group.cards.map((card) => <option key={card.id} value={card.id}>{card.name}</option>)}
                </optgroup>
              ))}
            </select>
          </label>
          <a
            href={`${DIRECTORY_URL}guide/${doc.guide_slug}`}
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1 text-primary hover:underline"
          >
            See it as a visitor <ExternalLink size={12} />
          </a>
        </>
      )}
    </div>
  )
}
