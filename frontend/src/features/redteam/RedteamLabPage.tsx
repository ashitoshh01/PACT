import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { CheckCircle2, Download, Play, Swords, XCircle } from 'lucide-react'
import { api } from '@/lib/api'
import type { RedteamRun, RedteamScenario } from '@/types'
import { Button, Card, CardHeader, SeverityBadge } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'

export function RedteamLabPage() {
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
    return (
      <div className="mx-auto max-w-6xl p-6">
        <div className="h-64 animate-pulse rounded-xl bg-white border border-slate-200" />
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-6xl p-4 sm:p-6 lg:p-8 space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900">V2 Security Verification Lab</h1>
          <p className="text-sm text-slate-500">
            Self-contained security tests verifying 4D RBAC ceilings, ReBAC expiry, token replay protection, approval hash binding, and DLP.
          </p>
        </div>
        <Button variant="primary" disabled={runningId !== null} onClick={() => void triggerRun()}>
          <Swords className="h-4 w-4" />
          {runningId === 'ALL' ? 'Running Suite...' : `Run All (${scenarios.length} Checks)`}
        </Button>
      </div>

      {activeRun && (
        <Card className={activeRun.failed_count === 0 ? 'border-emerald-200' : 'border-red-200'}>
          <CardHeader
            title={`Verification Report — ${activeRun.summary}`}
            subtitle={`Executed ${formatDateTime(activeRun.created_at)}`}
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
                  <th className="px-5 py-3">Check</th>
                  <th className="px-4 py-3">Expected</th>
                  <th className="px-4 py-3">Actual</th>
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

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {scenarios.map((sc) => (
          <Card key={sc.id} className="p-5 flex flex-col justify-between gap-4">
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-xs font-bold text-[#2563EB]">
                  {sc.code} · {sc.category}
                </span>
                <SeverityBadge severity={sc.severity} />
              </div>
              <h3 className="text-sm font-bold text-slate-900">{sc.name}</h3>
              <p className="text-xs text-slate-600 leading-relaxed">{sc.description}</p>
            </div>
            <div className="flex items-center justify-between pt-2 border-t border-slate-100">
              <span className="text-[11px] font-medium text-slate-500">Expected: {sc.expected_protected_decision}</span>
              <Button size="sm" variant="outline" disabled={runningId !== null} onClick={() => void triggerRun(sc.id)}>
                <Play className="h-3.5 w-3.5" />
                {runningId === sc.id ? 'Running...' : 'Run Check'}
              </Button>
            </div>
          </Card>
        ))}
      </div>

      {runs.length > 1 && (
        <Card className="p-5">
          <div className="text-xs font-semibold text-slate-700 mb-3">Previous Runs</div>
          <div className="flex flex-wrap gap-2">
            {runs.slice(0, 8).map((r) => (
              <button
                key={r.id}
                type="button"
                onClick={() => setActiveRun(r)}
                className={`rounded-lg border px-3 py-1.5 text-xs ${
                  activeRun?.id === r.id ? 'border-[#2563EB] bg-blue-50 text-[#2563EB] font-semibold' : 'border-slate-200 bg-white text-slate-600'
                }`}
              >
                {r.passed_count}/{r.total_scenarios} · {formatDateTime(r.created_at)}
              </button>
            ))}
          </div>
        </Card>
      )}
    </div>
  )
}
