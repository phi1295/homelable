import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Placeholder } from '@tiptap/extensions'
import { EditorContent, useEditor, type Editor as TiptapEditor } from '@tiptap/react'
import { Save, X } from 'lucide-react'
import { toast } from 'sonner'

import { mediaApi } from '@/api/client'
import { Button } from '@/components/ui/button'
import { DEMO } from '@/demo/mode'
import { showDemoNotice } from '@/demo/store'
import { DocEditor } from '../components/DocEditor'
import { LockedPage } from '../components/LockedPage'
import { parseFrontmatter } from '../frontmatter'
import { IMAGE_TYPES, SUPPORTED_LABEL, isSupportedMedia, uploadError } from '../media'
import type { LiveBlockName } from '../liveBlocks'
import type { LinkableDevice, LinkableDoc } from '../wikilinks'
import { EditorScreen } from './context'
import { canEditVisually, toEditor, toMarkdown } from './markdown'
import { pasteMarkdown } from './paste'
import { screenExtensions } from './screenExtensions'
import { PageDetails } from './PageDetails'
import { Toolbar } from './Toolbar'
import '../markdown/note-box.css'
import './visual-editor.css'

export interface VisualEditorProps {
  body: string
  title: string
  onChange: (body: string) => void
  onSave: () => void
  onCancel: () => void
  dirty: boolean
  saving: boolean
  deviceId?: string | null
  currentDocId?: string | null
  /** The page shows live facts, so its device names it. */
  live?: boolean
  liveBlocks?: Partial<Record<LiveBlockName, string>>
  onEditFacts?: () => void
  docs?: LinkableDoc[]
  devices?: LinkableDevice[]
}

const NONE: never[] = []
const NO_BLOCKS = {}

/** The settings block and the text under it. The block is kept to the byte. */
function split(body: string): { front: string; content: string } {
  const { content } = parseFrontmatter(body)
  return { front: body.slice(0, body.length - content.length), content }
}

export default function VisualEditor(props: VisualEditorProps) {
  // Decided once, on opening: a page does not change editors while being typed.
  const [visual] = useState(() => canEditVisually(split(props.body).content))
  const [advanced, setAdvanced] = useState(false)
  if (visual) return <Editor {...props} />
  if (advanced) return <DocEditor {...props} />
  return (
    <LockedPage
      body={props.body}
      docs={props.docs ?? NONE}
      devices={props.devices ?? NONE}
      liveBlocks={props.liveBlocks ?? NO_BLOCKS}
      onClose={props.onCancel}
      onAdvanced={() => setAdvanced(true)}
    />
  )
}

function Editor({
  body, title, onChange, onSave, onCancel, dirty, saving, deviceId, currentDocId,
  live = false, liveBlocks = NO_BLOCKS, onEditFacts, docs = NONE, devices = NONE,
}: VisualEditorProps) {
  // The last body this editor produced or was given, so its own changes coming
  // back as a prop are told apart from one made elsewhere (a restored draft).
  const latest = useRef(body)
  const callbacks = useRef({ onChange, onSave })
  const upload = useRef<(files: File[]) => void>(() => {})
  const self = useRef<TiptapEditor | null>(null)
  useEffect(() => { callbacks.current = { onChange, onSave } })

  const change = useCallback((next: string) => {
    latest.current = next
    callbacks.current.onChange(next)
  }, [])

  const extensions = useMemo(
    () => [...screenExtensions(), Placeholder.configure({ placeholder: 'Start writing, or use the buttons above.' })],
    [],
  )
  const editor = useEditor({
    extensions,
    content: toEditor(split(body).content),
    onUpdate: ({ editor: e }) => {
      const { front } = split(latest.current)
      const text = toMarkdown(e.getJSON())
      change(front ? `${front}\n${text}` : text)
    },
    editorProps: {
      attributes: { 'aria-label': 'Page text', role: 'textbox', 'aria-multiline': 'true' },
      handleKeyDown: (_view, event) => {
        if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
          event.preventDefault()
          callbacks.current.onSave()
          return true
        }
        return false
      },
      handleDrop: (_view, event) => {
        const files = Array.from(event.dataTransfer?.files ?? [])
        if (files.length === 0) return false
        event.preventDefault()
        upload.current(files)
        return true
      },
      handlePaste: (_view, event) => {
        const files = Array.from(event.clipboardData?.files ?? [])
        const text = event.clipboardData?.getData('text/plain') ?? ''
        if (self.current && pasteMarkdown(self.current, text, event.clipboardData?.getData('text/html') ?? '')) {
          event.preventDefault()
          return true
        }
        // Word and Excel copy a picture of the text beside it; the text is what was meant.
        if (files.length === 0 || text) return false
        event.preventDefault()
        upload.current(files)
        return true
      },
      // Word's own paste carries pictures as local paths nobody else can open.
      transformPastedHTML: (html) => html.replace(/<img[^>]+src=["']?(?:file:|data:)[^>]*>/gi, ''),
    },
  })

  useEffect(() => { self.current = editor }, [editor])
  useEffect(() => {
    if (!editor || body === latest.current) return
    latest.current = body
    editor.commands.setContent(toEditor(split(body).content), { emitUpdate: false })
  }, [body, editor])

  const uploadFiles = useCallback(async (files: File[]) => {
    if (DEMO) { showDemoNotice('docs-upload'); return }
    const accepted = files.filter(isSupportedMedia)
    if (accepted.length < files.length) toast.error(`Only ${SUPPORTED_LABEL} can go in a page`)
    for (const file of accepted) {
      try {
        const { url } = await mediaApi.upload(file)
        if (!editor || editor.isDestroyed) return
        const name = file.name.replace(/[[\]\s]+/g, ' ').trim()
        editor.chain().focus().insertContent(
          IMAGE_TYPES.includes(file.type)
            ? { type: 'image', attrs: { src: url, alt: name.replace(/\.[^.]+$/, '') } }
            : { type: 'text', text: name || 'file', marks: [{ type: 'link', attrs: { href: url } }] },
        ).run()
      } catch (error) {
        toast.error(uploadError(error))
      }
    }
  }, [editor])
  useEffect(() => { upload.current = (files) => void uploadFiles(files) }, [uploadFiles])

  const screen = useMemo(() => ({ docs, devices, liveBlocks, onEditFacts }), [docs, devices, liveBlocks, onEditFacts])

  return (
    <EditorScreen.Provider value={screen}>
      <div className="visual-editor flex h-full flex-col">
        <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-1.5">
          <div className="min-w-0 flex-1">
            {editor && (
              <Toolbar
                editor={editor}
                docs={docs}
                currentDocId={currentDocId}
                hasDevice={Boolean(deviceId)}
                onUpload={(files) => void uploadFiles(files)}
              />
            )}
          </div>
          <div className="ml-auto flex items-center gap-2">
            {dirty && <span className="text-[10px] text-muted-foreground">Unsaved</span>}
            <Button
              size="sm"
              variant="ghost"
              onClick={() => { if (!dirty || window.confirm('Discard the changes you made to this page?')) onCancel() }}
              className="cursor-pointer gap-1"
            >
              <X size={13} /> Cancel
            </Button>
            <Button size="sm" onClick={onSave} disabled={!dirty || saving} className="cursor-pointer gap-1">
              <Save size={13} /> {saving ? 'Saving…' : 'Save'}
            </Button>
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          <PageDetails body={body} title={title} titleFixed={live} onChange={change} />
          <EditorContent editor={editor} className="px-6 py-4" />
        </div>
      </div>
    </EditorScreen.Provider>
  )
}
