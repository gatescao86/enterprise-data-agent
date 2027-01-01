import { type KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react'
import { MAX_PICKS, PICK_SEPARATOR, searchLookup, type LookupItem } from './api'
import { CrossIcon } from './Icons'

// A searchable pick list for a workflow input: type to search, pick a row.
// Only listed values can be chosen. The list is a server pick list (`list`,
// searched as you type) or fixed `options`. `multiple`: up to MAX_PICKS picks,
// shown as chips, joined by PICK_SEPARATOR in the value. `disabledHint`: the
// input is off until another one is set (a county needs its state).

function splitPicks(value: string): string[] {
  return value
    .split(PICK_SEPARATOR.trim())
    .map((part) => part.trim())
    .filter(Boolean)
}

const SEARCH_DELAY_MS = 150

export default function Combobox({
  list,
  options,
  multiple = false,
  value,
  onChange,
  filter,
  placeholder,
  disabledHint,
  ariaLabel,
  autoFocus,
}: {
  list?: string
  options?: string[]
  multiple?: boolean
  value: string
  onChange: (value: string) => void
  filter?: string // a county list's state
  placeholder?: string
  disabledHint?: string
  ariaLabel: string
  autoFocus?: boolean
}) {
  const picks = multiple ? splitPicks(value) : value ? [value] : []
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [found, setFound] = useState<{ key: string; items: LookupItem[] } | null>(null)
  const [active, setActive] = useState(0)
  const [built, setBuilt] = useState<string | null>(null)
  // Labels of values picked here (a value carries ids; the label is for show).
  const [known, setKnown] = useState<Record<string, LookupItem>>({})
  const input = useRef<HTMLInputElement>(null)
  const listbox = useRef<HTMLDivElement>(null)

  // Server lists: search as you type, the latest answer wins.
  const key = `${list}|${filter ?? ''}|${query}`
  useEffect(() => {
    if (!open || !list) return
    let current = true
    const timer = setTimeout(() => {
      searchLookup(list, query, filter)
        .then((result) => {
          if (!current) return
          setFound({ key, items: result.items })
          setBuilt(result.built)
          setActive(0)
        })
        .catch(() => current && setFound({ key, items: [] }))
    }, SEARCH_DELAY_MS)
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [open, list, filter, query, key])

  const items = useMemo(() => {
    if (options) {
      const words = query.toLowerCase().split(/\s+/).filter(Boolean)
      return options
        .filter((option) => words.every((word) => option.toLowerCase().includes(word)))
        .map((option) => ({ value: option, label: option, detail: '' }))
    }
    return found?.key === key ? found.items : null // null: searching
  }, [options, query, found, key])
  const shown = (items ?? []).filter((item) => !picks.includes(item.value))
  const full = multiple && picks.length >= MAX_PICKS

  function pick(item: LookupItem) {
    setKnown((all) => ({ ...all, [item.value]: item }))
    setQuery('')
    setActive(0)
    if (multiple) {
      onChange([...picks, item.value].join(PICK_SEPARATOR))
      if (picks.length + 1 >= MAX_PICKS) setOpen(false)
      input.current?.focus()
    } else {
      onChange(item.value)
      setOpen(false)
    }
  }
  function remove(pickValue: string) {
    onChange(picks.filter((p) => p !== pickValue).join(PICK_SEPARATOR))
    input.current?.focus()
  }
  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (!open) return setOpen(true)
      const next = Math.min(shown.length - 1, Math.max(0, active + (event.key === 'ArrowDown' ? 1 : -1)))
      setActive(next)
      listbox.current?.children[next]?.scrollIntoView({ block: 'nearest' })
    } else if (event.key === 'Enter') {
      event.preventDefault() // never submits the form from here
      if (open && shown[active]) pick(shown[active])
    } else if (event.key === 'Escape') {
      if (open) event.preventDefault()
      setOpen(false)
    } else if (event.key === 'Backspace' && !query && multiple && picks.length) {
      remove(picks[picks.length - 1])
    }
  }

  const labelOf = (pickValue: string): LookupItem | undefined => known[pickValue]

  // One value picked: show it (label and detail), with a button to clear it.
  if (!multiple && value) {
    const item = labelOf(value)
    return (
      <div className="mt-1 flex w-full items-center gap-2 rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm">
        <span className="min-w-0 flex-1 truncate">
          {item?.label ?? value}
          {item?.detail && <span className="ml-2 text-xs text-gray-400">{item.detail}</span>}
        </span>
        <button
          type="button"
          onClick={() => {
            onChange('')
            setOpen(true)
            setTimeout(() => input.current?.focus())
          }}
          aria-label={`Clear ${ariaLabel}`}
          className="grid size-5 shrink-0 place-items-center rounded text-gray-400 hover:bg-gray-100 hover:text-gray-700"
        >
          <CrossIcon className="size-3.5" />
        </button>
      </div>
    )
  }

  return (
    <div className="relative mt-1 w-full">
      <div
        onClick={() => input.current?.focus()}
        className={`flex w-full flex-wrap items-center gap-1.5 rounded-lg border px-2 py-1.5 text-sm focus-within:border-gray-500 ${
          disabledHint ? 'border-gray-200 bg-gray-50' : 'border-gray-300 bg-white'
        }`}
      >
        {picks.map((pickValue) => (
          <span key={pickValue} className="flex max-w-full items-center gap-1 rounded-md bg-gray-100 py-0.5 pr-1 pl-2">
            <span className="truncate">{labelOf(pickValue)?.label ?? pickValue}</span>
            <button
              type="button"
              onClick={(event) => {
                event.stopPropagation()
                remove(pickValue)
              }}
              aria-label={`Remove ${labelOf(pickValue)?.label ?? pickValue}`}
              className="grid size-4 place-items-center rounded text-gray-400 hover:bg-gray-200 hover:text-gray-700"
            >
              <CrossIcon className="size-3" />
            </button>
          </span>
        ))}
        <input
          ref={input}
          role="combobox"
          aria-label={ariaLabel}
          aria-expanded={open}
          aria-autocomplete="list"
          value={query}
          disabled={Boolean(disabledHint) || full}
          autoFocus={autoFocus}
          placeholder={disabledHint ?? (full ? `Up to ${MAX_PICKS}` : picks.length ? 'Add another' : placeholder)}
          onChange={(event) => {
            setQuery(event.target.value)
            setOpen(true)
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
          className="min-w-32 flex-1 bg-transparent px-1 py-0.5 outline-none placeholder:text-gray-400 disabled:cursor-not-allowed"
        />
      </div>
      {open && !disabledHint && (
        <div className="absolute left-0 z-20 mt-1 w-full rounded-xl border border-gray-200 bg-white p-1 text-gray-900 shadow-lg">
          <div ref={listbox} role="listbox" className="max-h-72 overflow-y-auto">
            {shown.map((item, i) => (
              <button
                key={item.value}
                type="button"
                role="option"
                aria-selected={i === active}
                // mousedown, not click: the input's blur would close the list first.
                onMouseDown={(event) => {
                  event.preventDefault()
                  pick(item)
                }}
                onMouseEnter={() => setActive(i)}
                className={`flex w-full items-baseline gap-2 rounded-lg px-2 py-1.5 text-left text-sm ${
                  i === active ? 'bg-gray-100' : ''
                }`}
              >
                <span className="min-w-0 truncate font-medium">{item.label}</span>
                {item.detail && <span className="min-w-0 truncate text-xs text-gray-500">{item.detail}</span>}
              </button>
            ))}
          </div>
          {items === null && <p className="px-2 py-1.5 text-sm text-gray-400">Searching…</p>}
          {items !== null && shown.length === 0 && <p className="px-2 py-1.5 text-sm text-gray-400">No matches</p>}
          {list && built && <p className="border-t border-gray-100 px-2 pt-1.5 pb-1 text-xs text-gray-400">Data as of {built}</p>}
        </div>
      )}
    </div>
  )
}
