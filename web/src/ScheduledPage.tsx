import { type ReactNode, useEffect, useRef, useState } from 'react'
import {
  type Frequency,
  type Industry,
  type Repeat,
  type Schedule,
  type ScheduleRun,
  type Workflow,
  TIMEZONE,
  createSchedule,
  deleteSchedule,
  listScheduleRuns,
  runScheduleNow,
  updateSchedule,
} from './api'
import { Dropdown, Menu, type Option, Switch } from './Controls'
import {
  ArrowUpRightIcon,
  ChevronIcon,
  ClockIcon,
  CrossIcon,
  FilterIcon,
  MoreIcon,
  PencilIcon,
  PlusIcon,
  SearchIcon,
} from './Icons'
import { WorkflowCards } from './IndustriesPage'
import Markdown from './Markdown'

// Scheduled runs: a workflow that runs again on its own. Each run is a new
// chat in the workflow's project, made by the server, so it happens whether
// or not this page is open.

const FREQUENCIES: Option[] = [
  { value: 'daily', label: 'Daily' },
  { value: 'weekly', label: 'Weekly' },
  { value: 'monthly', label: 'Monthly' },
  { value: 'quarterly', label: 'Quarterly', hint: 'Jan, Apr, Jul, Oct' },
]
const WEEKDAYS: Option[] = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'].map(
  (label, i) => ({ value: String(i), label }),
)
// 1-31. A day a month doesn't have (the 31st in April) runs on its last day.
const DAYS: Option[] = Array.from({ length: 31 }, (_, i) => ({ value: String(i + 1), label: String(i + 1) }))

// "09:00" -> "9:00 AM"
function clockLabel(time: string): string {
  const [hour, minute] = time.split(':').map(Number)
  return `${hour % 12 || 12}:${String(minute).padStart(2, '0')} ${hour < 12 ? 'AM' : 'PM'}`
}

// Every 15 minutes of the day; a time off that grid (the agent may set 8:10)
// is added, so the current value is always one of the options.
function timeOptions(current: string): Option[] {
  const times = Array.from({ length: 96 }, (_, i) => {
    const minutes = i * 15
    return `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`
  })
  if (current && !times.includes(current)) times.push(current)
  return times.sort().map((time) => ({ value: time, label: clockLabel(time) }))
}

// "PT", "ET", ...: the time zone's short name, without standard/daylight.
function zoneName(timezone: string): string {
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: timezone, timeZoneName: 'shortGeneric' })
  return parts.formatToParts(new Date()).find((p) => p.type === 'timeZoneName')?.value ?? timezone
}

// The "Repeat task" card: a switch, and when it is on, how often (and on
// which weekday or day of the month) and at what time. Used by the workflow
// panel, the Scheduled tab and the offer under a finished run.
export function RepeatCard({
  on,
  onToggle,
  repeat,
  onChange,
  footer,
}: {
  on: boolean
  onToggle: (on: boolean) => void
  repeat: Repeat
  onChange: (repeat: Repeat) => void
  footer?: ReactNode // e.g. a Save button
}) {
  const set = (change: Partial<Repeat>) => onChange({ ...repeat, ...change })
  const timezone = repeat.timezone ?? TIMEZONE
  const row = 'flex items-center justify-between gap-4 py-3'
  return (
    <div className="rounded-2xl border border-gray-200 px-5">
      <div className="divide-y divide-gray-200">
        <div className={row}>
          <span className="text-sm font-medium text-gray-700">Repeat task</span>
          <Switch on={on} onChange={onToggle} ariaLabel="Repeat task" />
        </div>
        {on && (
          <>
            <div className={row}>
              <span className="text-sm font-medium text-gray-700">Repeat</span>
              <Dropdown
                variant="row"
                ariaLabel="Repeat"
                value={repeat.frequency}
                options={FREQUENCIES}
                onChange={(value) => {
                  const frequency = value as Frequency
                  set({
                    frequency,
                    weekday: frequency === 'weekly' ? (repeat.weekday ?? 0) : null,
                    day: frequency === 'monthly' || frequency === 'quarterly' ? (repeat.day ?? 1) : null,
                  })
                }}
              />
            </div>
            {repeat.frequency === 'weekly' && (
              <div className={row}>
                <span className="text-sm font-medium text-gray-700">On</span>
                <Dropdown
                  variant="row"
                  ariaLabel="Weekday"
                  value={String(repeat.weekday ?? 0)}
                  options={WEEKDAYS}
                  onChange={(value) => set({ weekday: Number(value) })}
                />
              </div>
            )}
            {(repeat.frequency === 'monthly' || repeat.frequency === 'quarterly') && (
              <div className={row}>
                <span className="text-sm font-medium text-gray-700">On</span>
                <Dropdown
                  variant="row"
                  ariaLabel="Day of the month"
                  value={String(repeat.day ?? 1)}
                  options={DAYS}
                  onChange={(value) => set({ day: Number(value) })}
                />
              </div>
            )}
            <div className={row}>
              <span className="text-sm font-medium text-gray-700">Time</span>
              <Dropdown
                variant="row"
                ariaLabel="Time"
                value={repeat.time}
                options={timeOptions(repeat.time)}
                display={`${clockLabel(repeat.time)} ${zoneName(timezone)}`}
                onChange={(time) => set({ time })}
              />
            </div>
          </>
        )}
      </div>
      {footer && <div className="flex items-center justify-end gap-3 border-t border-gray-200 py-3">{footer}</div>}
    </div>
  )
}

// ---- The Scheduled tab ---------------------------------------------------------

const SELECTED_ADDRESS = /^#scheduled\/([0-9a-f]+)$/

// "2026-12-27" for an instant, in a time zone: for counting calendar days.
function dayIn(seconds: number, timezone: string): number {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: timezone,
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
  }).formatToParts(new Date(seconds * 1000))
  const part = (type: string) => Number(parts.find((p) => p.type === type)?.value)
  return Date.UTC(part('year'), part('month') - 1, part('day')) / 86_400_000
}

// "Today at 9:00 AM", "Tomorrow at 9:00 AM", "Friday at 9:00 AM", "Jan 15 at
// 9:00 AM": in the schedule's time zone, named when it isn't the browser's.
function nextRunLabel(seconds: number, timezone: string): string {
  const days = dayIn(seconds, timezone) - dayIn(Date.now() / 1000, timezone)
  const date = new Date(seconds * 1000)
  const day =
    days === 0
      ? 'Today'
      : days === 1
        ? 'Tomorrow'
        : days < 7
          ? date.toLocaleDateString('en-US', { timeZone: timezone, weekday: 'long' })
          : date.toLocaleDateString('en-US', { timeZone: timezone, month: 'short', day: 'numeric' })
  const clock = date.toLocaleTimeString('en-US', { timeZone: timezone, hour: 'numeric', minute: '2-digit' })
  return `${day} at ${clock}${timezone === TIMEZONE ? '' : ` ${zoneName(timezone)}`}`
}

// What the Next run column says.
function nextRun(schedule: Schedule): string {
  if (schedule.last_status === 'running') return 'Running now'
  if (!schedule.enabled) return 'Paused'
  return nextRunLabel(schedule.next_run, schedule.repeat.timezone)
}

const frequencyLabel = (schedule: Schedule) =>
  FREQUENCIES.find((f) => f.value === schedule.repeat.frequency)?.label ?? schedule.repeat.frequency

// "8 hours ago", "3 days ago".
function ago(seconds: number): string {
  const elapsed = Date.now() / 1000 - seconds
  const format = new Intl.RelativeTimeFormat('en-US', { numeric: 'auto' })
  const units: [number, Intl.RelativeTimeFormatUnit][] = [
    [86_400 * 365, 'year'],
    [86_400 * 30, 'month'],
    [86_400, 'day'],
    [3600, 'hour'],
    [60, 'minute'],
  ]
  for (const [size, unit] of units) if (elapsed >= size) return format.format(-Math.floor(elapsed / size), unit)
  return 'just now'
}

// The group a past run is listed under, by the browser's calendar.
function runGroup(seconds: number): string {
  const days = dayIn(Date.now() / 1000, TIMEZONE) - dayIn(seconds, TIMEZONE)
  if (days === 0) return 'Today'
  if (days === 1) return 'Yesterday'
  return days < 7 ? 'Last 7 days' : days < 30 ? 'Last 30 days' : 'Earlier'
}

// "Dec 26" (with the year when it isn't this one).
function shortDate(seconds: number): string {
  const date = new Date(seconds * 1000)
  const thisYear = date.getFullYear() === new Date().getFullYear()
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', ...(thisYear ? {} : { year: 'numeric' }) })
}

// An answer as one line of plain text, for the list of past runs.
function plain(markdown: string): string {
  return markdown
    .replace(/!\[[^\]]*\]\([^)]*\)/g, '') // images
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1') // links: their text
    .replace(/[#*_`>|]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

// A schedule's mark: the same for every task, as workflows have no icons.
function TaskIcon() {
  return (
    <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-gray-100 text-gray-500">
      <ClockIcon className="size-3.5" />
    </span>
  )
}

function TaskName({ schedule }: { schedule: Schedule }) {
  return (
    <span className="min-w-0 truncate text-sm text-gray-900">
      {schedule.title}
      {schedule.label && <span className="text-gray-500"> – {schedule.label}</span>}
    </span>
  )
}

type Filter = 'all' | 'active' | 'paused'

// The Scheduled tab: every schedule in a table. Choosing one shows its runs
// beside a narrower list (address #scheduled/<id>).
export default function ScheduledPage({
  schedules,
  industry,
  onRefresh,
  onNew,
  onEdit,
  onOpenChat,
}: {
  schedules: Schedule[]
  industry: Industry | undefined // where new schedules come from
  onRefresh: () => void
  onNew: (workflow: Workflow) => void
  onEdit: (schedule: Schedule) => void
  onOpenChat: (id: string) => void
}) {
  const [choosing, setChoosing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [selectedId, setSelectedId] = useState<string | null>(() => location.hash.match(SELECTED_ADDRESS)?.[1] ?? null)
  const selected = schedules.find((s) => s.id === selectedId)

  // Runs happen on the server: check back now and then, faster while one runs.
  const running = schedules.some((s) => s.last_status === 'running')
  useEffect(() => {
    const timer = setInterval(onRefresh, running ? 5000 : 30000)
    return () => clearInterval(timer)
  }, [running, onRefresh])

  function select(id: string | null) {
    setSelectedId(id)
    setChoosing(false)
    history.replaceState(null, '', id ? `#scheduled/${id}` : '#scheduled')
  }

  async function act(action: () => Promise<unknown>) {
    setError(null)
    try {
      await action()
    } catch (e) {
      setError(String(e))
    }
    onRefresh()
  }

  const words = query.trim().toLowerCase()
  const shown = schedules.filter(
    (s) =>
      (filter === 'all' || (filter === 'active') === s.enabled) &&
      (!words || `${s.title} ${s.label} ${s.description}`.toLowerCase().includes(words)),
  )
  const canAdd = !!industry && industry.workflows.length > 0
  const add = canAdd && (
    <button
      onClick={() => {
        select(null)
        setChoosing(true)
      }}
      className="flex shrink-0 items-center gap-1.5 rounded-full bg-black py-1.5 pr-4 pl-3 text-sm font-medium text-white"
    >
      <PlusIcon className="size-4" />
      Add
    </button>
  )
  const tools = (
    <>
      <Menu
        label="Filter"
        icon={<FilterIcon className="size-4" />}
        active={filter !== 'all'}
        items={(['all', 'active', 'paused'] as Filter[]).map((f) => ({
          label: { all: 'All', active: 'Active', paused: 'Paused' }[f],
          checked: filter === f,
          onClick: () => setFilter(f),
        }))}
      />
      <label className="flex min-w-0 flex-1 items-center gap-2 rounded-full border border-gray-300 px-3 py-1.5 focus-within:border-gray-500">
        <SearchIcon className="size-4 shrink-0 text-gray-400" />
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search"
          className="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-gray-400"
        />
      </label>
    </>
  )
  const empty = (
    <p className="px-3 py-4 text-sm text-gray-500">
      {schedules.length === 0 ? 'No scheduled workflows yet.' : 'No schedules match.'}
    </p>
  )
  const errorLine = error && <p className="mt-4 text-sm text-red-600">{error}</p>

  if (selected) {
    return (
      <div className="flex min-h-0 flex-1">
        <aside className="flex w-80 shrink-0 flex-col border-r border-gray-200">
          <div className="px-5 pt-10">
            <div className="flex items-center justify-between gap-3">
              <h1 className="text-2xl font-medium text-gray-900">Scheduled</h1>
              {add}
            </div>
            <div className="mt-5 flex items-center gap-2">{tools}</div>
          </div>
          <ul className="mt-3 flex-1 overflow-y-auto px-3 pb-6">
            {shown.length === 0
              ? empty
              : shown.map((schedule) => (
                  <li key={schedule.id} className="border-b border-gray-100 py-1 last:border-0">
                    <button
                      onClick={() => select(schedule.id)}
                      className={`w-full rounded-xl px-3 py-2.5 text-left ${
                        schedule.id === selected.id ? 'bg-gray-100' : 'hover:bg-gray-50'
                      }`}
                    >
                      <span className="flex items-center gap-3">
                        <TaskIcon />
                        <TaskName schedule={schedule} />
                      </span>
                      <span className="mt-1 block truncate text-xs text-gray-500">
                        {nextRun(schedule)} · {frequencyLabel(schedule)}
                      </span>
                    </button>
                  </li>
                ))}
          </ul>
        </aside>
        <ScheduleDetail
          key={selected.id}
          schedule={selected}
          error={errorLine}
          onClose={() => select(null)}
          onEdit={() => onEdit(selected)}
          onRunNow={() => act(() => runScheduleNow(selected.id))}
          onToggle={() => act(() => updateSchedule(selected.id, { enabled: !selected.enabled }))}
          onDelete={() => {
            if (confirm(`Delete the schedule "${selected.title} – ${selected.label}"? Its past runs stay.`)) {
              select(null)
              act(() => deleteSchedule(selected.id))
            }
          }}
          onOpenChat={onOpenChat}
        />
      </div>
    )
  }

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-5xl px-6 pt-12 pb-12">
        <div className="flex items-center gap-3">
          <h1 className="mr-auto text-2xl font-medium text-gray-900">Scheduled</h1>
          {!choosing && <div className="flex w-80 items-center gap-2">{tools}</div>}
          {!choosing && add}
        </div>

        {choosing && industry ? (
          <section className="mt-6">
            <div className="mb-3 flex items-baseline justify-between">
              <h2 className="text-sm font-medium text-gray-500">Choose a workflow to schedule</h2>
              <button onClick={() => setChoosing(false)} className="text-sm text-gray-500 hover:text-gray-800">
                Cancel
              </button>
            </div>
            <WorkflowCards workflows={industry.workflows} onOpen={onNew} />
          </section>
        ) : (
          <div className="mt-6">
            {errorLine}
            <div className="grid grid-cols-[minmax(0,1fr)_14rem_9rem] gap-4 px-3 py-2 text-sm text-gray-500">
              <span>Task</span>
              <span>Next run</span>
              <span>Scheduled</span>
            </div>
            {shown.length === 0
              ? empty
              : shown.map((schedule) => (
                  <button
                    key={schedule.id}
                    onClick={() => select(schedule.id)}
                    className="grid w-full grid-cols-[minmax(0,1fr)_14rem_9rem] items-center gap-4 border-b border-gray-100 px-3 py-3.5 text-left text-sm hover:bg-gray-50"
                  >
                    <span className="flex min-w-0 items-center gap-3">
                      <TaskIcon />
                      <TaskName schedule={schedule} />
                    </span>
                    <span className={schedule.last_status === 'running' ? 'text-snowflake-navy' : 'text-gray-500'}>
                      {nextRun(schedule)}
                    </span>
                    <span className="text-gray-500">{frequencyLabel(schedule)}</span>
                  </button>
                ))}
          </div>
        )}
      </div>
    </div>
  )
}

// One schedule: its timing and actions, its last run's answer, and the runs before.
function ScheduleDetail({
  schedule,
  error,
  onClose,
  onEdit,
  onRunNow,
  onToggle,
  onDelete,
  onOpenChat,
}: {
  schedule: Schedule
  error: ReactNode
  onClose: () => void
  onEdit: () => void
  onRunNow: () => void
  onToggle: () => void
  onDelete: () => void
  onOpenChat: (id: string) => void
}) {
  const [runs, setRuns] = useState<ScheduleRun[] | null>(null)
  const [runsError, setRunsError] = useState<string | null>(null)
  const running = schedule.last_status === 'running'

  // Fetched again when a run ends (last_run or last_status changes).
  useEffect(() => {
    listScheduleRuns(schedule.id)
      .then(setRuns)
      .catch((e) => setRunsError(String(e)))
  }, [schedule.id, schedule.last_run, schedule.last_status])

  const [last, ...previous] = runs ?? []
  const groups: [string, ScheduleRun[]][] = []
  for (const run of previous) {
    const group = runGroup(run.at)
    if (groups.at(-1)?.[0] === group) groups.at(-1)![1].push(run)
    else groups.push([group, [run]])
  }
  const zone = zoneName(schedule.repeat.timezone)
  const iconButton = 'rounded-lg p-2 text-gray-500 hover:bg-gray-100 hover:text-gray-800'

  return (
    <div className="min-w-0 flex-1 overflow-y-auto">
      <header className="flex items-center gap-3 border-b border-gray-200 px-8 py-5">
        <TaskIcon />
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-base font-medium text-gray-900">
            {schedule.title}
            {schedule.label && <span className="font-normal text-gray-500"> – {schedule.label}</span>}
          </h2>
          <p className="mt-0.5 truncate text-sm text-gray-500">
            {schedule.description} {zone}
            {' · '}
            {running
              ? 'Running now'
              : schedule.enabled
                ? `Next: ${nextRunLabel(schedule.next_run, schedule.repeat.timezone)}`
                : 'Paused'}
          </p>
        </div>
        <Menu
          label="More"
          icon={<MoreIcon className="size-4" />}
          items={[
            { label: 'Run now', onClick: onRunNow, disabled: running },
            { label: schedule.enabled ? 'Pause' : 'Resume', onClick: onToggle },
            { label: 'Delete', onClick: onDelete, danger: true },
          ]}
        />
        <button onClick={onEdit} aria-label="Edit" title="Edit" className={iconButton}>
          <PencilIcon className="size-4" />
        </button>
        <button onClick={onClose} aria-label="Close" title="Close" className={iconButton}>
          <CrossIcon className="size-4" />
        </button>
      </header>

      <div className="max-w-3xl px-8 py-6">
        {error}
        {runsError && <p className="text-sm text-red-600">{runsError}</p>}
        {running && (
          <p className="mb-6 text-sm text-snowflake-navy">
            Running now…
            {schedule.last_conversation && (
              <OpenChat onClick={() => onOpenChat(schedule.last_conversation!)} label="Watch" />
            )}
          </p>
        )}
        {runs && !last && !running && (
          <p className="text-sm text-gray-500">
            Not run yet.{' '}
            {schedule.enabled && `The first run is ${nextRunLabel(schedule.next_run, schedule.repeat.timezone)}.`}
          </p>
        )}
        {last && (
          <section>
            <div className="flex items-baseline justify-between text-sm text-gray-500">
              <span>Last run</span>
              <span>{ago(last.at)}</span>
            </div>
            <LastRun run={last} onOpenChat={onOpenChat} />
          </section>
        )}
        {groups.length > 0 && (
          <section className="mt-8 border-t border-gray-200 pt-6">
            <h3 className="text-sm text-gray-500">Previous runs</h3>
            {groups.map(([group, list]) => (
              <div key={group} className="mt-4">
                <h4 className="mb-1 text-xs text-gray-400">{group}</h4>
                <ul>
                  {list.map((run) => (
                    <li key={run.conversation_id + run.at}>
                      <button
                        onClick={() => onOpenChat(run.conversation_id)}
                        className="-mx-2 flex w-[calc(100%+1rem)] items-center gap-3 rounded-lg px-2 py-2 text-left text-sm hover:bg-gray-50"
                      >
                        <span
                          className={`size-2 shrink-0 rounded-full ${run.status === 'failed' ? 'bg-red-500' : 'bg-snowflake'}`}
                        />
                        <span className="min-w-0 flex-1 truncate text-gray-800">
                          {run.status === 'failed' ? 'Failed' : plain(run.answer) || 'No answer'}
                        </span>
                        <span className="shrink-0 text-xs text-gray-400">{shortDate(run.at)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </section>
        )}
      </div>
    </div>
  )
}

function OpenChat({ onClick, label = 'Open chat' }: { onClick: () => void; label?: string }) {
  return (
    <button onClick={onClick} className="ml-2 inline-flex items-center gap-1 text-sm text-gray-500 hover:text-gray-800">
      {label}
      <ArrowUpRightIcon className="size-3.5" />
    </button>
  )
}

// The last run's answer, cut short (faded) until "Show more".
function LastRun({ run, onOpenChat }: { run: ScheduleRun; onOpenChat: (id: string) => void }) {
  const [expanded, setExpanded] = useState(false)
  const [long, setLong] = useState(false) // taller than the cut
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const element = box.current
    if (!element) return
    // Charts load after the text, so measure again whenever its size changes.
    const observer = new ResizeObserver(() => setLong(element.scrollHeight > element.clientHeight + 1))
    observer.observe(element.firstElementChild ?? element)
    return () => observer.disconnect()
  }, [])

  return (
    <div className="mt-2">
      {run.status === 'failed' ? (
        <p className="text-sm text-red-600">This run failed. The chat shows what went wrong.</p>
      ) : (
        <div className="relative">
          <div ref={box} className={expanded ? '' : 'max-h-72 overflow-hidden'}>
            <Markdown text={run.answer || 'No answer.'} conversationId={run.conversation_id} />
          </div>
          {long && !expanded && (
            <div className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-linear-to-t from-white" />
          )}
        </div>
      )}
      <div className="mt-3 flex flex-col items-start gap-2">
        {(long || expanded) && (
          <button
            onClick={() => setExpanded(!expanded)}
            className="inline-flex items-center gap-1 text-sm text-gray-500 hover:text-gray-800"
          >
            {expanded ? 'Show less' : 'Show more'}
            <ChevronIcon className={`size-3.5 ${expanded ? '-rotate-90' : 'rotate-90'}`} />
          </button>
        )}
        <span className="-ml-2">
          <OpenChat onClick={() => onOpenChat(run.conversation_id)} />
        </span>
      </div>
    </div>
  )
}

// After a workflow run: the "Repeat task" card, to run it again on a schedule
// in the same project with the same inputs. It shows the project's schedule
// of this workflow if there is one; changes apply on Save.
export function ScheduleOffer({
  industryId,
  workflow,
  projectId,
  inputs,
  existing,
  onSaved,
}: {
  industryId: string
  workflow: Workflow
  projectId: string
  inputs: Record<string, string>
  existing: Schedule | undefined // this project's schedule of this workflow
  onSaved: () => void
}) {
  const savedOn = existing?.enabled ?? false
  const savedRepeat: Repeat = existing?.repeat ?? workflow.schedule_hint
  const [on, setOn] = useState(savedOn)
  const [repeat, setRepeat] = useState<Repeat>(savedRepeat)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const same = (a: Repeat, b: Repeat) =>
    a.frequency === b.frequency && a.time === b.time && (a.weekday ?? null) === (b.weekday ?? null) &&
    (a.day ?? null) === (b.day ?? null)
  // Nothing to save while it matches what is saved (off and never scheduled counts as saved).
  const changed = on !== savedOn || (on && !same(repeat, savedRepeat))

  async function save() {
    setSaving(true)
    setError(null)
    try {
      if (existing) await updateSchedule(existing.id, on ? { ...repeat, enabled: true } : { enabled: false })
      else
        await createSchedule({ industry: industryId, workflow_id: workflow.id, inputs, project_id: projectId, repeat })
      onSaved()
    } catch (e) {
      setError(String(e))
    }
    setSaving(false)
  }

  return (
    <RepeatCard
      on={on}
      onToggle={setOn}
      repeat={repeat}
      onChange={setRepeat}
      footer={
        (changed || error) && (
          <>
            {error && <span className="mr-auto text-sm text-red-600">{error}</span>}
            <button
              onClick={save}
              disabled={saving || !changed}
              className="rounded-lg bg-black px-3 py-1.5 text-sm font-medium text-white disabled:opacity-30"
            >
              {saving ? 'Saving…' : 'Save'}
            </button>
          </>
        )
      }
    />
  )
}
