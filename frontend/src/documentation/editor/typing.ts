import { Extension } from '@tiptap/core'
import { Plugin } from '@tiptap/pm/state'

/** The hints the templates leave in a new page (`doc_template.py`, `doc_live.py`). */
const HINT = /^(…|One line: what this device is for\. Replace this quote\.|How it is set up, where the config lives, .* from scratch\.|Anything worth remembering about this device\.)$/

/** The parts of typing that need to know about more than one kind of node. */
export const Typing = Extension.create({
  name: 'typing',
  // Ahead of the lists, which would otherwise take Tab inside a table.
  priority: 1000,

  addKeyboardShortcuts() {
    return {
      Tab: ({ editor }) =>
        editor.isActive('table') &&
        (editor.commands.goToNextCell() || editor.chain().addRowAfter().goToNextCell().run()),
      'Shift-Tab': ({ editor }) => editor.isActive('table') && editor.commands.goToPreviousCell(),
    }
  },

  addProseMirrorPlugins() {
    return [
      new Plugin({
        props: {
          // Typing on a hint replaces it, as in a form, rather than adding to it.
          handleTextInput: (view, from, to, text) => {
            const at = view.state.doc.resolve(from)
            if (from !== to || !at.parent.isTextblock) return false
            let hint: { start: number; end: number } | null = null
            at.parent.forEach((node, offset) => {
              const start = at.start() + offset
              const end = start + node.nodeSize
              if (node.isText && node.marks.some((mark) => mark.type.name === 'italic') && HINT.test(node.text ?? '') && from >= start && from <= end) {
                hint = { start, end }
              }
            })
            if (!hint) return false
            const { start, end } = hint
            view.dispatch(view.state.tr.replaceWith(start, end, view.state.schema.text(text)).setStoredMarks([]).scrollIntoView())
            return true
          },
        },
      }),
    ]
  },
})
