// An interactive chart: a Vega-Lite spec (outputs/<name>.vl.json) written by
// the agent's code in the sandbox, drawn with vega-embed.
//
// The spec is untrusted, so it is drawn with these limits:
//  - expressions are interpreted, never compiled (no eval / new Function);
//  - the only URLs it may load are our map shapes, geo/*.json -> /geo/...
//    (data must be inside the spec); images and links elsewhere fail too;
//  - no "Open in Vega Editor" or "View source" (they post the data to
//    another site or open new windows); only PNG/SVG download;
//  - options a spec could carry for vega-embed (usermeta.embedOptions) are dropped.
//
// Loaded lazily (see App.tsx): vega is large, and only needed once a chart appears.
import { useEffect, useRef, useState } from 'react'
import embed, { type Config, type Result, type VisualizationSpec } from 'vega-embed'
import { loader } from 'vega'
import { expressionInterpreter } from 'vega-interpreter'
import { DownloadIcon } from './Icons'
// The look every chart shares; chartkit puts the same file into new specs.
import theme from '../../sandbox/chart_theme.json'

const MAX_BYTES = 5_000_000 // the same limit as chartkit.save_chart
const GEO_URL = /^geo\/([a-z-]+\.json)$/

// Fetches only our map shapes; any other URL is refused.
function safeLoader() {
  const base = loader()
  base.sanitize = async (uri: string) => {
    const match = GEO_URL.exec(uri)
    if (!match) throw new Error(`Charts can only load map shapes, not ${uri}`)
    return { href: `/geo/${match[1]}` }
  }
  return base
}

// Every data source URL in the spec ({"data": {"url": ...}} at any depth, as in
// layers and lookups). The loader would refuse the others anyway, but quietly
// (an empty chart); checking first gives a clear error.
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

export default function ChartView({ url, name }: { url: string; name: string }) {
  const box = useRef<HTMLDivElement>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let result: Result | undefined
    let cancelled = false
    loadSpec(url)
      .then((spec) => {
        if (cancelled || !box.current) return
        return embed(box.current, spec, {
          mode: 'vega-lite',
          ast: true,
          expr: expressionInterpreter,
          loader: safeLoader(),
          actions: { export: true, source: false, compiled: false, editor: false },
          downloadFileName: name,
          tooltip: { theme: 'light' },
          // For charts saved before the theme existed; a spec's own config wins.
          config: { ...(theme as Config), background: 'transparent' },
        })
      })
      .then((embedded) => {
        if (cancelled) embedded?.finalize()
        else result = embedded ?? undefined
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
      result?.finalize() // stops timers and listeners
    }
  }, [url, name])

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
  return <div ref={box} className="chart w-full overflow-x-auto rounded-xl border border-gray-200 bg-white p-3" />
}
