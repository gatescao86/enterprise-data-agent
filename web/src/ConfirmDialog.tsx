import { useEffect, useRef, useState } from 'react'

// A confirmation dialog (native <dialog> with showModal()). Runs the action
// and shows its error in the dialog.
export default function ConfirmDialog({
  title,
  message,
  confirmLabel,
  workingLabel = 'Working…',
  danger = false,
  onConfirm,
  onClose,
}: {
  title: string
  message: string
  confirmLabel: string
  workingLabel?: string // on the button while the action runs, e.g. "Deleting…"
  danger?: boolean // a destructive action: a red button
  onConfirm: () => Promise<void>
  onClose: () => void // after success, Cancel or Escape
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    dialog.current?.showModal()
  }, [])

  async function confirm() {
    setWorking(true)
    setError(null)
    try {
      await onConfirm()
      dialog.current?.close() // fires onClose
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      setWorking(false)
    }
  }

  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      onCancel={(e) => working && e.preventDefault()} // no Escape mid-way
      // A backdrop click cancels.
      onClick={(e) => e.target === dialog.current && !working && dialog.current?.close()}
      className="m-auto w-full max-w-sm rounded-2xl p-0 shadow-xl backdrop:bg-black/30"
    >
      <div className="p-6">
        <h2 className="text-lg font-medium text-gray-900">{title}</h2>
        <p className="mt-2 text-sm break-words text-gray-600">{message}</p>
        {error && <p className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        <div className="mt-6 flex justify-end gap-2">
          <button
            type="button"
            onClick={() => dialog.current?.close()}
            disabled={working}
            autoFocus // destructive actions don't take initial focus
            className="rounded-lg px-4 py-2 text-sm text-gray-600 hover:bg-gray-100 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={confirm}
            disabled={working}
            className={`rounded-lg px-4 py-2 text-sm font-medium text-white disabled:opacity-50 ${
              danger ? 'bg-red-600 hover:bg-red-700' : 'bg-black hover:bg-gray-800'
            }`}
          >
            {working ? workingLabel : confirmLabel}
          </button>
        </div>
      </div>
    </dialog>
  )
}
