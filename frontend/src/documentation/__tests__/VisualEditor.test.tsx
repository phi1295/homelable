import { useEffect, useState } from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, describe, expect, it, vi } from 'vitest'

import VisualEditor, { type VisualEditorProps } from '../editor/VisualEditor'

vi.mock('@/api/client', () => ({ documentsApi: {}, mediaApi: { upload: vi.fn(async () => ({ url: '/api/v1/media/x.png' })) } }))

beforeAll(() => {
  // jsdom lays nothing out; the editor asks where the caret is after each change.
  const none = () => ({ x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, toJSON: () => '' })
  Range.prototype.getBoundingClientRect = none
  Range.prototype.getClientRects = () => [] as unknown as DOMRectList
  document.elementFromPoint = () => null
})

const DOCS = [
  { id: 'd1', slug: 'plan', title: 'Network plan' },
  { id: 'me', slug: 'me', title: 'This page' },
]

function setup(body: string, over: Partial<VisualEditorProps> = {}) {
  const spies = { onChange: vi.fn(), onSave: vi.fn(), onCancel: vi.fn() }
  let current = body
  const outside = { push: (next: string) => { void next } }
  function Host() {
    const [text, setText] = useState(body)
    useEffect(() => { outside.push = setText }, [])
    return (
      <VisualEditor
        body={text}
        title="This page"
        dirty={text !== body}
        saving={false}
        docs={DOCS}
        currentDocId="me"
        {...over}
        {...spies}
        onChange={(next) => { current = next; spies.onChange(next); setText(next) }}
      />
    )
  }
  render(<Host />)
  return { ...spies, body: () => current, push: (next: string) => outside.push(next) }
}

const press = (name: string | RegExp) => userEvent.click(screen.getByRole('button', { name }))

describe('VisualEditor', () => {
  it('shows the finished page, not the markdown, and changes nothing by opening', () => {
    const page = setup('---\ntags: [a]\n---\n\n## Hello\n\nSome **bold** text', {})
    expect(screen.getByRole('heading', { name: 'Hello' })).toBeInTheDocument()
    expect(screen.queryByText(/\*\*|##|---/)).toBeNull()
    expect(page.onChange).not.toHaveBeenCalled()
  })

  it('shows live facts it will not let anyone type into, and opens the device form', async () => {
    const onEditFacts = vi.fn()
    setup('<!-- live:device-info -->', {
      deviceId: 'dev', live: true, onEditFacts, liveBlocks: { 'device-info': '| | |\n|---|---|\n| IP | 10.0.0.5 |' },
    })
    const panel = await screen.findByRole('region', { name: /device details/i })
    expect(within(panel).getByText('10.0.0.5')).toBeInTheDocument()
    expect(panel.closest('[contenteditable="false"]')).not.toBeNull()
    await userEvent.click(within(panel).getByRole('button', { name: /edit/i }))
    expect(onEditFacts).toHaveBeenCalled()
    // Named by its device, so there is no title to change here.
    expect(screen.queryByLabelText('Title')).toBeNull()
  })

  it('writes what the buttons do, and keeps the settings block as it was', async () => {
    const front = '---\ntags: [a]\ncreated: 2026-09-07\n---\n'
    const page = setup(`${front}\ntext`)
    await press('Checklist')
    expect(page.body()).toBe(`${front}\n- [ ] text\n`)
    await press('Undo')
    expect(page.body()).toBe(`${front}\ntext\n`)
    await press('Command box')
    expect(page.body()).toContain('```')
    await press('Table')
    expect(page.body()).toMatch(/\| -+ \|/)
  })

  it('links to a page picked by name, never to itself', async () => {
    const page = setup('')
    await press('Link to a page')
    expect(screen.queryByRole('button', { name: 'This page' })).toBeNull()
    await userEvent.type(screen.getByLabelText('Find a page'), 'netw')
    await press('Network plan')
    expect(page.body()).toContain('[[doc:d1]]')
    expect(await screen.findByText('Network plan')).toBeInTheDocument()
  })

  it('adds a web link without needing http typed', async () => {
    const page = setup('')
    await press('Web link')
    await userEvent.type(screen.getByLabelText('Web address'), 'example.com{Enter}')
    expect(page.body()).toContain('https://example.com')
  })

  it('edits tags, title, importance and review as a form', async () => {
    const page = setup('---\ntags: []\n---\n\nx')
    fireEvent.change(screen.getByLabelText('Tags'), { target: { value: 'backup, my net' } })
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'New: name' } })
    fireEvent.change(screen.getByLabelText('Importance'), { target: { value: 'high' } })
    fireEvent.change(screen.getByLabelText('Remind me to review'), { target: { value: '3m' } })
    expect(page.body()).toBe('---\ntags: [backup, my net]\ntitle: "New: name"\ncriticality: high\nreview_every: 3m\n---\n\nx')
    fireEvent.change(screen.getByLabelText('Importance'), { target: { value: '' } })
    expect(page.body()).not.toContain('criticality')
  })

  it('takes a draft restored from outside', async () => {
    const page = setup('one')
    page.push('two')
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Page text' })).toHaveTextContent('two'))
    expect(page.onChange).not.toHaveBeenCalled()
  })

  it('saves with Ctrl+S and asks before discarding changes', async () => {
    const page = setup('x')
    const text = screen.getByRole('textbox', { name: 'Page text' })
    fireEvent.keyDown(text, { key: 's', ctrlKey: true })
    expect(page.onSave).toHaveBeenCalled()
    await press('Quote')
    const ask = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    await press(/cancel/i)
    expect(page.onCancel).not.toHaveBeenCalled()
    await press(/cancel/i)
    expect(page.onCancel).toHaveBeenCalled()
    ask.mockRestore()
  })

  it('uploads a picture into the page', async () => {
    const page = setup('')
    fireEvent.change(screen.getByLabelText('Upload a file'), {
      target: { files: [new File(['x'], 'my rack.png', { type: 'image/png' })] },
    })
    await waitFor(() => expect(page.body()).toContain('![my rack](/api/v1/media/x.png)'))
  })

  it('shows a page it could damage to read, with the text editor behind Advanced', async () => {
    const page = setup('Before **bold**\n\n[![logo](/api/v1/media/x.png)](https://example.com)')
    expect(screen.getByText(/can read this page, but not edit it here/i)).toBeInTheDocument()
    expect(screen.getByText('bold').tagName).toBe('STRONG')
    expect(screen.queryByLabelText('Document source')).toBeNull()
    expect(screen.queryByText(/markdown/i)).toBeNull()
    await press(/advanced/i)
    await press('Open the text editor')
    expect(screen.getByLabelText('Document source')).toBeInTheDocument()
    expect(page.onChange).not.toHaveBeenCalled()
  })

  it('formats markdown as it is pasted', async () => {
    const page = setup('')
    fireEvent.paste(screen.getByRole('textbox', { name: 'Page text' }), {
      clipboardData: { files: [], types: ['text/plain'], getData: (type: string) => (type === 'text/plain' ? '## Steps\n\n- one\n- two' : '') },
    })
    expect(await screen.findByRole('heading', { name: 'Steps' })).toBeInTheDocument()
    expect(page.body()).toBe('## Steps\n\n- one\n- two\n')
  })
})
