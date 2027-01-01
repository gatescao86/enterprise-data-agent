import { Extension } from '@tiptap/react'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet, type EditorView } from '@tiptap/pm/view'

// Citations in the document editor: [n] markers with a Sources entry show as
// superscripts with the entry as a tooltip (CSS, .cite-mark in index.css), and
// a click goes to the entry. Decorations only: the document, and the markdown
// saved from it, keep the plain [n].

const MARKER = /\[(\d+)\](?!\()/g
const SOURCES = /^sources:?$/i

// entries: n -> the entry's position; flashing: the entry highlighted after a click.
type State = { decorations: DecorationSet; entries: Map<number, number>; flashing: number | null }

const key = new PluginKey<State>('citeMarks')

function build(doc: PmNode, flashing: number | null = null): State {
  // The last "Sources" heading (or bold-only paragraph) at the top level.
  let start = -1
  let heading = -1
  doc.forEach((node, offset, index) => {
    if ((node.type.name === 'heading' || node.type.name === 'paragraph') && SOURCES.test(node.textContent.trim())) {
      start = offset
      heading = index
    }
  })
  const entries = new Map<number, number>()
  const texts = new Map<number, string>()
  if (heading >= 0 && heading + 1 < doc.childCount && doc.child(heading + 1).type.name === 'orderedList') {
    const list = doc.child(heading + 1)
    const first = Number(list.attrs.start ?? 1)
    const listPos = start + doc.child(heading).nodeSize
    list.forEach((item, offset, k) => {
      entries.set(first + k, listPos + 1 + offset)
      texts.set(first + k, item.textContent.trim())
    })
  }
  const decorations: Decoration[] = []
  if (texts.size) {
    doc.nodesBetween(0, start, (node, pos) => {
      if (!node.isText || node.marks.some((m) => m.type.name === 'code' || m.type.name === 'link')) return
      for (const match of (node.text ?? '').matchAll(MARKER)) {
        const n = Number(match[1])
        const source = texts.get(n)
        if (!source) continue
        const from = pos + match.index
        const to = from + match[0].length
        decorations.push(
          Decoration.inline(from, from + 1, { class: 'cite-hide' }),
          Decoration.inline(from + 1, to - 1, { class: 'cite-mark', 'data-cite': String(n), 'data-source': source }),
          Decoration.inline(to - 1, to, { class: 'cite-hide' }),
        )
      }
    })
  }
  const flashPos = flashing === null ? undefined : entries.get(flashing)
  const flashNode = flashPos === undefined ? null : doc.nodeAt(flashPos)
  if (flashPos !== undefined && flashNode) {
    decorations.push(Decoration.node(flashPos, flashPos + flashNode.nodeSize, { class: 'cite-flash' }))
  }
  return { decorations: DecorationSet.create(doc, decorations), entries, flashing }
}

function goToEntry(view: EditorView, target: HTMLElement): boolean {
  const mark = target.closest('.cite-mark')
  if (!(mark instanceof HTMLElement)) return false
  // The highlight is a decoration: ProseMirror undoes class changes on its own nodes.
  const n = Number(mark.dataset.cite)
  const pos = key.getState(view.state)?.entries.get(n)
  const entry = pos === undefined ? null : view.nodeDOM(pos)
  if (!(entry instanceof HTMLElement)) return true
  entry.scrollIntoView({ behavior: 'smooth', block: 'center' })
  view.dispatch(view.state.tr.setMeta(key, n))
  setTimeout(() => {
    if (!view.isDestroyed && key.getState(view.state)?.flashing === n) view.dispatch(view.state.tr.setMeta(key, null))
  }, 1600)
  return true
}

export const CiteMarks = Extension.create({
  name: 'citeMarks',
  addProseMirrorPlugins() {
    return [
      new Plugin<State>({
        key,
        state: {
          init: (_, state) => build(state.doc),
          apply: (tr, value) => {
            const flashing: number | null | undefined = tr.getMeta(key)
            if (flashing !== undefined) return build(tr.doc, flashing)
            return tr.docChanged ? build(tr.doc, value.flashing) : value
          },
        },
        props: {
          decorations: (state) => key.getState(state)?.decorations,
          handleDOMEvents: {
            click: (view, event) => event.target instanceof HTMLElement && goToEntry(view, event.target),
          },
        },
      }),
    ]
  },
})
