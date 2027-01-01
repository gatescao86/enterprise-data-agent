import { type FormEvent, useEffect, useRef, useState } from 'react'
import {
  type AnyFile,
  type Repeat,
  type Workflow,
  type WorkflowInput,
  type WorkflowRun,
  listAllFiles,
  uploadName,
} from './api'
import Combobox from './Combobox'
import { Dropdown } from './Controls'
import { ClockIcon, CrossIcon, PencilIcon } from './Icons'
import { RepeatCard } from './ScheduledPage'

// A workflow being set up in a new chat. projectId: a rerun's project.
// schedule: the Repeat task card's initial state (the existing schedule's id, or null).
// saveOnly: from the Scheduled tab; saves the schedule without running.
export type Draft = {
  workflow: Workflow
  values: Record<string, string>
  projectId: string | null
  schedule: { id: string | null; repeat: Repeat; enabled: boolean }
  saveOnly?: boolean
}

export type RepeatChoice = { on: boolean; repeat: Repeat }

// A file input's choice: a local file, or an existing app file. On a rerun, a
// value without a choice names a file already in the project.
export type Picked = { kind: 'upload'; file: File } | { kind: 'existing'; file: AnyFile }

const SPREADSHEET = /\.(csv|xlsx|xls)$/i

// Initial values: given values, else each input's default, else blank.
function initialValues(workflow: Workflow, given: Record<string, string>): Record<string, string> {
  return Object.fromEntries(workflow.inputs.map((input) => [input.name, given[input.name] ?? input.default ?? '']))
}

// The workflow configuration panel, in place of the empty chat. Content comes
// from the skill's frontmatter.
// canRepeat: false hides the Repeat task card (the hosted demo, for non-owners).
// locked: why a run can't start now (a usage limit), shown in place of starting.
export default function WorkflowPanel({
  draft,
  onRun,
  onCancel,
  canRepeat = true,
  locked = null,
}: {
  draft: Draft
  onRun: (values: Record<string, string>, picked: Picked[], repeat: RepeatChoice) => Promise<void>
  onCancel: () => void
  canRepeat?: boolean
  locked?: string | null
}) {
  const { workflow } = draft
  const [values, setValues] = useState(() => initialValues(workflow, draft.values))
  const [repeatOn, setRepeatOn] = useState(draft.schedule.enabled)
  const [repeat, setRepeat] = useState(draft.schedule.repeat)
  const [picked, setPicked] = useState<Record<string, Picked>>({})
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const main = workflow.inputs.filter((input) => !input.advanced)
  const advanced = workflow.inputs.filter((input) => input.advanced)
  const ready = workflow.inputs.every((input) => !input.required || values[input.name]?.trim())

  function set(name: string, value: string, file?: Picked) {
    // Inputs that depend on this one (a county on its state) start over.
    const dependents = workflow.inputs.filter((input) => input.depends_on === name).map((input) => input.name)
    setValues((v) => ({ ...v, ...Object.fromEntries(dependents.map((d) => [d, ''])), [name]: value }))
    setPicked((all) => {
      const rest = Object.fromEntries(Object.entries(all).filter(([key]) => key !== name))
      return file ? { ...rest, [name]: file } : rest
    })
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!ready || starting) return
    setStarting(true)
    setError(null)
    try {
      await onRun(values, Object.values(picked), { on: repeatOn && canRepeat, repeat })
    } catch (e) {
      setError(String(e))
      setStarting(false)
    }
  }

  const field = (input: WorkflowInput, i: number) => {
    const parent = workflow.inputs.find((other) => other.name === input.depends_on)
    return (
      <Field
        key={input.name}
        input={input}
        value={values[input.name] ?? ''}
        parent={parent && { label: parent.label, value: values[parent.name] ?? '' }}
        autoFocus={i === 0}
        onChange={set}
      />
    )
  }

  return (
    <div className="flex-1 overflow-y-auto">
      <form onSubmit={submit} className="mx-auto max-w-2xl px-4 pt-[10vh] pb-12">
        <h2 className="text-2xl font-medium text-gray-900">{workflow.title}</h2>
        <p className="mt-2 text-sm text-gray-500">{workflow.summary}</p>
        <dl className="mt-4 space-y-2 text-sm">
          {workflow.data && workflow.data.length > 0 && (
            <Chips label="Data" items={workflow.data} className="bg-gray-100 text-gray-600" />
          )}
          {workflow.deliverables && workflow.deliverables.length > 0 && (
            <Chips label="Deliverables" items={workflow.deliverables} className="bg-snowflake/10 text-snowflake-navy" />
          )}
        </dl>
        <HowItWorks how={workflow.how_it_works} />

        <div className="mt-6 rounded-2xl border border-gray-200 p-5">
          <div className="space-y-4">{main.map(field)}</div>
          {advanced.length > 0 && (
            <details className="group mt-5 border-t border-gray-100 pt-4">
              <summary className="cursor-pointer list-none text-sm text-gray-500 select-none hover:text-gray-800">
                <span className="inline-block transition-transform group-open:rotate-90">›</span> Advanced settings
              </summary>
              <div className="mt-4 space-y-4">{advanced.map((input, i) => field(input, main.length + i))}</div>
            </details>
          )}
        </div>

        {canRepeat && (
          <div className="mt-4">
            <RepeatCard on={repeatOn} onToggle={setRepeatOn} repeat={repeat} onChange={setRepeat} />
            {repeatOn && (
              <p className="mt-2 px-1 text-xs text-gray-400">
                {draft.saveOnly
                  ? "Each run is a new chat in the workflow's project."
                  : "Runs now, then on this schedule. Each run is a new chat in the workflow's project."}
              </p>
            )}
          </div>
        )}

        {error && <p className="mt-3 text-sm text-red-600">{error}</p>}
        {locked && !draft.saveOnly && <p className="mt-3 text-sm text-gray-600">{locked}</p>}
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="rounded-lg px-4 py-2 text-sm text-gray-600 hover:bg-gray-100"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={!ready || starting || (locked !== null && !draft.saveOnly)}
            className="rounded-lg bg-black px-4 py-2 text-sm font-medium text-white disabled:opacity-30"
          >
            {draft.saveOnly
              ? starting
                ? 'Saving…'
                : 'Save schedule'
              : starting
                ? 'Starting…'
                : draft.projectId
                  ? 'Rerun'
                  : 'Run'}
          </button>
        </div>
      </form>
    </div>
  )
}

function HowItWorks({ how }: { how: Workflow['how_it_works'] }) {
  return (
    <details className="group mt-4 text-sm">
      <summary className="w-fit cursor-pointer list-none text-gray-500 select-none hover:text-gray-800">
        <span className="inline-block transition-transform group-open:rotate-90">›</span> How this workflow works
      </summary>
      <div className="mt-2 space-y-3 rounded-xl bg-gray-50 px-4 py-3 text-gray-700">
        <p>{how.method}</p>
        <div>
          <h3 className="font-medium text-gray-900">Steps</h3>
          <ol className="mt-1 list-decimal space-y-1 pl-5">
            {how.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </div>
        <div>
          <h3 className="font-medium text-gray-900">Limitations</h3>
          <ul className="mt-1 list-disc space-y-1 pl-5">
            {how.limitations.map((limit) => (
              <li key={limit}>{limit}</li>
            ))}
          </ul>
        </div>
      </div>
    </details>
  )
}

function Chips({ label, items, className }: { label: string; items: string[]; className: string }) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <dt className="w-24 shrink-0 text-gray-400">{label}</dt>
      {items.map((item) => (
        <dd key={item} className={`rounded-full px-2 py-0.5 text-xs ${className}`}>
          {item}
        </dd>
      ))}
    </div>
  )
}

const control =
  'mt-1 w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm outline-none focus:border-gray-500'

function Field({
  input,
  value,
  parent,
  autoFocus,
  onChange,
}: {
  input: WorkflowInput
  value: string
  parent?: { label: string; value: string } // the input this one depends on
  autoFocus: boolean
  onChange: (name: string, value: string, file?: Picked) => void
}) {
  const pickList = Boolean(input.list) || Boolean(input.options && input.multiple)
  // A div: a <label> would forward clicks to its first control.
  const Wrapper = input.type === 'file' || input.options || pickList ? 'div' : 'label'
  return (
    <Wrapper className="block">
      <span className="text-sm font-medium text-gray-700">
        {input.label}
        {input.required && <span className="text-red-500"> *</span>}
      </span>
      {input.type === 'file' ? (
        <FileField input={input} value={value} onChange={onChange} />
      ) : pickList ? (
        <Combobox
          list={input.list}
          options={input.list ? undefined : input.options}
          multiple={input.multiple}
          value={value}
          onChange={(picked) => onChange(input.name, picked)}
          filter={parent?.value || undefined}
          disabledHint={parent && !parent.value ? `Choose a ${parent.label.toLowerCase()} first` : undefined}
          placeholder={input.placeholder ?? (input.multiple ? 'Choose any (optional)' : undefined)}
          ariaLabel={input.label}
          autoFocus={autoFocus}
        />
      ) : input.options ? (
        <Dropdown
          ariaLabel={input.label}
          value={value}
          options={[
            ...(!input.required && !input.default ? [{ value: '', label: '—' }] : []),
            ...input.options.map((option) => ({ value: option, label: option })),
          ]}
          onChange={(option) => onChange(input.name, option)}
        />
      ) : (
        <input
          value={value}
          onChange={(e) => onChange(input.name, e.target.value)}
          placeholder={input.placeholder}
          required={input.required}
          maxLength={100}
          autoFocus={autoFocus}
          className={control}
        />
      )}
    </Wrapper>
  )
}

// A file input: a local upload or an existing app file. The value is its name in the project.
function FileField({
  input,
  value,
  onChange,
}: {
  input: WorkflowInput
  value: string
  onChange: (name: string, value: string, file?: Picked) => void
}) {
  const picker = useRef<HTMLInputElement>(null)
  const [existing, setExisting] = useState<AnyFile[]>([])
  useEffect(() => {
    listAllFiles()
      .then((files) => setExisting(files.filter((f) => SPREADSHEET.test(f.name))))
      .catch(() => {})
  }, [])

  if (value) {
    return (
      <span className="mt-1 flex w-fit max-w-full items-center gap-2 rounded-lg border border-gray-200 px-3 py-1.5 text-sm">
        <span className="truncate">{value}</span>
        <button
          type="button"
          onClick={() => onChange(input.name, '')}
          aria-label={`Remove ${value}`}
          className="rounded-full p-0.5 text-gray-500 hover:bg-gray-100"
        >
          <CrossIcon className="size-3" />
        </button>
      </span>
    )
  }
  return (
    <span className="mt-1 flex flex-wrap items-center gap-2">
      <button
        type="button"
        onClick={() => picker.current?.click()}
        className="rounded-lg border border-gray-300 px-3 py-1.5 text-sm text-gray-700 hover:bg-gray-50"
      >
        Upload
      </button>
      <input
        ref={picker}
        type="file"
        accept=".csv,.xlsx,.xls"
        hidden
        onChange={(e) => {
          const file = e.target.files?.[0]
          if (file) onChange(input.name, uploadName(file.name), { kind: 'upload', file })
          e.target.value = ''
        }}
      />
      {existing.length > 0 && (
        <span className="min-w-0 flex-1 [&>div]:mt-0">
          <Dropdown
            ariaLabel="Choose an existing file"
            value=""
            placeholder="Choose an existing file…"
            options={existing.map((file, i) => ({
              value: String(i),
              label: `${file.name} · ${file.project_name ?? file.conversation_title ?? 'Chat'}`,
            }))}
            onChange={(i) => {
              const file = existing[Number(i)]
              if (file) onChange(input.name, uploadName(file.name), { kind: 'existing', file })
            }}
          />
        </span>
      )}
      {input.placeholder && <span className="w-full text-xs text-gray-400">{input.placeholder}</span>}
    </span>
  )
}

// A workflow turn's question: the workflow and its inputs, with an edit-and-rerun action.
export function ParameterSummary({
  run,
  workflow,
  onEdit,
}: {
  run: WorkflowRun
  workflow: Workflow | undefined // undefined: the workflow no longer exists
  onEdit?: () => void
}) {
  const label = (name: string) => workflow?.inputs.find((i) => i.name === name)?.label ?? name
  const given = Object.entries(run.inputs).filter(([, value]) => value.trim())
  return (
    <div className="ml-auto max-w-[85%] rounded-2xl bg-gray-100 px-4 py-3">
      <div className="flex items-center gap-3">
        <span className="text-sm font-medium text-gray-900">{run.title}</span>
        {run.scheduled && (
          <span className="flex items-center gap-1 text-xs text-gray-500">
            <ClockIcon className="size-3" />
            Scheduled run
          </span>
        )}
        {onEdit && workflow && (
          <button
            onClick={onEdit}
            className="ml-auto flex items-center gap-1 rounded-full px-2 py-0.5 text-xs text-gray-500 hover:bg-gray-200 hover:text-gray-800"
          >
            <PencilIcon className="size-3" />
            Edit parameters
          </button>
        )}
      </div>
      {given.length > 0 && (
        <p className="mt-1 text-sm text-gray-600">
          {given.map(([name, value]) => `${label(name)}: ${value}`).join(' · ')}
        </p>
      )}
    </div>
  )
}
