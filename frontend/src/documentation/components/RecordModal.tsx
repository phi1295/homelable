import { useEffect, useState } from 'react'
import { toast } from 'sonner'

import { documentsApi } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { copyToClipboard } from '@/utils/clipboard'

/** How to get any AI tool to write down what was built with it, and bring that here. */
export function RecordModal({ open, onClose, onImport }: { open: boolean; onClose: () => void; onImport: () => void }) {
  const [prompt, setPrompt] = useState('')
  useEffect(() => {
    if (open) documentsApi.aiInstructions().then(({ data }) => setPrompt(data.standing)).catch(() => {})
  }, [open])

  async function copy(which: 'standing' | 'text') {
    try {
      const { data } = await documentsApi.aiInstructions()
      if (!(await copyToClipboard(data[which]))) throw new Error('blocked')
      toast.success(which === 'standing' ? 'Copied. Paste it into the AI tool’s settings.' : 'Copied. Paste it into the chat.')
    } catch {
      toast.error('Could not copy the instructions')
    }
  }

  return (
    <Dialog open={open} onOpenChange={(value) => !value && onClose()}>
      <DialogContent className="border-border bg-popover sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Record a project</DialogTitle>
          <DialogDescription className="text-xs">
            Have the AI tool you built it with write down how it was built, what was chosen and why.
          </DialogDescription>
        </DialogHeader>
        <ol className="list-decimal space-y-4 pl-5 text-sm">
          <li>
            <p className="font-medium">Once for each AI tool</p>
            <p className="mb-2 text-xs text-muted-foreground">
              Paste this into its settings, where it keeps instructions for every chat. From then on it knows what to do.
            </p>
            {prompt && (
              <pre tabIndex={0} aria-label="The prompt" className="mb-2 max-h-40 overflow-y-auto whitespace-pre-wrap rounded-md border border-border bg-background p-2.5 font-sans text-xs">
                {prompt}
              </pre>
            )}
            <Button size="sm" variant="secondary" className="cursor-pointer" onClick={() => void copy('standing')}>Copy for its settings</Button>
          </li>
          <li>
            <p className="font-medium">In the chat, say “Record this project”</p>
            <p className="mb-2 text-xs text-muted-foreground">
              For an old chat, or a tool without such settings, paste the full instructions into the chat first.
            </p>
            <Button size="sm" variant="secondary" className="cursor-pointer" onClick={() => void copy('text')}>Copy for one chat</Button>
          </li>
          <li>
            <p className="font-medium">Bring the record here</p>
            <p className="mb-2 text-xs text-muted-foreground">Paste what it wrote, or choose the file it gave you.</p>
            <Button size="sm" className="cursor-pointer" onClick={onImport}>Import the record</Button>
          </li>
        </ol>
      </DialogContent>
    </Dialog>
  )
}
