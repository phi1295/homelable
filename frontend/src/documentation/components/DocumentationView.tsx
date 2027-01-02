import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Archive, BookOpen, ChevronDown, ChevronRight, FilePlus, FileUp, FolderPlus, House, Link2, ListChecks, Radio, Search, Sparkles, Trash2, X } from 'lucide-react'
import { toast } from 'sonner'

import { docsviewApi, documentsApi, scanApi } from '@/api/client'
import { DEMO } from '@/demo/mode'
import { showDemoNotice } from '@/demo/store'
import { InventoryDeviceModal } from '@/components/modals/InventoryDeviceModal'
import { GitSyncButton } from '@/components/common/GitSyncButton'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useCanvasStore } from '@/stores/canvasStore'
import { useDesignStore } from '@/stores/designStore'
import type { InventoryEntry, ServiceInfo } from '@/types'
import { cn } from '@/lib/utils'
import { DOCS_VIEW_SEGMENT, withBase } from '@/utils/basePath'
import { copyToClipboard } from '@/utils/clipboard'
import { formatRelative } from '@/utils/timeFormat'
import { downloadAllDocs, downloadDoc } from '../export'
import { isOverdue } from '../frontmatter'
import { dismissHomepageBanner, isHomepageBannerDismissed } from '../homepageBanner'
import { missingCount } from '../missingRecords'
import type { RecordCheck } from '../types'
import { NotSaved } from '../secrets'
import { driftedIds, useDocsStore } from '../store'
import {
  buildDeviceTree,
  buildLibraryTree,
  canMoveInto,
  deviceLabel,
  filterGroups,
  filterTree,
} from '../tree'
import { GROUP_BY_LABELS, type GroupBy, type TreeLeaf, type UpdatePreview } from '../types'
import { DocTreeGroups, DocTreeItem, type CreateInFolder, type TreeDnd } from './DocTree'
import { DocViewer } from './DocViewer'
import { GuideBar } from './GuideBar'
import { ImportModal } from './ImportModal'
import { MissingRecordsModal } from './MissingRecordsModal'
import { MigrateNotesBanner } from './MigrateNotesBanner'
import { NewDocMenu } from './NewDocMenu'
import { ProposalReview } from './ProposalReview'
import { RecordModal } from './RecordModal'
import { RegenerateDocModal } from './RegenerateDocModal'
import { SecretsModal } from './SecretsModal'
import { SetHomepageModal } from './SetHomepageModal'
import { TrashModal } from './TrashModal'
import { UpdateFromDeviceModal } from './UpdateFromDeviceModal'

// Loaded on the first edit: reading a page should not wait for the editor.
const VisualEditor = lazy(() => import('../editor/VisualEditor'))

// The live demo is standalone too, but serves documents from the browser.
const STANDALONE = import.meta.env.VITE_STANDALONE === 'true' && !DEMO

const GROUP_OPTIONS = Object.keys(GROUP_BY_LABELS) as GroupBy[]

function updateConfirmation(result: UpdatePreview): string {
  const names = [...new Set(
    result.changes
      .filter((change) => change.status !== 'same')
      .map((change) => change.name.trim())
      .filter(Boolean),
  )]
  if (names.length === 0) return 'Documentation already matched the device — marked as up to date'
  const shown = names.slice(0, 3).join(', ')
  return `Documentation updated: ${shown}${names.length > 3 ? `, and ${names.length - 3} more` : ''}`
}

/**
 * The Documentation section.
 *
 * The first part of the app that is not about one canvas: a device is
 * documented once and reads the same wherever it is drawn, so this view sits
 * beside the canvas rather than inside a design.
 */
export function DocumentationView() {
  const {
    docs,
    loaded,
    loadDocs,
    openDoc,
    open,
    draft,
    dirty,
    saving,
    note,
    setNote,
    pendingDraft,
    startEdit,
    setDraft,
    cancelEdit,
    save,
    acceptPendingDraft,
    discardPendingDraft,
    create,
    move,
    remove,
    toggleStar,
    setIcon,
    setHomepage,
    markReviewed,
    setTags,
    regenerate,
    makeLive,
    openForService,
    refreshFacts,
    revisions,
    revisionsLoading,
    revisionPreview,
    loadRevisions,
    previewRevision,
    closeRevisionPreview,
    restore,
    backlinks,
    backlinksLoading,
    coverage,
    loadCoverage,
    scaffold,
    preview,
    previewLoading,
    resolutions,
    openUpdatePreview,
    setResolution,
    clearResolutions,
    applyUpdate,
    groupBy,
    setGroupBy,
    expanded,
    toggleExpanded,
    setExpanded,
    treeWidth,
    setTreeWidth,
    filter,
    setFilter,
  } = useDocsStore()

  const designs = useDesignStore((s) => s.designs)
  const activeDesignId = useDesignStore((s) => s.activeDesignId)
  const nodes = useCanvasStore((s) => s.nodes)

  const [devices, setDevices] = useState<InventoryEntry[]>([])
  const [editingDevice, setEditingDevice] = useState<InventoryEntry | null>(null)
  const [converting, setConverting] = useState(false)
  const [ranges, setRanges] = useState<string[]>([])
  const [libraryOpen, setLibraryOpen] = useState(true)
  const [regenerateOpen, setRegenerateOpen] = useState(false)
  const [regenerating, setRegenerating] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [updateOpen, setUpdateOpen] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [trashOpen, setTrashOpen] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [recordOpen, setRecordOpen] = useState(false)
  const [missingOpen, setMissingOpen] = useState(false)
  const [recordCheck, setRecordCheck] = useState<RecordCheck | null>(null)
  // Again whenever a page is added, removed or saved.
  useEffect(() => {
    if (DEMO) return
    let current = true
    documentsApi.recordCheck().then(({ data }) => current && setRecordCheck(data)).catch(() => {})
    return () => { current = false }
  }, [docs, missingOpen])
  const [homepageConfirm, setHomepageConfirm] = useState(false)
  const [settingHome, setSettingHome] = useState(false)
  const [homeBannerDismissed, setHomeBannerDismissed] = useState(() => isHomepageBannerDismissed())
  const updateFlow = useRef(0)

  useEffect(() => {
    updateFlow.current++
    setUpdateOpen(false)
  }, [openDoc?.id])

  useEffect(() => {
    void loadDocs()
    void loadCoverage()
    // The page may have stayed open while its device was edited on the canvas.
    void refreshFacts()
    if (STANDALONE) return
    scanApi
      .pending()
      .then((res) => setDevices(res.data as InventoryEntry[]))
      // The tree still renders the Library without the inventory.
      .catch(() => setDevices([]))
    // The scan ranges name the Subnet groups (#581); without them each
    // address falls back to its own /24.
    scanApi
      .getConfig()
      .then((res) => setRanges(res.data.ranges ?? []))
      .catch(() => setRanges([]))
  }, [loadDocs, loadCoverage, refreshFacts])

  // `review_every` rides along on the summary, so the badge needs no bodies.
  const overdue = useMemo(
    () =>
      new Set(
        docs
          .filter((doc) => isOverdue(doc.frontmatter ?? {}, doc.reviewed_at, doc.created_at))
          .map((doc) => doc.id),
      ),
    [docs],
  )

  const drifted = useMemo(() => driftedIds(docs), [docs])

  const deviceGroups = useMemo(
    () =>
      filterGroups(
        buildDeviceTree({
          groupBy,
          devices,
          docs,
          context: { nodes, designs, activeDesignId, ranges },
          drifted,
          overdue,
        }),
        filter,
      ),
    [activeDesignId, designs, devices, docs, drifted, filter, groupBy, nodes, overdue, ranges],
  )

  const libraryItems = useMemo(() => filterTree(buildLibraryTree(docs), filter), [docs, filter])
  const starred = useMemo(() => new Set(docs.filter((d) => d.starred).map((d) => d.id)), [docs])
  const suggested = useMemo(() => docs.filter((d) => d.proposed), [docs])
  const homepage = useMemo(() => docs.find((d) => d.is_homepage) ?? null, [docs])
  const linkableDevices = useMemo(
    () => devices.map((d) => ({ id: d.id, label: deviceLabel(d) })),
    [devices],
  )

  const handleSelect = useCallback(
    async (leaf: TreeLeaf) => {
      if (dirty && !window.confirm('Discard the unsaved changes to this document?')) return
      if (leaf.docId) {
        await open(leaf.docId)
        return
      }
      if (!leaf.deviceId) return
      const device = devices.find((d) => d.id === leaf.deviceId)
      const doc = await create({
        title: device ? deviceLabel(device) : leaf.label,
        kind: 'device',
        deviceId: leaf.deviceId,
      })
      if (doc) {
        await open(doc.id)
        toast.success('Document created from the device facts')
      }
    },
    [create, devices, dirty, open],
  )

  // A folder's `+`. The folder opens so the new item lands in sight; a page
  // opens for writing, a folder has nothing to write yet.
  const handleCreateIn = useCallback(
    async (input: CreateInFolder) => {
      const doc = await create(input)
      if (!doc) return
      if (!expanded.includes(input.parentId)) setExpanded([...expanded, input.parentId])
      if (doc.kind !== 'folder') await open(doc.id)
    },
    [create, expanded, open, setExpanded],
  )

  // Filing by drag. The confirmation is the point — a document that moves
  // because a pointer slipped is worse than one nobody filed.
  const [draggingId, setDraggingId] = useState<string | null>(null)
  const [overId, setOverId] = useState<string | null>(null)
  const [rootOver, setRootOver] = useState(false)

  const dragged = useMemo(
    () => (draggingId ? (docs.find((d) => d.id === draggingId) ?? null) : null),
    [docs, draggingId],
  )

  const allowDrop = useCallback(
    (targetId: string | null) => (dragged ? canMoveInto(docs, dragged, targetId) : false),
    [docs, dragged],
  )

  const handleDrop = useCallback(
    async (targetId: string | null) => {
      const doc = dragged
      setDraggingId(null)
      setOverId(null)
      setRootOver(false)
      if (!doc || !canMoveInto(docs, doc, targetId)) return
      const target = targetId ? docs.find((d) => d.id === targetId) : null
      if (targetId && !target) return
      const question = target
        ? `Move \u201c${doc.title}\u201d into \u201c${target.title}\u201d?`
        : `Move \u201c${doc.title}\u201d out to the top of the Library?`
      if (!window.confirm(question)) return
      try {
        await move(doc.id, targetId)
        // Land somewhere the user can see: a closed folder would swallow it.
        if (targetId && !expanded.includes(targetId)) setExpanded([...expanded, targetId])
        toast.success(target ? `Moved into \u201c${target.title}\u201d` : 'Moved to the top of the Library')
      } catch {
        toast.error('Could not move that document')
      }
    },
    [docs, dragged, expanded, move, setExpanded],
  )

  const dnd: TreeDnd = useMemo(
    () => ({
      draggingId,
      overId,
      canDrop: allowDrop,
      onDragStart: (leaf) => setDraggingId(leaf.docId ?? null),
      onDragEnd: () => {
        setDraggingId(null)
        setOverId(null)
        setRootOver(false)
      },
      onDragOver: setOverId,
      onDrop: (targetId) => void handleDrop(targetId),
    }),
    [allowDrop, draggingId, handleDrop, overId],
  )

  const handleSave = useCallback(async () => {
    if (await save()) toast.success('Saved')
    else if (useDocsStore.getState().loadError) toast.error(useDocsStore.getState().loadError)
  }, [save])

  const handleDelete = useCallback(async () => {
    if (!openDoc) return
    if (!window.confirm(DEMO ? `Delete “${openDoc.title}”?` : `Move “${openDoc.title}” to the Trash? You can restore it from there.`)) return
    await remove(openDoc.id)
    toast.success(DEMO ? 'Document deleted' : 'Moved to the Trash')
  }, [openDoc, remove])

  // Taking the homepage from another page is asked first; the first one is not.
  const applyHomepage = useCallback(
    async (id: string) => {
      setSettingHome(true)
      const ok = await setHomepage(id)
      setSettingHome(false)
      setHomepageConfirm(false)
      if (ok) toast.success('Homepage set')
      else toast.error('Could not set the homepage')
    },
    [setHomepage],
  )

  const handleSetHomepage = useCallback(() => {
    if (!openDoc || openDoc.is_homepage) return
    if (homepage) setHomepageConfirm(true)
    else void applyHomepage(openDoc.id)
  }, [applyHomepage, homepage, openDoc])

  // The banner's shortcut: a page to write the homepage in, already set as one,
  // and scaffolded server-side with links to the canvases, Library and gear.
  const handleCreateHomepage = useCallback(async () => {
    const doc = await create({ title: 'Home', templateId: 'homepage' })
    if (!doc) return
    await applyHomepage(doc.id)
    await open(doc.id)
  }, [applyHomepage, create, open])

  // The whole space, zipped server-side: the tree only holds summaries, so the
  // bodies to write are not in the browser yet.
  const handleExportAll = useCallback(async () => {
    if (DEMO) { showDemoNotice('docs-export'); return }
    setExporting(true)
    try {
      await downloadAllDocs()
      toast.success('Documentation exported')
    } catch {
      toast.error('Could not export the documentation')
    } finally {
      setExporting(false)
    }
  }, [])

  const handleRegenerate = useCallback(async () => {
    if (!openDoc) return
    setRegenerating(true)
    const ok = await regenerate(openDoc.id)
    setRegenerating(false)
    if (!ok) {
      toast.error('Could not regenerate that document')
      return
    }
    setRegenerateOpen(false)
    toast.success('Document regenerated — the old body is in its history')
  }, [openDoc, regenerate])

  const handleCancelUpdate = useCallback(() => {
    updateFlow.current++
    setUpdateOpen(false)
    clearResolutions()
  }, [clearResolutions])

  const finishUpdate = useCallback(async (review: UpdatePreview, flow: number, docId: string) => {
    const result = await applyUpdate()
    const current = useDocsStore.getState()
    if (
      flow !== updateFlow.current ||
      current.openDoc?.id !== docId ||
      (current.preview !== null && current.preview.preview_id !== review.preview_id)
    ) return
    if (result === 'failed') {
      toast.error('Could not apply the update')
      return
    }
    if (result === 'stale') {
      // The document moved under the preview; show it again and re-compare,
      // so the user is never applying against a body they have not seen.
      setUpdateOpen(true)
      await open(docId)
      if (flow !== updateFlow.current || useDocsStore.getState().openDoc?.id !== docId) return
      toast.error('That preview was out of date — review the current document again')
      await openUpdatePreview()
      return
    }
    setUpdateOpen(false)
    clearResolutions()
    toast.success(updateConfirmation(review), {
      action: { label: 'View history', onClick: () => setHistoryOpen(true) },
    })
  }, [applyUpdate, clearResolutions, open, openUpdatePreview])

  // The comparison only ever opens the review. Even an update with no conflict
  // waits for the Update button: nothing is written to a document unseen.
  const handleUpdatePreview = useCallback(async () => {
    if (!openDoc) return
    const flow = ++updateFlow.current
    const docId = openDoc.id
    setUpdateOpen(true)
    const result = await openUpdatePreview()
    if (flow !== updateFlow.current || useDocsStore.getState().openDoc?.id !== docId) return
    if (result === null) toast.error('Could not compare this document with the device')
  }, [openDoc, openUpdatePreview])

  const handleApplyUpdate = useCallback(async () => {
    if (!openDoc || !preview) return
    const flow = ++updateFlow.current
    await finishUpdate(preview, flow, openDoc.id)
  }, [finishUpdate, openDoc, preview])

  // Applying the merge on a doc with an edit in flight would silently destroy
  // the draft text it replaced; the button is hidden while editing instead.
  const showUpdate = openDoc !== null && draft === null

  // The rail is loaded when it is opened, and again whenever the document it is
  // showing changes underneath it — a save adds a revision to the list.
  const openDocId = openDoc?.id
  const openDocSavedAt = openDoc?.updated_at
  useEffect(() => {
    if (!historyOpen || !openDocId) return
    void loadRevisions(openDocId)
  }, [historyOpen, openDocId, openDocSavedAt, loadRevisions])

  const handleToggleHistory = useCallback(() => {
    setHistoryOpen((open) => {
      // Closing the rail leaves the version being read; there would be no way
      // back to the current body otherwise.
      if (open) closeRevisionPreview()
      return !open
    })
  }, [closeRevisionPreview])

  const handleRestore = useCallback(
    async (revisionId: string) => {
      if (!openDoc) return
      const revision = revisions.find((r) => r.id === revisionId)
      const when = revision ? formatRelative(revision.saved_at) : 'that version'
      if (!window.confirm(`Restore the version from ${when}? The current body is saved to the history first.`)) {
        return
      }
      try {
        await restore(openDoc.id, revisionId)
      } catch (error) {
        if (!(error instanceof NotSaved)) toast.error('Could not restore that version')
        return
      }
      toast.success('Version restored — the body it replaced is in the history')
    },
    [openDoc, restore, revisions],
  )

  const handleMigrate = useCallback(async () => {
    const created = await scaffold({ onlyWithNotes: true })
    await loadDocs()
    toast.success(created === 1 ? '1 note became a document' : `${created} notes became documents`)
  }, [loadDocs, scaffold])

  const handleMakeLive = useCallback(async (id?: string) => {
    setConverting(true)
    const converted = await makeLive(id)
    setConverting(false)
    if (converted === null) toast.error('Could not make the facts live')
    else toast.success(`${converted === 1 ? '1 page now shows' : `${converted} pages now show`} live facts. The old version is in the page history.`)
  }, [makeLive])

  // Live facts are edited in the device's own form, the same one the inventory uses.
  const openDeviceId = openDoc?.device_id ?? openDoc?.facts_device_id
  const handleOpenService = useCallback(
    async (service: Partial<ServiceInfo>) => {
      if (openDeviceId && !(await openForService(openDeviceId, service))) toast.error('Could not open the page for that service')
    },
    [openDeviceId, openForService],
  )
  const factsDevice = useMemo(() => devices.find((d) => d.id === openDeviceId) ?? null, [devices, openDeviceId])
  const handleEditFacts = useMemo(() => (factsDevice ? () => setEditingDevice(factsDevice) : undefined), [factsDevice])

  const copied = useMemo(() => docs.filter((d) => d.kind === 'device' && d.device_id && d.live === false).length, [docs])

  // The read-only link to this documentation, when DOCS_VIEW_KEY is set. The
  // key is admin-only — the app asks the server for it rather than being told
  // at build time — and with the feature off there is simply no button.
  const [docsLink, setDocsLink] = useState<string | null>(null)
  useEffect(() => {
    if (STANDALONE) return
    docsviewApi
      .getConfig()
      .then(({ data }) =>
        setDocsLink(
          data.enabled && data.key
            ? `${window.location.origin}${withBase(DOCS_VIEW_SEGMENT)}?key=${encodeURIComponent(data.key)}`
            : null,
        ),
      )
      .catch(() => setDocsLink(null))
  }, [])

  // Drag-to-resize the tree pane. Width lives in localStorage, per viewer.
  const dragging = useRef(false)
  useEffect(() => {
    const move = (event: MouseEvent) => {
      if (!dragging.current) return
      setTreeWidth(Math.min(520, Math.max(180, event.clientX - 48)))
    }
    const up = () => {
      dragging.current = false
    }
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
    return () => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
    }
  }, [setTreeWidth])

  if (STANDALONE) {
    return (
      <div className="flex flex-1 items-center justify-center p-8 text-center">
        <div className="max-w-md">
          <BookOpen className="mx-auto mb-3 opacity-40" size={28} />
          <h2 className="mb-1 text-sm font-semibold">Documentation needs the backend</h2>
          <p className="text-xs text-muted-foreground">
            Standalone mode keeps canvases in the browser and has nowhere to store documents or
            search them. Run Homelable with its API to use this section.
          </p>
        </div>
      </div>
    )
  }

  return (
    <div className="flex min-h-0 flex-1">
      <aside
        style={{ width: treeWidth }}
        className="flex min-h-0 shrink-0 flex-col border-r border-border"
      >
        <div className="flex items-center gap-1 border-b border-border px-2 py-2">
          <Search size={13} className="shrink-0 opacity-50" />
          <Input
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder="Filter documents"
            aria-label="Filter documents"
            className="h-6 border-0 bg-transparent px-1 text-xs shadow-none focus-visible:ring-0"
          />
          {filter && (
            <Button size="icon-xs" variant="ghost" aria-label="Clear filter" onClick={() => setFilter('')}>
              <X />
            </Button>
          )}
        </div>

        <div className="flex items-center gap-1 border-b border-border px-2 py-1.5">
          <label htmlFor="docs-group-by" className="text-[10px] uppercase tracking-wide text-muted-foreground/70">
            Group by
          </label>
          <select
            id="docs-group-by"
            value={groupBy}
            onChange={(event) => setGroupBy(event.target.value as GroupBy)}
            className="ml-auto cursor-pointer rounded border border-border bg-transparent px-1 py-0.5 text-xs"
          >
            {GROUP_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {GROUP_BY_LABELS[option]}
              </option>
            ))}
          </select>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto py-1">
          <div className="flex items-center gap-0.5 px-2 pb-1 pt-1">
            <button
              type="button"
              onClick={() => setLibraryOpen((value) => !value)}
              aria-expanded={libraryOpen}
              className="flex flex-1 cursor-pointer items-center gap-1 text-left text-[10px] font-semibold uppercase tracking-wide text-muted-foreground/50"
            >
              {libraryOpen ? <ChevronDown size={10} /> : <ChevronRight size={10} />}
              Library
            </button>
            <NewDocMenu
              placement="down"
              onCreate={async (input) => {
                const doc = await create(input)
                if (doc) await open(doc.id)
              }}
              trigger={
                <Button
                  size="icon-xs"
                  variant="ghost"
                  aria-label="New document"
                  title="New document"
                  data-tour="docs-new"
                >
                  <FilePlus />
                </Button>
              }
            />
            <Button
              size="icon-xs"
              variant="ghost"
              aria-label="New folder"
              title="New folder"
              onClick={async () => {
                const title = window.prompt('Folder name')
                if (title?.trim()) await create({ title: title.trim(), kind: 'folder' })
              }}
            >
              <FolderPlus />
            </Button>
          </div>

          {/* Dropping on the empty space around the Library files a document at
              its top level — the only way back out of a folder. */}
          <div
            onDragOver={(event) => {
              if (!allowDrop(null)) return
              event.preventDefault()
              event.dataTransfer.dropEffect = 'move'
              setRootOver(true)
            }}
            onDragLeave={() => setRootOver(false)}
            onDrop={(event) => {
              if (!allowDrop(null)) return
              event.preventDefault()
              void handleDrop(null)
            }}
            className={cn(
              'min-h-6 rounded',
              rootOver && 'bg-primary/10 ring-1 ring-inset ring-primary/40',
            )}
          >
            {libraryOpen &&
              libraryItems.map((leaf) => (
                <DocTreeItem
                  key={leaf.id}
                  leaf={leaf}
                  depth={1}
                  activeId={openDoc?.id ?? null}
                  expanded={expanded}
                  starred={starred}
                  homeId={homepage?.id ?? null}
                  onSelect={(item) => void handleSelect(item)}
                  onToggle={toggleExpanded}
                  dnd={dnd}
                  onCreateIn={handleCreateIn}
                />
              ))}
            {libraryOpen && libraryItems.length === 0 && (
              <p className="px-3 py-1 text-xs text-muted-foreground/60">
                Nothing here yet — runbooks and overviews live in the Library.
              </p>
            )}
          </div>

          <p
            data-tour="docs-devices"
            className="mt-3 px-2 pb-1 pt-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground/50"
          >
            Devices
          </p>
          <DocTreeGroups
            groups={deviceGroups}
            activeId={openDoc?.id ?? null}
            expanded={expanded}
            starred={starred}
            onSelect={(leaf) => void handleSelect(leaf)}
            onToggle={toggleExpanded}
          />
        </div>

        {!DEMO && (
          <div className="flex flex-wrap items-center gap-1 border-t border-border px-2 pt-1.5">
            <Button size="xs" variant="ghost" className="cursor-pointer gap-1 px-1.5" title="Make pages from pasted text or files" onClick={() => setImportOpen(true)}>
              <FileUp size={12} /> Import
            </Button>
            <Button size="xs" variant="ghost" className="cursor-pointer gap-1 px-1.5" title="Deleted pages" onClick={() => setTrashOpen(true)}>
              <Trash2 size={12} /> Trash
            </Button>
            <Button size="xs" variant="ghost" className="cursor-pointer gap-1 px-1.5" title="Have any AI tool write down what you built with it" onClick={() => setRecordOpen(true)}>
              <Sparkles size={12} /> Record a project
            </Button>
            <Button size="xs" variant="ghost" className="cursor-pointer gap-1 px-1.5" title="Services nobody has written down yet" onClick={() => setMissingOpen(true)}>
              <ListChecks size={12} /> Missing records
              {missingCount(recordCheck) > 0 && <span className="rounded-full bg-primary/20 px-1.5 text-[10px] text-primary">{missingCount(recordCheck)}</span>}
            </Button>
          </div>
        )}
        <div className={cn('flex items-center gap-1 px-2 py-1.5', DEMO && 'border-t border-border')}>
          <Button
            size="xs"
            variant="ghost"
            className="cursor-pointer gap-1 px-1.5"
            title="Download every document as a zip of .md files"
            disabled={exporting || docs.length === 0}
            onClick={() => void handleExportAll()}
          >
            <Archive size={12} />
            {exporting ? 'Exporting…' : 'Export all'}
          </Button>
          <GitSyncButton unsaved={dirty} subject="document" size="xs" className="gap-1 px-1.5" />
          {docsLink && (
            <Button
              size="xs"
              variant="ghost"
              className="cursor-pointer gap-1 px-1.5"
              title="Copy the read-only link — anyone holding it reads every document"
              onClick={async () => {
                if (await copyToClipboard(docsLink)) toast.success('Read-only link copied')
                else toast.error('Could not copy the link')
              }}
            >
              <Link2 size={12} />
              Share link
            </Button>
          )}
          {coverage && (
            <span
              className="ml-auto text-[10px] tabular-nums text-muted-foreground/70"
              title={`${coverage.documented} of ${coverage.devices} devices documented · ${coverage.header_only} still only the generated header`}
            >
              {coverage.documented}/{coverage.devices}
            </span>
          )}
        </div>
      </aside>

      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize the document tree"
        onMouseDown={() => {
          dragging.current = true
        }}
        className="w-1 shrink-0 cursor-col-resize bg-transparent hover:bg-primary/30"
      />

      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        {coverage && coverage.notes_unmigrated > 0 && (
          <MigrateNotesBanner count={coverage.notes_unmigrated} onMigrate={() => void handleMigrate()} />
        )}

        {copied > 0 && draft === null && (
          <div className="flex items-center gap-2 border-b border-border bg-primary/5 px-4 py-1.5 text-xs">
            <Radio size={13} className="shrink-0 text-primary" />
            <span>
              {copied === 1 ? '1 device page holds' : `${copied} device pages hold`} a copy of facts that can go out of date.{' '}
              <span className="text-muted-foreground">Everything you wrote is kept.</span>
            </span>
            <Button
              size="xs"
              variant="secondary"
              className="ml-auto cursor-pointer"
              disabled={converting}
              onClick={() => void handleMakeLive()}
            >
              Make them live
            </Button>
          </div>
        )}

        {loaded && !homepage && !homeBannerDismissed && (
          <div className="flex items-center gap-2 border-b border-border bg-primary/5 px-4 py-1.5 text-xs">
            <House size={13} className="shrink-0 text-primary" />
            <span className="text-muted-foreground">
              You don&apos;t seem to have a homepage yet — create one, or open an existing page and
              set it as the homepage.
            </span>
            <Button
              size="xs"
              variant="secondary"
              className="ml-auto cursor-pointer"
              onClick={() => void handleCreateHomepage()}
            >
              Create homepage
            </Button>
            <Button
              size="icon-xs"
              variant="ghost"
              aria-label="Dismiss for two weeks"
              title="Dismiss for two weeks"
              className="cursor-pointer"
              onClick={() => {
                dismissHomepageBanner()
                setHomeBannerDismissed(true)
              }}
            >
              <X />
            </Button>
          </div>
        )}

        {pendingDraft !== null && (
          <div className="flex items-center gap-2 border-b border-border bg-[var(--status-pending,#e3b341)]/10 px-4 py-1.5 text-xs">
            <span className="text-[var(--status-pending,#e3b341)]">
              Unsaved changes from a previous session were found.
            </span>
            <Button size="xs" variant="secondary" className="cursor-pointer" onClick={acceptPendingDraft}>
              Restore them
            </Button>
            <Button size="xs" variant="ghost" className="cursor-pointer" onClick={discardPendingDraft}>
              Discard
            </Button>
          </div>
        )}

        {!openDoc && (
          <div className={cn('flex flex-1 items-center justify-center p-8 text-center')}>
            <div className="max-w-sm">
              <BookOpen className="mx-auto mb-3 opacity-30" size={26} />
              <p className="text-sm font-medium">
                {loaded && docs.length === 0 ? 'Nothing is documented yet' : 'Pick a document'}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                Selecting a device with no document creates one from its scanned facts, filled in
                for you and yours to maintain from there.
              </p>
            </div>
          </div>
        )}

        {suggested.length > 0 && !openDoc?.proposed && draft === null && (
          <div className="flex flex-wrap items-center gap-2 border-b border-border bg-primary/5 px-4 py-1.5 text-xs">
            <Sparkles size={13} className="shrink-0 text-primary" />
            <span>A change to a guide is waiting for you:</span>
            {suggested.map((d) => (
              <Button key={d.id} size="xs" variant="secondary" className="cursor-pointer" onClick={() => void open(d.id)}>{d.title}</Button>
            ))}
          </div>
        )}

        {openDoc && draft === null && !revisionPreview && !DEMO && openDoc.kind !== 'folder' && (
          <>
            <GuideBar key={openDoc.id} doc={openDoc} />
            {openDoc.proposed && <ProposalReview key={`p${openDoc.id}`} doc={openDoc} />}
          </>
        )}

        {openDoc && draft === null && (
          <DocViewer
            doc={openDoc}
            docs={docs}
            devices={linkableDevices}
            drifted={openDoc.drifted ?? false}
            backlinks={backlinks}
            backlinksLoading={backlinksLoading}
            history={{
              open: historyOpen,
              loading: revisionsLoading,
              revisions,
              preview: revisionPreview,
              onToggle: handleToggleHistory,
              onSelect: (id) => void previewRevision(id),
              onClosePreview: closeRevisionPreview,
              onRestore: (id) => void handleRestore(id),
            }}
            onEdit={startEdit}
            onToggleStar={() => void toggleStar(openDoc.id)}
            onSetHomepage={handleSetHomepage}
            onMarkReviewed={() => void markReviewed(openDoc.id)}
            onSetTags={(tags) => void setTags(tags)}
            onSetIcon={(icon) => void setIcon(openDoc.id, icon)}
            onUpdateFromDevice={() => void handleUpdatePreview()}
            onMakeLive={() => void handleMakeLive(openDoc.id)}
            onEditFacts={handleEditFacts}
            onRegenerate={() => setRegenerateOpen(true)}
            onDownload={() => downloadDoc(openDoc)}
            onDelete={() => void handleDelete()}
            onOpenDoc={(id) => void open(id)}
            onOpenService={openDoc?.device_id ? handleOpenService : undefined}
            onCreateFromLink={async (label) => {
              const doc = await create({ title: label })
              if (doc) await open(doc.id)
            }}
            onToggleTask={(body) => {
              // A checkbox is an edit like any other: it goes through the draft
              // so it is saved explicitly, never behind the user's back.
              startEdit()
              setDraft(body)
            }}
          />
        )}

        {openDoc && draft !== null && (
          <Suspense fallback={<p className="p-6 text-xs text-muted-foreground">Opening the editor…</p>}>
          <VisualEditor
            key={openDoc.id}
            body={draft}
            title={openDoc.title}
            live={openDoc.live}
            liveBlocks={openDoc.live_blocks}
            onEditFacts={handleEditFacts}
            onChange={setDraft}
            onSave={() => void handleSave()}
            onCancel={cancelEdit}
            dirty={dirty}
            saving={saving}
            deviceId={openDoc.device_id}
            currentDocId={openDoc.id}
            docs={docs}
            devices={linkableDevices}
          />
          </Suspense>
        )}
        {openDoc && draft !== null && dirty && (
          <label className="flex items-center gap-2 border-t border-border px-4 py-2 text-xs">
            <span className="shrink-0 text-muted-foreground">Why this change?</span>
            <Input
              value={note}
              maxLength={1000}
              onChange={(event) => setNote(event.target.value)}
              onKeyDown={(event) => { if (event.key === 'Enter') void handleSave() }}
              placeholder="Optional. Kept in the page’s history."
              className="h-7 text-xs"
            />
          </label>
        )}

        <SecretsModal />
        <TrashModal open={trashOpen} onClose={() => setTrashOpen(false)} />
        <MissingRecordsModal
          open={missingOpen}
          onClose={() => setMissingOpen(false)}
          check={recordCheck}
          onCheck={setRecordCheck}
          docs={docs}
          onOpenDoc={(id) => void open(id)}
        />
        <RecordModal open={recordOpen} onClose={() => setRecordOpen(false)} onImport={() => { setRecordOpen(false); setImportOpen(true) }} />
        <ImportModal open={importOpen} onClose={() => setImportOpen(false)} onRecord={() => { setImportOpen(false); setRecordOpen(true) }} />

        <InventoryDeviceModal
          factsOnly
          device={editingDevice}
          onClose={() => setEditingDevice(null)}
          onSaved={(saved) => {
            setDevices((prev) => prev.map((d) => (d.id === saved.id ? saved : d)))
            setEditingDevice(null)
            void refreshFacts()
          }}
        />
        <RegenerateDocModal
          open={regenerateOpen && openDoc !== null}
          title={openDoc?.title ?? ''}
          fromDevice={Boolean(openDoc?.device_id)}
          busy={regenerating}
          onCancel={() => setRegenerateOpen(false)}
          onConfirm={() => void handleRegenerate()}
        />
        <SetHomepageModal
          open={homepageConfirm && openDoc !== null}
          title={openDoc?.title ?? ''}
          currentTitle={homepage?.title ?? ''}
          busy={settingHome}
          onCancel={() => setHomepageConfirm(false)}
          onConfirm={() => openDoc && void applyHomepage(openDoc.id)}
        />
        <UpdateFromDeviceModal
          open={showUpdate && updateOpen}
          docTitle={openDoc?.title ?? ''}
          preview={preview}
          loading={previewLoading}
          resolutions={resolutions}
          onPreview={() => void handleUpdatePreview()}
          onResolve={(id, item) => setResolution(id, item)}
          onCancel={handleCancelUpdate}
          onApply={() => void handleApplyUpdate()}
          docs={docs}
          devices={linkableDevices}
        />
      </div>
    </div>
  )
}
