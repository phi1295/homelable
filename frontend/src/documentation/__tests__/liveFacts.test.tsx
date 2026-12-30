import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { expandLive, liveBlockName } from '../liveBlocks'
import { Markdown } from '../markdown/Markdown'

describe('live facts on the page', () => {
  it('shows the current facts in place of the marker', () => {
    render(<Markdown body={'before\n\n<!-- live:services -->\n\nafter'} liveBlocks={{ services: '| Service |\n|---|\n| nginx |' }} />)
    expect(screen.getByRole('region', { name: /services/i })).toHaveTextContent('nginx')
  })

  it('offers Edit only where the host can edit', () => {
    const onEditFacts = vi.fn()
    const { rerender } = render(<Markdown body="<!-- live:services -->" liveBlocks={{ services: '' }} />)
    expect(screen.queryByRole('button', { name: /edit/i })).toBeNull()
    rerender(<Markdown body="<!-- live:services -->" liveBlocks={{ services: '' }} onEditFacts={onEditFacts} />)
    fireEvent.click(screen.getByRole('button', { name: /edit/i }))
    expect(onEditFacts).toHaveBeenCalled()
  })

  it('leaves out a location nobody set, and still hides ordinary comments', () => {
    const { container } = render(<Markdown body={'<!-- live:rack -->\n\n<!-- secret -->'} liveBlocks={{ rack: '' }} />)
    expect(container.textContent?.trim()).toBe('')
  })

  it('ticks the right box on a page with a settings block', () => {
    const onToggleTask = vi.fn()
    const body = '---\ntags: []\nowner: me\n---\n\n- [ ] one\n- [ ] two'
    render(<Markdown body={body} onToggleTask={onToggleTask} />)
    fireEvent.click(screen.getAllByRole('checkbox')[1])
    expect(onToggleTask).toHaveBeenCalledWith(body.replace('[ ] two', '[x] two'))
  })

  it('draws a note box and shows a renamed page by its new name', () => {
    render(<Markdown body={'> [!warning]\n> Hot\n\n[[doc:d1]]'} docs={[{ id: 'd1', slug: 's', title: 'Renamed' }]} />)
    expect(screen.getByText('Hot').closest('.note-box')).toHaveAttribute('data-kind', 'warning')
    expect(screen.queryByText(/\[!warning\]/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Renamed' })).toBeInTheDocument()
  })

  it('writes the facts out when a page is downloaded', () => {
    const body = 'a\n<!-- live:rack -->\n```\n<!-- live:rack -->\n```'
    expect(expandLive(body, { rack: 'Shelf' })).toBe(
      'a\n<!-- live:rack -->\n\nShelf\n\n<!-- /live:rack -->\n```\n<!-- live:rack -->\n```',
    )
    expect(liveBlockName('<!-- live:constructor -->')).toBeNull()
  })
})
