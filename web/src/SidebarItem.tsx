import { type ReactNode, useState } from 'react'
import ConfirmDialog from './ConfirmDialog'
import { Menu, type MenuItem } from './Controls'
import { MoreIcon } from './Icons'

// A project or chat in the sidebar, with a ··· menu: Rename (inline), any
// `extraItems`, and Delete (confirmed). `readOnly` (a demo of someone else's): no menu.
export default function SidebarItem({
  label,
  icon,
  active,
  menuLabel,
  deleteTitle,
  deleteMessage,
  onOpen,
  onRename,
  onDelete,
  extraItems = [],
  readOnly = false,
}: {
  label: string
  icon?: ReactNode
  active: boolean
  menuLabel: string // e.g. "Project options"
  deleteTitle: string
  deleteMessage: string
  onOpen: () => void
  onRename: (name: string) => Promise<void>
  onDelete: () => Promise<void>
  extraItems?: MenuItem[]
  readOnly?: boolean
}) {
  const [menuOpen, setMenuOpen] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function rename(value: string) {
    setRenaming(false)
    const name = value.trim()
    if (!name || name === label) return
    setError(null)
    try {
      await onRename(name)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  if (renaming) {
    return (
      <input
        defaultValue={label}
        autoFocus
        maxLength={80}
        aria-label="New name"
        onFocus={(e) => e.currentTarget.select()}
        onBlur={(e) => rename(e.currentTarget.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.currentTarget.blur() // saves in onBlur
          if (e.key === 'Escape') setRenaming(false)
        }}
        className="w-full rounded-lg border border-white/20 bg-white/10 px-3 py-1.5 text-sm text-white outline-none focus:border-snowflake"
      />
    )
  }

  return (
    <>
      <div
        className={`group flex items-center rounded-lg ${
          active ? 'bg-snowflake/20 text-white' : 'text-white/80 hover:bg-white/10 hover:text-white'
        }`}
      >
        <button
          onClick={onOpen}
          title={label}
          className="flex min-w-0 flex-1 items-center gap-2 py-2 pl-3 text-left text-sm"
        >
          {icon}
          <span className="truncate">{label}</span>
        </button>
        {!readOnly && (
          <div
            className={`shrink-0 pr-1 ${menuOpen ? '' : 'opacity-0 group-focus-within:opacity-100 group-hover:opacity-100'}`}
          >
            <Menu
              label={menuLabel}
              icon={<MoreIcon className="size-4" />}
              buttonClassName="rounded-md p-1 text-white/70 hover:bg-white/15 hover:text-white"
              onOpenChange={setMenuOpen}
              items={[
                { label: 'Rename', onClick: () => setRenaming(true) },
                ...extraItems,
                { label: 'Delete', danger: true, onClick: () => setConfirming(true) },
              ]}
            />
          </div>
        )}
      </div>
      {error && <p className="px-3 pb-1 text-xs text-red-300">{error}</p>}
      {confirming && (
        <ConfirmDialog
          title={deleteTitle}
          message={deleteMessage}
          confirmLabel="Delete"
          workingLabel="Deleting…"
          danger
          onConfirm={onDelete}
          onClose={() => setConfirming(false)}
        />
      )}
    </>
  )
}
