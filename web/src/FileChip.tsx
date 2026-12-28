import { fileType } from './fileType'
import { CrossIcon, FileIcon } from './Icons'


// The coloured square with a file icon (or a spinner while uploading).
export function FileTile({ name, uploading = false }: { name: string; uploading?: boolean }) {
  return (
    <div className={`grid size-10 shrink-0 place-items-center rounded-lg text-white ${fileType(name).color}`}>
      {uploading ? (
        <span className="size-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />
      ) : (
        <FileIcon className="size-5" />
      )}
    </div>
  )
}

// An attached file: a coloured tile with the file's type, its name, and
// (in the input box) a spinner while it uploads and a button to remove it.
export default function FileChip({
  name,
  uploading = false,
  error,
  onRemove,
}: {
  name: string
  uploading?: boolean
  error?: string
  onRemove?: () => void
}) {
  return (
    <div
      title={error ?? name}
      className={`group relative flex w-60 items-center gap-3 rounded-2xl border p-2 pr-3 text-left ${
        error ? 'border-red-200 bg-red-50' : 'border-gray-200 bg-white'
      }`}
    >
      <FileTile name={name} uploading={uploading} />
      <div className="min-w-0 text-sm">
        <p className="truncate font-medium">{name}</p>
        <p className={`truncate text-xs ${error ? 'text-red-600' : 'text-gray-500'}`}>
          {error ?? fileType(name).label}
        </p>
      </div>
      {onRemove && (
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Remove ${name}`}
          className="absolute -top-2 -right-2 grid size-5 place-items-center rounded-full border border-gray-200 bg-white text-gray-600 opacity-0 shadow-sm group-hover:opacity-100 focus:opacity-100"
        >
          <CrossIcon className="size-3" />
        </button>
      )}
    </div>
  )
}
