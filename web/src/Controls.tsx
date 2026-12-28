import { type KeyboardEvent, type ReactNode, useEffect, useRef, useState } from 'react'
import { CheckIcon, ChevronIcon } from './Icons'

// Form controls drawn by the app, so they look the same in every browser: a
// native <select> opens the system's menu (dark on some systems), which does
// not match the rest of the page.

export type Option = { value: string; label: string; hint?: string }

// A dropdown whose menu looks like the app's other menus (see IndustrySwitcher).
// variant 'row': the value in gray with a chevron, for a settings row.
// variant 'field': a full-width bordered box, like a text input.
export function Dropdown({
  value,
  options,
  onChange,
  display,
  placeholder,
  variant = 'field',
  ariaLabel,
}: {
  value: string
  options: Option[]
  onChange: (value: string) => void
  display?: ReactNode // what the closed control shows, if not the option's label
  placeholder?: string // shown when no option has the value
  variant?: 'row' | 'field'
  ariaLabel?: string
}) {
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0) // the option the arrow keys are on
  const button = useRef<HTMLButtonElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const current = options.find((o) => o.value === value)

  // Opened: the chosen option in view (a long list, like times of day).
  useEffect(() => {
    if (open) list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'center' })
  }, [open])

  function show() {
    setActive(Math.max(0, options.findIndex((o) => o.value === value)))
    setOpen(true)
  }
  function choose(option: Option) {
    setOpen(false)
    button.current?.focus()
    if (option.value !== value) onChange(option.value)
  }
  function onKeyDown(event: KeyboardEvent) {
    if (!open) {
      if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) {
        event.preventDefault()
        show()
      }
      return
    }
    if (event.key === 'Escape') {
      event.preventDefault()
      setOpen(false)
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const next = Math.min(options.length - 1, Math.max(0, active + (event.key === 'ArrowDown' ? 1 : -1)))
      setActive(next)
      list.current?.children[next]?.scrollIntoView({ block: 'nearest' })
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      if (options[active]) choose(options[active])
    } else if (event.key === 'Tab') {
      setOpen(false)
    }
  }

  const shown = display ?? current?.label ?? placeholder ?? ''
  return (
    <div className={`relative ${variant === 'field' ? 'mt-1 w-full' : ''}`}>
      <button
        ref={button}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        onClick={() => (open ? setOpen(false) : show())}
        onKeyDown={onKeyDown}
        className={
          variant === 'row'
            ? 'flex items-center gap-2 rounded-lg py-1 pr-1 pl-2 text-sm text-gray-500 hover:bg-gray-50 hover:text-gray-800'
            : 'flex w-full items-center gap-2 rounded-lg border border-gray-300 bg-white px-3 py-2 text-left text-sm outline-none focus:border-gray-500'
        }
      >
        <span className={`min-w-0 flex-1 truncate ${!current && !display ? 'text-gray-400' : ''}`}>{shown}</span>
        <ChevronIcon className={`size-3.5 shrink-0 text-gray-400 transition-transform ${open ? '-rotate-90' : 'rotate-90'}`} />
      </button>
      {open && (
        <>
          {/* A click anywhere else closes the menu. */}
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div
            ref={list}
            role="listbox"
            className={`absolute z-20 mt-1 max-h-72 overflow-y-auto rounded-xl border border-gray-200 bg-white p-1 text-gray-900 shadow-lg ${
              variant === 'row' ? 'right-0 min-w-44' : 'left-0 w-full'
            }`}
          >
            {options.map((option, i) => (
              <button
                key={option.value}
                type="button"
                role="option"
                aria-selected={option.value === value}
                onClick={() => choose(option)}
                onMouseEnter={() => setActive(i)}
                className={`flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left text-sm ${
                  i === active ? 'bg-gray-100' : ''
                }`}
              >
                <span className="min-w-0 flex-1 truncate">
                  {option.label}
                  {option.hint && <span className="ml-2 text-xs text-gray-400">{option.hint}</span>}
                </span>
                {option.value === value && <CheckIcon className="size-4 shrink-0 text-gray-600" />}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  )
}

// An on/off switch.
export function Switch({
  on,
  onChange,
  ariaLabel,
}: {
  on: boolean
  onChange: (on: boolean) => void
  ariaLabel: string
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={ariaLabel}
      onClick={() => onChange(!on)}
      className={`relative h-6 w-11 shrink-0 rounded-full transition-colors ${on ? 'bg-snowflake' : 'bg-gray-200'}`}
    >
      <span
        className={`absolute top-0.5 left-0.5 size-5 rounded-full bg-white shadow transition-transform ${
          on ? 'translate-x-5' : ''
        }`}
      />
    </button>
  )
}

export type MenuItem = { label: string; onClick: () => void; checked?: boolean; danger?: boolean; disabled?: boolean }

// A button that opens a short menu of actions (or choices, with checked),
// styled like Dropdown's menu.
export function Menu({
  label,
  icon,
  items,
  active = false,
}: {
  label: string // for screen readers and the tooltip
  icon: ReactNode
  items: MenuItem[]
  active?: boolean // shown darker: e.g. a filter that is on
}) {
  const [open, setOpen] = useState(false)
  return (
    <div className="relative">
      <button
        type="button"
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        onKeyDown={(event) => event.key === 'Escape' && setOpen(false)}
        className={`rounded-lg p-2 hover:bg-gray-100 hover:text-gray-800 ${active ? 'text-gray-900' : 'text-gray-500'}`}
      >
        {icon}
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div
            role="menu"
            className="absolute right-0 z-20 mt-1 min-w-40 rounded-xl border border-gray-200 bg-white p-1 text-gray-900 shadow-lg"
          >
            {items.map((item) => (
              <button
                key={item.label}
                type="button"
                role="menuitem"
                disabled={item.disabled}
                onClick={() => {
                  setOpen(false)
                  item.onClick()
                }}
                className={`flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-gray-100 disabled:opacity-40 ${
                  item.danger ? 'text-red-600' : ''
                }`}
              >
                <span className="flex-1">{item.label}</span>
                {item.checked && <CheckIcon className="size-4 shrink-0 text-gray-600" />}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
