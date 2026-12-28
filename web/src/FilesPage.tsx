import { type FormEvent, type ReactNode, Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react'
import {
  type AnyFile,
  type DocRef,
  type ProjectSummary,
  UPLOAD_TYPES,
  anyFileUrl,
  deleteAnyFile,
  docOf,
  isChart,
  isImage,
  listAllFiles,
  renameProjectFile,
  sameDoc,
  uploadName,
  uploadProjectFile,
} from './api'
import ConfirmDialog from './ConfirmDialog'
import { FileTile } from './FileChip'
import { ChevronIcon, DownloadIcon, FolderIcon, MessageIcon, PencilIcon, PlusIcon, SearchIcon, TrashIcon } from './Icons'

const ChartView = lazy(() => import('./ChartView')) // vega loads only when a chart is opened

// The Files page: every file the user uploaded (sources) and every file the
// agent made (artifacts), in folders: one per project of the current
// industry, and "Chats" for chats outside any project. A folder opens as a
// sortable grid. Documents and sheets open in the side pane (App's) to edit.

// The folder a file belongs in: its project (a project chat's files too), or 'chats'.
type FolderId = string // a project id, or CHATS
const CHATS = 'chats'

// A file's identity: where it lives, then its path there.
const keyOf = (f: AnyFile) => `${f.conversation_id ?? `project:${f.project_id}`}/${f.path}`

// A saved chart (x.vl.json) comes with its picture (x.png), in the same place:
// the picture is the chart's thumbnail, not a row of its own.
function pictureOf(file: AnyFile, byKey: Map<string, AnyFile>): AnyFile | undefined {
  if (!isChart(file.path)) return undefined
  return byKey.get(keyOf({ ...file, path: file.path.replace(/\.vl\.json$/i, '.png') }))
}

// "CSV", "XLSX", "MD"; a chart spec is a "Chart", not JSON.
function formatOf(name: string): string {
  if (isChart(name)) return 'Chart'
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot + 1).toUpperCase() : 'File'
}

type FileColumn = 'name' | 'folder' | 'format' | 'type' | 'created' | 'updated'
type FolderColumn = 'name' | 'count' | 'updated'
type Sort<C> = { column: C; descending: boolean }

// Grid templates, written out in full so Tailwind sees them. Narrow (the side
// pane open beside the page): the Created column hides.
const FILE_COLUMNS =
  'grid-cols-[minmax(0,1fr)_4.5rem_5rem_6rem_6.5rem] @3xl:grid-cols-[minmax(0,1fr)_4.5rem_5rem_6rem_6rem_6.5rem]'
const SEARCH_COLUMNS =
  'grid-cols-[minmax(0,1fr)_9rem_4.5rem_5rem_6rem_6.5rem] @3xl:grid-cols-[minmax(0,1fr)_9rem_4.5rem_5rem_6rem_6rem_6.5rem]'
const FOLDER_COLUMNS = 'grid-cols-[minmax(0,1fr)_6rem_8rem]'

type Upload = { key: number; name: string; error?: string }

export default function FilesPage({
  projects,
  industryId,
  openDoc,
  refresh,
  onOpenDocument,
  onDeleted,
  onOpenChat,
  onOpenProject,
}: {
  projects: ProjectSummary[] // the current industry's, and untagged ones
  industryId: string | null
  openDoc: DocRef | null // highlighted in the grid
  refresh: number // bumped when a file may have changed elsewhere
  onOpenDocument: (doc: DocRef) => void
  onDeleted: (file: AnyFile) => void // e.g. close it if it is open
  onOpenChat: (conversationId: string) => void
  onOpenProject: (projectId: string) => void
}) {
  const [files, setFiles] = useState<AnyFile[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [openFolder, setOpenFolder] = useState<FolderId | null>(null)
  const [folderSort, setFolderSort] = useState<Sort<FolderColumn>>({ column: 'updated', descending: true })
  const [fileSort, setFileSort] = useState<Sort<FileColumn>>({ column: 'updated', descending: true })
  const [uploads, setUploads] = useState<Upload[]>([])
  const [deleting, setDeleting] = useState<AnyFile | null>(null) // asking to confirm
  const nextKey = useRef(0)

  async function reload() {
    try {
      setFiles(await listAllFiles())
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  useEffect(() => {
    let live = true
    listAllFiles().then(
      (list) => live && setFiles(list),
      (e) => live && setError(e instanceof Error ? e.message : String(e)),
    )
    return () => {
      live = false
    }
  }, [refresh])

  const byKey = useMemo(() => new Map((files ?? []).map((f) => [keyOf(f), f])), [files])
  const projectNames = new Map(projects.map((p) => [p.id, p.name]))
  // This industry's files (and untagged ones), without chart pictures, each
  // with its folder. A file of a project from another industry has none.
  const scoped = useMemo(() => {
    const pictures = new Set((files ?? []).map((f) => pictureOf(f, byKey)).filter((p) => p !== undefined))
    return (files ?? []).flatMap((f) => {
      if (pictures.has(f) || (f.industry && f.industry !== industryId)) return []
      const folder = f.project_id ?? CHATS
      if (folder !== CHATS && !projects.some((p) => p.id === folder)) return []
      return [{ file: f, folder }]
    })
  }, [files, byKey, industryId, projects])

  // The open folder, unless it is gone (deleted, or another industry's now).
  const folder = openFolder === CHATS || projects.some((p) => p.id === openFolder) ? openFolder : null
  const folderName = (id: FolderId) => (id === CHATS ? 'Chats' : (projectNames.get(id) ?? 'Project'))

  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const matches = (f: AnyFile) => {
    const text = [f.name, f.description, f.project_name, f.conversation_title, formatOf(f.name)].join(' ').toLowerCase()
    return words.every((w) => text.includes(w))
  }
  const searching = words.length > 0
  // The rows: the open folder's files, or (searching at the top) every folder's.
  const rows = scoped.filter(({ file, folder: f }) => (folder === null ? searching : f === folder) && matches(file))

  function upload(projectId: string, list: FileList) {
    for (const file of Array.from(list)) {
      const key = nextKey.current++
      setUploads((u) => [...u, { key, name: uploadName(file.name) }])
      uploadProjectFile(projectId, file).then(
        async () => {
          await reload()
          setUploads((u) => u.filter((x) => x.key !== key))
        },
        (e: Error) => setUploads((u) => u.map((x) => (x.key === key ? { ...x, error: e.message } : x))),
      )
    }
  }

  // Runs from the confirmation dialog, which shows a failure itself.
  async function remove(file: AnyFile) {
    try {
      await deleteAnyFile(file)
      const picture = pictureOf(file, byKey)
      if (picture) await deleteAnyFile(picture).catch(() => {})
      onDeleted(file)
    } finally {
      await reload()
    }
  }

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-5xl px-6 pt-12 pb-12">
        <div className="flex items-end justify-between gap-4">
          <div className="min-w-0">
            {folder === null ? (
              <h1 className="text-3xl font-medium text-gray-900">Files</h1>
            ) : (
              <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-3xl font-medium">
                <button onClick={() => setOpenFolder(null)} className="shrink-0 text-gray-400 hover:text-gray-800">
                  Files
                </button>
                <ChevronIcon className="size-5 shrink-0 text-gray-300" />
                <span className="truncate text-gray-900">{folderName(folder)}</span>
              </nav>
            )}
            {folder !== null && folder !== CHATS && (
              <button onClick={() => onOpenProject(folder)} className="mt-2 text-sm text-gray-500 underline hover:text-gray-800">
                Open project
              </button>
            )}
          </div>
          {folder !== CHATS && (
            <UploadButton projects={projects} only={folder} onPick={upload} />
          )}
        </div>

        <label className="mt-8 flex items-center gap-2 rounded-full border border-gray-200 px-3.5 py-2 focus-within:border-gray-400">
          <SearchIcon className="size-4 shrink-0 text-gray-400" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={folder === null ? 'Search all files' : `Search in ${folderName(folder)}`}
            aria-label="Search files"
            className="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-gray-400"
          />
        </label>

        {error && <p className="mt-4 rounded-xl bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>}

        {uploads.length > 0 && (
          <ul className="mt-4 space-y-0.5">
            {uploads.map((u) => (
              <li key={u.key} className="flex items-center gap-3 rounded-xl px-2 py-2">
                <FileTile name={u.name} uploading={!u.error} />
                <div className="min-w-0 text-sm">
                  <p className="truncate font-medium">{u.name}</p>
                  <p className={`truncate text-xs ${u.error ? 'text-red-600' : 'text-gray-500'}`}>
                    {u.error ?? 'Uploading…'}
                  </p>
                </div>
                {u.error && (
                  <button
                    onClick={() => setUploads((list) => list.filter((x) => x.key !== u.key))}
                    className="ml-auto text-xs text-gray-500 hover:text-gray-800"
                  >
                    Dismiss
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}

        <div className="mt-6">
          {files === null && !error ? (
            <p className="px-2 text-sm text-gray-400">Loading…</p>
          ) : folder === null && !searching ? (
            <FolderGrid
              folders={folderRows(projects, scoped)}
              sort={folderSort}
              onSort={setFolderSort}
              onOpen={(id) => {
                setOpenFolder(id)
                setQuery('')
              }}
            />
          ) : (
            <FileGrid
              rows={rows}
              withFolder={folder === null}
              folderName={folderName}
              sort={fileSort}
              onSort={setFileSort}
              openDoc={openDoc}
              byKey={byKey}
              empty={searching ? 'No files match.' : 'No files yet.'}
              onOpenDocument={onOpenDocument}
              onRemove={setDeleting}
              onRenamed={reload}
              onOpenChat={onOpenChat}
            />
          )}
        </div>
      </div>
      {deleting && (
        <ConfirmDialog
          title={`Delete ${deleting.name}?`}
          message={`It will be removed from ${
            deleting.conversation_id ? `the chat “${deleting.conversation_title}”` : `the project “${deleting.project_name}”`
          }. This can't be undone.`}
          confirmLabel="Delete"
          workingLabel="Deleting…"
          danger
          onConfirm={() => remove(deleting)}
          onClose={() => setDeleting(null)}
        />
      )}
    </div>
  )
}

type FolderRow = { id: FolderId; name: string; count: number; updated: number | null }

// One row per project (empty ones too: something can be uploaded there), and
// "Chats" when chats outside projects have files.
function folderRows(projects: ProjectSummary[], scoped: { file: AnyFile; folder: FolderId }[]): FolderRow[] {
  const stats = new Map<FolderId, { count: number; updated: number }>()
  for (const { file, folder } of scoped) {
    const s = stats.get(folder) ?? { count: 0, updated: 0 }
    stats.set(folder, { count: s.count + 1, updated: Math.max(s.updated, file.modified) })
  }
  const rows = projects.map((p) => ({
    id: p.id,
    name: p.name,
    count: stats.get(p.id)?.count ?? 0,
    updated: stats.get(p.id)?.updated ?? null,
  }))
  const chats = stats.get(CHATS)
  if (chats) rows.push({ id: CHATS, name: 'Chats', count: chats.count, updated: chats.updated })
  return rows
}

// Compare by a column, then by name, so equal values keep a stable order.
function compare<T>(a: T, b: T, value: (row: T) => string | number | null, name: (row: T) => string, descending: boolean) {
  const [x, y] = [value(a), value(b)]
  let order = 0
  if (x === null || y === null) order = x === y ? 0 : x === null ? 1 : -1
  else if (typeof x === 'number' && typeof y === 'number') order = x - y
  else order = String(x).localeCompare(String(y), undefined, { sensitivity: 'base', numeric: true })
  if (x !== null && y !== null && descending) order = -order // empty values stay last either way
  return order || name(a).localeCompare(name(b), undefined, { sensitivity: 'base', numeric: true })
}

function FolderGrid({
  folders,
  sort,
  onSort,
  onOpen,
}: {
  folders: FolderRow[]
  sort: Sort<FolderColumn>
  onSort: (sort: Sort<FolderColumn>) => void
  onOpen: (id: FolderId) => void
}) {
  const value = (f: FolderRow) => (sort.column === 'name' ? f.name : sort.column === 'count' ? f.count : f.updated)
  const sorted = [...folders].sort((a, b) => compare(a, b, value, (f) => f.name, sort.descending))
  if (folders.length === 0) {
    return <p className="px-2 py-10 text-center text-sm text-gray-400">No projects yet.</p>
  }
  return (
    <div role="table" aria-label="Folders">
      <div role="row" className={`grid ${FOLDER_COLUMNS} border-b border-gray-200 px-2 pb-2`}>
        <SortHeader label="Name" column="name" sort={sort} onSort={onSort} />
        <SortHeader label="Files" column="count" sort={sort} onSort={onSort} />
        <SortHeader label="Updated" column="updated" sort={sort} onSort={onSort} />
      </div>
      {sorted.map((f) => (
        <button
          key={f.id}
          role="row"
          onClick={() => onOpen(f.id)}
          className={`grid w-full ${FOLDER_COLUMNS} items-center border-b border-gray-100 px-2 py-3 text-left text-sm hover:bg-gray-50`}
        >
          <span role="cell" className="flex min-w-0 items-center gap-3">
            {f.id === CHATS ? (
              <MessageIcon className="size-5 shrink-0 text-gray-500" />
            ) : (
              <FolderIcon className="size-5 shrink-0 text-gray-500" />
            )}
            <span className="truncate font-medium">{f.name}</span>
          </span>
          <span role="cell" className="text-gray-500">
            {f.count}
          </span>
          <span role="cell" className="text-gray-500">
            {f.updated ? <DateText seconds={f.updated} /> : '—'}
          </span>
        </button>
      ))}
    </div>
  )
}

function FileGrid({
  rows,
  withFolder,
  folderName,
  sort,
  onSort,
  openDoc,
  byKey,
  empty,
  onOpenDocument,
  onRemove,
  onRenamed,
  onOpenChat,
}: {
  rows: { file: AnyFile; folder: FolderId }[]
  withFolder: boolean // search results across folders: say which
  folderName: (id: FolderId) => string
  sort: Sort<FileColumn>
  onSort: (sort: Sort<FileColumn>) => void
  openDoc: DocRef | null
  byKey: Map<string, AnyFile>
  empty: string
  onOpenDocument: (doc: DocRef) => void
  onRemove: (file: AnyFile) => void
  onRenamed: () => Promise<void>
  onOpenChat: (conversationId: string) => void
}) {
  const value = ({ file, folder }: { file: AnyFile; folder: FolderId }) => {
    switch (sort.column) {
      case 'name':
        return file.name
      case 'folder':
        return folderName(folder)
      case 'format':
        return formatOf(file.name)
      case 'type':
        return file.origin === 'upload' ? 'Source' : 'Artifact'
      case 'created':
        return file.created
      case 'updated':
        return file.modified
    }
  }
  const sorted = [...rows].sort((a, b) => compare(a, b, value, (r) => r.file.name, sort.descending))
  const columns = withFolder ? SEARCH_COLUMNS : FILE_COLUMNS
  return (
    <div role="table" aria-label="Files" className="@container">
      <div role="row" className={`grid ${columns} gap-x-3 border-b border-gray-200 px-2 pb-2`}>
        <SortHeader label="Name" column="name" sort={sort} onSort={onSort} />
        {withFolder && <SortHeader label="Folder" column="folder" sort={sort} onSort={onSort} />}
        <SortHeader label="Format" column="format" sort={sort} onSort={onSort} />
        <SortHeader label="Type" column="type" sort={sort} onSort={onSort} />
        <SortHeader label="Created" column="created" sort={sort} onSort={onSort} className="hidden @3xl:flex" />
        <SortHeader label="Updated" column="updated" sort={sort} onSort={onSort} />
        <span role="columnheader" className="sr-only">
          Actions
        </span>
      </div>
      {sorted.map(({ file, folder }) => {
        const doc = docOf(file)
        return (
          <Row
            key={keyOf(file)}
            file={file}
            columns={columns}
            folder={withFolder ? folderName(folder) : null}
            picture={pictureOf(file, byKey)}
            open={doc !== null && openDoc !== null && sameDoc(doc, openDoc)}
            onOpenDocument={onOpenDocument}
            onRemove={() => onRemove(file)}
            onRenamed={onRenamed}
            onOpenChat={onOpenChat}
          />
        )
      })}
      {rows.length === 0 && <p className="px-2 py-10 text-center text-sm text-gray-400">{empty}</p>}
    </div>
  )
}

// A column header: click to sort by it, again to reverse.
function SortHeader<C extends string>({
  label,
  column,
  sort,
  onSort,
  className = 'flex',
}: {
  label: string
  column: C
  sort: Sort<C>
  onSort: (sort: Sort<C>) => void
  className?: string
}) {
  const active = sort.column === column
  return (
    <span
      role="columnheader"
      aria-sort={active ? (sort.descending ? 'descending' : 'ascending') : 'none'}
      className={`${className} min-w-0`}
    >
      <button
        // Names read best A→Z first; numbers and dates newest or largest first.
        onClick={() => onSort({ column, descending: active ? !sort.descending : !['name', 'folder', 'format', 'type'].includes(column) })}
        className={`flex items-center gap-1 text-xs font-medium ${active ? 'text-gray-900' : 'text-gray-500 hover:text-gray-800'}`}
      >
        {label}
        <span aria-hidden="true" className={`text-[10px] ${active ? '' : 'invisible'}`}>
          {sort.descending ? '▼' : '▲'}
        </span>
      </button>
    </span>
  )
}

// One file: its cells, actions on hover. Documents and sheets open in the
// side pane, charts below the row, pictures in a new tab.
function Row({
  file,
  columns,
  folder,
  picture,
  open,
  onOpenDocument,
  onRemove,
  onRenamed,
  onOpenChat,
}: {
  file: AnyFile
  columns: string
  folder: string | null // shown in search results
  picture?: AnyFile
  open: boolean
  onOpenDocument: (doc: DocRef) => void
  onRemove: () => void
  onRenamed: () => Promise<void>
  onOpenChat: (conversationId: string) => void
}) {
  const [chartOpen, setChartOpen] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const url = anyFileUrl(file)
  const doc = docOf(file)
  const chart = isChart(file.name)
  const thumbnail = picture ? anyFileUrl(picture) : isImage(file.name) ? url : null
  const canRename = !file.conversation_id

  const name = <span className="block truncate text-sm font-medium">{file.name}</span>
  let opener: ReactNode
  if (doc) {
    opener = (
      <button onClick={() => onOpenDocument(doc)} title="Open to read and edit" className="min-w-0 text-left hover:underline">
        {name}
      </button>
    )
  } else if (chart) {
    opener = (
      <button
        onClick={() => setChartOpen(!chartOpen)}
        aria-expanded={chartOpen}
        title={chartOpen ? 'Hide the chart' : 'Show the chart'}
        className="min-w-0 text-left hover:underline"
      >
        {name}
      </button>
    )
  } else if (isImage(file.name)) {
    opener = (
      <a href={url} target="_blank" rel="noreferrer" className="min-w-0 hover:underline">
        {name}
      </a>
    )
  } else {
    opener = <span className="min-w-0">{name}</span>
  }

  const action = 'grid size-8 shrink-0 place-items-center rounded-lg text-gray-500 hover:bg-gray-200'
  const hidden = 'opacity-0 group-hover:opacity-100 focus:opacity-100'
  return (
    <div role="row" className={`group border-b border-gray-100 ${open ? 'bg-gray-100' : 'hover:bg-gray-50'}`}>
      <div className={`grid ${columns} items-center gap-x-3 px-2 py-2`}>
        <div role="cell" className="flex min-w-0 items-center gap-3">
          {thumbnail ? (
            // The server sends png/jpg/webp inline (never svg), so this is safe to show.
            <img src={thumbnail} alt="" className="size-9 shrink-0 rounded-lg border border-gray-200 object-cover" />
          ) : (
            <FileTile name={file.name} />
          )}
          {renaming ? (
            <RenameForm
              file={file}
              onDone={async (changed) => {
                if (changed) await onRenamed()
                setRenaming(false)
              }}
            />
          ) : (
            <div className="flex min-w-0 flex-col">
              {opener}
              {file.conversation_id && (
                <button
                  onClick={() => onOpenChat(file.conversation_id!)}
                  title="Open the chat"
                  className="truncate text-left text-xs text-gray-500 hover:text-gray-800 hover:underline"
                >
                  from: {file.conversation_title}
                </button>
              )}
            </div>
          )}
        </div>
        {folder !== null && (
          <span role="cell" className="truncate text-sm text-gray-500">
            {folder}
          </span>
        )}
        <span role="cell" className="text-sm text-gray-600">
          {formatOf(file.name)}
        </span>
        <span role="cell">
          <span
            className={`rounded-full px-2 py-0.5 text-xs ${
              file.origin === 'upload' ? 'bg-blue-50 text-blue-700' : 'bg-violet-50 text-violet-700'
            }`}
          >
            {file.origin === 'upload' ? 'Source' : 'Artifact'}
          </span>
        </span>
        <span role="cell" className="hidden text-sm text-gray-500 @3xl:block">
          <DateText seconds={file.created} />
        </span>
        <span role="cell" className="text-sm text-gray-500">
          <DateText seconds={file.modified} />
        </span>
        <span role="cell" className="flex justify-end">
          <a href={url} download aria-label={`Download ${file.name}`} title="Download" className={`${action} ${hidden}`}>
            <DownloadIcon />
          </a>
          {canRename ? (
            <button
              onClick={() => setRenaming(true)}
              aria-label={`Rename ${file.name}`}
              title="Rename"
              className={`${action} ${hidden}`}
            >
              <PencilIcon />
            </button>
          ) : (
            <span className="size-8 shrink-0" title="Files in a chat keep their names: the chat refers to them" />
          )}
          <button
            onClick={onRemove}
            aria-label={`Delete ${file.name}`}
            title="Delete"
            className={`${action} ${hidden} hover:text-red-600`}
          >
            <TrashIcon />
          </button>
        </span>
      </div>
      {chartOpen && (
        <div className="px-2 pb-3">
          <Suspense fallback={<div className="h-72 animate-pulse rounded-xl border border-gray-200 bg-gray-50" />}>
            <ChartView url={url} name={file.name.replace(/\.vl\.json$/i, '')} />
          </Suspense>
        </div>
      )}
    </div>
  )
}

const THIS_YEAR = new Date().getFullYear()

// A date ("Dec 3", or "Mar 4, 2025" in another year); the time on hover.
function DateText({ seconds }: { seconds: number }) {
  const date = new Date(seconds * 1000)
  const sameYear = date.getFullYear() === THIS_YEAR
  return (
    <time dateTime={date.toISOString()} title={date.toLocaleString()}>
      {date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: sameYear ? undefined : 'numeric' })}
    </time>
  )
}

// The name in an input box: Enter saves, Escape (or leaving it) cancels.
function RenameForm({ file, onDone }: { file: AnyFile; onDone: (changed: boolean) => Promise<void> }) {
  const [name, setName] = useState(file.name)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const input = useRef<HTMLInputElement>(null)

  useEffect(() => {
    // Select the name without its ending, which can't change.
    const end = file.name.toLowerCase().endsWith('.vl.json') ? -'.vl.json'.length : file.name.lastIndexOf('.')
    input.current?.focus()
    input.current?.setSelectionRange(0, end > 0 ? end : file.name.length + end)
  }, [file.name])

  async function submit(event: FormEvent) {
    event.preventDefault()
    const next = uploadName(name.trim())
    if (next === file.name) return onDone(false)
    setSaving(true)
    try {
      await renameProjectFile(file.project_id!, file.name, next)
      await onDone(true)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      setSaving(false)
      input.current?.focus() // keep typing, or Esc to cancel
    }
  }

  return (
    <form onSubmit={submit} className="min-w-0 flex-1">
      <input
        ref={input}
        value={name}
        readOnly={saving} // not disabled: that would take the focus away
        onChange={(e) => {
          setName(e.target.value)
          setError(null)
        }}
        onKeyDown={(e) => e.key === 'Escape' && onDone(false)}
        onBlur={() => !saving && !error && onDone(false)}
        aria-label="New name"
        className="w-full rounded-lg border border-gray-300 px-2 py-1 text-sm outline-none focus:border-gray-500"
      />
      <p className={`mt-0.5 truncate text-xs ${error ? 'text-red-600' : 'text-gray-500'}`}>
        {error ?? 'Enter to save, Esc to cancel'}
      </p>
    </form>
  )
}

// "Upload": into a project (a chat's uploads belong to that chat's messages).
// Filtering by a project uploads straight there; otherwise pick one first.
function UploadButton({
  projects,
  only,
  onPick,
}: {
  projects: ProjectSummary[]
  only: string | null
  onPick: (projectId: string, files: FileList) => void
}) {
  const picker = useRef<HTMLInputElement>(null)
  const target = useRef<string | null>(null)
  const [menu, setMenu] = useState(false)

  function choose(projectId: string) {
    target.current = projectId
    setMenu(false)
    picker.current?.click()
  }

  return (
    <div className="relative shrink-0">
      <input
        ref={picker}
        type="file"
        accept={UPLOAD_TYPES}
        multiple
        hidden
        onChange={(e) => {
          if (e.target.files && target.current) onPick(target.current, e.target.files)
          e.target.value = ''
        }}
      />
      <button
        onClick={() => (only ? choose(only) : setMenu(!menu))}
        disabled={projects.length === 0}
        title={projects.length === 0 ? 'Create a project first: uploads go into a project' : undefined}
        aria-expanded={only ? undefined : menu}
        className="flex items-center gap-1.5 rounded-full bg-gray-900 px-4 py-2 text-sm text-white hover:bg-gray-700 disabled:opacity-40"
      >
        <PlusIcon className="size-4" />
        Upload
      </button>
      {menu && (
        <>
          {/* A click anywhere else closes the menu. */}
          <div className="fixed inset-0 z-10" onClick={() => setMenu(false)} />
          <div className="absolute right-0 z-20 mt-2 max-h-80 w-64 overflow-y-auto rounded-xl border border-gray-200 bg-white p-1 shadow-lg">
            <p className="px-3 pt-2 pb-1 text-xs text-gray-500">Upload to</p>
            {projects.map((p) => (
              <button
                key={p.id}
                onClick={() => choose(p.id)}
                className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-gray-100"
              >
                <FolderIcon className="size-4 shrink-0 text-gray-500" />
                <span className="truncate">{p.name}</span>
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
