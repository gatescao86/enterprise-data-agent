// Citations in the agent's markdown (the format: src/data_agent/citations.py):
// [n] markers in the text, then a "**Sources**" (or "## Sources") heading and a
// numbered list. Entries may link a tool step: [query](#Q3).

type Node = { type: string; value?: string; children?: Node[]; data?: Record<string, unknown> }

const HEADING = /^[ \t]*(?:\*\*Sources:?\*\*|#{1,6}[ \t]+Sources):?[ \t]*$/gim
const ENTRY = /^[ \t]*(\d+)\.[ \t]+(.+)$/gm
const MARKER = /\[(\d+)\](?!\()/g
export const REF_HREF = /^#(Q\d+)$/

export type Source = { text: string; ref?: string }

// n -> the Sources entry: its plain text (for the tooltip) and the step it links.
export function parseSources(markdown: string): Map<number, Source> {
  const headings = [...markdown.matchAll(HEADING)]
  const sources = new Map<number, Source>()
  if (!headings.length) return sources
  const last = headings[headings.length - 1]
  const list = markdown.slice(last.index + last[0].length)
  for (const [, n, entry] of list.matchAll(ENTRY)) {
    const ref = entry.match(/\]\(#(Q\d+)\)/)?.[1]
    const text = entry
      .replace(/\[[^\]]*\]\(#Q\d+\)/g, '')
      .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/[`*]/g, '')
      .trim()
    sources.set(Number(n), { text, ref })
  }
  return sources
}

// The paragraph or heading that starts the Sources list.
function isSourcesHeading(node: Node): boolean {
  const text = (n: Node): string => n.value ?? (n.children ?? []).map(text).join('')
  if (node.type === 'heading') return /^sources:?$/i.test(text(node).trim())
  if (node.type !== 'paragraph' || node.children?.length !== 1) return false
  const only = node.children[0]
  return only.type === 'strong' && /^sources:?$/i.test(text(only).trim())
}

// A remark plugin: [n] with a Sources entry becomes a <sup data-cite="n">, in the
// text before the Sources heading; the heading and its list get class "sources",
// and entry n gets the id `${prefix}-n`.
export function remarkCitations(sources: Map<number, Source>, prefix: string) {
  return () => (tree: Node) => {
    const children = tree.children ?? []
    const start = children.findLastIndex(isSourcesHeading)
    children.forEach((node, i) => {
      if (start >= 0 && i >= start) {
        if (i === start || i === start + 1) node.data = { ...node.data, hProperties: { className: 'sources' } }
        if (i === start + 1 && node.type === 'list') {
          const first = Number((node as Node & { start?: number }).start ?? 1)
          node.children?.forEach((item, k) => {
            item.data = { ...item.data, hProperties: { id: `${prefix}-${first + k}` } }
          })
        }
        return
      }
      cite(node, sources)
    })
  }
}

function cite(node: Node, sources: Map<number, Source>) {
  if (!node.children || node.type === 'link' || node.type === 'linkReference') return
  // Adjacent text nodes are merged first: "[", "1", "]" may arrive split.
  const merged: Node[] = []
  for (const child of node.children) {
    const previous = merged[merged.length - 1]
    if (child.type === 'text' && previous?.type === 'text') previous.value = (previous.value ?? '') + child.value
    else merged.push(child.type === 'text' ? { ...child } : child)
  }
  node.children = merged.flatMap((child) => {
    if (child.type !== 'text') {
      cite(child, sources)
      return [child]
    }
    const value = child.value ?? ''
    const parts: Node[] = []
    let last = 0
    for (const match of value.matchAll(MARKER)) {
      const n = Number(match[1])
      if (!sources.has(n)) continue
      if (match.index > last) parts.push({ type: 'text', value: value.slice(last, match.index).replace(/ $/, '') })
      parts.push({
        type: 'citation',
        data: { hName: 'sup', hProperties: { dataCite: String(n) } },
        children: [{ type: 'text', value: String(n) }],
      })
      last = match.index + match[0].length
    }
    if (!parts.length) return [child]
    if (last < value.length) parts.push({ type: 'text', value: value.slice(last) })
    return parts
  })
}

// Scroll to an element (a Sources entry, a tool step) and flash it.
export function flash(element: HTMLElement) {
  element.scrollIntoView({ behavior: 'smooth', block: 'center' })
  element.classList.add('cite-flash')
  setTimeout(() => element.classList.remove('cite-flash'), 1600)
}

// Open the tool step a citation links (its <details> and the ones around it),
// scroll to it and flash it.
export function openStep(ref: string) {
  const step = document.getElementById(`ref-${ref}`)
  if (!step) return
  for (let el: HTMLElement | null = step; el; el = el.parentElement) {
    if (el instanceof HTMLDetailsElement) el.open = true
  }
  flash(step)
}
