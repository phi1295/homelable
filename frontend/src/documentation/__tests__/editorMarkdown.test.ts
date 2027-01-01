import { describe, expect, it } from 'vitest'

import { canEditVisually, toEditor, toMarkdown } from '../editor/markdown'
import { parseFrontmatter } from '../frontmatter'
import pages from './fixtures/pages.json'

/** A picture that is itself a link, which the editor has no way to write back. */
export const LOSES = '[![logo](/api/v1/media/x.png)](https://example.com)'

const again = (markdown: string) => toMarkdown(toEditor(markdown))

describe('opening and saving a page in the visual editor', () => {
  // Every page the server can generate, in the exact form it writes them.
  it.each(Object.entries(pages))('loses nothing from the %s', (_name, body) => {
    const { content } = parseFrontmatter(body)
    expect(canEditVisually(content)).toBe(true)
    // Saved twice it is the same file, so a page does not creep with each save.
    expect(again(again(content))).toBe(again(content))
  })

  it.each([
    ['page links', 'See [[device:nas-01]] and [[doc:abc|the plan]] and [[VLAN plan]].'],
    ['a link in a table', '| A | B |\n|---|---|\n| [[doc:abc]] | x \\| y |'],
    ['live facts', '<!-- live:services -->'],
    ['a hidden comment', 'a\n\n<!-- kept -->\n\nb <!-- inline --> c'],
    ['a note box', '> [!WARNING]\n> Do **not**.\n>\n> - a\n> - b'],
    ['nested checklists', '- [ ] a\n- [x] b\n  - [ ] c'],
    ['a command', '```bash\n# a | [[b]] <c>\n\n\n$ x\n```'],
    ['tags in a sentence', 'Press <kbd>Ctrl</kbd> on <host>'],
    ['characters markdown uses', '5 \\* 3, a\\_b, 1 < 2 & \\[x\\]'],
    ['a line break written as a tag', 'one<br>two<br/>\nthree'],
    ['two line breaks together', 'one<br><br>two'],
    ['a line break at the end, or in a heading', 'one<br>\n\n## two<br>three'],
    ['line breaks in a table', '| a | b |\n|---|---|\n| x<br>y<br><br>z | w |'],
    ['a command in a numbered step', '1. Run\n\n   ```bash\n   sudo ls\n     in\n\n   x\n   ```\n\n2. Next\n\n   More.\n\n10. Ten\n\n    ```\n    a\n    ```'],
    ['lists inside numbered steps', '1. a\n   - b\n     - c\n   - [ ] d\n2. e\n   1. f\n      ```\n      g\n      ```'],
    ['formatting in numbered steps', '1. Press **OK**<br>then `go` [here](https://example.com) [[doc:a]]\n   ```\n   ls\n   ```\n2. Done[^1]  \n   really\n\n[^1]: Or nearly.'],
    ['a list that starts at 3', '3. a\n4. b'],
    ['a footnote', 'a[^1] b[^note].\n\n[^1]: First one,\n    on two lines.\n[^note]: Second.\n\nAfter.'],
    ['a link named at the end of the page', 'See [the site][1] and [1].\n\n[1]: https://example.com "Title"'],
    ['text that begins like a heading or a list', '\\# 3 on it\n\n1\\. of 4\n\n\\- x\n\n\\> y'],
    ['a command box holding a fence', '````\n```\nx\n```\n````'],
    ['a link with a title', '[a](https://example.com "Title")'],
    ['an uploaded picture', '![rack](/api/v1/media/a.png)'],
  ])('keeps %s', (_name, markdown) => {
    expect(canEditVisually(markdown)).toBe(true)
  })

  it('writes page links and live facts exactly as they were', () => {
    const markdown = 'See [[doc:abc|the plan]].\n\n<!-- live:services -->\n'
    expect(again(markdown)).toBe(markdown)
  })

  it('joins lines that were only wrapped in the file, but not a command', () => {
    expect(again('one\ntwo')).toBe('one two\n')
    expect(again('```\none\ntwo\n```')).toBe('```\none\ntwo\n```\n')
  })

  it('keeps a command in a numbered step to the space', () => {
    const markdown = '1. Run\n   ```\n   sudo ls\n     in\n   ```\n2. Next\n'
    expect(again(markdown)).toBe(markdown)
  })

  it('never loses a line break typed twice, last, or in a heading', () => {
    const line = (type: string, ...content: object[]) => ({ type: 'doc', content: [{ type, ...(type === 'heading' ? { attrs: { level: 2 } } : {}), content }] })
    const text = (t: string) => ({ type: 'text', text: t })
    const br = { type: 'hardBreak' }
    for (const doc of [line('paragraph', text('a'), br, br, text('b')), line('paragraph', text('a'), br), line('heading', text('a'), br, text('b'))]) {
      expect(toEditor(toMarkdown(doc))).toMatchObject(doc)
    }
  })

  it('refuses a page it would damage', () => {
    expect(canEditVisually(LOSES)).toBe(false)
  })
})
