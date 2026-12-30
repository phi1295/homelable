import { useState } from 'react'

import { Input } from '@/components/ui/input'
import { parseFrontmatter, tagsOf, withField, withTags } from '../frontmatter'

/** The page's settings, which used to be typed as a code block at the top of it. */

const REVIEW = [
  ['', 'Never'], ['1m', 'Every month'], ['3m', 'Every 3 months'], ['6m', 'Every 6 months'], ['1y', 'Every year'],
]
const IMPORTANCE = [['', 'Not set'], ['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['critical', 'Critical']]

function Choice({ label, value, options, onChange }: {
  label: string
  value: string
  options: string[][]
  onChange: (value: string) => void
}) {
  // A value typed by hand before this form existed still shows as what it is.
  const all = options.some(([id]) => id === value) ? options : [...options, [value, value]]
  return (
    <label className="flex flex-col gap-1 text-[11px] text-muted-foreground">
      {label}
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="h-8 rounded-md border border-border bg-background px-2 text-xs text-foreground"
      >
        {all.map(([id, text]) => <option key={id} value={id}>{text}</option>)}
      </select>
    </label>
  )
}

function Field({ label, value, placeholder, onCommit }: {
  label: string
  value: string
  placeholder?: string
  onCommit: (value: string) => void
}) {
  const [typed, setTyped] = useState<string | null>(null)
  return (
    <label className="flex min-w-32 flex-1 flex-col gap-1 text-[11px] text-muted-foreground">
      {label}
      <Input
        value={typed ?? value}
        placeholder={placeholder}
        onChange={(event) => { setTyped(event.target.value); onCommit(event.target.value) }}
        onBlur={() => setTyped(null)}
        className="h-8 text-xs text-foreground"
      />
    </label>
  )
}

export function PageDetails({ body, title, titleFixed, onChange }: {
  body: string
  title: string
  /** The page is named after its device, so there is no title to edit here. */
  titleFixed: boolean
  onChange: (body: string) => void
}) {
  const { data } = parseFrontmatter(body)
  const text = (key: string) => (data[key] == null ? '' : String(data[key]))
  return (
    <div className="flex flex-wrap gap-3 border-b border-border px-6 py-3">
      {!titleFixed && (
        <Field
          label="Title"
          value={text('title') || title}
          // Emptied while retyping: the page keeps its name until there is a new one.
          onCommit={(value) => value.trim() && onChange(withField(body, 'title', value.trim()))}
        />
      )}
      <Field
        label="Tags"
        value={tagsOf(data).join(', ')}
        placeholder="backup, network"
        onCommit={(value) => onChange(withTags(body, value.split(',').map((tag) => tag.trim()).filter(Boolean)))}
      />
      <Choice label="Importance" value={text('criticality')} options={IMPORTANCE} onChange={(v) => onChange(withField(body, 'criticality', v))} />
      <Choice label="Remind me to review" value={text('review_every')} options={REVIEW} onChange={(v) => onChange(withField(body, 'review_every', v))} />
    </div>
  )
}
