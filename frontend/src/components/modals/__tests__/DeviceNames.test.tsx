import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { InventoryDeviceModal } from '../InventoryDeviceModal'
import { ImportNamesModal } from '../ImportNamesModal'
import { scanApi } from '@/api/client'
import type { InventoryEntry } from '@/types'

vi.mock('@/api/client', () => ({
  scanApi: { updatePending: vi.fn(), importNames: vi.fn(), nameListener: vi.fn() },
}))
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('sonner', () => ({ toast }))

const device = {
  id: 'd1', ip: '10.0.0.9', mac: null, hostname: 'tv.local', label: 'Living Room TV', os: null, services: [],
  suggested_type: null, status: 'pending', discovered_at: '2026-01-01T00:00:00Z', dns_names: ['tv.example.com'],
  announced_names: { mdns: { name: 'tv.local', at: '' }, bonjour: { name: 'Living Room TV', at: '' } },
  name_history: [{ at: '2026-01-02T00:00:00Z', old: 'Old telly', new: 'Living Room TV', source: 'bonjour' }],
} as InventoryEntry

beforeEach(() => vi.clearAllMocks())

describe('device names', () => {
  it('shows what the device calls itself, its DNS names and its earlier names', () => {
    render(<InventoryDeviceModal device={device} onClose={vi.fn()} />)
    const names = screen.getByTestId('device-names').textContent ?? ''
    expect(names.indexOf('Living Room TV')).toBeLessThan(names.indexOf('tv.local'))
    expect(names).toContain('Old telly')
    expect(screen.getByText('tv.example.com')).toBeInTheDocument()
  })

  it('says a typed name will be replaced, and saves DNS names as a list', async () => {
    vi.mocked(scanApi.updatePending).mockResolvedValue({ data: device } as never)
    render(<InventoryDeviceModal device={device} onClose={vi.fn()} factsOnly />)
    expect(screen.getByText(/calls itself “Living Room TV”/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('DNS names'), { target: { value: 'a.example, b.example' } })
    fireEvent.click(screen.getByText('Save'))
    await waitFor(() => expect(scanApi.updatePending).toHaveBeenCalled())
    expect(vi.mocked(scanApi.updatePending).mock.calls[0][1].dns_names).toEqual(['a.example', 'b.example'])
  })

  it('adds no names section for a device that never announced one', () => {
    render(<InventoryDeviceModal device={{ ...device, announced_names: null, name_history: null }} onClose={vi.fn()} />)
    expect(screen.queryByTestId('device-names')).toBeNull()
  })
})

describe('ImportNamesModal', () => {
  const open = () => {
    const props = { open: true, onClose: vi.fn(), onNamed: vi.fn() }
    render(<ImportNamesModal {...props} />)
    return props
  }

  it('sends the list and reports what happened', async () => {
    vi.mocked(scanApi.nameListener).mockResolvedValue({
      data: { enabled: true, listening: false, error: 'The DHCP port is in use', heard: 0, last_heard: null },
    } as never)
    vi.mocked(scanApi.importNames).mockResolvedValue({ data: { read: 3, named: 1, already_named: 1, not_found: 1 } } as never)
    const props = open()
    expect(await screen.findByText(/port is in use/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Device names'), { target: { value: '10.0.0.9 tv' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add names' }))
    await waitFor(() => expect(props.onNamed).toHaveBeenCalled())
    expect(toast.success).toHaveBeenCalledWith('1 device named, 1 already had a name, 1 not in the inventory')
  })

  it('keeps the text when nothing in it could be read', async () => {
    vi.mocked(scanApi.nameListener).mockRejectedValue(new Error('x'))
    vi.mocked(scanApi.importNames).mockResolvedValue({ data: { read: 0, named: 0, already_named: 0, not_found: 0 } } as never)
    const props = open()
    fireEvent.change(screen.getByLabelText('Device names'), { target: { value: 'hello' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add names' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(props.onClose).not.toHaveBeenCalled()
    expect(screen.getByLabelText('Device names')).toHaveValue('hello')
  })
})

describe('services on a device', () => {
  const service = { port: 9898, protocol: 'tcp' as const, service_name: 'Backrest', state: 'stopped' as const, host: 'https://b.example', doc_id: 'p1' }

  it('opens the page and the site, and shows one that is not running', () => {
    const onOpenServicePage = vi.fn()
    render(<InventoryDeviceModal device={{ ...device, services: [service] }} onClose={vi.fn()} onOpenServicePage={onOpenServicePage} />)
    expect(screen.getByText('stopped')).toBeInTheDocument()
    expect(screen.getByLabelText('Open Backrest')).toHaveAttribute('href', 'https://b.example')
    fireEvent.click(screen.getByLabelText('Page of Backrest'))
    expect(onOpenServicePage).toHaveBeenCalledWith('d1', service)
  })

  it('edits what a service is for, and can clear a field, without losing its page', async () => {
    vi.mocked(scanApi.updatePending).mockResolvedValue({ data: device } as never)
    render(<InventoryDeviceModal device={{ ...device, services: [service] }} onClose={vi.fn()} factsOnly />)
    fireEvent.click(screen.getByTitle('Edit service'))
    fireEvent.change(screen.getByLabelText('What it is for'), { target: { value: 'Nightly copies' } })
    fireEvent.change(screen.getByPlaceholderText('Node host (app.example.com)'), { target: { value: '' } })
    fireEvent.change(screen.getByLabelText('Directory page'), { target: { value: 'hide' } })
    const saves = screen.getAllByText('Save')
    fireEvent.click(saves[saves.length - 1])
    await waitFor(() => expect(screen.queryByLabelText('What it is for')).toBeNull())
    fireEvent.click(screen.getByText('Save'))
    await waitFor(() => expect(scanApi.updatePending).toHaveBeenCalled())
    const saved = vi.mocked(scanApi.updatePending).mock.calls[0][1].services?.[0]
    expect(saved).toMatchObject({ description: 'Nightly copies', directory: false, doc_id: 'p1' })
    expect(saved?.host).toBeUndefined()
  })
})
