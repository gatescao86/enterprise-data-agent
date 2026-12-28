import { useState } from 'react'
import type { Industry, Workflow } from './api'
import { BankIcon, BriefcaseIcon, CheckIcon, ChevronIcon, GridIcon, HealthIcon } from './Icons'

// Industries come first: the landing page where the user chooses one, the
// switcher at the top of the sidebar, and the industry's prebuilt workflows
// on the workspace page. What they show comes from industries.yaml (api.ts).

// The `icon` names used in industries.yaml, with a colour for each.
const ICONS: Record<string, { Icon: typeof GridIcon; color: string }> = {
  briefcase: { Icon: BriefcaseIcon, color: 'bg-indigo-50 text-indigo-600' },
  bank: { Icon: BankIcon, color: 'bg-emerald-50 text-emerald-700' },
  health: { Icon: HealthIcon, color: 'bg-rose-50 text-rose-600' },
}

export function IndustryIcon({ icon, className = 'size-10' }: { icon: string; className?: string }) {
  const { Icon, color } = ICONS[icon] ?? { Icon: GridIcon, color: 'bg-gray-100 text-gray-600' }
  return (
    <span className={`flex shrink-0 items-center justify-center rounded-xl ${color} ${className}`}>
      <Icon className="size-1/2" />
    </span>
  )
}

function count(n: number, word: string) {
  return `${n} ${word}${n === 1 ? '' : 's'}`
}

// The first page: choose an industry. Full screen, before any workspace.
export function IndustryLanding({
  industries,
  onChoose,
}: {
  industries: Industry[]
  onChoose: (industryId: string) => void
}) {
  return (
    <div className="h-screen overflow-y-auto bg-[#fbfbfb]">
      <div className="mx-auto max-w-5xl px-6 pt-[12vh] pb-16">
        <h1 className="text-center text-4xl font-medium tracking-tight text-gray-900">Choose your industry</h1>
        <div className="mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {industries.map((industry) => (
            <button
              key={industry.id}
              onClick={() => onChoose(industry.id)}
              className="flex flex-col items-start rounded-2xl border border-gray-200 bg-white p-6 text-left transition hover:-translate-y-0.5 hover:border-gray-300 hover:shadow-md"
            >
              <IndustryIcon icon={industry.icon} className="size-11" />
              <h2 className="mt-5 text-lg font-medium text-gray-900">{industry.name}</h2>
              <p className="mt-1 text-xs font-medium text-gray-400">
                {industry.workflows.length ? count(industry.workflows.length, 'prebuilt workflow') : 'Workflows coming soon'}
              </p>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}

// Workflows as cards; a click opens the workflow's configuration in a new chat.
export function WorkflowCards({ workflows, onOpen }: { workflows: Workflow[]; onOpen: (workflow: Workflow) => void }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {workflows.map((workflow) => (
        <button
          key={workflow.id}
          onClick={() => onOpen(workflow)}
          className="flex flex-col rounded-xl border border-gray-200 p-4 text-left transition hover:border-gray-300 hover:shadow-sm"
        >
          <h3 className="text-sm font-medium text-gray-900">{workflow.title}</h3>
          <p className="mt-1 line-clamp-2 text-sm text-gray-500">{workflow.summary}</p>
          {/* mt-auto: the chips line up at the bottom of cards of different heights. */}
          {workflow.data && (
            <div className="mt-auto flex flex-wrap gap-1.5 pt-3">
              {workflow.data.map((source) => (
                <span key={source} className="rounded-full bg-gray-100 px-2 py-0.5 text-xs text-gray-600">
                  {source}
                </span>
              ))}
            </div>
          )}
        </button>
      ))}
    </div>
  )
}

// The Workflows tab: every prebuilt workflow of the industry.
export function WorkflowsPage({
  industry,
  onOpen,
}: {
  industry: Industry | undefined
  onOpen: (workflow: Workflow) => void
}) {
  const workflows = industry?.workflows ?? []
  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-4xl px-6 pt-12 pb-12">
        <h1 className="text-2xl font-medium text-gray-900">Workflows</h1>
        <div className="mt-6">
          {workflows.length ? (
            <WorkflowCards workflows={workflows} onOpen={onOpen} />
          ) : (
            <p className="text-sm text-gray-500">No workflows yet.</p>
          )}
        </div>
      </div>
    </div>
  )
}

// The top of the sidebar: the current industry; its menu switches to another,
// or goes back to the landing page ("All industries").
export function IndustrySwitcher({
  industries,
  current,
  onChoose,
  onAll,
}: {
  industries: Industry[]
  current: Industry | undefined
  onChoose: (industryId: string) => void
  onAll: () => void
}) {
  const [open, setOpen] = useState(false)
  return (
    <div className="relative">
      <button
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        aria-label="Switch industry"
        className="flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left text-white hover:bg-white/10"
      >
        {current && <IndustryIcon icon={current.icon} className="size-7 rounded-lg" />}
        <span className="min-w-0 flex-1 truncate text-sm font-semibold">{current?.name ?? 'Choose an industry'}</span>
        <ChevronIcon className={`size-3.5 shrink-0 text-white/70 transition-transform ${open ? '-rotate-90' : 'rotate-90'}`} />
      </button>
      {open && (
        <>
          {/* A click anywhere else closes the menu. */}
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div className="absolute left-0 z-20 mt-1 w-72 rounded-xl border border-gray-200 bg-white p-1 text-gray-900 shadow-lg">
            {industries.map((industry) => (
              <button
                key={industry.id}
                onClick={() => {
                  setOpen(false)
                  if (industry.id !== current?.id) onChoose(industry.id)
                }}
                className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-gray-100"
              >
                <IndustryIcon icon={industry.icon} className="size-6 rounded-md" />
                <span className="min-w-0 flex-1 truncate">{industry.name}</span>
                {industry.id === current?.id && <CheckIcon className="size-4 shrink-0 text-gray-600" />}
              </button>
            ))}
            <div className="my-1 border-t border-gray-100" />
            <button
              onClick={() => {
                setOpen(false)
                onAll()
              }}
              className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-sm text-gray-600 hover:bg-gray-100"
            >
              <span className="grid size-6 place-items-center">
                <GridIcon className="size-4" />
              </span>
              All industries
            </button>
          </div>
        </>
      )}
    </div>
  )
}
