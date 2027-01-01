import { useCallback, useEffect, useState } from 'react'
import { toast } from 'sonner'

import { documentsApi } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { formatRelative } from '@/utils/timeFormat'
import { useDocsStore } from '../store'
import type { TrashEntry } from '../types'

const BY: Record<TrashEntry['deleted_by'], string> = {
  you: 'Deleted by you',
  ai: 'Deleted by an AI tool',
  restore: 'Removed by a restore from GitHub',
}

/** Deleted pages, with their history. They stay until the owner empties it. */
export function TrashModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const loadDocs = useDocsStore((s) => s.loadDocs)
  const openPage = useDocsStore((s) => s.open)
  const [entries, setEntries] = useState<TrashEntry[] | null>(null)
  const [failed, setFailed] = useState(false)

  const load = useCallback(
    () =>
      documentsApi.trash().then(
        ({ data }) => { setEntries(data); setFailed(false) },
        () => setFailed(true),
      ),
    [],
  )
  useEffect(() => { if (open) void load() }, [open, load])

  async function restore(entry: TrashEntry) {
    try {
      const { data } = await documentsApi.restoreTrash(entry.id)
      await loadDocs()
      toast.success(`“${entry.title}” is back`)
      if (entry.kind !== 'folder' && !useDocsStore.getState().dirty) {
        onClose()
        await openPage(data[0])
      } else await load()
    } catch (error) {
      const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
      toast.error(typeof detail === 'string' ? detail : 'Could not put it back')
    }
  }

  async function forGood(question: string, act: () => Promise<unknown>) {
    if (!window.confirm(question)) return
    try {
      await act()
    } catch {
      toast.error('Could not delete it')
    }
    await load()
  }

  return (
    <Dialog open={open} onOpenChange={(value) => !value && onClose()}>
      <DialogContent className="border-border bg-popover sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Trash</DialogTitle>
          <DialogDescription className="text-xs">Deleted pages keep their history and stay here until you empty it.</DialogDescription>
        </DialogHeader>
        {failed && <p role="alert" className="text-xs">Could not open the Trash.</p>}
        {entries?.length === 0 && <p className="py-4 text-center text-xs text-muted-foreground">The Trash is empty.</p>}
        <ul className="max-h-[50vh] divide-y divide-border overflow-y-auto">
          {entries?.map((entry) => (
            <li key={entry.id} className="flex items-center gap-2 py-2">
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm">{entry.title}</p>
                <p className="text-xs text-muted-foreground">
                  {BY[entry.deleted_by] ?? BY.you}, {formatRelative(entry.deleted_at)}
                  {entry.inside.length > 0 && ` · with ${entry.inside.length} inside: ${entry.inside.slice(0, 3).join(', ')}${entry.inside.length > 3 ? '…' : ''}`}
                </p>
              </div>
              <Button size="xs" variant="secondary" className="cursor-pointer" aria-label={`Restore ${entry.title}`} onClick={() => void restore(entry)}>
                Restore
              </Button>
              <Button
                size="xs" variant="ghost" className="cursor-pointer" aria-label={`Delete ${entry.title} for good`}
                onClick={() => void forGood(`Delete “${entry.title}” and its history for good? This can’t be undone.`, () => documentsApi.deleteForGood(entry.id))}
              >
                Delete for good
              </Button>
            </li>
          ))}
        </ul>
        {Boolean(entries?.length) && (
          <Button
            size="sm" variant="ghost" className="cursor-pointer justify-self-end text-[var(--status-offline,#f85149)]"
            onClick={() => void forGood(`Delete everything in the Trash for good? That is ${entries?.length === 1 ? '1 deletion' : `${entries?.length} deletions`}, with all history. This can’t be undone.`, () => documentsApi.emptyTrash())}
          >
            Empty the Trash
          </Button>
        )}
      </DialogContent>
    </Dialog>
  )
}
