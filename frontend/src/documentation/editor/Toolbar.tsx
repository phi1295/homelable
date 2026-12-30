import { useMemo, useRef, useState } from 'react'
import { Menu } from '@base-ui/react/menu'
import { useEditorState, type Editor } from '@tiptap/react'
import {
  Bold, ChevronDown, Code, ExternalLink, FileText, ImagePlus, Italic, List, ListChecks, ListOrdered, Minus,
  Quote, Radio, Redo2, Strikethrough, Table, TerminalSquare, TriangleAlert, Undo2, type LucideIcon,
} from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import { IMAGE_TYPES, LINKED_TYPES } from '../media'
import { LIVE_BLOCKS, type LiveBlockName } from '../liveBlocks'
import type { LinkableDoc } from '../wikilinks'
import { NOTE_KINDS } from './extensions'

function Tool({ icon: Icon, label, active, disabled, onClick }: {
  icon: LucideIcon
  label: string
  active?: boolean
  disabled?: boolean
  onClick: () => void
}) {
  return (
    <Button
      size="icon-xs"
      variant="ghost"
      title={label}
      aria-label={label}
      aria-pressed={active}
      disabled={disabled}
      // Keeps the text selection the button is about to act on.
      onMouseDown={(event) => event.preventDefault()}
      onClick={onClick}
      className={cn('cursor-pointer', active && 'bg-muted text-primary')}
    >
      <Icon />
    </Button>
  )
}

interface Item { id: string; label: string; hint?: string; onPick: () => void }

function Picker({ icon: Icon, label, text, items }: { icon: LucideIcon; label: string; text?: string; items: Item[] }) {
  return (
    <Menu.Root>
      <Menu.Trigger
        title={label}
        aria-label={label}
        className="flex h-6 cursor-pointer items-center gap-1 rounded-md px-1.5 text-xs text-foreground outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Icon size={14} aria-hidden />
        {text}
        <ChevronDown size={10} aria-hidden />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner align="start" sideOffset={4} className="isolate z-50">
          <Menu.Popup finalFocus={false} className="max-h-80 min-w-48 overflow-y-auto rounded-lg bg-popover p-1 text-popover-foreground shadow-md ring-1 ring-foreground/10">
            {items.map((item) => (
              <Menu.Item
                key={item.id}
                onClick={item.onPick}
                className="flex cursor-pointer flex-col rounded-md px-2 py-1.5 text-sm outline-none data-highlighted:bg-muted"
              >
                {item.label}
                {item.hint && <span className="text-[11px] text-muted-foreground">{item.hint}</span>}
              </Menu.Item>
            ))}
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  )
}

const Gap = () => <span className="mx-1 h-4 w-px bg-border" aria-hidden />

const STYLES = [
  { id: 'p', label: 'Normal text' }, { id: '1', label: 'Title' }, { id: '2', label: 'Heading' },
  { id: '3', label: 'Subheading' }, { id: '4', label: 'Small heading' },
]

interface Props {
  editor: Editor
  docs: LinkableDoc[]
  currentDocId?: string | null
  hasDevice: boolean
  onUpload: (files: File[]) => void
}

export function Toolbar({ editor, docs, currentDocId, hasDevice, onUpload }: Props) {
  const file = useRef<HTMLInputElement>(null)
  const [asking, setAsking] = useState<'web' | 'page' | null>(null)
  const [typed, setTyped] = useState('')

  const on = useEditorState({
    editor,
    selector: ({ editor: e }) => ({
      style: [1, 2, 3, 4].find((level) => e.isActive('heading', { level }))?.toString() ?? 'p',
      bold: e.isActive('bold'), italic: e.isActive('italic'), strike: e.isActive('strike'), code: e.isActive('code'),
      bullet: e.isActive('bulletList'), ordered: e.isActive('orderedList'), task: e.isActive('taskList'),
      quote: e.isActive('blockquote'), command: e.isActive('codeBlock'), link: e.isActive('link'), table: e.isActive('table'),
      note: e.isActive('noteBox'), undo: e.can().undo(), redo: e.can().redo(),
    }),
  })
  const run = () => editor.chain().focus()

  const pages = useMemo(() => {
    const needle = typed.trim().toLowerCase()
    return docs.filter((doc) => doc.id !== currentDocId && doc.title.toLowerCase().includes(needle)).slice(0, 30)
  }, [docs, currentDocId, typed])

  const close = () => { setAsking(null); setTyped('') }

  const applyLink = () => {
    const raw = typed.trim()
    if (!raw) run().extendMarkRange('link').unsetLink().run()
    else {
      const href = /^([a-z][a-z0-9+.-]*:|\/|#)/i.test(raw) ? raw : `https://${raw}`
      if (editor.state.selection.empty && !on.link) {
        run().insertContent({ type: 'text', text: raw, marks: [{ type: 'link', attrs: { href } }] }).run()
      } else run().extendMarkRange('link').setLink({ href }).run()
    }
    close()
  }

  return (
    <>
      <div role="toolbar" aria-label="Formatting" className="flex flex-wrap items-center gap-0.5">
        <Tool icon={Undo2} label="Undo" disabled={!on.undo} onClick={() => run().undo().run()} />
        <Tool icon={Redo2} label="Redo" disabled={!on.redo} onClick={() => run().redo().run()} />
        <Gap />
        <Picker
          icon={FileText}
          label="Text style"
          text={STYLES.find((s) => s.id === on.style)?.label}
          items={STYLES.map((style) => ({
            id: style.id,
            label: style.label,
            onPick: () =>
              style.id === 'p' ? run().setParagraph().run() : run().setHeading({ level: Number(style.id) as 1 | 2 | 3 | 4 }).run(),
          }))}
        />
        <Gap />
        <Tool icon={Bold} label="Bold" active={on.bold} onClick={() => run().toggleBold().run()} />
        <Tool icon={Italic} label="Italic" active={on.italic} onClick={() => run().toggleItalic().run()} />
        <Tool icon={Strikethrough} label="Strikethrough" active={on.strike} onClick={() => run().toggleStrike().run()} />
        <Tool icon={Code} label="Code in a sentence" active={on.code} onClick={() => run().toggleCode().run()} />
        <Gap />
        <Tool icon={List} label="Bulleted list" active={on.bullet} onClick={() => run().toggleBulletList().run()} />
        <Tool icon={ListOrdered} label="Numbered list" active={on.ordered} onClick={() => run().toggleOrderedList().run()} />
        <Tool icon={ListChecks} label="Checklist" active={on.task} onClick={() => run().toggleTaskList().run()} />
        <Gap />
        <Tool
          icon={ExternalLink}
          label="Web link"
          active={on.link}
          onClick={() => { setTyped(String(editor.getAttributes('link').href ?? '')); setAsking('web') }}
        />
        <Tool icon={FileText} label="Link to a page" onClick={() => { setTyped(''); setAsking('page') }} />
        <Tool icon={ImagePlus} label="Image or PDF" onClick={() => file.current?.click()} />
        <Gap />
        <Tool icon={TerminalSquare} label="Command box" active={on.command} onClick={() => run().toggleCodeBlock().run()} />
        {on.table ? (
          <Picker
            icon={Table}
            label="Change this table"
            text="Table"
            items={[
              { id: 'row', label: 'Add row below', onPick: () => run().addRowAfter().run() },
              { id: 'col', label: 'Add column to the right', onPick: () => run().addColumnAfter().run() },
              { id: 'delrow', label: 'Delete row', onPick: () => run().deleteRow().run() },
              { id: 'delcol', label: 'Delete column', onPick: () => run().deleteColumn().run() },
              { id: 'del', label: 'Delete table', onPick: () => run().deleteTable().run() },
            ]}
          />
        ) : (
          <Tool icon={Table} label="Table" onClick={() => run().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()} />
        )}
        <Picker
          icon={TriangleAlert}
          label="Note box"
          items={[
            ...NOTE_KINDS.map((kind) => ({
              id: kind.id,
              label: kind.label,
              onPick: () =>
                on.note
                  ? run().updateAttributes('noteBox', { kind: kind.id }).run()
                  : run().insertContent({ type: 'noteBox', attrs: { kind: kind.id }, content: [{ type: 'paragraph' }] }).run(),
            })),
            ...(on.note ? [{ id: 'off', label: 'Remove the box, keep the text', onPick: () => run().lift('noteBox').run() }] : []),
          ]}
        />
        <Tool icon={Quote} label="Quote" active={on.quote} onClick={() => run().toggleBlockquote().run()} />
        <Tool icon={Minus} label="Dividing line" onClick={() => run().setHorizontalRule().run()} />
        {hasDevice && (
          <>
            <Gap />
            <Picker
              icon={Radio}
              label="Insert live facts"
              text="Live facts"
              items={(Object.keys(LIVE_BLOCKS) as LiveBlockName[]).map((name) => ({
                id: name,
                label: LIVE_BLOCKS[name].title,
                hint: LIVE_BLOCKS[name].hint,
                onPick: () => run().insertContent({ type: 'liveBlock', attrs: { name } }).run(),
              }))}
            />
          </>
        )}
        <input
          ref={file}
          type="file"
          multiple
          accept={[...IMAGE_TYPES, ...LINKED_TYPES].join(',')}
          aria-label="Upload a file"
          className="hidden"
          onChange={(event) => {
            onUpload(Array.from(event.target.files ?? []))
            event.target.value = ''
          }}
        />
      </div>

      {asking && (
        <form
          className="relative flex w-full items-center gap-2 py-1"
          onSubmit={(event) => {
            event.preventDefault()
            if (asking === 'web') applyLink()
          }}
          onKeyDown={(event) => { if (event.key === 'Escape') { event.stopPropagation(); close(); editor.commands.focus() } }}
        >
          <Input
            autoFocus
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            aria-label={asking === 'web' ? 'Web address' : 'Find a page'}
            placeholder={asking === 'web' ? 'https://… (leave empty to remove the link)' : 'Type part of the page name'}
            className="h-7 max-w-md text-xs"
          />
          {asking === 'web' && <Button size="xs" type="submit" className="cursor-pointer">Apply</Button>}
          <Button size="xs" type="button" variant="ghost" className="cursor-pointer" onClick={close}>Cancel</Button>
          {asking === 'page' && (
            <ul className="absolute top-full left-0 z-20 max-h-64 w-full max-w-md overflow-y-auto rounded-lg bg-popover p-1 shadow-md ring-1 ring-foreground/10">
              {pages.length === 0 && <li className="px-2 py-1.5 text-xs text-muted-foreground">No page matches.</li>}
              {pages.map((doc) => (
                <li key={doc.id}>
                  <button
                    type="button"
                    className="w-full cursor-pointer rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted"
                    onClick={() => {
                      // By id, so renaming the page never breaks the link.
                      run().insertContent([{ type: 'wikiLink', attrs: { inner: `doc:${doc.id}` } }, { type: 'text', text: ' ' }]).run()
                      close()
                    }}
                  >
                    {doc.title}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </form>
      )}
    </>
  )
}
