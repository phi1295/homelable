import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import DirectoryEditor from '../DirectoryEditor'
import { useDirectoryStore } from '../store'
import { directoryApi } from '@/api/client'
import { layout } from './layout.test'

vi.mock('@/api/client', () => ({
  DIRECTORY_URL: '/api/v1/directory',
  directoryApi: { layout: vi.fn(), saveLayout: vi.fn(), undoLayout: vi.fn(), preview: vi.fn() },
  mediaApi: { upload: vi.fn() },
}))
const api = vi.mocked(directoryApi)

beforeEach(() => {
  vi.clearAllMocks()
  useDirectoryStore.setState({ loaded: null, layout: null, busy: false, error: null })
  api.layout.mockResolvedValue({ data: layout() } as never)
})

const open = async () => {
  render(<DirectoryEditor />)
  await screen.findByRole('region', { name: 'Everyday' })
}
const group = (name: string) => within(screen.getByRole('region', { name }))

describe('DirectoryEditor', () => {
  it('drags a card to another group and saves the order', async () => {
    await open()
    const dataTransfer = { setData: vi.fn(), effectAllowed: '' }
    fireEvent.dragStart(group('Everyday').getByText('one').closest('li')!, { dataTransfer })
    fireEvent.dragOver(screen.getByRole('region', { name: 'Gadgets' }), { dataTransfer })
    fireEvent.drop(screen.getByRole('region', { name: 'Gadgets' }), { dataTransfer })
    expect(group('Gadgets').getByText('one')).toBeInTheDocument()
    api.saveLayout.mockResolvedValue({ data: { ...layout(), version: 'v2' } } as never)
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(api.saveLayout).toHaveBeenCalled())
    expect(api.saveLayout.mock.calls[0][0].groups[1].cards[0].id).toBe('one')
  })

  it('edits the words on a card', async () => {
    await open()
    fireEvent.click(screen.getByRole('button', { name: 'Edit two' }))
    fireEvent.change(within(screen.getByRole('dialog')).getByDisplayValue('two'), { target: { value: 'Photos' } })
    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(group('Everyday').getByText('Photos')).toBeInTheDocument()
    expect(screen.getByText('Unsaved')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }))
    expect(group('Everyday').getByText('two')).toBeInTheDocument()
  })

  it('says why something is not on the page, and adds it', async () => {
    await open()
    expect(screen.getByText('Works in the background')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add: worker' }))
    expect(group('Needs a name').getByText('worker')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show again: old' }))
    expect(group('Needs a name').getByText('old')).toBeInTheDocument()
  })

  it('keeps the work and says what went wrong when a save is refused', async () => {
    await open()
    fireEvent.change(screen.getByLabelText('Page title'), { target: { value: 'Our house' } })
    api.saveLayout.mockRejectedValue({ response: { status: 409, data: { detail: 'The directory was changed somewhere else' } } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('changed somewhere else')
    expect(screen.getByLabelText('Page title')).toHaveValue('Our house')
  })

  it('previews without letting the page touch Homelable, and undoes the last save', async () => {
    await open()
    api.preview.mockResolvedValue({ data: '<p>page</p>' } as never)
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByTitle('Preview of the directory page')).toHaveAttribute('sandbox', 'allow-scripts')
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
    api.undoLayout.mockResolvedValue({ data: { ...layout(), title: 'Before' } } as never)
    fireEvent.click(await screen.findByText('Undo last save'))
    await waitFor(() => expect(screen.getByLabelText('Page title')).toHaveValue('Before'))
  })
})
