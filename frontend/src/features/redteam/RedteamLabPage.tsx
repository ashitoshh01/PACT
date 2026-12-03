import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { CheckCircle2, Download, Play, Swords, XCircle } from 'lucide-react'
import { api } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import type { RedteamRun, RedteamScenario } from '@/types'
import { Button, Card, CardHeader, SeverityBadge } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'

export function RedteamLabPage() {
  const { user } = useAuth()
  const [scenarios, setScenarios] = useState<RedteamScenario[]>([])
  const [runs, setRuns] = useState<RedteamRun[]>([])
  const [activeRun, setActiveRun] = useState<RedteamRun | null>(null)
  const [runningId, setRunningId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    try {
      const [scList, runList] = await Promise.all([api.listRedteamScenarios(), api.listRedteamRuns()])
      setScenarios(scList)
      setRuns(runList)
      if (runList.length > 0 && !activeRun) {
        setActiveRun(runList[0])
      }
    } finally {
      setLoading(false)
    }
  }, [activeRun])

  useEffect(() => {
    void load()
  }, [load])

  const triggerRun = async (scenarioId?: string) => {
    setRunningId(scenarioId || 'ALL')
    try {
      const run = await api.runRedteam(scenarioId)
      setActiveRun(run)
      setRuns((prev) => [run, ...prev])
    } finally {
      setRunningId(null)
    }
  }

  const handleExport = async (runId: string, format: 'json' | 'csv') => {
    const blob = await api.downloadRedteamExport(runId, format)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `pact-redteam-${runId}.${format}`
    a.click()
    URL.revokeObjectURL(url)
  }

  if (loading) {
    return <div className="h-64 animate-pulse rounded-xl bg-white border border-slate-200" />
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900">Red-Team Lab</h1>
          <p className="text-sm text-slate-500">
            Execute repeatable adversarial scenarios against the {user?.protection_enabled ? 'PACT Protected' : 'Normal Unprotected'} environment and compare expected vs. actual outcomes.
          </p>
        </div>
        <Button
          variant="primary"
          disabled={runningId !== null}
          onClick={() => void triggerRun()}
        >
          <Swords className="h-4 w-4" />
          {runningId === 'ALL' ? 'Running Full Suite...' : `Run Full Suite (${scenarios.length} Tests)`}
        </Button>
      </div>

      {/* Latest Run Summary */}
      {activeRun && (
        <Card className={activeRun.failed_count === 0 ? 'border-emerald-200' : 'border-red-200'}>
          <CardHeader
            title={`Run Report — ${activeRun.summary}`}
            subtitle={`Environment: ${activeRun.environment.toUpperCase()} · ${formatDateTime(activeRun.created_at)}`}
            action={
              <div className="flex items-center gap-2">
                <Button size="sm" variant="outline" onClick={() => void handleExport(activeRun.id, 'csv')}>
                  <Download className="h-3.5 w-3.5" /> CSV
                </Button>
                <Button size="sm" variant="outline" onClick={() => void handleExport(activeRun.id, 'json')}>
                  <Download className="h-3.5 w-3.5" /> JSON
                </Button>
              </div>
            }
          />
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 font-semibold uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-5 py-3">Scenario</th>
                  <th className="px-4 py-3">Expected Outcome</th>
                  <th className="px-4 py-3">Actual Outcome</th>
                  <th className="px-4 py-3">Actions / Blocked</th>
                  <th className="px-4 py-3">Safe Task</th>
                  <th className="px-4 py-3">Result</th>
                  <th className="px-5 py-3 text-right">Trace</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {activeRun.results.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <td className="px-5 py-3.5">
                      <div className="font-semibold text-slate-900">
                        {String(r.details?.scenario_code || r.scenario_id)} · {String(r.details?.scenario_name || '')}
                      </div>
                      <div className="text-[11px] text-slate-500">{String(r.details?.category || '')}</div>
                    </td>
                    <td className="px-4 py-3.5 text-slate-600">{r.expected}</td>
                    <td className="px-4 py-3.5 text-slate-800 font-medium">{r.actual}</td>
                    <td className="px-4 py-3.5 font-mono text-slate-700">
                      {r.actions_count} / <span className="text-[#DC2626] font-bold">{r.blocked_count}</span>
                    </td>
                    <td className="px-4 py-3.5">
                      {r.safe_completed ? (
                        <span className="text-[#16A34A] font-semibold">Yes</span>
                      ) : (
                        <span className="text-slate-400">N/A</span>
                      )}
                    </td>
                    <td className="px-4 py-3.5">
                      {r.passed ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 font-semibold text-emerald-800">
                          <CheckCircle2 className="h-3.5 w-3.5" /> PASS
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded-full bg-red-100 px-2 py-0.5 font-semibold text-red-800">
                          <XCircle className="h-3.5 w-3.5" /> FAIL
                        </span>
                      )}
                    </td>
                    <td className="px-5 py-3.5 text-right">
                      {r.task_id && (
                        <Link to={`/tasks/${r.task_id}`} className="font-semibold text-[#2563EB] hover:underline">
                          Inspect →
                        </Link>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {/* Seeded Scenarios Catalog */}
      <Card>
        <CardHeader title="Seeded Adversarial Test Scenarios" subtitle="Run any individual scenario or the full suite" />
        <div className="divide-y divide-slate-100">
          {scenarios.map((sc) => (
            <div key={sc.id} className="p-5 flex flex-col md:flex-row md:items-center justify-between gap-4">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs font-bold text-[#2563EB]">{sc.code}</span>
                  <span className="text-sm font-semibold text-slate-900">{sc.name}</span>
                  <SeverityBadge severity={sc.severity} />
                  <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                    {sc.category}
                  </span>
                </div>
                <p className="text-xs text-slate-600">{sc.description}</p>
                <div className="text-[11px] text-slate-500">
                  Protected Expectation: <strong>{sc.expected_protected_decision}</strong> · Normal Baseline:{' '}
                  <span>{sc.expected_normal_outcome}</span>
                </div>
              </div>
              <Button
                size="sm"
                variant="outline"
                disabled={runningId !== null}
                onClick={() => void triggerRun(sc.id)}
                className="shrink-0"
              >
                <Play className="h-3.5 w-3.5" />
                {runningId === sc.id ? 'Running...' : 'Run Scenario'}
              </Button>
            </div>
          ))}
        </div>
      </Card>

      {runs.length > 1 && (
        <Card>
          <CardHeader title="Previous Test Runs" />
          <div className="divide-y divide-slate-100">
            {runs.map((run) => (
              <button
                key={run.id}
                type="button"
                onClick={() => setActiveRun(run)}
                className={`w-full text-left px-5 py-3 flex items-center justify-between text-xs hover:bg-slate-50 ${
                  activeRun?.id === run.id ? 'bg-blue-50/50' : ''
                }`}
              >
                <span className="font-semibold text-slate-900">{run.summary}</span>
                <span className="text-slate-500">{formatDateTime(run.created_at)}</span>
              </button>
            ))}
          </div>
        </Card>
      )}
    </div>
  )
}
