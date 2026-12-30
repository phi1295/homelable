import { useEffect, useRef, useState } from 'react'
import { Ear, Tags } from 'lucide-react'
import { toast } from 'sonner'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { scanApi, type NameListenerStatus } from '@/api/client'
import { formatRelative } from '@/utils/timeFormat'

interface ImportNamesModalProps {
  open: boolean
  onClose: () => void
  /** Called when at least one device got a name, so the list can refresh. */
  onNamed: () => void
}

function listenerLine(status: NameListenerStatus): string {
  if (status.error) return `Not listening for names: ${status.error}`
  if (!status.listening) return 'Not listening for names. Set DHCP_LISTENER_ENABLED=true to hear devices as they join the network.'
  if (!status.heard) return 'Listening for names. None heard since Homelable started; devices say theirs when they reconnect.'
  return `Listening for names. ${status.heard} heard since Homelable started, the last ${formatRelative(status.last_heard ?? '')}.`
}

/** Fill in missing names from a list, whatever made it: a router page, a CSV, typing. */
export function ImportNamesModal({ open, onClose, onNamed }: ImportNamesModalProps) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<NameListenerStatus | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    let stale = false
    scanApi
      .nameListener()
      .then((res) => !stale && setStatus(res.data))
      .catch(() => !stale && setStatus(null))
    return () => {
      stale = true
    }
  }, [open])

  const submit = async () => {
    setBusy(true)
    try {
      const { data } = await scanApi.importNames(text)
      if (data.read === 0) {
        toast.error('No names found. Each line needs a name and an IP or MAC address.')
        return
      }
      const rest = [
        data.already_named && `${data.already_named} already had a name`,
        data.not_found && `${data.not_found} not in the inventory`,
      ].filter(Boolean)
      toast.success([`${data.named} device${data.named === 1 ? '' : 's'} named`, ...rest].join(', '))
      if (data.named) onNamed()
      setText('')
      onClose()
    } catch {
      toast.error('Could not add the names')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="bg-popover border-border max-w-xl">
        <DialogHeader>
          <DialogTitle className="text-foreground flex items-center gap-2">
            <Tags size={16} className="text-primary" />
            Add names from a list
          </DialogTitle>
        </DialogHeader>
        <div className="space-y-3 py-1">
          <p className="text-xs text-muted-foreground">
            One device per line: its name with its IP or MAC address, in any order. Devices that already have a name keep it.
          </p>
          <Textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={9}
            aria-label="Device names"
            placeholder={'192.168.1.20, aa:bb:cc:dd:ee:ff, Kitchen speaker\n192.168.1.21, Office printer'}
            className="bg-secondary border-border text-xs font-mono max-h-[45vh]"
          />
          <input
            ref={fileRef}
            type="file"
            accept=".csv,.txt,.tsv,text/plain,text/csv"
            className="hidden"
            data-testid="names-file"
            onChange={async (e) => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) setText(await file.text())
            }}
          />
          {status && (
            <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground" data-testid="name-listener">
              <Ear size={12} className="shrink-0 mt-0.5" aria-hidden />
              {listenerLine(status)}
            </p>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" size="sm" onClick={() => fileRef.current?.click()} className="sm:mr-auto">
            Open a file
          </Button>
          <Button variant="ghost" size="sm" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button size="sm" onClick={submit} disabled={busy || !text.trim()}>
            {busy ? 'Adding…' : 'Add names'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
