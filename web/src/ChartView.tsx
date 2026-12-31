// A Vega-Lite spec (outputs/<name>.vl.json) rendered with vega-embed.
//
// Security: the spec is untrusted.
//  - expressions are interpreted (no eval / new Function);
//  - the loader fetches only geo/*.json map shapes (-> /geo/...);
//  - vega-embed's action menu is off; the toolbar exports PNG/SVG only;
//  - usermeta.embedOptions is dropped.
import { type ReactNode, useEffect, useRef, useState } from 'react'
import embed, { type Config, type Result, type VisualizationSpec } from 'vega-embed'
import { loader, type View } from 'vega'
import { expressionInterpreter } from 'vega-interpreter'
import { Menu } from './Controls'
import { CrossIcon, DownloadIcon, MaximizeIcon } from './Icons'
// Shared with chartkit.
import theme from '../../sandbox/chart_theme.json'

const MAX_BYTES = 5_000_000 // same as chartkit.MAX_BYTES
const GEO_URL = /^geo\/([a-z-]+\.json)$/

function safeLoader() {
  const base = loader()
  base.sanitize = async (uri: string) => {
    const match = GEO_URL.exec(uri)
    if (!match) throw new Error(`Charts can only load map shapes, not ${uri}`)
    return { href: `/geo/${match[1]}` }
  }
  return base
}

// Every data URL in the spec, at any depth. Checked up front for a clear error
// (the loader would refuse them silently).
function dataUrls(value: unknown): string[] {
  if (Array.isArray(value)) return value.flatMap(dataUrls)
  if (typeof value !== 'object' || value === null) return []
  return Object.entries(value).flatMap(([key, item]) => {
    const url = key === 'data' && typeof item?.url === 'string' ? [item.url] : []
    return [...url, ...dataUrls(item)]
  })
}

async function loadSpec(url: string): Promise<VisualizationSpec> {
  const response = await fetch(url)
  if (!response.ok) throw new Error(`Couldn't load the chart (${response.status}).`)
  const text = await response.text()
  if (text.length > MAX_BYTES) throw new Error('The chart is too large to show.')
  const spec = JSON.parse(text)
  if (typeof spec !== 'object' || spec === null || !String(spec.$schema ?? '').includes('vega-lite')) {
    throw new Error('Not a Vega-Lite chart.')
  }
  delete spec.usermeta // would let the spec change the options below
  const outside = dataUrls(spec).find((u) => !GEO_URL.test(u))
  if (outside) throw new Error(`charts can only load map shapes, not ${outside}`)
  return spec
}

// The look of every toolbar button (App.tsx copies it for the save button).
const TOOLBAR_BUTTON =
  'grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100 hover:text-gray-800 disabled:opacity-40'

// Renders a loaded spec into a box; reports its view (for downloads).
function Embed({ spec, name, onView }: { spec: VisualizationSpec; name: string; onView?: (view: View) => void }) {
  const box = useRef<HTMLDivElement>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let result: Result | undefined
    let cancelled = false
    if (!box.current) return
    embed(box.current, spec, {
      mode: 'vega-lite',
      ast: true,
      expr: expressionInterpreter,
      loader: safeLoader(),
      actions: false,
      downloadFileName: name,
      tooltip: { theme: 'light' },
      // For specs without the theme; the spec's own config takes precedence.
      config: { ...(theme as Config), background: 'transparent' },
    })
      .then((embedded) => {
        if (cancelled) return embedded.finalize()
        result = embedded
        onView?.(embedded.view)
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
      result?.finalize()
    }
  }, [spec, name, onView])

  if (error) return <p className="px-1 py-2 text-sm text-red-700">Couldn't show the chart: {error}</p>
  return <div ref={box} className="chart w-full overflow-x-auto" />
}

// A chart card: the chart, with a toolbar (`actions`, e.g. Save to project;
// Download as PNG or SVG; Fullscreen) at its top right.
export default function ChartView({ url, name, actions }: { url: string; name: string; actions?: ReactNode }) {
  const [spec, setSpec] = useState<VisualizationSpec | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [view, setView] = useState<View | null>(null)
  const [fullscreen, setFullscreen] = useState(false)

  useEffect(() => {
    let cancelled = false
    loadSpec(url).then(
      (loaded) => !cancelled && setSpec(loaded),
      (e: unknown) => !cancelled && setError(e instanceof Error ? e.message : String(e)),
    )
    return () => {
      cancelled = true
    }
  }, [url])

  useEffect(() => {
    if (!fullscreen) return
    const close = (event: KeyboardEvent) => event.key === 'Escape' && setFullscreen(false)
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [fullscreen])

  async function download(type: 'png' | 'svg') {
    if (!view) return
    const link = document.createElement('a')
    link.href = await view.toImageURL(type, type === 'png' ? 2 : 1)
    link.download = `${name}.${type}`
    link.click()
  }

  if (error) {
    return (
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
        <span>Couldn't show the chart: {error}</span>
        <a href={url} download className="flex items-center gap-1.5 underline">
          <DownloadIcon className="size-3.5" />
          {name}.vl.json
        </a>
      </div>
    )
  }
  if (!spec) return <div className="h-72 animate-pulse rounded-xl border border-gray-200 bg-gray-50" />

  const toolbar = (
    <div className="flex items-center gap-0.5">
      {actions}
      <Menu
        label="Download"
        icon={<DownloadIcon className="size-4" />}
        buttonClassName={TOOLBAR_BUTTON}
        items={[
          { label: 'PNG image', onClick: () => download('png'), disabled: !view },
          { label: 'SVG image', onClick: () => download('svg'), disabled: !view },
        ]}
      />
      <button
        type="button"
        onClick={() => setFullscreen(true)}
        aria-label="Fullscreen"
        title="Fullscreen"
        className={TOOLBAR_BUTTON}
      >
        <MaximizeIcon className="size-4" />
      </button>
    </div>
  )
  return (
    <div className="rounded-xl border border-gray-200 bg-white">
      <div className="flex justify-end px-1.5 pt-1.5">{toolbar}</div>
      <div className="px-3 pb-3">
        <Embed spec={spec} name={name} onView={setView} />
      </div>
      {fullscreen && (
        <div
          className="fixed inset-0 z-50 grid place-items-center bg-black/40 p-6"
          onClick={() => setFullscreen(false)}
        >
          <div
            role="dialog"
            aria-label={name}
            onClick={(event) => event.stopPropagation()}
            className="flex max-h-full w-full max-w-6xl flex-col rounded-2xl bg-white shadow-xl"
          >
            <div className="flex justify-end px-2 pt-2">
              <button
                type="button"
                onClick={() => setFullscreen(false)}
                aria-label="Close"
                title="Close"
                className={TOOLBAR_BUTTON}
              >
                <CrossIcon className="size-4" />
              </button>
            </div>
            <div className="min-h-0 overflow-auto px-6 pb-6">
              <Embed spec={spec} name={name} />
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
