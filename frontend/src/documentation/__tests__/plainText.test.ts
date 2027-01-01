import { describe, expect, it } from 'vitest'
import { plainLine, plainPage } from '../plainText'

describe('showing a page as words', () => {
  it.each([
    ['## Backups', 'Backups'],
    ['- [ ] Check the **NAS**', '☐ Check the NAS'],
    ['  - `ls` and [a link](https://example.com)', '  • ls and a link'],
    ['See [[doc:abc|the plan]] and [[VLANs]]', 'See the plan and VLANs'],
    ['| Port | 80 |', 'Port  ·  80'],
    ['|---|:-:|', ''],
    ['> [!WARNING]', 'Warning:'],
    ['![rack](/api/v1/media/a.png)', '[Picture: rack]'],
    ['<!-- live:services -->', '[Services: current facts]'],
    ['5 \\* 3 and snake_case_name', '5 * 3 and snake_case_name'],
    ['Done[^1].', 'Done (1).'],
    ['[^1]: Or nearly.', 'Footnote 1: Or nearly.'],
    ['one<br>two', 'one two'],
  ])('%s', (line, words) => expect(plainLine(line)).toBe(words))

  it('shows settings by name and leaves commands exactly as typed', () => {
    expect(plainPage('---\nhomelable: 1\ntags: [a, b]\ncriticality: high\n---\n\n# Hi\n\n```bash\n# **not** bold\n```\n')).toBe(
      'Importance: high\nTags: a, b\n\nHi\n\n# **not** bold',
    )
  })
})
