import { KeyRound } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useSecretsQuestion } from '../secrets'
import type { SecretFinding } from '../types'

export function FoundSecrets({ findings }: { findings: SecretFinding[] }) {
  return (
    <ul className="space-y-1 text-xs">
      {findings.slice(0, 6).map((finding) => (
        <li key={`${finding.line}-${finding.hint}`}>
          {finding.near && <span className="text-muted-foreground">{finding.near} </span>}
          <code className="rounded bg-muted px-1">{finding.hint}</code> looks like a {finding.what}
        </li>
      ))}
      {findings.length > 6 && <li>and {findings.length - 6} more</li>}
    </ul>
  )
}

/** Asked before something that looks like a password is saved or shown to visitors. */
export function SecretsModal() {
  const question = useSecretsQuestion((s) => s.question)
  const answer = (value: 'not' | 'keep' | null) => question?.answer(value)
  return (
    <Dialog open={question !== null} onOpenChange={(open) => !open && answer(null)}>
      <DialogContent className="border-border bg-popover sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <KeyRound size={16} className="text-[var(--status-pending,#e3b341)]" /> Is there a password on this page?
          </DialogTitle>
          <DialogDescription className="text-xs">
            Nothing has been saved yet. Write where a password is kept instead of the password itself.
            {question?.guide && ' Visitors can read a guide, so it can’t hold one.'}
          </DialogDescription>
        </DialogHeader>
        <FoundSecrets findings={question?.findings ?? []} />
        <DialogFooter className="flex-wrap gap-2">
          {!question?.guide && (
            <Button variant="ghost" size="sm" className="cursor-pointer" onClick={() => answer('keep')}>
              Keep it on this page
            </Button>
          )}
          <Button variant="ghost" size="sm" className="cursor-pointer" onClick={() => answer('not')}>
            It’s not a password
          </Button>
          <Button size="sm" className="cursor-pointer" onClick={() => answer(null)}>
            Go back and take it out
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
