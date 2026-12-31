import { useEffect, useState } from 'react'
import { Switch } from './Controls'
import { type UsageReport, type UsageTotals, changeLimits, getUsage } from './api'

// Owners only: usage today and ever, every limit (changed live), and the latest runs.
export default function UsagePage() {
  const [report, setReport] = useState<UsageReport | null>(null)
  const [edits, setEdits] = useState<Record<string, string>>({})
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    getUsage().then(setReport, (e) => setError(String(e)))
  }, [])

  async function save(values: Record<string, number>) {
    setSaving(true)
    setError(null)
    try {
      const updated = await changeLimits(values)
      setReport((r) => (r ? { ...r, limits: updated.limits } : updated))
      setEdits({})
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setSaving(false)
    }
  }

  if (!report) {
    return <div className="flex-1 p-12 text-sm text-gray-500">{error ?? 'Loading…'}</div>
  }
  const limit = (key: string) => report.limits.find((l) => l.key === key)?.value ?? 0
  const live = limit('live_execution') >= 1
  const changed = Object.entries(edits).filter(([key, text]) => text !== String(limit(key)))
  const invalid = changed.some(([, text]) => text.trim() === '' || !(Number(text) >= 0))

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-5xl px-6 pt-12 pb-12">
        <div className="flex items-center gap-3">
          <h1 className="mr-auto text-2xl font-medium text-gray-900">Usage and limits</h1>
          <span className="text-sm text-gray-600">Live questions</span>
          <Switch
            on={live}
            ariaLabel="Live questions"
            onChange={(on) => save({ live_execution: on ? 1 : 0 })}
          />
        </div>
        <p className="mt-2 text-sm text-gray-500">
          {report.enforced
            ? 'Changes apply from the next question. Costs are estimates from token counts and the prices below.'
            : 'Limits apply only in the hosted demo (AUTH=on). Usage is still recorded here.'}{' '}
          Model: {report.model}.
        </p>
        {report.snowflake_paused && (
          <p className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900">
            Snowflake's resource monitor stopped the warehouse today: new questions are refused until tomorrow
            (UTC).
          </p>
        )}
        {error && <p className="mt-3 text-sm text-red-600">{error}</p>}

        <div className="mt-6 grid gap-4 sm:grid-cols-2">
          <Totals title="Today (UTC)" totals={report.today} scope="daily" limit={limit} />
          <Totals title="All time" totals={report.lifetime} scope="lifetime" limit={limit} />
        </div>

        <h2 className="mt-10 text-sm font-medium text-gray-500">Limits</h2>
        <div className="mt-2 overflow-hidden rounded-2xl border border-gray-200">
          <table className="w-full text-sm">
            <tbody>
              {report.limits
                .filter((l) => l.key !== 'live_execution')
                .map((l) => (
                  <tr key={l.key} className="border-b border-gray-100 last:border-0">
                    <td className="px-4 py-2 font-mono text-xs text-gray-700">{l.key}</td>
                    <td className="px-4 py-2 text-gray-500">{l.description}</td>
                    <td className="w-36 px-4 py-1.5">
                      <input
                        inputMode="decimal"
                        aria-label={l.key}
                        value={edits[l.key] ?? String(l.value)}
                        onChange={(e) => setEdits((all) => ({ ...all, [l.key]: e.target.value }))}
                        className="w-full rounded-lg border border-gray-200 px-2 py-1 text-right tabular-nums outline-none focus:border-gray-400"
                      />
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
        <div className="mt-3 flex items-center justify-end gap-2">
          {changed.length > 0 && (
            <button onClick={() => setEdits({})} className="rounded-lg px-4 py-2 text-sm text-gray-600 hover:bg-gray-100">
              Discard
            </button>
          )}
          <button
            disabled={changed.length === 0 || invalid || saving}
            onClick={() => save(Object.fromEntries(changed.map(([key, text]) => [key, Number(text)])))}
            className="rounded-lg bg-black px-4 py-2 text-sm font-medium text-white disabled:opacity-30"
          >
            {saving ? 'Saving…' : 'Save limits'}
          </button>
        </div>
        <p className="mt-2 text-xs text-gray-400">
          Snowflake's own cap is its resource monitor, changed in Snowflake: ALTER RESOURCE MONITOR
          DEMO_DAILY_MONITOR SET CREDIT_QUOTA = 3;
        </p>

        <h2 className="mt-10 text-sm font-medium text-gray-500">Latest questions</h2>
        <div className="mt-2 overflow-x-auto rounded-2xl border border-gray-200">
          <table className="w-full text-sm whitespace-nowrap">
            <thead className="text-left text-xs text-gray-500">
              <tr className="border-b border-gray-100">
                {['Started', 'User', 'Status', 'Cost', 'Tokens in / out', 'SQL', 'Python', 'Stopped by'].map((h) => (
                  <th key={h} className="px-4 py-2 font-normal">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {report.runs.map((run) => (
                <tr key={run.id} className="border-b border-gray-100 last:border-0">
                  <td className="px-4 py-2 text-gray-500">{new Date(run.started * 1000).toLocaleString()}</td>
                  <td className="px-4 py-2">{run.user === 'local' ? 'You' : run.user}</td>
                  <td className="px-4 py-2">
                    {run.status}
                    {run.refunded ? ' (given back)' : ''}
                  </td>
                  <td className="px-4 py-2 tabular-nums">${run.cost_usd.toFixed(3)}</td>
                  <td className="px-4 py-2 tabular-nums">
                    {run.input_tokens.toLocaleString()} / {run.output_tokens.toLocaleString()}
                  </td>
                  <td className="px-4 py-2 tabular-nums">
                    {run.sql_queries} · {run.sql_seconds.toFixed(1)} s
                  </td>
                  <td className="px-4 py-2 tabular-nums">{run.sandbox_runs}</td>
                  <td className="px-4 py-2 text-gray-500">{run.stop_reason ?? ''}</td>
                </tr>
              ))}
              {report.runs.length === 0 && (
                <tr>
                  <td colSpan={8} className="px-4 py-6 text-center text-gray-400">
                    No questions yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

function Totals({
  title,
  totals,
  scope,
  limit,
}: {
  title: string
  totals: UsageTotals
  scope: 'daily' | 'lifetime'
  limit: (key: string) => number
}) {
  const rows: [string, string][] = [
    ['Questions', `${totals.runs} of ${limit(`${scope}.runs`)}`],
    ['Estimated cost', `$${totals.cost_usd.toFixed(2)} of $${limit(`${scope}.cost_usd`)}`],
    ['Snowflake time', `${Math.round(totals.sql_seconds)} s of ${limit(`${scope}.sql_seconds`)} s`],
    ['Estimated credits', totals.est_credits.toFixed(3)],
    [
      'Tokens in / out',
      `${(totals.input_tokens + totals.cache_read_tokens + totals.cache_write_tokens).toLocaleString()} / ${totals.output_tokens.toLocaleString()}`,
    ],
    ...(totals.signups !== undefined
      ? [['New accounts', `${totals.signups} of ${limit('daily.signups')}`] as [string, string]]
      : []),
  ]
  return (
    <div className="rounded-2xl border border-gray-200 p-5">
      <h3 className="text-sm font-medium text-gray-900">{title}</h3>
      <dl className="mt-3 space-y-1.5 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="text-gray-500">{label}</dt>
            <dd className="text-gray-900 tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}
