import { useRef, useState, type ReactNode } from 'react'
import { Loader2, Upload } from 'lucide-react'
import { toast } from 'sonner'

import { mediaApi } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { CardIcon } from './CardIcon'
import type { DirectoryCard, DirectoryLayout } from './types'

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-1 text-xs">
      <span className="text-muted-foreground">{label}</span>
      {children}
      {hint && <span className="text-[11px] text-muted-foreground">{hint}</span>}
    </label>
  )
}

/** The words, picture and link of one card. */
export function CardForm({ card, icons, onSave, onClose }: {
  card: DirectoryCard
  icons: DirectoryLayout['icons']
  onSave: (changes: Partial<DirectoryCard>) => void
  onClose: () => void
}) {
  const [form, setForm] = useState({ name: card.name, description: card.description, usage: card.usage, icon: card.icon, url: card.url })
  const [uploading, setUploading] = useState(false)
  const picker = useRef<HTMLInputElement>(null)
  const set = (changes: Partial<typeof form>) => setForm((f) => ({ ...f, ...changes }))

  const upload = async (file: File) => {
    setUploading(true)
    try {
      const { filename } = await mediaApi.upload(file)
      set({ icon: `/api/v1/media/${filename}` })
    } catch {
      toast.error('Could not use that picture. It needs to be a PNG, JPG, WebP or SVG.')
    } finally {
      setUploading(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto border-border bg-popover">
        <DialogHeader><DialogTitle>Edit card</DialogTitle></DialogHeader>
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            onSave({ ...form, name: form.name.trim() || card.name })
          }}
        >
          <Field
            label="Name"
            hint={
              card.kind === 'service' ? 'Changes the name of this service everywhere in Homelable.'
                : card.kind === 'device' && card.device !== form.name ? `The device calls itself “${card.device}”. Your name is kept beside it.`
                  : undefined
            }
          >
            <Input autoFocus value={form.name} maxLength={120} onChange={(e) => set({ name: e.target.value })} />
          </Field>
          <Field label="What it is for">
            <Input value={form.description} maxLength={300} placeholder="One line, in everyday words" onChange={(e) => set({ description: e.target.value })} />
          </Field>
          <Field label="Link" hint={card.auto_url && form.url !== card.auto_url ? `Leave empty to use ${card.auto_url}` : 'Where Open leads. Leave empty if there is nothing to open.'}>
            <Input value={form.url} inputMode="url" placeholder="https://" onChange={(e) => set({ url: e.target.value })} />
          </Field>
          <Field label="How to use it" hint="Shown on the card. Most useful when there is no link.">
            <Input value={form.usage} maxLength={300} onChange={(e) => set({ usage: e.target.value })} />
          </Field>
          <fieldset className="flex flex-col gap-2">
            <legend className="mb-1 text-xs text-muted-foreground">Picture</legend>
            <div className="grid grid-cols-[repeat(auto-fill,minmax(2.25rem,1fr))] gap-1">
              {Object.entries(icons).map(([key, { label }]) => (
                <button
                  key={key} type="button" title={label} aria-label={label} aria-pressed={form.icon === key}
                  onClick={() => set({ icon: key })}
                  className={`flex size-9 cursor-pointer items-center justify-center rounded-md border hover:bg-secondary ${form.icon === key ? 'border-primary text-primary' : 'border-transparent text-muted-foreground'}`}
                >
                  <CardIcon icon={key} icons={icons} className="size-5" />
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2">
              <input
                ref={picker} type="file" accept="image/png,image/jpeg,image/webp,image/svg+xml" className="hidden" aria-label="Picture file"
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  e.target.value = ''
                  if (file) void upload(file)
                }}
              />
              <Button type="button" size="sm" variant="secondary" disabled={uploading} onClick={() => picker.current?.click()} className="cursor-pointer gap-1.5">
                {uploading ? <Loader2 size={13} className="animate-spin" /> : <Upload size={13} />} Use my own picture
              </Button>
              {form.icon.startsWith('/') && <CardIcon icon={form.icon} icons={icons} className="size-8" />}
            </div>
          </fieldset>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose} className="cursor-pointer">Cancel</Button>
            <Button type="submit" disabled={uploading} className="cursor-pointer">Done</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
