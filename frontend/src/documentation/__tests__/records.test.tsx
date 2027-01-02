import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { directoryApi, documentsApi } from '@/api/client'
import { GuideBar } from '../components/GuideBar'
import { ImportModal } from '../components/ImportModal'
import { MissingRecordsModal } from '../components/MissingRecordsModal'
import { ProposalReview } from '../components/ProposalReview'
import { RecordModal } from '../components/RecordModal'
import { SecretsModal } from '../components/SecretsModal'
import { TrashModal } from '../components/TrashModal'
import { copyToClipboard } from '@/utils/clipboard'
import { useDocsStore } from '../store'
import type { Doc, RecordCheck } from '../types'

vi.mock('@/utils/clipboard', () => ({ copyToClipboard: vi.fn(async () => true) }))
vi.mock('@/api/client', () => ({
  DIRECTORY_URL: '/api/v1/directory/',
  directoryApi: { layout: vi.fn() },
  documentsApi: {
    list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), backlinks: vi.fn(), setGuide: vi.fn(), proposals: vi.fn(), acceptProposal: vi.fn(),
    refuseProposal: vi.fn(), trash: vi.fn(), restoreTrash: vi.fn(), deleteForGood: vi.fn(), emptyTrash: vi.fn(), import: vi.fn(), aiInstructions: vi.fn(), answerRecordCheck: vi.fn(),
  },
}))
const api = vi.mocked(documentsApi)
const ok = (data: unknown) => ({ data }) as never
const asks = (guide = false) => ({ response: { status: 409, data: { detail: { code: 'secrets', guide, findings: [{ line: 3, what: 'password', hint: 'Hu••••', near: 'Wi-Fi password:' }] } } } })

const doc = (extra: Partial<Doc> = {}): Doc => ({
  id: 'd1', kind: 'page', title: 'Printing', slug: 'printing', sort_order: 0, tags: [], frontmatter: {}, starred: false,
  body: 'Press green.', created_at: '2027-01-01T00:00:00Z', updated_at: '2027-01-01T00:00:00Z', ...extra,
})

beforeEach(() => {
  vi.clearAllMocks()
  useDocsStore.setState({ openDoc: doc(), docs: [doc()], draft: null, dirty: false, note: '' })
  api.list.mockResolvedValue(ok([]))
  api.get.mockResolvedValue(ok(doc()))
  api.backlinks.mockResolvedValue(ok([]))
  vi.mocked(directoryApi.layout).mockResolvedValue(ok({ groups: [{ id: 'g', name: 'Everyday', cards: [{ id: 'c1', name: 'Printer' }] }] }))
  vi.spyOn(window, 'confirm').mockReturnValue(true)
})

describe('a question about a password', () => {
  const save = () => {
    render(<SecretsModal />)
    useDocsStore.setState({ draft: 'Password: Hunter2', dirty: true, note: ' New lock ' })
    return useDocsStore.getState().save()
  }

  it('sends the reason, asks, and saves with the answer', async () => {
    api.update.mockRejectedValueOnce(asks()).mockResolvedValueOnce(ok(doc({ body: 'Password: Hunter2' })))
    const saved = save()
    expect(await screen.findByText('Hu••••')).toBeInTheDocument()
    fireEvent.click(screen.getByText('It’s not a password'))
    expect(await saved).toBe(true)
    expect(api.update).toHaveBeenLastCalledWith('d1', { body: 'Password: Hunter2', revision_note: 'New lock', secrets: 'not' })
    expect(useDocsStore.getState().note).toBe('')
  })

  it('keeps the draft and says nothing failed when the owner goes back', async () => {
    api.update.mockRejectedValueOnce(asks())
    const saved = save()
    fireEvent.click(await screen.findByText('Go back and take it out'))
    expect(await saved).toBe(false)
    expect(api.update).toHaveBeenCalledTimes(1)
    expect(useDocsStore.getState()).toMatchObject({ draft: 'Password: Hunter2', dirty: true, loadError: null })
  })

  it('does not offer to keep one on a guide', async () => {
    api.update.mockRejectedValueOnce(asks(true))
    void save()
    await screen.findByText('Hu••••')
    expect(screen.queryByText('Keep it on this page')).toBeNull()
  })
})

describe('a new page filed in a new folder', () => {
  it('brings the folder into the tree', async () => {
    api.create.mockResolvedValue(ok(doc({ id: 'd2', parent_id: 'new-folder' })))
    await useDocsStore.getState().create({ title: 'x', templateId: 'guide' })
    expect(api.list).toHaveBeenCalled()
  })
})

describe('the Guide switch', () => {
  it('opens a page, links to what visitors see, and picks its card', async () => {
    api.setGuide.mockResolvedValue(ok(doc({ is_guide: true, guide_slug: 'printing' })))
    const { rerender } = render(<GuideBar doc={doc()} />)
    expect(screen.getByText('Only you can read this page.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('switch', { name: 'Guide' }))
    await waitFor(() => expect(api.setGuide).toHaveBeenCalledWith('d1', { on: true }))
    rerender(<GuideBar doc={useDocsStore.getState().openDoc as Doc} />)
    expect(await screen.findByRole('link')).toHaveAttribute('href', '/api/v1/directory/guide/printing')
    await screen.findByRole('option', { name: 'Printer' })
    fireEvent.change(screen.getByLabelText('Shown with'), { target: { value: 'c1' } })
    await waitFor(() => expect(api.setGuide).toHaveBeenLastCalledWith('d1', { on: true, card: 'c1' }))
  })
})

describe('a change that waits', () => {
  const proposal = { id: 'p1', document_id: 'd1', title: 'Printing', body: 'Press blue.', note: 'It is blue', source: 'mcp', created_at: '2027-01-01T00:00:00Z', outdated: true }

  it('is looked at before it is used', async () => {
    api.proposals.mockResolvedValue(ok([proposal]))
    api.acceptProposal.mockResolvedValue(ok(doc({ body: 'Press blue.' })))
    render(<ProposalReview doc={doc({ proposed: true })} />)
    expect(await screen.findByText('It is blue')).toBeInTheDocument()
    expect(screen.getByText(/would undo that/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Use it' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Show the changes' }))
    expect(screen.getByText(/Press blue/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Use it' }))
    await waitFor(() => expect(useDocsStore.getState().openDoc?.body).toBe('Press blue.'))
  })
})

describe('the Trash', () => {
  it('says who deleted what, and puts it back', async () => {
    api.trash.mockResolvedValue(ok([{ id: 't1', title: 'Lamp', kind: 'folder', deleted_by: 'ai', deleted_at: '2027-01-01T00:00:00Z', inside: ['Bulb'] }]))
    api.restoreTrash.mockResolvedValue(ok(['d9']))
    render(<TrashModal open onClose={vi.fn()} />)
    expect(await screen.findByText(/Deleted by an AI tool/)).toHaveTextContent('with 1 inside: Bulb')
    fireEvent.click(screen.getByRole('button', { name: 'Restore Lamp' }))
    await waitFor(() => expect(api.restoreTrash).toHaveBeenCalledWith('t1'))
    fireEvent.click(screen.getByRole('button', { name: 'Empty the Trash' }))
    await waitFor(() => expect(api.emptyTrash).toHaveBeenCalled())
  })
})

describe('Import', () => {
  const result = (extra = {}) => ({ name: '', title: 'Lamp', record: true, error: null, secrets: [], same_as: null, document_id: null, ...extra })

  it('offers to update the page of the same name, and waits for an answer about a password', async () => {
    api.import.mockResolvedValueOnce(ok([result({ same_as: { id: 'd1', title: 'Lamp' }, secrets: [{ line: 1, what: 'password', hint: 'Hu••', near: '' }] })]))
    const onClose = vi.fn()
    const onRecord = vi.fn()
    render(<ImportModal open onClose={onClose} onRecord={onRecord} />)
    fireEvent.click(screen.getByRole('button', { name: 'Show me the prompt' }))
    expect(onRecord).toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Text to import'), { target: { value: '# Lamp' } })
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(await dialog.findByLabelText('What to do with Lamp')).toHaveValue('d1')
    expect(dialog.getByRole('button', { name: 'Import' })).toBeDisabled()
    fireEvent.change(dialog.getByLabelText('The possible password in Lamp'), { target: { value: 'not' } })
    api.import.mockResolvedValueOnce(ok([result({ document_id: 'd1' })]))
    fireEvent.click(dialog.getByRole('button', { name: 'Import' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(api.import).toHaveBeenLastCalledWith([{ name: '', text: '# Lamp', into: 'd1', secrets: 'not' }], false)
  })
})

describe('Record a project', () => {
  it('copies the short form for settings, the full one for a chat, and leads on to Import', async () => {
    api.aiInstructions.mockResolvedValue(ok({ text: 'FULL', standing: 'SHORT' }))
    const onImport = vi.fn()
    render(<RecordModal open onClose={vi.fn()} onImport={onImport} />)
    expect(await screen.findByLabelText('The prompt')).toHaveTextContent('SHORT')
    fireEvent.click(screen.getByRole('button', { name: 'Copy for its settings' }))
    await waitFor(() => expect(copyToClipboard).toHaveBeenLastCalledWith('SHORT'))
    fireEvent.click(screen.getByRole('button', { name: 'Copy for one chat' }))
    await waitFor(() => expect(copyToClipboard).toHaveBeenLastCalledWith('FULL'))
    fireEvent.click(screen.getByRole('button', { name: 'Import the record' }))
    expect(onImport).toHaveBeenCalled()
  })
})

describe('Missing records', () => {
  const service = (extra = {}) => ({ key: 'lamp.service', name: 'Lamp', what: '', unit: 'lamp.service', ports: [8200], url: null, records: [], linked: false, skip: false, ...extra })
  const check = (...services: ReturnType<typeof service>[]): RecordCheck => ({ services, unfinished: [{ id: 'd1', title: 'Printing', gaps: ['Decisions'] }] })

  it('asks for what is missing, one service at a time', async () => {
    api.aiInstructions.mockResolvedValue(ok({ text: 'FULL', standing: 'SHORT' }))
    api.answerRecordCheck.mockResolvedValue(ok(check()))
    const onCheck = vi.fn()
    const onOpenDoc = vi.fn()
    render(<MissingRecordsModal open onClose={vi.fn()} check={check(service(), service({ key: 'ssh.service', name: 'SSH', skip: true }))} onCheck={onCheck} docs={[doc()]} onOpenDoc={onOpenDoc} />)
    expect(screen.getByText('No record yet (1)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Copy prompt for Lamp' }))
    await waitFor(() => expect(copyToClipboard).toHaveBeenLastCalledWith(expect.stringMatching(/^FULL[^]*“Lamp”[^]*lamp\.service[^]*8200/)))
    const words = screen.getByLabelText('What Lamp is for')
    fireEvent.change(words, { target: { value: 'Lights up' } })
    fireEvent.blur(words)
    await waitFor(() => expect(api.answerRecordCheck).toHaveBeenLastCalledWith({ key: 'lamp.service', description: 'Lights up' }))
    fireEvent.change(screen.getByLabelText('Page that records Lamp'), { target: { value: 'd1' } })
    await waitFor(() => expect(api.answerRecordCheck).toHaveBeenLastCalledWith({ key: 'lamp.service', document_id: 'd1' }))
    fireEvent.click(screen.getByRole('button', { name: 'Lamp needs no record' }))
    await waitFor(() => expect(api.answerRecordCheck).toHaveBeenLastCalledWith({ key: 'lamp.service', skip: true }))
    expect(onCheck).toHaveBeenCalledTimes(3)
    expect(screen.getByText('Empty or unknown: Decisions')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Printing' }))
    expect(onOpenDoc).toHaveBeenCalledWith('d1')
  })
})
