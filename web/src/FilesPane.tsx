import { useEffect, useState } from 'react'
import { type Project, getProject, shownFiles } from './api'
import { ChevronsRightIcon, FolderIcon, MaximizeIcon, MinimizeIcon } from './Icons'
import { Files } from './ProjectFiles'

// A project's files, in a pane on the right of the project page and of its
// chats. It can cover the page (maximized) or shrink to a thin rail (collapsed).
// Opening a document or sheet is App's job: it swaps this pane for the editor.
export default function FilesPane({
  projectId,
  refresh,
  collapsed,
  onToggleCollapsed,
  maximized,
  onToggleMaximize,
  onOpenDocument,
  onOpenChat,
}: {
  projectId: string
  refresh: number // bumped after each agent turn: it may have saved a file here
  collapsed: boolean
  onToggleCollapsed: () => void
  maximized: boolean
  onToggleMaximize: () => void
  onOpenDocument: (name: string) => void
  onOpenChat: (conversationId: string) => void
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

  useEffect(() => {
    let live = true // a slow answer for an earlier project is dropped
    getProject(projectId).then(
      (p) => live && setProject(p),
      (e) => live && setError(String(e)),
    )
    return () => {
      live = false
    }
  }, [projectId, refresh])

  const count = project ? shownFiles(project.files).length : null

  if (collapsed) {
    return (
      <aside aria-label="Files" className="h-full border-l border-gray-200 bg-[#f9f9f9]">
        <button
          onClick={onToggleCollapsed}
          title="Show the project's files"
          aria-label="Show files"
          className="flex w-full flex-col items-center gap-1 py-3 text-gray-500 hover:text-gray-800"
        >
          <FolderIcon className="size-5" />
          {count !== null && <span className="text-xs">{count}</span>}
        </button>
      </aside>
    )
  }

  return (
    <aside aria-label="Files" className="flex h-full min-w-0 flex-col border-l border-gray-200 bg-white">
      <header className="flex items-center gap-2 border-b border-gray-200 px-4 py-2.5">
        <FolderIcon className="size-4 shrink-0 text-gray-600" />
        <h2 className="min-w-0 flex-1 truncate text-sm font-medium">
          Files
          {count !== null && <span className="ml-1.5 font-normal text-gray-400">{count}</span>}
        </h2>
        <button
          onClick={onToggleMaximize}
          aria-label={maximized ? 'Restore files size' : 'Maximize files'}
          aria-pressed={maximized}
          title={maximized ? 'Restore' : 'Maximize'}
          className="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100"
        >
          {maximized ? <MinimizeIcon className="size-4" /> : <MaximizeIcon className="size-4" />}
        </button>
        {!maximized && (
          <button
            onClick={onToggleCollapsed}
            aria-label="Collapse files"
            title="Collapse"
            className="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100"
          >
            <ChevronsRightIcon className="size-4" />
          </button>
        )}
      </header>
      <div className="flex-1 overflow-y-auto px-3 pb-8">
        <div className={maximized ? 'mx-auto max-w-4xl' : ''}>
          {error ? (
            <p className="p-4 text-sm text-red-600">{error}</p>
          ) : project ? (
            <Files project={project} onChanged={reload} onOpenChat={onOpenChat} onOpenDocument={onOpenDocument} />
          ) : null}
        </div>
      </div>
    </aside>
  )
}
