import { Editor, type JSONContent } from '@tiptap/core'
import { describe, expect, it } from 'vitest'
import { documentExtensions } from '../editor/extensions'
import { toMarkdown } from '../editor/markdown'
import { hasFormatting, looksLikeMarkdown, pasteMarkdown } from '../editor/paste'

const editorWith = (content: string | JSONContent) => new Editor({ extensions: documentExtensions(), content, autofocus: 'end' })

describe('pasting markdown', () => {
  it('becomes formatted text, without the settings block of the file it came from', () => {
    const editor = editorWith('<p></p>')
    expect(pasteMarkdown(editor, '---\ntags: [x]\n---\r\n# Title\r\n\r\n1. Run\r\n   ```\r\n   ls\r\n   ```\r\n- [ ] do **it**', '')).toBe(true)
    const html = editor.getHTML()
    expect(html).toContain('<h1>Title</h1>')
    expect(html).toContain('<strong>it</strong>')
    expect(html).toContain('data-type="taskList"')
    expect(html).not.toContain('tags')
    expect(toMarkdown(editor.getJSON())).toContain('   ls\n')
  })

  it('puts a phrase into the sentence', () => {
    const editor = editorWith({ type: 'doc', content: [{ type: 'paragraph', content: [{ type: 'text', text: 'Use ' }] }] })
    editor.commands.focus('end')
    pasteMarkdown(editor, 'the **big** one', '')
    expect(editor.getHTML()).toBe('<p>Use the <strong>big</strong> one</p>')
  })

  it.each([
    ['ordinary text', 'Meet at 5 - maybe 6.\nBring 2 * 3 cables_and_such', ''],
    ['text copied with its formatting', '# Title', '<h1>Title</h1>'],
  ])('leaves %s alone', (_name, text, html) => {
    expect(pasteMarkdown(editorWith('<p></p>'), text, html)).toBe(false)
  })

  it('falls back to plain text rather than lose part of it', () => {
    expect(pasteMarkdown(editorWith('<p></p>'), '1. [ ] numbered box\n2. [x] **two**', '')).toBe(false)
  })

  it('leaves a command box alone', () => {
    const editor = editorWith('<pre><code>x</code></pre>')
    editor.commands.focus('end')
    expect(pasteMarkdown(editor, '# comment\n- a\n- b', '')).toBe(false)
  })

  it('reads code editors’ coloured text as plain text', () => {
    expect(hasFormatting('<meta><div style="color:red"><span># Title</span></div>')).toBe(false)
    expect(looksLikeMarkdown('| a | b |\n|---|---|\n| 1 | 2 |')).toBe(true)
    expect(looksLikeMarkdown('a | b')).toBe(false)
  })

  it('runs nothing that was pasted', () => {
    const editor = editorWith('<p></p>')
    pasteMarkdown(editor, '# x\n\n<img src=x onerror=alert(1)>\n\n[a](javascript:alert(1)) <script>alert(1)</script>', '')
    const page = document.createElement('div')
    page.innerHTML = editor.getHTML()
    expect(page.querySelector('img, script, [onerror]')).toBeNull()
    for (const link of page.querySelectorAll('a')) expect(link.getAttribute('href') ?? '').not.toContain('javascript:')
  })
})
