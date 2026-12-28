import { useState } from 'react'
import { PlusIcon } from './Icons'

// "New project" (in the sidebar, styled for its dark background): becomes a name
// field; Enter creates it.
export default function NewProjectButton({ onCreate }: { onCreate: (name: string) => Promise<void> }) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState('')

  async function create() {
    const trimmed = name.trim()
    setEditing(false)
    setName('')
    if (trimmed) await onCreate(trimmed)
  }

  if (editing) {
    return (
      <input
        value={name}
        autoFocus
        maxLength={80}
        placeholder="Project name"
        onChange={(e) => setName(e.target.value)}
        onBlur={create}
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.currentTarget.blur() // saving happens in onBlur, once
          if (e.key === 'Escape') {
            setName('')
            setEditing(false)
          }
        }}
        className="w-full rounded-lg border border-white/20 bg-white/10 px-3 py-1.5 text-sm text-white outline-none placeholder:text-white/55 focus:border-snowflake"
      />
    )
  }
  return (
    <button
      onClick={() => setEditing(true)}
      className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-white/80 hover:bg-white/10 hover:text-white"
    >
      <PlusIcon className="size-4" />
      New project
    </button>
  )
}
