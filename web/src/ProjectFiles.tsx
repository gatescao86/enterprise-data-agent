import { type ReactNode, Suspense, lazy, useRef, useState } from 'react'
import {
  type Project,
  type ProjectFile,
  UPLOAD_TYPES,
  deleteProjectFile,
  isChart,
  pictureOf,
  shownFiles,
  isDocument,
  isSheet,
  isImage,
  projectFileUrl,
  uploadName,
  uploadProjectFile,
} from './api'
import ConfirmDialog from './ConfirmDialog'
import { FileTile } from './FileChip'
import { fileType } from './fileType'
import { DownloadIcon, PlusIcon, TrashIcon } from './Icons'

const ChartView = lazy(() => import('./ChartView'))

// A file being uploaded (shown until the list reloads with it), or one that failed.
type Pending = { key: number; name: string; error?: string }

// The project's files in two groups: uploads, and artifacts saved from chats
// (each linked to its source chat).
export function Files({
  project,
  onChanged,
  onOpenChat,
  onOpenDocument,
}: {
  project: Project
  onChanged: () => Promise<void>
  onOpenChat: (conversationId: string) => void
  onOpenDocument: (name: string) => void
}) {
  const picker = useRef<HTMLInputElement>(null)
  const nextKey = useRef(0)
  const [pending, setPending] = useState<Pending[]>([])
  const [deleting, setDeleting] = useState<ProjectFile | null>(null)
  const uploads = project.files.filter((f) => f.kind === 'upload')
  const artifacts = shownFiles(project.files).filter((f) => f.kind === 'artifact')

  function addFiles(files: FileList) {
    for (const file of Array.from(files)) {
      const key = nextKey.current++
      setPending((list) => [...list, { key, name: uploadName(file.name) }])
      uploadProjectFile(project.id, file).then(
        async () => {
          await onChanged()
          setPending((list) => list.filter((p) => p.key !== key))
        },
        (error: Error) => setPending((list) => list.map((p) => (p.key === key ? { ...p, error: error.message } : p))),
      )
    }
  }

  // Called by ConfirmDialog, which shows errors.
  async function remove(file: ProjectFile) {
    await deleteProjectFile(project.id, file.name)
    const picture = pictureOf(file, project.files)
    if (picture) await deleteProjectFile(project.id, picture)
    await onChanged()
  }

  return (
    <div className="space-y-8 pt-4">
      <section>
        <SectionHeader
          title="Sources"
          count={uploads.length}
        >
          <input
            ref={picker}
            type="file"
            accept={UPLOAD_TYPES}
            multiple
            hidden
            onChange={(e) => {
              if (e.target.files) addFiles(e.target.files)
              e.target.value = ''
            }}
          />
          <button
            onClick={() => picker.current?.click()}
            className="flex shrink-0 items-center gap-1.5 rounded-full border border-gray-200 px-3 py-1.5 text-sm hover:bg-gray-50"
          >
            <PlusIcon className="size-4" />
            Add files
          </button>
        </SectionHeader>
        <ul className="space-y-1">
          {pending.map((p) => (
            <li key={p.key} className="flex items-center gap-3 rounded-xl px-2 py-2">
              <FileTile name={p.name} uploading={!p.error} />
              <div className="min-w-0 text-sm">
                <p className="truncate font-medium">{p.name}</p>
                <p className={`truncate text-xs ${p.error ? 'text-red-600' : 'text-gray-500'}`}>
                  {p.error ?? 'Uploading…'}
                </p>
              </div>
              {p.error && (
                <button
                  onClick={() => setPending((list) => list.filter((x) => x.key !== p.key))}
                  className="ml-auto text-xs text-gray-500 hover:text-gray-800"
                >
                  Dismiss
                </button>
              )}
            </li>
          ))}
          {uploads.map((file) => (
            <FileRow
              key={file.name}
              projectId={project.id}
              file={file}
              onRemove={() => setDeleting(file)}
              onOpenDocument={onOpenDocument}
            >
              {fileType(file.name).label} · {readableSize(file.size)} · added {readableDate(file.created)}
            </FileRow>
          ))}
          {uploads.length === 0 && pending.length === 0 && (
            <p className="px-2 py-3 text-sm text-gray-400">No documents yet.</p>
          )}
        </ul>
      </section>

      <section>
        <SectionHeader
          title="Artifacts"
          count={artifacts.length}
        />
        <ul className="space-y-1">
          {artifacts.map((file) => (
            <FileRow
              key={file.name}
              projectId={project.id}
              file={file}
              picture={pictureOf(file, project.files)}
              onRemove={() => setDeleting(file)}
              onOpenDocument={onOpenDocument}
              onOpenChat={file.source_conversation ? () => onOpenChat(file.source_conversation!) : undefined}
            >
              {file.description && <>{file.description} · </>}
              {readableSize(file.size)} · saved {readableDate(file.created)}
            </FileRow>
          ))}
          {artifacts.length === 0 && (
            <p className="px-2 py-3 text-sm text-gray-400">
              No artifacts yet.
            </p>
          )}
        </ul>
      </section>
      {deleting && (
        <ConfirmDialog
          title={`Delete ${deleting.name}?`}
          message={`It will be removed from the project “${project.name}”. This can't be undone.`}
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

function SectionHeader({
  title,
  count,
  children,
}: {
  title: string
  count: number
  children?: ReactNode
}) {
  return (
    <div className="mb-2 flex items-end justify-between gap-4 px-2">
      <div>
        <h3 className="text-sm font-medium">
          {title}
          <span className="ml-1.5 font-normal text-gray-400">{count}</span>
        </h3>
      </div>
      {children}
    </div>
  )
}

// One file row; a chart opens below it when clicked.
function FileRow({
  projectId,
  file,
  picture,
  onRemove,
  onOpenDocument,
  onOpenChat,
  children,
}: {
  projectId: string
  file: ProjectFile
  picture?: string // a chart's picture, x.png next to x.vl.json
  onRemove: () => void
  onOpenDocument: (name: string) => void
  // A sibling of the row button: buttons can't be nested.
  onOpenChat?: () => void
  children: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const url = projectFileUrl(projectId, file.name)
  const chart = isChart(file.name)
  const thumbnail = picture ? projectFileUrl(projectId, picture) : isImage(file.name) ? url : null
  const summary = (
    <>
      {thumbnail ? (
        // Only png/jpg/webp are served inline (no SVG).
        <img src={thumbnail} alt="" className="size-10 shrink-0 rounded-lg border border-gray-200 object-cover" />
      ) : (
        <FileTile name={file.name} />
      )}
      <div className="min-w-0 flex-1 text-sm">
        <p className="truncate font-medium">{file.name}</p>
        <p className="truncate text-xs text-gray-500">{children}</p>
      </div>
    </>
  )
  return (
    <li className="group rounded-xl hover:bg-gray-50">
      <div className="flex items-center gap-3 px-2 py-2">
        {isDocument(file.name) || isSheet(file.name) ? (
          <button
            onClick={() => onOpenDocument(file.name)}
            title="Open to read and edit"
            className="flex min-w-0 flex-1 items-center gap-3 text-left"
          >
            {summary}
          </button>
        ) : chart ? (
          <button
            onClick={() => setOpen(!open)}
            aria-expanded={open}
            title={open ? 'Hide the chart' : 'Show the chart'}
            className="flex min-w-0 flex-1 items-center gap-3 text-left"
          >
            {summary}
          </button>
        ) : (
          summary
        )}
        {onOpenChat && (
          <button
            onClick={onOpenChat}
            title="Open the chat that saved this file"
            className="shrink-0 rounded-lg px-2 py-1 text-xs text-gray-500 hover:bg-gray-200 hover:text-gray-800"
          >
            Open chat
          </button>
        )}
        <a
          href={url}
          download
          aria-label={`Download ${file.name}`}
          className="grid size-8 place-items-center rounded-lg text-gray-500 opacity-0 group-hover:opacity-100 hover:bg-gray-200 focus:opacity-100"
        >
          <DownloadIcon />
        </a>
        <button
          onClick={onRemove}
          aria-label={`Delete ${file.name}`}
          className="grid size-8 place-items-center rounded-lg text-gray-500 opacity-0 group-hover:opacity-100 hover:bg-gray-200 hover:text-red-600 focus:opacity-100"
        >
          <TrashIcon />
        </button>
      </div>
      {open && (
        <div className="px-2 pb-3">
          <Suspense fallback={<div className="h-72 animate-pulse rounded-xl border border-gray-200 bg-gray-50" />}>
            <ChartView url={url} name={file.name.replace(/\.vl\.json$/i, '')} />
          </Suspense>
        </div>
      )}
    </li>
  )
}

function readableDate(seconds: number): string {
  return new Date(seconds * 1000).toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
  })
}

function readableSize(size: number): string {
  if (size >= 1_000_000) return `${(size / 1_000_000).toFixed(1)} MB`
  return `${Math.max(Math.round(size / 1000), 1)} KB`
}
