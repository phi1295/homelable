import { describe, expect, it } from 'vitest'

import { canEditVisually, toEditor, toMarkdown } from '../editor/markdown'
import { parseFrontmatter } from '../frontmatter'
import pages from './fixtures/pages.json'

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

  it('refuses a page it would damage', () => {
    expect(canEditVisually('a[^1]\n\n[^1]: a footnote')).toBe(false)
  })
})
