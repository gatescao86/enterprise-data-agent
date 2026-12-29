import { diffArrays } from 'diff'

// Markdown split into blocks, each with its trailing blank lines: joining them
// reproduces the text exactly.
export function blocks(text: string): string[] {
  const result: string[] = []
  const gaps = /\n{2,}/g
  let start = 0
  for (let gap = gaps.exec(text); gap; gap = gaps.exec(text)) {
    const end = gap.index + gap[0].length
    if (end > start) result.push(text.slice(start, end))
    start = end
  }
  if (start < text.length) result.push(text.slice(start))
  return result
}

export type Part = { kind: 'same'; blocks: string[] } | { kind: 'change'; removed: string[]; added: string[] }

// The proposal as unchanged runs and changes (blocks removed and inserted at one place).
export function changes(before: string, after: string): Part[] {
  const parts: Part[] = []
  for (const part of diffArrays(blocks(before), blocks(after))) {
    const last = parts[parts.length - 1]
    if (!part.added && !part.removed) {
      parts.push({ kind: 'same', blocks: part.value })
    } else if (last?.kind === 'change') {
      if (part.added) last.added.push(...part.value)
      else last.removed.push(...part.value)
    } else {
      parts.push({
        kind: 'change',
        removed: part.removed ? [...part.value] : [],
        added: part.added ? [...part.value] : [],
      })
    }
  }
  return parts
}

// The text with each change taken (true) or left out (false).
export function merge(parts: Part[], decisions: boolean[]): string {
  let change = 0
  return parts
    .map((part) => {
      if (part.kind === 'same') return part.blocks.join('')
      return (decisions[change++] ? part.added : part.removed).join('')
    })
    .join('')
}
