import { useEffect, useMemo, useRef, useState } from 'react'
import { DataGrid, type Column, type RenderEditCellContentProps } from 'react-data-grid'
import 'react-data-grid/lib/styles.css'
import {
  AgentBusy,
  DocumentChanged,
  docName,
  getSheet,
  resolveProposal,
  saveSheet,
  type DocRef,
  type SheetData,
  type SheetProposal,
} from './api'
import type { Flush } from './DocumentPane'
import { CheckIcon, ChevronIcon, CrossIcon, DownloadIcon, MaximizeIcon, MinimizeIcon } from './Icons'
import { applyOp, cellName, columnLetters, parseClipboard, type Sheet, type SheetOp } from './sheetOps'

// A CSV or Excel file open beside the chat, as a grid: click a cell and type,
// paste a block copied from a spreadsheet, insert and delete rows and
// columns. Every edit becomes an operation (sheetOps.ts) that is applied here
// at once and saved shortly after; the server changes only those cells, so
// an Excel file keeps its formulas, formatting and other sheets.
//
// When the agent has proposed changes, the grid shows the file as it would
// be, with the changed cells marked, and a list of the changes to accept or
// reject one by one.

type GridRow = { r: number; cells: string[] } // r: the row's index, from 0
type Status = 'saved' | 'saving' | 'unsaved' | 'failed' | 'changed'

const SAVE_DELAY_MS = 800

function toSheets(data: SheetData['sheets']): Sheet[] {
  return data.map((s) => ({
    name: s.name,
    rows: s.rows,
    formulas: new Map(s.formulas.map(([r, c, f]) => [`${r - 1},${c - 1}`, f])),
  }))
}

export default function SheetPane({
  doc,
  download,
  conversationId,
  locked,
  proposal,
  refresh,
  flushRef,
  onResolved,
  onClose,
  maximized,
  onToggleMaximize,
  backLabel,
}: {
  doc: DocRef
  download: string | null
  conversationId: string
  locked: boolean // the agent is answering: no editing meanwhile
  proposal: SheetProposal | null
  refresh: number // bumped after each agent turn: reload if the file changed
  flushRef: React.RefObject<Flush | null>
  onResolved: () => void
  onClose: () => void
  maximized: boolean
  onToggleMaximize: () => void
  backLabel?: string // set in a project: onClose goes back to this list instead of closing
}) {
  const [generation, setGeneration] = useState(0)
  const key = `${JSON.stringify(doc)}:${generation}`
  const [result, setResult] = useState<{ key: string; data?: SheetData; error?: string } | null>(null)
  const [sheets, setSheets] = useState<Sheet[]>([])
  const [current, setCurrent] = useState(0) // which sheet is showing
  const [status, setStatus] = useState<Status>('saved')
  const base = useRef<string | null>(null) // the version our edits are made on
  const pending = useRef<SheetOp[]>([]) // edits not yet saved
  const timer = useRef<number | null>(null)
  const saving = useRef<Promise<void>>(Promise.resolve())
  const stale = useRef(false)

  const loaded = result?.key === key ? (result.data ?? null) : null
  const error = result?.key === key ? (result.error ?? null) : null

  useEffect(() => {
    let live = true
    getSheet(doc).then(
      (data) => {
        if (!live) return
        base.current = data.version
        pending.current = []
        stale.current = false
        setStatus('saved')
        setSheets(toSheets(data.sheets))
        setCurrent(0)
        setResult({ key, data })
      },
      (e: Error) => live && setResult({ key, error: e.message }),
    )
    return () => {
      live = false
    }
  }, [doc, key])

  // After an agent turn the file may have changed: reload unless edits are waiting.
  useEffect(() => {
    if (refresh === 0) return
    getSheet(doc).then(
      (data) => {
        if (data.version !== base.current && pending.current.length === 0) setGeneration((g) => g + 1)
      },
      () => {},
    )
  }, [refresh, doc])

  // One save at a time, each built on the version the previous one returned.
  function save(): Promise<void> {
    if (timer.current !== null) {
      clearTimeout(timer.current)
      timer.current = null
    }
    saving.current = saving.current.then(async () => {
      if (pending.current.length === 0 || stale.current || base.current === null) return
      const batch = pending.current
      pending.current = []
      setStatus('saving')
      try {
        base.current = await saveSheet(doc, batch, base.current)
        setStatus(pending.current.length ? 'unsaved' : 'saved')
      } catch (e) {
        if (e instanceof DocumentChanged) {
          stale.current = true
          setStatus('changed')
          return
        }
        pending.current = [...batch, ...pending.current] // keep them: try again
        setStatus(e instanceof AgentBusy ? 'unsaved' : 'failed')
      }
    })
    return saving.current
  }

  const saveRef = useRef(save)
  useEffect(() => {
    saveRef.current = save
  })
  useEffect(() => {
    const flush = () => saveRef.current()
    flushRef.current = flush
    return () => {
      if (flushRef.current === flush) flushRef.current = null
      void saveRef.current() // closing or switching files: keep the last edits
    }
  }, [flushRef])

  function edit(ops: SheetOp[]) {
    if (ops.length === 0 || stale.current) return
    setSheets((list) =>
      list.map((s) => ops.reduce((sheet, op) => (op.sheet === s.name ? applyOp(sheet, op) : sheet), s)),
    )
    pending.current.push(...ops)
    setStatus('unsaved')
    if (timer.current !== null) clearTimeout(timer.current)
    timer.current = window.setTimeout(() => void save(), SAVE_DELAY_MS)
  }

  const reviewing = proposal !== null
  const canEdit = !!loaded?.editable && !locked && !reviewing && status !== 'changed'

  return (
    <aside className="flex h-full min-w-0 flex-col border-l border-gray-200 bg-white" aria-label="Document">
      <header className="flex items-center gap-2 border-b border-gray-200 px-4 py-2.5">
        {backLabel && (
          <button
            onClick={onClose}
            title={`Back to ${backLabel}`}
            className="-ml-2 flex shrink-0 items-center gap-0.5 rounded-lg py-1 pr-2 pl-1 text-sm text-gray-500 hover:bg-gray-100 hover:text-gray-800"
          >
            <ChevronIcon className="size-4 rotate-180" />
            {backLabel}
          </button>
        )}
        <h2 className="min-w-0 flex-1 truncate text-sm font-medium" title={docName(doc)}>
          {docName(doc)}
        </h2>
        {!reviewing && loaded?.editable && <SaveStatus status={status} />}
        {download && (
          <a
            href={download}
            download
            aria-label="Download"
            title="Download"
            className="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100"
          >
            <DownloadIcon className="size-4" />
          </a>
        )}
        <button
          onClick={onToggleMaximize}
          aria-label={maximized ? 'Restore document size' : 'Maximize document'}
          aria-pressed={maximized}
          title={maximized ? 'Show the conversation' : 'Maximize'}
          className="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100"
        >
          {maximized ? <MinimizeIcon className="size-4" /> : <MaximizeIcon className="size-4" />}
        </button>
        {!backLabel && (
          <button
            onClick={onClose}
            aria-label="Close document"
            title="Close"
            className="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100"
          >
            <CrossIcon className="size-4" />
          </button>
        )}
      </header>
      {status === 'changed' && (
        <div className="flex items-center gap-3 border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-800">
          <span className="flex-1">This file changed since you opened it. Your latest edits weren't saved.</span>
          <button
            onClick={() => setGeneration((g) => g + 1)}
            className="rounded-full border border-amber-300 px-3 py-0.5 hover:bg-amber-100"
          >
            Reload
          </button>
        </div>
      )}
      {loaded && !loaded.editable && (
        <p className="border-b border-gray-200 bg-gray-50 px-4 py-2 text-sm text-gray-600">
          Read only. {loaded.reason}
        </p>
      )}
      {error ? (
        <p className="m-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>
      ) : !loaded ? (
        <div className="m-6 h-40 animate-pulse rounded-xl bg-gray-50" />
      ) : reviewing ? (
        <Review
          key={proposal.id}
          proposal={proposal}
          conversationId={conversationId}
          onDone={() => {
            onResolved()
            setGeneration((g) => g + 1)
          }}
        />
      ) : (
        <Grid
          sheets={sheets}
          current={Math.min(current, sheets.length - 1)}
          onSheet={setCurrent}
          editable={canEdit}
          onEdit={edit}
        />
      )}
    </aside>
  )
}

function SaveStatus({ status }: { status: Status }) {
  const text = {
    saved: 'Saved',
    saving: 'Saving…',
    unsaved: 'Editing…',
    failed: "Couldn't save",
    changed: 'Not saved',
  }[status]
  const color = status === 'failed' || status === 'changed' ? 'text-red-600' : 'text-gray-400'
  return (
    <span className={`text-xs ${color}`} aria-live="polite">
      {text}
    </span>
  )
}

// ---- The grid ------------------------------------------------------------------------

// The cell editor: starts from the formula, if the cell has one.
function CellEditor({
  row,
  column,
  onRowChange,
  onClose,
  formula,
}: RenderEditCellContentProps<GridRow> & { formula: string | undefined }) {
  const c = Number(column.key)
  const [value, setValue] = useState(formula ?? row.cells[c] ?? '')
  return (
    <input
      aria-label={`${cellName(row.r, c)}`}
      className="h-full w-full px-2 text-sm outline-none"
      ref={(input) => {
        input?.focus()
      }}
      value={value}
      onChange={(e) => {
        setValue(e.target.value)
        const cells = [...row.cells]
        while (cells.length <= c) cells.push('')
        cells[c] = e.target.value
        onRowChange({ ...row, cells })
      }}
      onBlur={() => onClose(true, false)}
    />
  )
}

function Grid({
  sheets,
  current,
  onSheet,
  editable,
  onEdit,
  marks,
}: {
  sheets: Sheet[]
  current: number
  onSheet: (index: number) => void
  editable: boolean
  onEdit?: (ops: SheetOp[]) => void
  marks?: { cells: Set<string>; rows: Set<string> } // "sheet|row|col" and "sheet|row", from 1
}) {
  const sheet = sheets[current]
  const [active, setActive] = useState<{ r: number; c: number | null } | null>(null)

  // One spare row and column to type into: setting a cell there extends the sheet.
  const width = Math.max(...sheet.rows.map((row) => row.length), 0) + 1
  const rows: GridRow[] = useMemo(
    () => Array.from({ length: sheet.rows.length + 1 }, (_, r) => ({ r, cells: sheet.rows[r] ?? [] })),
    [sheet.rows],
  )

  const columns = useMemo<Column<GridRow>[]>(() => {
    const numbers: Column<GridRow> = {
      key: '#',
      name: '',
      frozen: true,
      width: 52,
      resizable: false,
      cellClass: 'sheet-rownum',
      renderCell: ({ row }) => row.r + 1,
    }
    return [
      numbers,
      ...Array.from({ length: width }, (_, c): Column<GridRow> => ({
        key: String(c),
        name: columnLetters(c),
        width: 120,
        resizable: true,
        editable,
        cellClass: (row) => {
          const formula = sheet.formulas.has(`${row.r},${c}`) ? 'sheet-formula' : ''
          const changed = marks?.cells.has(`${sheet.name}|${row.r + 1}|${c + 1}`) ? 'sheet-changed' : ''
          return `${formula} ${changed}`.trim() || undefined
        },
        renderCell: ({ row }) => row.cells[c] ?? '',
        renderEditCell: (props) => <CellEditor {...props} formula={sheet.formulas.get(`${props.row.r},${c}`)} />,
      })),
    ]
  }, [width, editable, sheet, marks])

  function set(r: number, c: number, value: string): SheetOp {
    return { op: 'set', sheet: sheet.name, cell: cellName(r, c), value }
  }

  const structural: [string, () => SheetOp | null][] = [
    ['Row above', () => active && { op: 'insert_rows', sheet: sheet.name, row: active.r + 1, count: 1 }],
    ['Row below', () => active && { op: 'insert_rows', sheet: sheet.name, row: active.r + 2, count: 1 }],
    [
      'Delete row',
      () =>
        active && active.r < sheet.rows.length
          ? { op: 'delete_rows', sheet: sheet.name, row: active.r + 1, count: 1 }
          : null,
    ],
    [
      'Column left',
      () =>
        active?.c != null ? { op: 'insert_cols', sheet: sheet.name, col: columnLetters(active.c), count: 1 } : null,
    ],
    [
      'Column right',
      () =>
        active?.c != null ? { op: 'insert_cols', sheet: sheet.name, col: columnLetters(active.c + 1), count: 1 } : null,
    ],
    [
      'Delete column',
      () =>
        active?.c != null ? { op: 'delete_cols', sheet: sheet.name, col: columnLetters(active.c), count: 1 } : null,
    ],
  ]

  return (
    <>
      {onEdit && (
        <div
          role="toolbar"
          aria-label="Rows and columns"
          className="flex shrink-0 flex-wrap items-center gap-0.5 border-b border-gray-100 px-3 py-1.5"
        >
          {structural.map(([label, make], i) => (
            <button
              key={label}
              type="button"
              disabled={!editable || !make()}
              onClick={() => {
                const op = make()
                if (op) onEdit([op])
              }}
              className={`h-7 rounded-md px-2 text-xs font-medium text-gray-600 hover:bg-gray-100 disabled:opacity-40 ${
                i === 3 ? 'ml-2' : ''
              }`}
            >
              {label}
            </button>
          ))}
          <span className="ml-auto text-xs text-gray-400">
            {active && active.c !== null ? cellName(active.r, active.c) : ''}
          </span>
        </div>
      )}
      {/* As tall as its rows (header, rows, a horizontal scrollbar), and no
          taller than the pane: the sheet tabs then sit right under it. */}
      <div className="min-h-0" style={{ height: (rows.length + 1) * 30 + 18 }}>
        <DataGrid
          key={sheet.name}
          // Inline: the grid's own stylesheet sets a 350px height that a class can't override.
          style={{ blockSize: '100%' }}
          className="rdg-light sheet-grid"
          aria-label={sheet.name}
          columns={columns}
          rows={rows}
          rowHeight={30}
          headerRowHeight={30}
          getRowKey={(row) => row.r}
          rowClass={(row) => (marks?.rows.has(`${sheet.name}|${row.r + 1}`) ? 'sheet-inserted' : undefined)}
          onActivePositionChange={({ rowIdx, column }) =>
            setActive(rowIdx < 0 ? null : { r: rowIdx, c: column && column.key !== '#' ? Number(column.key) : null })
          }
          onRowsChange={(changed, { indexes, column }) => {
            const c = Number(column.key)
            const ops = indexes
              .map((i) => changed[i])
              .filter(
                (row) => (row.cells[c] ?? '') !== (sheet.formulas.get(`${row.r},${c}`) ?? sheet.rows[row.r]?.[c] ?? ''),
              )
              .map((row) => set(row.r, c, row.cells[c] ?? ''))
            onEdit?.(ops)
          }}
          onCellCopy={({ row, column }, event) => {
            const c = Number(column.key)
            if (Number.isNaN(c)) return
            event.clipboardData.setData('text/plain', sheet.formulas.get(`${row.r},${c}`) ?? row.cells[c] ?? '')
            event.preventDefault()
          }}
          onCellPaste={({ row, column }, event) => {
            const c = Number(column.key)
            const block = parseClipboard(event.clipboardData.getData('text/plain'))
            event.preventDefault()
            // A block copied from a spreadsheet fills cells down and to the right.
            const ops = block.flatMap((cells, i) => cells.map((value, j) => set(row.r + i, c + j, value)))
            onEdit?.(ops)
            return row // already applied above
          }}
        />
      </div>
      {sheets.length > 1 && (
        <div
          role="tablist"
          aria-label="Sheets"
          className="flex shrink-0 gap-0.5 overflow-x-auto border-t border-gray-200 px-2 py-1"
        >
          {sheets.map((s, i) => (
            <button
              key={s.name}
              role="tab"
              aria-selected={i === current}
              onClick={() => onSheet(i)}
              className={`shrink-0 rounded-md px-3 py-1 text-xs ${
                i === current ? 'bg-gray-900 text-white' : 'text-gray-600 hover:bg-gray-100'
              }`}
            >
              {s.name}
            </button>
          ))}
        </div>
      )}
    </>
  )
}

// ---- Reviewing the agent's changes ------------------------------------------------------

function Review({
  proposal,
  conversationId,
  onDone,
}: {
  proposal: SheetProposal
  conversationId: string
  onDone: () => void
}) {
  const count = proposal.changes.length
  const [decisions, setDecisions] = useState<(boolean | undefined)[]>(() => Array(count).fill(undefined))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [current, setCurrent] = useState(0)
  const preview = useMemo(() => toSheets(proposal.preview), [proposal.preview])
  const marks = useMemo(
    () => ({
      cells: new Set(proposal.cells.map(([s, r, c]) => `${s}|${r}|${c}`)),
      rows: new Set(proposal.inserted.map(([s, r]) => `${s}|${r}`)),
    }),
    [proposal.cells, proposal.inserted],
  )

  async function finish(final: boolean[]) {
    setBusy(true)
    setError(null)
    try {
      const accepted = final.flatMap((take, i) => (take ? [i] : []))
      await resolveProposal(conversationId, proposal.id, { accepted })
      onDone()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      setBusy(false)
    }
  }

  function decide(index: number, accept: boolean) {
    const next = decisions.map((d, i) => (i === index ? accept : d))
    setDecisions(next)
    if (next.every((d) => d !== undefined)) void finish(next as boolean[])
  }

  const decided = decisions.filter((d) => d !== undefined).length
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 border-b border-gray-200 bg-blue-50/60 px-4 py-2 text-sm">
        <span className="flex-1 text-gray-700">
          {proposal.outdated
            ? 'The file changed after these edits were proposed.'
            : `The agent proposed ${count} change${count === 1 ? '' : 's'}${decided ? ` · ${decided} reviewed` : ''}`}
        </span>
        {!proposal.outdated && (
          <button
            disabled={busy}
            onClick={() => finish(Array(count).fill(true))}
            className="rounded-full bg-gray-900 px-3 py-1 text-xs text-white hover:bg-gray-700 disabled:opacity-50"
          >
            Accept all
          </button>
        )}
        <button
          disabled={busy}
          onClick={() => finish(Array(count).fill(false))}
          className="rounded-full border border-gray-300 bg-white px-3 py-1 text-xs hover:bg-gray-50 disabled:opacity-50"
        >
          {proposal.outdated ? 'Dismiss' : 'Reject all'}
        </button>
      </div>
      {error && <p className="border-b border-red-200 bg-red-50 px-4 py-2 text-sm text-red-700">{error}</p>}
      <ol
        className="max-h-56 shrink-0 divide-y divide-gray-100 overflow-y-auto border-b border-gray-200"
        aria-label="Changes"
      >
        {proposal.changes.map((change, i) => (
          <li key={i} className="flex items-center gap-2 px-4 py-1.5 text-sm">
            <span className={`min-w-0 flex-1 truncate ${decisions[i] === false ? 'text-gray-400 line-through' : ''}`}>
              {change}
            </span>
            {decisions[i] === undefined ? (
              <>
                <button
                  disabled={busy || proposal.outdated}
                  onClick={() => decide(i, false)}
                  className="flex items-center gap-1 rounded-full border border-gray-300 px-2.5 py-0.5 text-xs hover:bg-gray-50 disabled:opacity-50"
                >
                  <CrossIcon className="size-3" /> Reject
                </button>
                <button
                  disabled={busy || proposal.outdated}
                  onClick={() => decide(i, true)}
                  className="flex items-center gap-1 rounded-full bg-gray-900 px-2.5 py-0.5 text-xs text-white hover:bg-gray-700 disabled:opacity-50"
                >
                  <CheckIcon className="size-3" /> Accept
                </button>
              </>
            ) : (
              <button
                disabled={busy}
                onClick={() => setDecisions(decisions.map((d, j) => (j === i ? undefined : d)))}
                className="text-xs text-gray-500 hover:underline"
              >
                {decisions[i] ? 'Accepted' : 'Rejected'} · Undo
              </button>
            )}
          </li>
        ))}
      </ol>
      <p className="px-4 pt-2 text-xs text-gray-500">Preview (changes in green)</p>
      <Grid
        sheets={preview}
        current={Math.min(current, preview.length - 1)}
        onSheet={setCurrent}
        editable={false}
        marks={marks}
      />
    </>
  )
}
