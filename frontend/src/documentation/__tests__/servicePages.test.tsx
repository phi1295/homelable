import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { LivePanel } from '../components/LivePanel'
import { expandLive } from '../liveBlocks'

const ref = encodeURIComponent(JSON.stringify({ port: 9898, protocol: 'tcp', service_name: 'Backrest' }))
const facts = `| Service |\n|---|\n| [Tracker](#doc=abc) |\n| [Backrest](#service=${ref}) |\n| <https://t.example> |`

describe('service pages', () => {
  it('opens a page that exists, and asks for one that does not', () => {
    const onOpenDoc = vi.fn()
    const onOpenService = vi.fn()
    render(<LivePanel name="services" facts={facts} onOpenDoc={onOpenDoc} onOpenService={onOpenService} />)
    fireEvent.click(screen.getByRole('button', { name: 'Tracker' }))
    expect(onOpenDoc).toHaveBeenCalledWith('abc')
    fireEvent.click(screen.getByRole('button', { name: 'Backrest' }))
    expect(onOpenService).toHaveBeenCalledWith({ port: 9898, protocol: 'tcp', service_name: 'Backrest' })
    expect(screen.getByRole('link')).toHaveAttribute('href', 'https://t.example')
  })

  it('shows plain names where nothing can be opened', () => {
    render(<LivePanel name="services" facts={facts} />)
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.getByText('Tracker')).toBeInTheDocument()
  })

  it('leaves app-only links out of a downloaded file', () => {
    expect(expandLive('<!-- live:services -->', { services: facts })).toContain('| Tracker |')
    expect(expandLive('<!-- live:services -->', { services: facts })).not.toContain('#service=')
  })
})
