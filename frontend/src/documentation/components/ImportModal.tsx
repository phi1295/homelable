import { useRef, useState } from 'react'
import { FileUp } from 'lucide-react'
import { toast } from 'sonner'

import { documentsApi } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import { useDocsStore } from '../store'
import type { ImportItem, ImportResult, SecretsAnswer } from '../types'
import { FoundSecrets } from './SecretsModal'

const TOO_BIG = 2_000_000

/** Text from anywhere, such as an AI tool's record, made into private pages. */
export function ImportModal({ open, onClose, onRecord }: { open: boolean; onClose: () => void; onRecord: () => void }) {
  return (
    <Dialog open={open} onOpenChange={(value) => !value && onClose()}>
      <DialogContent className="border-border bg-popover sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Import pages</DialogTitle>
          <DialogDescription className="text-xs">Paste a page, or choose files ending in .md. New pages are private.</DialogDescription>
        </DialogHeader>
        <p className="rounded-md border border-border bg-muted/40 px-3 py-2 text-xs">
          Coming from an AI chat? Say “Record this project” there first, so nothing is left out. The tool needs the prompt for that once.{' '}
          <button type="button" className="cursor-pointer text-primary hover:underline" onClick={onRecord}>Show me the prompt</button>
        </p>
        {open && <Importer onClose={onClose} />}
      </DialogContent>
    </Dialog>
  )
}

function Importer({ onClose }: { onClose: () => void }) {
  const { loadDocs, open } = useDocsStore()
  const [text, setText] = useState('')
  const [items, setItems] = useState<ImportItem[]>([])
  const [found, setFound] = useState<ImportResult[] | null>(null)
  const [skip, setSkip] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const files = useRef<HTMLInputElement>(null)

  async function check(next: ImportItem[]) {
    setBusy(true)
    setError(null)
    try {
      const { data } = await documentsApi.import(next, true)
      // The same name most likely means the same page, brought up to date.
      setItems(next.map((item, i) => ({ ...item, into: data[i].same_as?.id ?? null })))
      setSkip(new Set(data.flatMap((result, i) => (result.error ? [i] : []))))
      setFound(data)
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
      setError(typeof detail === 'string' ? detail : 'Could not read that')
    } finally {
      setBusy(false)
    }
  }

  async function choose(list: FileList | null) {
    const chosen = Array.from(list ?? [])
    if (chosen.length === 0) return
    const big = chosen.find((file) => file.size > TOO_BIG)
    if (big) { setError(`${big.name} is too big for a page`); return }
    await check(await Promise.all(chosen.map(async (file) => ({ name: file.name, text: await file.text() }))))
  }

  const change = (index: number, edits: Partial<ImportItem>) =>
    setItems((list) => list.map((item, i) => (i === index ? { ...item, ...edits } : item)))
  const chosen = items.flatMap((_, i) => (skip.has(i) ? [] : [i]))
  const unanswered = chosen.some((i) => (found?.[i].secrets.length ?? 0) > 0 && !items[i].secrets)

  async function run() {
    setBusy(true)
    try {
      const { data } = await documentsApi.import(chosen.map((i) => items[i]), false)
      const made = data.filter((result) => result.document_id)
      await loadDocs()
      const failed = data.find((result) => result.error)
      if (failed) toast.error(`${failed.title || failed.name}: ${failed.error}`)
      if (made.length > 0) {
        toast.success(made.length === 1 ? `“${made[0].title}” imported` : `${made.length} pages imported`)
        if (!useDocsStore.getState().dirty) await open(made[0].document_id as string)
        onClose()
      }
    } catch {
      setError('Could not import. Nothing was changed.')
    } finally {
      setBusy(false)
    }
  }

  if (found === null) {
    return (
      <>
        <Textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          aria-label="Text to import"
          placeholder="Paste the whole text here."
          className="h-56 resize-none text-xs"
        />
        {error && <p role="alert" className="text-xs text-[var(--status-offline,#f85149)]">{error}</p>}
        <input
          ref={files} type="file" multiple accept=".md,.markdown,.txt,text/markdown,text/plain" className="hidden" aria-label="Files to import"
          onChange={(event) => { void choose(event.target.files); event.target.value = '' }}
        />
        <DialogFooter className="gap-2">
          <Button variant="secondary" size="sm" disabled={busy} className="cursor-pointer gap-1.5" onClick={() => files.current?.click()}>
            <FileUp size={13} /> Choose files
          </Button>
          <Button size="sm" disabled={busy || !text.trim()} className="cursor-pointer" onClick={() => void check([{ name: '', text }])}>Next</Button>
        </DialogFooter>
      </>
    )
  }

  return (
    <>
      <ul className="max-h-[50vh] divide-y divide-border overflow-y-auto">
        {found.map((result, i) => (
          <li key={i} className="space-y-1.5 py-2.5 text-xs">
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox" checked={!skip.has(i)} disabled={Boolean(result.error)} className="cursor-pointer"
                onChange={() => setSkip((old) => { const next = new Set(old); if (!next.delete(i)) next.add(i); return next })}
              />
              <span className="min-w-0 flex-1 truncate">{result.title || result.name || 'Pasted text'}</span>
              {result.record && <span className="text-xs text-muted-foreground">Project record</span>}
            </label>
            {result.error && <p role="alert" className="pl-6 text-[var(--status-offline,#f85149)]">{result.error}</p>}
            {result.same_as && (
              <select
                aria-label={`What to do with ${result.title}`}
                value={items[i].into ?? ''}
                onChange={(event) => change(i, { into: event.target.value || null })}
                className="ml-6 cursor-pointer rounded border border-border bg-background px-1.5 py-1"
              >
                <option value={result.same_as.id}>Update the page you have. The old version is kept.</option>
                <option value="">Make a second page</option>
              </select>
            )}
            {result.secrets.length > 0 && !skip.has(i) && (
              <div className="ml-6 space-y-1.5 rounded border border-[var(--status-pending,#e3b341)]/50 p-2">
                <FoundSecrets findings={result.secrets} />
                <select
                  aria-label={`The possible password in ${result.title}`}
                  value={items[i].secrets ?? ''}
                  onChange={(event) => change(i, { secrets: (event.target.value || null) as SecretsAnswer | null })}
                  className="cursor-pointer rounded border border-border bg-background px-1.5 py-1"
                >
                  <option value="">Choose what to do</option>
                  <option value="not">It’s not a password</option>
                  <option value="keep">Keep it on this private page</option>
                </select>
                <p className="text-muted-foreground">Or go back and take it out of the text.</p>
              </div>
            )}
          </li>
        ))}
      </ul>
      {error && <p role="alert" className="text-xs text-[var(--status-offline,#f85149)]">{error}</p>}
      <DialogFooter className="gap-2">
        <Button variant="ghost" size="sm" disabled={busy} className="cursor-pointer" onClick={() => setFound(null)}>Back</Button>
        <Button size="sm" disabled={busy || chosen.length === 0 || unanswered} className="cursor-pointer" onClick={() => void run()}>
          {chosen.length === 1 ? 'Import' : `Import ${chosen.length} pages`}
        </Button>
      </DialogFooter>
    </>
  )
}
