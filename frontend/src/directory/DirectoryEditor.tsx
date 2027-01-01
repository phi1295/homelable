import { useEffect, useMemo, useState, type DragEvent, type ReactNode } from 'react'
import {
  ArrowDown, ArrowUp, CircleAlert, ExternalLink, Eye, EyeOff, GripVertical, Loader2, Monitor, Pencil, Pin, Plus, Save, Smartphone, Trash2, Undo2,
} from 'lucide-react'
import { toast } from 'sonner'

import { directoryApi, DIRECTORY_URL } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { CardForm } from './CardForm'
import { CardIcon } from './CardIcon'
import {
  addCard, addGroup, deleteGroup, editCard, editGroup, findCard, hideCard, moveCard, nudgeCard, nudgeGroup, removeCard, toDraft, UNNAMED,
} from './layout'
import { useDirectoryStore } from './store'
import type { DirectoryCard, DirectoryGroup, DirectoryLayout } from './types'

const newId = () => crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`

function IconButton({ label, onClick, disabled, pressed, children }: {
  label: string; onClick: () => void; disabled?: boolean; pressed?: boolean; children: ReactNode
}) {
  return (
    <button
      type="button" aria-label={label} title={label} onClick={onClick} disabled={disabled} aria-pressed={pressed}
      className={`flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-md hover:bg-secondary disabled:cursor-default disabled:opacity-30 ${pressed ? 'text-primary' : 'text-muted-foreground hover:text-foreground'}`}
    >
      {children}
    </button>
  )
}

/** Arranging the directory page: groups, cards, and what is not on it. */
export default function DirectoryEditor() {
  const { layout, loaded, busy, error, load, change, discard, save, undo } = useDirectoryStore()
  const [editing, setEditing] = useState<string | null>(null)
  const [dragged, setDragged] = useState<string | null>(null)
  const [over, setOver] = useState<string | null>(null)
  const [preview, setPreview] = useState<string | null>(null)
  const dirty = layout !== loaded

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  const edited = useMemo(() => (layout && editing ? findCard(layout, editing)?.card : undefined), [layout, editing])

  if (!layout || !loaded) {
    return (
      <div className="flex flex-1 items-center justify-center gap-3 text-sm text-muted-foreground">
        {error ? <>{error} <Button size="sm" onClick={() => void load()}>Try again</Button></> : <Loader2 className="animate-spin" aria-label="Loading" />}
      </div>
    )
  }

  const drop = (group: string, before: string | null) => (e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    if (dragged) change((l) => moveCard(l, dragged, group, before))
    setDragged(null)
    setOver(null)
  }
  const allow = (key: string) => (e: DragEvent) => {
    if (!dragged) return
    e.preventDefault()
    e.stopPropagation()
    setOver(key)
  }

  const openPreview = async () => {
    try {
      setPreview((await directoryApi.preview(toDraft(layout, loaded))).data)
    } catch {
      toast.error('Could not draw the preview')
    }
  }

  const hidden = layout.off.filter((c) => c.hidden)
  const missing = layout.off.filter((c) => !c.hidden)

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <header className="flex flex-wrap items-center gap-2 border-b border-border px-5 py-3">
        <h1 className="mr-auto text-base font-semibold">Directory page</h1>
        {dirty && <span className="text-xs text-muted-foreground">Unsaved</span>}
        <Button size="sm" variant="ghost" className="cursor-pointer gap-1.5" onClick={() => window.open(DIRECTORY_URL, '_blank', 'noopener')}>
          <ExternalLink size={13} /> Open the page
        </Button>
        <Button size="sm" variant="ghost" className="cursor-pointer gap-1.5" onClick={() => void openPreview()}><Eye size={13} /> Preview</Button>
        {dirty ? (
          <Button size="sm" variant="ghost" className="cursor-pointer" onClick={discard}>Discard changes</Button>
        ) : (
          <Button
            size="sm" variant="ghost" className="cursor-pointer gap-1.5" disabled={!layout.can_undo || busy}
            onClick={async () => { if (await undo()) toast.success('The page is back as it was before the last save') }}
          >
            <Undo2 size={13} /> Undo last save
          </Button>
        )}
        <Button
          size="sm" className="cursor-pointer gap-1.5" disabled={!dirty || busy}
          onClick={async () => { if (await save()) toast.success('Directory saved') }}
        >
          {busy ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />} Save
        </Button>
      </header>
      {error && <p role="alert" className="border-b border-border bg-destructive/10 px-5 py-2 text-xs text-destructive">{error}</p>}

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex max-w-4xl flex-col gap-6 px-5 py-5">
          <div className="grid gap-3 sm:grid-cols-[14rem_1fr]">
            <label className="flex flex-col gap-1 text-xs text-muted-foreground">
              Page title
              <Input value={layout.title} maxLength={80} onChange={(e) => change((l) => ({ ...l, title: e.target.value }))} />
            </label>
            <label className="flex flex-col gap-1 text-xs text-muted-foreground">
              Welcome message
              <Textarea rows={2} maxLength={600} value={layout.welcome} placeholder="Optional. Shown under the title." onChange={(e) => change((l) => ({ ...l, welcome: e.target.value }))} />
            </label>
          </div>

          {layout.groups.map((group, index) => (
            <GroupBox
              key={group.id} group={group} layout={layout} first={index === 0} last={index === layout.groups.length - 1}
              change={change} active={over === group.id} onDragOver={allow(group.id)} onDrop={drop(group.id, null)}
              onAdd={() => { const id = newId(); change((l) => addCard(l, group.id, id)); setEditing(id) }}
            >
              {group.cards.map((card, at) => (
                <CardRow
                  key={card.id} card={card} layout={layout} group={group} first={at === 0} last={at === group.cards.length - 1}
                  change={change} onEdit={() => setEditing(card.id)} active={over === card.id} dragging={dragged === card.id}
                  onDragStart={() => setDragged(card.id)} onDragEnd={() => { setDragged(null); setOver(null) }}
                  onDragOver={allow(card.id)} onDrop={drop(group.id, card.id)}
                />
              ))}
            </GroupBox>
          ))}
          <Button variant="secondary" className="cursor-pointer gap-1.5 self-start" onClick={() => change((l) => addGroup(l, newId()))}>
            <Plus size={14} /> Add a group
          </Button>

          <OffList
            title="Hidden" cards={hidden} layout={layout} empty="Nothing is hidden." button="Show again"
            onAdd={(id) => change((l) => moveCard(l, id, UNNAMED))}
          />
          <OffList
            title="Not on the page" cards={missing} layout={layout} empty="Everything Homelable found is on the page." button="Add"
            onAdd={(id) => change((l) => moveCard(l, id, UNNAMED))}
          />
        </div>
      </div>

      {edited && (
        <CardForm
          key={edited.id} card={edited} icons={layout.icons} onClose={() => setEditing(null)}
          onSave={(changes) => { change((l) => editCard(l, edited.id, changes)); setEditing(null) }}
        />
      )}
      {preview !== null && <Preview html={preview} onClose={() => setPreview(null)} />}
    </div>
  )
}

type Change = (edit: (layout: DirectoryLayout) => DirectoryLayout) => void

function GroupBox({ group, layout, first, last, change, active, onDragOver, onDrop, onAdd, children }: {
  group: DirectoryGroup; layout: DirectoryLayout; first: boolean; last: boolean; change: Change; active: boolean
  onDragOver: (e: DragEvent) => void; onDrop: (e: DragEvent) => void; onAdd: () => void; children: ReactNode
}) {
  const fixed = group.id === UNNAMED
  const home = layout.groups.find((g) => g.id === UNNAMED)?.name
  return (
    <section
      aria-label={group.name} onDragOver={onDragOver} onDrop={onDrop}
      className={`rounded-xl border p-3 ${active ? 'border-primary' : 'border-border'}`}
    >
      <div className="flex flex-wrap items-center gap-1">
        <Input
          value={group.name} maxLength={80} aria-label="Group name" className="h-8 w-56 border-transparent font-semibold hover:border-border"
          onChange={(e) => change((l) => editGroup(l, group.id, { name: e.target.value }))}
        />
        <div className="ml-auto flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
          <label className="flex cursor-pointer items-center gap-1.5">
            <input type="checkbox" checked={group.collapsed} onChange={(e) => change((l) => editGroup(l, group.id, { collapsed: e.target.checked }))} /> Starts closed
          </label>
          <label className="flex cursor-pointer items-center gap-1.5">
            <input type="checkbox" checked={group.hidden} onChange={(e) => change((l) => editGroup(l, group.id, { hidden: e.target.checked }))} /> Hidden from visitors
          </label>
          <span className="flex">
            <IconButton label={`Move ${group.name} up`} disabled={first} onClick={() => change((l) => nudgeGroup(l, group.id, -1))}><ArrowUp size={14} /></IconButton>
            <IconButton label={`Move ${group.name} down`} disabled={last} onClick={() => change((l) => nudgeGroup(l, group.id, 1))}><ArrowDown size={14} /></IconButton>
            {!fixed && (
              <IconButton label={`Delete ${group.name}. Its cards move to ${home}`} onClick={() => change((l) => deleteGroup(l, group.id))}><Trash2 size={14} /></IconButton>
            )}
          </span>
        </div>
      </div>
      {fixed && <p className="px-3 pb-1 text-xs text-muted-foreground">New things Homelable finds wait here. Name them, then move them to a group.</p>}
      <ul className="mt-1 flex flex-col">{children}</ul>
      {group.cards.length === 0 && <p className="px-3 py-3 text-xs text-muted-foreground">Empty. Drag a card here.</p>}
      <Button size="sm" variant="ghost" className="mt-1 cursor-pointer gap-1.5 text-muted-foreground" onClick={onAdd}><Plus size={13} /> Add a card by hand</Button>
    </section>
  )
}

function CardRow({ card, layout, group, first, last, change, onEdit, active, dragging, onDragStart, onDragEnd, onDragOver, onDrop }: {
  card: DirectoryCard; layout: DirectoryLayout; group: DirectoryGroup; first: boolean; last: boolean; change: Change; onEdit: () => void
  active: boolean; dragging: boolean; onDragStart: () => void; onDragEnd: () => void; onDragOver: (e: DragEvent) => void; onDrop: (e: DragEvent) => void
}) {
  const line = card.description || card.usage
  return (
    <li
      draggable onDragEnd={onDragEnd} onDragOver={onDragOver} onDrop={onDrop}
      onDragStart={(e) => { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', card.name); onDragStart() }}
      className={`flex flex-wrap items-center gap-2 border-t px-1 py-1.5 ${active ? 'border-primary' : 'border-border/50'} ${dragging ? 'opacity-40' : ''}`}
    >
      <GripVertical size={14} className="hidden shrink-0 cursor-grab text-muted-foreground sm:block" aria-hidden />
      <CardIcon icon={card.icon} icons={layout.icons} className="size-6 shrink-0 text-primary" />
      <div className="min-w-40 flex-1">
        <p className="truncate text-sm font-medium">{card.name}{card.device && card.device !== card.name && <span className="ml-2 text-xs font-normal text-muted-foreground">{card.device}</span>}</p>
        <p className="truncate text-xs text-muted-foreground">{line || 'No description'}{!card.url && ' (no link)'}</p>
        {card.note && <p className="flex items-center gap-1 text-xs text-[var(--status-pending,#e3b341)]"><CircleAlert size={12} aria-hidden /> {card.note}</p>}
      </div>
      <span className="ml-auto flex items-center">
        <select
          aria-label={`Group for ${card.name}`} value={group.id}
          onChange={(e) => change((l) => moveCard(l, card.id, e.target.value))}
          className="mr-1 h-8 max-w-36 rounded-md border border-border bg-background px-1.5 text-xs"
        >
          {layout.groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </select>
        <IconButton label={`Move ${card.name} up`} disabled={first} onClick={() => change((l) => nudgeCard(l, card.id, -1))}><ArrowUp size={14} /></IconButton>
        <IconButton label={`Move ${card.name} down`} disabled={last} onClick={() => change((l) => nudgeCard(l, card.id, 1))}><ArrowDown size={14} /></IconButton>
        <IconButton label={`Pin ${card.name} to the top of the page`} pressed={card.pinned} onClick={() => change((l) => editCard(l, card.id, { pinned: !card.pinned }))}><Pin size={14} /></IconButton>
        <IconButton label={`Edit ${card.name}`} onClick={onEdit}><Pencil size={14} /></IconButton>
        {card.kind === 'manual'
          ? <IconButton label={`Delete ${card.name}`} onClick={() => change((l) => removeCard(l, card.id))}><Trash2 size={14} /></IconButton>
          : <IconButton label={`Hide ${card.name}`} onClick={() => change((l) => hideCard(l, card.id))}><EyeOff size={14} /></IconButton>}
      </span>
    </li>
  )
}

function OffList({ title, cards, layout, empty, button, onAdd }: {
  title: string; cards: DirectoryCard[]; layout: DirectoryLayout; empty: string; button: string; onAdd: (id: string) => void
}) {
  return (
    <details className="rounded-xl border border-border p-3" open={title === 'Hidden' && cards.length > 0}>
      <summary className="cursor-pointer text-sm font-semibold">{title} ({cards.length})</summary>
      {cards.length === 0 && <p className="pt-2 text-xs text-muted-foreground">{empty}</p>}
      <ul className="mt-2 flex flex-col">
        {cards.map((card) => (
          <li key={card.id} className="flex items-center gap-2 border-t border-border/50 px-1 py-1.5">
            <CardIcon icon={card.icon} icons={layout.icons} className="size-5 shrink-0 text-muted-foreground" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm">{card.name}{card.device && card.device !== card.name && <span className="ml-2 text-xs text-muted-foreground">{card.device}</span>}</p>
              {card.reason && <p className="text-xs text-muted-foreground">{card.reason}</p>}
            </div>
            <Button size="sm" variant="secondary" aria-label={`${button}: ${card.name}`} className="cursor-pointer" onClick={() => onAdd(card.id)}>{button}</Button>
          </li>
        ))}
      </ul>
    </details>
  )
}

/** The page exactly as a visitor would get it, at two sizes. */
function Preview({ html, onClose }: { html: string; onClose: () => void }) {
  const [phone, setPhone] = useState(false)
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex h-[92vh] max-w-[min(96vw,72rem)] flex-col border-border bg-popover sm:max-w-[min(96vw,72rem)]">
        <DialogHeader className="flex-row items-center gap-2">
          <DialogTitle className="mr-3">As a visitor sees it</DialogTitle>
          <Button size="sm" variant={phone ? 'ghost' : 'secondary'} aria-pressed={!phone} className="cursor-pointer gap-1.5" onClick={() => setPhone(false)}><Monitor size={13} /> Computer</Button>
          <Button size="sm" variant={phone ? 'secondary' : 'ghost'} aria-pressed={phone} className="cursor-pointer gap-1.5" onClick={() => setPhone(true)}><Smartphone size={13} /> Phone</Button>
        </DialogHeader>
        <iframe
          title="Preview of the directory page" srcDoc={html} sandbox="allow-scripts"
          className={`min-h-0 flex-1 self-center rounded-lg border border-border bg-white ${phone ? 'w-[390px] max-w-full' : 'w-full'}`}
        />
      </DialogContent>
    </Dialog>
  )
}
