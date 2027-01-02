import { useState } from 'react'
import { toast } from 'sonner'

import { documentsApi } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { copyToClipboard } from '@/utils/clipboard'
import { missingCount } from '../missingRecords'
import type { DocumentSummary, RecordCheck, RecordedService } from '../types'

interface Props {
  open: boolean
  onClose: () => void
  check: RecordCheck | null
  onCheck: (check: RecordCheck) => void
  docs: DocumentSummary[]
  onOpenDoc: (id: string) => void
}

/** What runs on this machine that nobody has written down, and records with empty sections. */
export function MissingRecordsModal({ open, onClose, check, onCheck, docs, onOpenDoc }: Props) {
  const services = check?.services ?? []
  const missing = services.filter((s) => !s.skip && s.records.length === 0)
  const done = services.filter((s) => !s.skip && s.records.length > 0)
  const skipped = services.filter((s) => s.skip)
  const pages = docs.filter((d) => d.kind !== 'folder')

  async function answer(data: Parameters<typeof documentsApi.answerRecordCheck>[0]) {
    try {
      onCheck((await documentsApi.answerRecordCheck(data)).data)
    } catch {
      toast.error('Could not save that')
    }
  }

  async function copyPrompt(service: RecordedService) {
    try {
      const { data } = await documentsApi.aiInstructions()
      const about = [
        `The project to record is “${service.name}”.`,
        service.what && `What it is for: ${service.what}`,
        service.unit && `It runs on my Linux machine as ${service.unit}.`,
        service.ports.length > 0 && `Port: ${service.ports.join(', ')}.`,
      ].filter(Boolean).join('\n')
      if (!(await copyToClipboard(`${data.text}\n\n## Record this project\n\n${about}\n`))) throw new Error('blocked')
      toast.success(`Copied. Paste it into the chat where you built ${service.name}.`)
    } catch {
      toast.error('Could not copy the prompt')
    }
  }

  const link = (service: RecordedService) => (
    <select
      aria-label={`Page that records ${service.name}`}
      value={service.linked ? service.records[0]?.id ?? '' : ''}
      onChange={(event) => void answer({ key: service.key, document_id: event.target.value || null })}
      className="h-7 max-w-44 cursor-pointer rounded border border-border bg-background px-1.5 text-xs"
    >
      <option value="">{service.records.length > 0 ? 'Found by its name' : 'I have a page for it…'}</option>
      {pages.map((page) => <option key={page.id} value={page.id}>{page.title}</option>)}
    </select>
  )

  const openPage = (id: string) => { onClose(); onOpenDoc(id) }

  return (
    <Dialog open={open} onOpenChange={(value) => !value && onClose()}>
      <DialogContent className="border-border bg-popover sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Missing records</DialogTitle>
          <DialogDescription className="text-xs">
            What runs on this machine without a page that says how it was built and why.
          </DialogDescription>
        </DialogHeader>
        <div className="max-h-[65vh] space-y-5 overflow-y-auto text-sm">
          {check && missingCount(check) === 0 && check.unfinished.length === 0 && (
            <p className="py-2 text-muted-foreground">
              {services.length > 0 ? 'Everything is written down.' : 'No services are known yet. Scan the network, then look again.'}
            </p>
          )}
          {missing.length > 0 && (
            <section aria-label="No record yet">
              <h3 className="mb-1 font-medium">No record yet ({missing.length})</h3>
              <ul className="divide-y divide-border">
                {missing.map((service) => (
                  <li key={service.key} className="space-y-1.5 py-2.5">
                    <p>{service.name}</p>
                    <Description key={service.what} service={service} onSave={(words) => void answer({ key: service.key, description: words })} />
                    <div className="flex flex-wrap items-center gap-2">
                      <Button size="xs" className="cursor-pointer" aria-label={`Copy prompt for ${service.name}`} onClick={() => void copyPrompt(service)}>Copy prompt</Button>
                      {link(service)}
                      <Button size="xs" variant="ghost" className="cursor-pointer" aria-label={`${service.name} needs no record`} onClick={() => void answer({ key: service.key, skip: true })}>
                        Needs no record
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {Boolean(check?.unfinished.length) && (
            <section aria-label="Records to finish">
              <h3 className="mb-1 font-medium">Records to finish ({check?.unfinished.length})</h3>
              <ul className="divide-y divide-border">
                {check?.unfinished.map((record) => (
                  <li key={record.id} className="py-2">
                    <button type="button" className="cursor-pointer text-primary hover:underline" onClick={() => openPage(record.id)}>{record.title}</button>
                    <p className="text-xs text-muted-foreground">Empty or unknown: {record.gaps.join(', ')}</p>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {done.length > 0 && (
            <details>
              <summary className="cursor-pointer font-medium">Written down ({done.length})</summary>
              <ul className="divide-y divide-border">
                {done.map((service) => (
                  <li key={service.key} className="flex flex-wrap items-center gap-2 py-2 text-xs">
                    <span className="min-w-0 flex-1 text-sm">{service.name}</span>
                    {service.records.map((r) => (
                      <button key={r.id} type="button" className="cursor-pointer text-primary hover:underline" onClick={() => openPage(r.id)}>{r.title}</button>
                    ))}
                    {link(service)}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {skipped.length > 0 && (
            <details>
              <summary className="cursor-pointer font-medium">Needs no record ({skipped.length})</summary>
              <ul className="divide-y divide-border">
                {skipped.map((service) => (
                  <li key={service.key} className="flex items-center gap-2 py-1.5">
                    <span className="min-w-0 flex-1">{service.name}</span>
                    <Button size="xs" variant="ghost" className="cursor-pointer" aria-label={`Ask for a record of ${service.name}`} onClick={() => void answer({ key: service.key, skip: false })}>It needs one</Button>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

function Description({ service, onSave }: { service: RecordedService; onSave: (words: string) => void }) {
  const [words, setWords] = useState(service.what)
  if (service.what) return <p className="text-xs text-muted-foreground">{service.what}</p>
  const save = () => words.trim() && onSave(words.trim())
  return (
    <Input
      value={words}
      maxLength={500}
      aria-label={`What ${service.name} is for`}
      placeholder="No description. What is it for?"
      onChange={(event) => setWords(event.target.value)}
      onBlur={save}
      onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur() }}
      className="h-7 text-xs"
    />
  )
}
