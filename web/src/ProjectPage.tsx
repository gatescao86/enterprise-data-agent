import { type ReactNode, useEffect, useState } from 'react'
import { type Industry, type Project, getProject, updateProject } from './api'
import { FolderIcon } from './Icons'
import { IndustryIcon } from './IndustriesPage'

// A project's page: name, composer (from App), instructions, and chats by
// last use.
export default function ProjectPage({
  projectId,
  composer,
  onOpenChat,
  onRenamed,
  industries,
  version,
}: {
  projectId: string
  version: number // bumped when the project changes elsewhere
  composer: ReactNode
  onOpenChat: (conversationId: string) => void
  onRenamed: () => void
  industries: Industry[]
}) {
  const [project, setProject] = useState<Project | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function reload() {
    try {
      setProject(await getProject(projectId))
    } catch (e) {
      setError(String(e))
    }
  }

  // App keys this component by projectId; `version` reloads it.
  useEffect(() => {
    getProject(projectId).then(setProject, (e) => setError(String(e)))
  }, [projectId, version])

  if (error) return <p className="m-auto text-sm text-red-600">{error}</p>
  if (!project) return null
  const industry = industries.find((i) => i.id === project.industry)

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-3xl px-4 pt-16 pb-12">
        {industry && (
          <span className="mb-3 flex w-fit items-center gap-1.5 rounded-full border border-gray-200 py-0.5 pr-2.5 pl-1 text-xs text-gray-600">
            <IndustryIcon icon={industry.icon} className="size-5 rounded-full" />
            {industry.name}
          </span>
        )}
        {project.read_only ? (
          // Someone else's demo: nothing to change.
          <div className="flex items-center gap-3">
            <FolderIcon className="size-7 shrink-0 text-gray-700" />
            <h1 className="truncate px-2 py-1 text-2xl font-medium">{project.name}</h1>
          </div>
        ) : (
          <ProjectName
            name={project.name}
            onSave={async (name) => {
              await updateProject(project.id, { name })
              await reload()
              onRenamed()
            }}
          />
        )}
        <div className="mt-6">{composer}</div>
        {!project.read_only && (
          <Instructions
            text={project.instructions}
            onSave={async (instructions) => {
              await updateProject(project.id, { instructions })
              await reload()
            }}
          />
        )}

        <h3 className="mt-8 border-b border-gray-200 px-3 pb-2 text-sm font-medium">
          Chats
          <span className="ml-1.5 font-normal text-gray-400">{project.conversations.length}</span>
        </h3>
        <ul className="divide-y divide-gray-100">
          {project.conversations.map((c) => (
            <li key={c.id}>
              <button
                onClick={() => onOpenChat(c.id)}
                className="flex w-full items-baseline gap-4 rounded-lg px-3 py-3 text-left text-sm hover:bg-gray-50"
              >
                <span className="min-w-0 flex-1 truncate">{c.title}</span>
                <span className="shrink-0 text-xs text-gray-400" title={new Date(c.updated * 1000).toLocaleString()}>
                  {activityDate(c.updated)}
                </span>
              </button>
            </li>
          ))}
          {project.conversations.length === 0 && (
            <p className="px-3 py-6 text-sm text-gray-400">No chats yet.</p>
          )}
        </ul>
      </div>
    </div>
  )
}

// Click to rename.
function ProjectName({ name, onSave }: { name: string; onSave: (name: string) => Promise<void> }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(name)

  async function save() {
    setEditing(false)
    const trimmed = draft.trim()
    if (trimmed && trimmed !== name) await onSave(trimmed)
    else setDraft(name)
  }

  return (
    <div className="flex items-center gap-3">
      <FolderIcon className="size-7 shrink-0 text-gray-700" />
      {editing ? (
        <input
          value={draft}
          maxLength={80}
          autoFocus
          onChange={(e) => setDraft(e.target.value)}
          onBlur={save}
          onKeyDown={(e) => {
            if (e.key === 'Enter') e.currentTarget.blur() // saving happens in onBlur, once
            if (e.key === 'Escape') {
              setDraft(name)
              setEditing(false)
            }
          }}
          className="min-w-0 flex-1 rounded-lg border border-gray-300 px-2 py-1 text-2xl font-medium outline-none"
        />
      ) : (
        <button
          onClick={() => setEditing(true)}
          title="Rename"
          className="truncate rounded-lg px-2 py-1 text-2xl font-medium hover:bg-gray-100"
        >
          {name}
        </button>
      )}
    </div>
  )
}

function Instructions({ text, onSave }: { text: string; onSave: (text: string) => Promise<void> }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(text)

  if (!editing) {
    return (
      <button
        onClick={() => {
          setDraft(text)
          setEditing(true)
        }}
        className="mt-4 block w-full rounded-2xl border border-gray-200 px-4 py-3 text-left hover:bg-gray-50"
      >
        <p className="text-sm font-medium">Instructions</p>
        <p className="mt-0.5 line-clamp-2 text-sm whitespace-pre-wrap text-gray-500">
          {text || 'Add instructions'}
        </p>
      </button>
    )
  }
  return (
    <div className="mt-4 rounded-2xl border border-gray-300 p-3">
      <p className="px-1 text-sm font-medium">Instructions</p>
      <textarea
        value={draft}
        maxLength={4000}
        rows={5}
        autoFocus
        onChange={(e) => setDraft(e.target.value)}
        className="mt-2 w-full resize-y rounded-lg bg-gray-50 p-2 text-sm outline-none"
      />
      <div className="mt-2 flex justify-end gap-2 text-sm">
        <button onClick={() => setEditing(false)} className="rounded-full px-4 py-1.5 hover:bg-gray-100">
          Cancel
        </button>
        <button
          onClick={async () => {
            await onSave(draft)
            setEditing(false)
          }}
          className="rounded-full bg-black px-4 py-1.5 text-white hover:bg-gray-800"
        >
          Save
        </button>
      </div>
    </div>
  )
}

// "Today", "Yesterday", "Dec 3", or "Mar 4, 2025" for an earlier year.
function activityDate(seconds: number): string {
  const date = new Date(seconds * 1000)
  const startOfToday = new Date()
  startOfToday.setHours(0, 0, 0, 0)
  const days = Math.floor((startOfToday.getTime() - date.getTime()) / 86_400_000) + 1
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  return date.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    ...(date.getFullYear() !== startOfToday.getFullYear() && { year: 'numeric' }),
  })
}
