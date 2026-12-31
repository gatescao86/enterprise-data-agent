import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from 'react'
import type { DataSource } from './api'
import { Switch } from './Controls'
import {
  BankIcon,
  BoltIcon,
  BookIcon,
  BuildingIcon,
  ChartIcon,
  CloudIcon,
  DatabaseIcon,
  FilingsIcon,
  FlameIcon,
  FlaskIcon,
  GlobeIcon,
  HealthIcon,
  HomeIcon,
  LightbulbIcon,
  MapIcon,
  PeopleIcon,
  PieIcon,
  PinIcon,
  PlaneIcon,
  TrendIcon,
} from './Icons'

type IconType = (p: { className?: string }) => ReactNode

// data_sources.yaml `icon` -> its icon.
const ICONS: Record<string, IconType> = {
  filings: FilingsIcon,
  ownership: PieIcon,
  chart: ChartIcon,
  bank: BankIcon,
  branch: PinIcon,
  home: HomeIcon,
  trend: TrendIcon,
  globe: GlobeIcon,
  people: PeopleIcon,
  cloud: CloudIcon,
  flame: FlameIcon,
  bolt: BoltIcon,
  flask: FlaskIcon,
  book: BookIcon,
  health: HealthIcon,
  lightbulb: LightbulbIcon,
  building: BuildingIcon,
  plane: PlaneIcon,
  map: MapIcon,
}

const sourceIcon = (icon: string) => ICONS[icon] ?? DatabaseIcon

const POPOVER_WIDTH = 300 // about; it fits the longest name
const POPOVER_HEIGHT = 420 // the most it takes before scrolling

// The tray beneath the composer. Data sources: a pill opening a popover with
// a switch per source; the server refuses the data of the ones turned off.
export default function ContextBar({
  sources,
  disabled,
  onChange,
  locked,
}: {
  sources: DataSource[]
  disabled: string[]
  onChange: (disabled: string[]) => void
  locked: boolean // a turn is running
}) {
  const pill = useRef<HTMLButtonElement>(null)
  const [position, setPosition] = useState<CSSProperties | null>(null)
  const open = position !== null && !locked
  const on = sources.filter((s) => !disabled.includes(s.id))

  useEffect(() => {
    if (!open) return
    const close = (event: KeyboardEvent) => event.key === 'Escape' && setPosition(null)
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [open])

  function toggle() {
    const rect = pill.current?.getBoundingClientRect()
    if (open || !rect) return setPosition(null)
    const left = Math.max(8, Math.min(rect.left, window.innerWidth - POPOVER_WIDTH - 8))
    // Opens upward when there's no room below (a chat's composer is at the bottom).
    const upward = rect.bottom + POPOVER_HEIGHT > window.innerHeight && rect.top > window.innerHeight - rect.bottom
    setPosition(
      upward
        ? { left, bottom: window.innerHeight - rect.top + 6, maxHeight: rect.top - 16 }
        : { left, top: rect.bottom + 6, maxHeight: window.innerHeight - rect.bottom - 16 },
    )
  }

  function set(id: string, enabled: boolean) {
    const next = enabled ? disabled.filter((d) => d !== id) : [...disabled, id]
    onChange(sources.map((s) => s.id).filter((s) => next.includes(s)))
  }

  if (sources.length === 0) return null
  const badge = 'grid size-6 place-items-center rounded-full bg-white ring-1 ring-gray-200'
  return (
    <div className="mx-5 -mt-6 flex items-center rounded-b-[24px] bg-gray-50 px-2 pt-7 pb-1.5">
      <button
        ref={pill}
        type="button"
        onClick={toggle}
        disabled={locked}
        aria-haspopup="dialog"
        aria-expanded={open}
        className={`flex items-center gap-2 rounded-full py-1 pr-3 pl-1 text-sm text-gray-800 hover:bg-gray-200/70 disabled:opacity-50 disabled:hover:bg-transparent ${
          open ? 'bg-gray-200/70' : ''
        }`}
      >
        <span className="flex -space-x-1.5">
          {on.slice(0, 2).map((s) => {
            const Icon = sourceIcon(s.icon)
            return (
              <span key={s.id} className={`${badge} text-gray-900`}>
                <Icon className="size-3.5" />
              </span>
            )
          })}
          <span className={`${badge} text-[11px] text-gray-500 tabular-nums`}>{on.length}</span>
        </span>
        Data sources
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setPosition(null)} />
          <ul
            role="dialog"
            aria-label="Data sources"
            style={position}
            className="fixed z-20 w-max max-w-[calc(100vw-16px)] overflow-y-auto rounded-2xl border border-gray-100 bg-white p-1.5 text-gray-900 shadow-[0_8px_30px_rgba(0,0,0,0.12)]"
          >
            {sources.map((s) => {
              const Icon = sourceIcon(s.icon)
              const enabled = !disabled.includes(s.id)
              return (
                <li key={s.id} className="flex items-center gap-3 rounded-xl py-1 pr-2 pl-3">
                  <Icon className="size-[18px] shrink-0 text-gray-900" />
                  <span className="mr-4 flex-1 text-sm whitespace-nowrap">{s.name}</span>
                  <Switch on={enabled} onChange={(value) => set(s.id, value)} ariaLabel={s.name} small />
                </li>
              )
            })}
          </ul>
        </>
      )}
    </div>
  )
}
