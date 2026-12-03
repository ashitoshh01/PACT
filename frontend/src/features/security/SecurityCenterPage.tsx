import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, CheckCircle2, Lock, Shield, ShieldAlert, Unlock, XCircle } from 'lucide-react'
import { api } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import type { DashboardSummary, SecurityDecision, WorkspaceData } from '@/types'
import { Button, Card, CardHeader, StatusPill } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'

export function SecurityCenterPage() {
  const { user, lastWorkspaceEvent } = useAuth()
  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [decisions, setDecisions] = useState<SecurityDecision[]>([])
  const [workspaceData, setWorkspaceData] = useState<WorkspaceData | null>(null)
  const [decisionFilter, setDecisionFilter] = useState<string>('ALL')
  const [minRisk, setMinRisk] = useState<number>(0)
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    try {
      const [sum, decs, ws] = await Promise.all([
        api.dashboardSummary(),
        api.listDecisions({
          decision: decisionFilter === 'ALL' ? undefined : decisionFilter,
          min_risk: minRisk > 0 ? minRisk : undefined,
        }),
        api.getWorkspaceData(),
      ])
      setSummary(sum)
      setDecisions(decs)
      setWorkspaceData(ws)
    } finally {
      setLoading(false)
    }
  }, [decisionFilter, minRisk])

  useEffect(() => {
    void load()
  }, [load, lastWorkspaceEvent?.event_id])

  const handleRestore = async (taskId: string) => {
    await api.restoreContainment(taskId, 'Restored from Security Center after operator review.')
    await load()
  }

  if (loading || !summary) {
    return <div className="h-56 animate-pulse rounded-xl bg-white border border-slate-200" />
  }

  const m = summary.metrics
  const containedTasks = workspaceData?.contained_tasks || []

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold tracking-tight text-slate-900">Security Center</h1>
        <p className="text-sm text-slate-500">
          Inspect gateway authorization decisions, risk scores, policy violations, and task-scoped containment sessions.
        </p>
      </div>

      {/* Decision Counts */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <Card className="p-4">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>Allowed Actions</span>
            <CheckCircle2 className="h-4 w-4 text-[#16A34A]" />
          </div>
          <div className="mt-2 text-2xl font-bold text-slate-900">{m.actions_allowed}</div>
        </Card>
        <Card className="p-4">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>Denied / Blocked</span>
            <XCircle className="h-4 w-4 text-[#DC2626]" />
          </div>
          <div className="mt-2 text-2xl font-bold text-slate-900">{m.actions_blocked}</div>
        </Card>
        <Card className="p-4">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>Approval Required</span>
            <AlertTriangle className="h-4 w-4 text-[#F59E0B]" />
          </div>
          <div className="mt-2 text-2xl font-bold text-slate-900">{m.actions_approval_required}</div>
        </Card>
        <Card className="p-4">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>Contained Sessions</span>
            <Lock className="h-4 w-4 text-[#4F46E5]" />
          </div>
          <div className="mt-2 text-2xl font-bold text-slate-900">{containedTasks.length}</div>
        </Card>
      </div>

      {/* Contained Sessions Panel */}
      {containedTasks.length > 0 && (
        <Card className="border-red-200">
          <CardHeader
            title="Contained Sessions & Recovery"
            subtitle="Sensitive tools remain suspended on contained tasks until authorized restoration"
          />
          <div className="divide-y divide-slate-100">
            {containedTasks.map((ct) => (
              <div key={ct.id} className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 px-5 py-4">
                <div>
                  <div className="flex items-center gap-2">
                    <Lock className="h-4 w-4 text-[#DC2626]" />
                    <Link to={`/tasks/${ct.id}`} className="text-sm font-semibold text-slate-900 hover:underline">
                      {ct.title}
                    </Link>
                    <StatusPill status={ct.status} />
                  </div>
                  <p className="mt-1 text-xs text-slate-600">{ct.containment_reason}</p>
                </div>
                {user?.protection_enabled && (
                  <Button variant="outline" size="sm" onClick={() => void handleRestore(ct.id)}>
                    <Unlock className="h-3.5 w-3.5" /> Restore Access
                  </Button>
                )}
              </div>
            ))}
          </div>
        </Card>
      )}

      {/* Decisions Filter & Table */}
      <Card>
        <CardHeader
          title="Gateway Security Decisions"
          subtitle="Filter by decision outcome and minimum risk score"
          action={
            <div className="flex flex-wrap items-center gap-2">
              {['ALL', 'DENY', 'REQUIRE_APPROVAL', 'ALLOW'].map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setDecisionFilter(d)}
                  className={`rounded-full px-2.5 py-1 text-xs font-medium ${
                    decisionFilter === d
                      ? 'bg-[#2563EB] text-white'
                      : 'border border-slate-200 bg-white text-slate-600'
                  }`}
                >
                  {d.replace(/_/g, ' ')}
                </button>
              ))}
              <select
                value={minRisk}
                onChange={(e) => setMinRisk(Number(e.target.value))}
                className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs"
              >
                <option value={0}>All Risk Levels</option>
                <option value={45}>Medium+ (45+)</option>
                <option value={75}>High+ (75+)</option>
                <option value={90}>Critical (90+)</option>
              </select>
            </div>
          }
        />

        <div className="divide-y divide-slate-100">
          {decisions.length === 0 ? (
            <div className="p-8 text-center text-xs text-slate-500">
              {user?.protection_enabled
                ? 'No security decisions match the selected filter.'
                : 'Normal Workspace runs without the PACT Gateway, so zero gateway decisions are logged.'}
            </div>
          ) : (
            decisions.map((dec) => (
              <div key={dec.id} className="px-5 py-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusPill status={dec.decision} />
                    <span
                      className={`rounded px-2 py-0.5 text-xs font-bold ${
                        dec.risk_score >= 85
                          ? 'bg-red-100 text-red-800'
                          : dec.risk_score >= 45
                            ? 'bg-amber-100 text-amber-800'
                            : 'bg-emerald-100 text-emerald-800'
                      }`}
                    >
                      Risk {dec.risk_score}/100
                    </span>
                    <span className="text-xs text-slate-400">{formatDateTime(dec.created_at)}</span>
                  </div>
                  <p className="text-xs text-slate-700">{dec.explanation}</p>
                  <div className="flex flex-wrap gap-1.5">
                    {dec.reason_codes.map((rc) => (
                      <span
                        key={rc}
                        className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-700"
                      >
                        {rc}
                      </span>
                    ))}
                    {dec.policy_ids.map((pid) => (
                      <span
                        key={pid}
                        className="rounded border border-blue-200 bg-blue-50 px-1.5 py-0.5 font-mono text-[10px] font-medium text-[#2563EB]"
                      >
                        {pid}
                      </span>
                    ))}
                  </div>
                </div>
                <Link
                  to={`/tasks/${dec.task_id}`}
                  className="shrink-0 text-xs font-semibold text-[#2563EB] hover:underline"
                >
                  Inspect Task Trace →
                </Link>
              </div>
            ))
          )}
        </div>
      </Card>
    </div>
  )
}
