import { useEffect, useMemo, useState } from 'react'
import { Sparkles } from 'lucide-react'
import { toast } from 'sonner'

import { documentsApi } from '@/api/client'
import { Button } from '@/components/ui/button'
import { formatRelative } from '@/utils/timeFormat'
import { collapseDiff, diffLines } from '../diff'
import { plainPage } from '../plainText'
import { NotSaved, withSecrets } from '../secrets'
import { useDocsStore } from '../store'
import type { Doc, DocProposal } from '../types'
import { Changes } from './DocHistory'

/** Changes to a guide that wait for its owner: what would change, and yes or no. */
export function ProposalReview({ doc }: { doc: Doc }) {
  const { replaceDoc, loadDocs } = useDocsStore()
  const [waiting, setWaiting] = useState<DocProposal[]>([])
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let current = true
    documentsApi.proposals(doc.id).then(({ data }) => current && setWaiting(data)).catch(() => {})
    return () => { current = false }
  }, [doc.id, doc.updated_at])

  const proposal = waiting[0]
  const rows = useMemo(
    () => (proposal ? collapseDiff(diffLines(plainPage(doc.body), plainPage(proposal.body))) : []),
    [doc.body, proposal],
  )
  if (!proposal) return null

  async function decide(accept: boolean) {
    setBusy(true)
    try {
      if (accept) {
        const { data } = await withSecrets((secrets) => documentsApi.acceptProposal(doc.id, proposal.id, secrets))
        replaceDoc(data)
        toast.success('Change made. The old version is in the history.')
      } else {
        await documentsApi.refuseProposal(doc.id, proposal.id)
        const { data } = await documentsApi.get(doc.id)
        replaceDoc(data)
        toast.success('Change refused. The page stays as it is.')
      }
      setWaiting((list) => list.filter((p) => p.id !== proposal.id))
      void loadDocs()
    } catch (error) {
      if (!(error instanceof NotSaved)) toast.error('Could not do that')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section aria-label="Suggested change" className="border-b border-border bg-primary/5">
      <div className="flex flex-wrap items-center gap-2 px-6 py-2 text-xs">
        <Sparkles size={13} className="shrink-0 text-primary" />
        <div className="min-w-0 flex-1">
          <p className="font-medium">An AI tool suggests a change to this page, {formatRelative(proposal.created_at)}</p>
          {proposal.note && <p className="whitespace-pre-line text-muted-foreground">{proposal.note}</p>}
          {proposal.outdated && (
            <p className="text-[var(--status-pending,#e3b341)]">
              You changed the page after this was written. Using it would undo that, so look at the changes first.
            </p>
          )}
        </div>
        <Button size="xs" variant="secondary" aria-expanded={open} className="cursor-pointer" onClick={() => setOpen((v) => !v)}>
          {open ? 'Hide the changes' : 'Show the changes'}
        </Button>
        <Button size="xs" variant="ghost" disabled={busy} className="cursor-pointer" onClick={() => void decide(false)}>Refuse</Button>
        <Button size="xs" disabled={busy || !open} title={open ? undefined : 'Look at the changes first'} className="cursor-pointer" onClick={() => void decide(true)}>
          Use it
        </Button>
      </div>
      {open && <div className="max-h-[45vh] overflow-y-auto border-t border-border bg-background [&>div]:pb-4"><Changes rows={rows} /></div>}
    </section>
  )
}
