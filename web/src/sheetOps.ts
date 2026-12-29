// Spreadsheet operations, applied locally; the server applies the same ones (sheets.py).

export type SheetOp =
  | { op: 'set'; sheet: string; cell: string; value: string }
  | { op: 'insert_rows'; sheet: string; row: number; count: number }
  | { op: 'delete_rows'; sheet: string; row: number; count: number }
  | { op: 'insert_cols'; sheet: string; col: string; count: number }
  | { op: 'delete_cols'; sheet: string; col: string; count: number }

// Rows of cell texts (possibly ragged), and formulas by "row,col" (0-based).
export type Sheet = { name: string; rows: string[][]; formulas: Map<string, string> }

// 0 -> 'A', 25 -> 'Z', 26 -> 'AA'
export function columnLetters(index: number): string {
  let n = index + 1
  let letters = ''
  while (n > 0) {
    const rest = (n - 1) % 26
    letters = String.fromCharCode(65 + rest) + letters
    n = Math.floor((n - 1) / 26)
  }
  return letters
}

export function cellName(row: number, col: number): string {
  return `${columnLetters(col)}${row + 1}`
}

function columnIndex(letters: string): number {
  let n = 0
  for (const letter of letters.toUpperCase()) n = n * 26 + letter.charCodeAt(0) - 64
  return n - 1
}

// Shift formula positions with inserted or deleted rows and columns.
function shiftFormulas(formulas: Map<string, string>, axis: 0 | 1, at: number, delta: number): Map<string, string> {
  const moved = new Map<string, string>()
  for (const [key, formula] of formulas) {
    const position = key.split(',').map(Number)
    const p = position[axis]
    if (delta < 0 && p >= at && p < at - delta) continue // deleted
    if (p >= at) position[axis] = p + delta
    moved.set(position.join(','), formula)
  }
  return moved
}

// The sheet after one operation (a new object).
export function applyOp(sheet: Sheet, op: SheetOp): Sheet {
  const rows = sheet.rows.map((row) => [...row])
  let formulas = sheet.formulas
  if (op.op === 'set') {
    const match = /^([A-Z]+)(\d+)$/.exec(op.cell)!
    const r = Number(match[2]) - 1
    const c = columnIndex(match[1])
    while (rows.length <= r) rows.push([])
    while (rows[r].length <= c) rows[r].push('')
    rows[r][c] = op.value
    formulas = new Map(formulas)
    if (op.value.startsWith('=')) formulas.set(`${r},${c}`, op.value)
    else formulas.delete(`${r},${c}`)
  } else if (op.op === 'insert_rows') {
    rows.splice(op.row - 1, 0, ...Array.from({ length: op.count }, () => []))
    formulas = shiftFormulas(formulas, 0, op.row - 1, op.count)
  } else if (op.op === 'delete_rows') {
    rows.splice(op.row - 1, op.count)
    formulas = shiftFormulas(formulas, 0, op.row - 1, -op.count)
  } else {
    const at = columnIndex(op.col)
    for (const row of rows) {
      if (op.op === 'insert_cols' && row.length > at) row.splice(at, 0, ...Array(op.count).fill(''))
      if (op.op === 'delete_cols') row.splice(at, op.count)
    }
    formulas = shiftFormulas(formulas, 1, at, op.op === 'insert_cols' ? op.count : -op.count)
  }
  return { ...sheet, rows, formulas }
}

// Tab-separated clipboard text as rows of cells.
export function parseClipboard(text: string): string[][] {
  const lines = text.replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n')
  return lines.map((line) => line.split('\t'))
}
