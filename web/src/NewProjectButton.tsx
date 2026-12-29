import { type FormEvent, useEffect, useRef, useState } from 'react'
import { PlusIcon } from './Icons'

// "New project" in the sidebar: opens the Create project dialog.
export default function NewProjectButton({
  onCreate,
}: {
  onCreate: (name: string, instructions: string) => Promise<void>
}) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-white/80 hover:bg-white/10 hover:text-white"
      >
        <PlusIcon className="size-4" />
        New project
      </button>
      {open && <CreateProjectDialog onCreate={onCreate} onClose={() => setOpen(false)} />}
    </>
  )
}

function CreateProjectDialog({
  onCreate,
  onClose,
}: {
  onCreate: (name: string, instructions: string) => Promise<void>
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [name, setName] = useState('')
  const [instructions, setInstructions] = useState('')
  const [working, setWorking] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    dialog.current?.showModal()
  }, [])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!name.trim()) return
    setWorking(true)
    setError(null)
    try {
      await onCreate(name.trim(), instructions.trim())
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
      onCancel={(e) => working && e.preventDefault()}
      onClick={(e) => e.target === dialog.current && !working && dialog.current?.close()}
      className="m-auto w-full max-w-lg rounded-2xl p-0 shadow-xl backdrop:bg-black/30"
    >
      <form onSubmit={submit} className="p-6">
        <h2 className="text-lg font-medium text-gray-900">Create project</h2>

        <label className="mt-5 block">
          <span className="text-sm font-medium text-gray-700">Name</span>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            autoFocus
            maxLength={80}
            className="mt-1.5 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm outline-none placeholder:text-gray-400 focus:border-gray-500"
          />
        </label>

        <label className="mt-4 block">
          <span className="text-sm font-medium text-gray-700">
            Instructions <span className="font-normal text-gray-400">(optional)</span>
          </span>
          <textarea
            value={instructions}
            onChange={(e) => setInstructions(e.target.value)}
            rows={4}
            maxLength={4000}
            placeholder="Tell the agent how to work in this project."
            className="mt-1.5 block w-full resize-y rounded-lg border border-gray-300 px-3 py-2 text-sm outline-none placeholder:text-gray-400 focus:border-gray-500"
          />
        </label>

        {error && <p className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        <div className="mt-6 flex justify-end gap-2">
          <button
            type="button"
            onClick={() => dialog.current?.close()}
            disabled={working}
            className="rounded-lg px-4 py-2 text-sm text-gray-600 hover:bg-gray-100 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={working || !name.trim()}
            className="rounded-lg bg-black px-4 py-2 text-sm font-medium text-white hover:bg-gray-800 disabled:opacity-40"
          >
            {working ? 'Creating…' : 'Create project'}
          </button>
        </div>
      </form>
    </dialog>
  )
}
