import type { ReactNode } from 'react'
import type { AgentEvent } from './api'
import { CheckIcon, ChevronIcon, CrossIcon } from './Icons'

type ToolStart = Extract<AgentEvent, { type: 'tool_start' }>
type ToolEnd = Extract<AgentEvent, { type: 'tool_end' }>

// Progress for one turn.
// - With plan_steps: a checklist; when the turn ends it collapses to
//   "Completed N steps", each step expanding to its tool calls.
// - Without a plan: "Working on it…", then "Details".
// `activity` (workflow runs): a collapsed log of tool calls while running.
export function Progress({
  events,
  finished,
  activity = false,
}: {
  events: AgentEvent[]
  finished: boolean
  activity?: boolean
}) {
  const steps = planState(events, finished)
  const calls = events.filter((e): e is ToolStart => e.type === 'tool_start' && e.name !== 'plan_steps')
  const log = activity && !finished && calls.length > 0 && (
    <Disclosure summary={`Activity (${calls.length})`} icon={null}>
      <Calls calls={calls} events={events} stopped={false} />
    </Disclosure>
  )
  if (steps && finished) return <FinishedPlan steps={steps} events={events} />
  if (steps) {
    return (
      <div>
        <LivePlan steps={steps} />
        {log}
      </div>
    )
  }
  if (!finished) {
    return (
      <div>
        <p className="flex items-center gap-2 py-1 text-sm text-gray-500" aria-live="polite">
          <Spinner />
          <span className="animate-pulse">Working on it…</span>
        </p>
        {log}
      </div>
    )
  }
  if (calls.length === 0) return null
  return (
    <Disclosure
      summary={`Details (${count(calls.length, 'step')})`}
      icon={<CheckIcon className="size-4 text-gray-400" />}
    >
      <Calls calls={calls} events={events} />
    </Disclosure>
  )
}

type StepState = 'done' | 'current' | 'todo' | 'failed'
type Step = { label: string; state: StepState; calls: ToolStart[] }

// The checklist from the newest plan_steps call, or null. The current step is
// the highest `step` reached, or the last step once the answer streams after
// the final tool call. An error or Stop without an answer fails the current step.
function planState(events: AgentEvent[], finished: boolean): Step[] | null {
  const plans = events.filter((e): e is ToolStart => e.type === 'tool_start' && e.name === 'plan_steps')
  const labels = plans.length ? plans[plans.length - 1].input.steps : null
  if (!Array.isArray(labels) || labels.length === 0) return null
  const last = labels.length - 1
  const calls = events.filter((e): e is ToolStart => e.type === 'tool_start' && e.name !== 'plan_steps')
  // Each call's step (0-based); a call without one inherits the previous call's.
  const stepOf = new Map<string, number>()
  let previous = 0
  for (const call of calls) {
    const step = Number(call.input.step)
    previous = Number.isInteger(step) ? Math.min(Math.max(step - 1, 0), last) : previous
    stepOf.set(call.id, previous)
  }
  const indexOf = (call: ToolStart) => stepOf.get(call.id) ?? 0
  let current = Math.max(0, ...calls.map(indexOf))
  const answered = events.some((e) => e.type === 'answer')
  const writing = events[events.length - 1]?.type === 'text_delta' && current >= last - 1
  if (answered || writing) current = last
  const failed = finished && !answered
  return labels.map((label, i) => ({
    label: String(label),
    calls: calls.filter((call) => indexOf(call) === i),
    state: finished && !failed ? 'done' : i < current ? 'done' : i > current ? 'todo' : failed ? 'failed' : 'current',
  }))
}

function LivePlan({ steps }: { steps: Step[] }) {
  const current = steps.find((s) => s.state === 'current')
  return (
    <div className="py-1 text-sm">
      {/* Announce only the current step. */}
      <p className="sr-only" aria-live="polite">
        {current?.label}
      </p>
      <ol className="space-y-1.5">
        {steps.map((step, i) => (
          <li key={i} className="flex items-center gap-2.5">
            <StepIcon state={step.state} />
            <span
              className={
                step.state === 'current'
                  ? 'font-medium text-gray-900'
                  : step.state === 'done'
                    ? 'text-gray-500'
                    : 'text-gray-400'
              }
            >
              {step.label}
              {step.state === 'current' && '…'}
            </span>
          </li>
        ))}
      </ol>
    </div>
  )
}

function FinishedPlan({ steps, events }: { steps: Step[]; events: AgentEvent[] }) {
  const failedAt = steps.findIndex((s) => s.state === 'failed')
  const summary =
    failedAt >= 0 ? `Stopped after step ${failedAt + 1} of ${steps.length}` : `Completed ${count(steps.length, 'step')}`
  const icon =
    failedAt >= 0 ? <CrossIcon className="size-4 text-red-500" /> : <CheckIcon className="size-4 text-green-600" />
  return (
    <Disclosure summary={summary} icon={icon}>
      <ol className="space-y-0.5">
        {steps.map((step, i) => (
          <li key={i}>
            {step.calls.length ? (
              <details className="group/step">
                <summary className="inline-flex cursor-pointer list-none items-center gap-2.5 py-1 text-gray-600 select-none hover:text-gray-900">
                  <StepIcon state={step.state} />
                  <span>{step.label}</span>
                  <ChevronIcon className="size-3.5 transition-transform group-open/step:rotate-90" />
                </summary>
                <div className="mt-1 mb-2 ml-1.5 border-l border-gray-200 pl-4">
                  <Calls calls={step.calls} events={events} />
                </div>
              </details>
            ) : (
              <p className="flex items-center gap-2.5 py-1 text-gray-600">
                <StepIcon state={step.state} />
                <span>{step.label}</span>
              </p>
            )}
          </li>
        ))}
      </ol>
    </Disclosure>
  )
}

function Disclosure({ summary, icon, children }: { summary: string; icon: ReactNode; children: ReactNode }) {
  return (
    <details className="group/steps text-sm">
      <summary className="inline-flex cursor-pointer list-none items-center gap-2 rounded-lg py-1 text-gray-500 select-none hover:text-gray-800">
        {icon}
        <span>{summary}</span>
        <ChevronIcon className="size-3.5 transition-transform group-open/steps:rotate-90" />
      </summary>
      <div className="mt-1 ml-1.5 border-l border-gray-200 pl-4">{children}</div>
    </details>
  )
}

// stopped: the turn ended; calls without a result were cut off.
function Calls({ calls, events, stopped = true }: { calls: ToolStart[]; events: AgentEvent[]; stopped?: boolean }) {
  const endOf = (start: ToolStart) => events.find((e): e is ToolEnd => e.type === 'tool_end' && e.id === start.id)
  return (
    <div className="space-y-0.5">
      {calls.map((start) => (
        <ToolCard key={start.id} start={start} end={endOf(start)} stopped={stopped} />
      ))}
    </div>
  )
}

function StepIcon({ state }: { state: StepState }) {
  if (state === 'done') return <CheckIcon className="size-4 shrink-0 text-green-600" />
  if (state === 'failed') return <CrossIcon className="size-4 shrink-0 text-red-500" />
  if (state === 'current') return <Spinner />
  return <span className="mx-px size-3.5 shrink-0 rounded-full border-2 border-gray-300" />
}

function Spinner() {
  return (
    <span className="mx-px size-3.5 shrink-0 animate-spin rounded-full border-2 border-gray-300 border-t-gray-700" />
  )
}

function count(n: number, word: string) {
  return `${n} ${word}${n === 1 ? '' : 's'}`
}

// One tool call: a summary line expanding to code and output. `end` is absent
// while running; `stopped`: the turn ended before it finished.
export default function ToolCard({ start, end, stopped }: { start: ToolStart; end?: ToolEnd; stopped: boolean }) {
  const code = codeOf(start)
  return (
    <details id={end?.ref ? `ref-${end.ref}` : undefined} className="group rounded-lg text-sm transition-colors">
      <summary className="inline-flex cursor-pointer list-none items-center gap-2 rounded-lg py-1 text-gray-500 select-none hover:text-gray-800">
        <StatusIcon end={end} stopped={stopped} />
        <span>{describe(start, end)}</span>
        <ChevronIcon className="size-3.5 transition-transform group-open:rotate-90" />
      </summary>

      <div className="mt-2 space-y-2">
        {code ? (
          <CodeBlock label={start.name === 'run_sql' ? 'SQL' : 'Python'} code={code} />
        ) : (
          <CodeBlock label="Input" code={JSON.stringify(inputWithoutStatus(start), null, 2)} />
        )}
        {end && (
          <pre
            className={`max-h-72 overflow-auto rounded-xl border p-4 text-xs leading-5 ${
              end.ok ? 'border-gray-200 bg-gray-50 text-gray-700' : 'border-red-200 bg-red-50 text-red-700'
            }`}
          >
            {end.output}
          </pre>
        )}
      </div>
    </details>
  )
}

function CodeBlock({ label, code }: { label: string; code: string }) {
  return (
    <div className="overflow-hidden rounded-xl bg-[#0d0d0d]">
      <div className="bg-[#2f2f2f] px-4 py-1.5 text-xs text-gray-300">{label}</div>
      <pre className="overflow-x-auto p-4 text-xs leading-5 text-gray-100">{code}</pre>
    </div>
  )
}

function StatusIcon({ end, stopped }: { end?: ToolEnd; stopped: boolean }) {
  if (end) {
    return end.ok ? <CheckIcon className="size-4 text-green-600" /> : <CrossIcon className="size-4 text-red-600" />
  }
  if (stopped) return <span className="size-2.5 rounded-sm bg-gray-400" />
  return <Spinner />
}

function codeOf(start: ToolStart): string | null {
  const { sql, code } = start.input
  if (start.name === 'run_sql' && typeof sql === 'string') return sql
  if (start.name === 'run_python' && typeof code === 'string') return code
  return null
}

// "project/Q2 memo.pdf" -> "Q2 memo.pdf"
function fileName(path: unknown): string {
  return typeof path === 'string' ? (path.split('/').pop() ?? path) : 'a file'
}

// The input without progress fields (step; status in older chats).
function inputWithoutStatus(start: ToolStart): Record<string, unknown> {
  const { status: _status, step: _step, ...input } = start.input
  return input
}

// A one-line summary: the agent's status sentence, else a label from the tool
// (using `end` when finished, e.g. the saved file's final name).
function describe(start: ToolStart, end?: ToolEnd): string {
  const input = start.input
  if (typeof input.status === 'string' && input.status.trim()) return input.status.trim()
  switch (start.name) {
    case 'load_domain':
      return `Read the ${input.name} semantic model`
    case 'list_tables':
      return 'Listed the tables'
    case 'describe_table':
      return `Looked up the columns of ${input.table_name}`
    case 'run_sql':
      return input.save_as ? `Ran SQL, saved as ${input.save_as}` : 'Ran SQL'
    case 'run_python':
      return 'Ran Python'
    case 'read_document':
      return `Read ${fileName(input.path)}`
    case 'edit_document':
      return `Proposed changes to ${fileName(input.path)}`
    case 'search_clinical_trials':
      return `Searched clinical trials: ${input.query}`
    case 'search_pubmed':
      return `Searched research papers: ${input.query}`
    case 'save_to_project': {
      // The result ends with "project/<final name>." (may differ from the requested name).
      const saved = end?.ok ? end.output.match(/project\/(.+)\.$/)?.[1] : undefined
      return `Saved ${saved ?? (input.name ? String(input.name) : fileName(input.path))} to the project`
    }
    default:
      return start.name
  }
}
