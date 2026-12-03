import React, { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Bot,
  CheckCircle2,
  Plus,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from 'lucide-react'
import { api } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import type { DashboardSummary } from '@/types'
import { Button, Card, CardHeader, SeverityBadge, StatusPill } from '@/components/ui/primitives'
import { formatTime } from '@/lib/utils'

export function OverviewPage() {
  const { user, lastWorkspaceEvent } = useAuth()
  const navigate = useNavigate()
  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const loadSummary = useCallback(async () => {
    try {
      const data = await api.dashboardSummary()
      setSummary(data)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load dashboard')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadSummary()
  }, [loadSummary, lastWorkspaceEvent?.event_id])

  if (loading) {
    return (
      <div className="space-y-6">
        <div className="h-8 w-64 animate-pulse rounded-lg bg-slate-200" />
        <div className="grid grid-cols-2 lg:grid-cols-6 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="h-24 animate-pulse rounded-xl bg-white border border-slate-200" />
          ))}
        </div>
      </div>
    )
  }

  if (error || !summary) {
    return (
      <Card className="p-6">
        <div className="text-sm font-semibold text-red-700">{error || 'Unable to load dashboard'}</div>
        <Button size="sm" className="mt-3" onClick={() => void loadSummary()}>
          Retry
        </Button>
      </Card>
    )
  }

  const m = summary.metrics
  const totalRiskDecisions =
    summary.risk_distribution.low +
    summary.risk_distribution.medium +
    summary.risk_distribution.high +
    summary.risk_distribution.critical

  const statCards = [
    { label: 'Active Tasks', value: m.active_tasks, icon: Activity, tone: 'text-[#2563EB]' },
    { label: 'Completed Tasks', value: m.completed_tasks, icon: CheckCircle2, tone: 'text-[#16A34A]' },
    { label: 'Actions Allowed', value: m.actions_allowed, icon: ShieldCheck, tone: 'text-[#16A34A]' },
    { label: 'Actions Blocked', value: m.actions_blocked, icon: XCircle, tone: 'text-[#DC2626]' },
    { label: 'Open Incidents', value: m.open_incidents, icon: ShieldAlert, tone: 'text-[#F59E0B]' },
    { label: 'Agent Status', value: summary.agent_status, icon: Bot, tone: 'text-[#4F46E5]', isText: true },
  ]

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900">Overview Dashboard</h1>
          <p className="text-sm text-slate-500">
            {user?.protection_enabled
              ? 'Real-time runtime security posture and agent execution activity.'
              : 'Normal Workspace simulation posture (runtime authorization disabled).'}
          </p>
        </div>
        <div className="flex items-center gap-2.5">
          <Button variant="outline" onClick={() => navigate('/attacks')}>
            Attack Explorer
          </Button>
          <Button variant="primary" onClick={() => navigate('/workspace')}>
            <Plus className="h-4 w-4" />
            Create Task
          </Button>
        </div>
      </div>

      {/* Pending Human Approvals Banner */}
      {summary.pending_approvals.length > 0 && (
        <Card className="border-amber-300 bg-amber-50/70 p-4">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div className="flex items-start gap-3">
              <AlertTriangle className="mt-0.5 h-5 w-5 text-[#F59E0B] shrink-0" />
              <div>
                <h3 className="text-sm font-semibold text-amber-950">
                  {summary.pending_approvals.length} Action(s) Awaiting Human Approval
                </h3>
                <p className="text-xs text-amber-800">
                  {summary.pending_approvals[0].explanation}
                </p>
              </div>
            </div>
            <Button
              size="sm"
              variant="outline"
              className="border-amber-300 bg-white text-amber-900"
              onClick={() => navigate(`/tasks/${summary.pending_approvals[0].task_id}`)}
            >
              Review Request
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </Card>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-4">
        {statCards.map((card) => {
          const Icon = card.icon
          return (
            <Card key={card.label} className="p-4">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-slate-500">{card.label}</span>
                <Icon className={`h-4 w-4 ${card.tone}`} />
              </div>
              <div className={`mt-2 font-bold tracking-tight text-slate-900 ${card.isText ? 'text-base' : 'text-2xl'}`}>
                {card.value}
              </div>
            </Card>
          )
        })}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Recent Tasks */}
        <Card className="lg:col-span-7">
          <CardHeader
            title="Recent Task Activity"
            subtitle="Click any task to open its execution trace & attack graph"
            action={
              <Link to="/tasks" className="text-xs font-medium text-[#2563EB] hover:underline">
                View all
              </Link>
            }
          />
          <div className="divide-y divide-slate-100">
            {summary.recent_tasks.length === 0 ? (
              <div className="p-8 text-center text-xs text-slate-500">
                No tasks executed yet. Launch a scenario in the Agent Workspace.
              </div>
            ) : (
              summary.recent_tasks.map((task) => (
                <Link
                  key={task.id}
                  to={`/tasks/${task.id}`}
                  className="flex items-center justify-between gap-4 px-5 py-3.5 hover:bg-slate-50 transition-colors"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-sm font-medium text-slate-900">{task.title}</span>
                      {task.is_contained && (
                        <span className="rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-semibold text-red-700">
                          CONTAINED
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex items-center gap-3 text-xs text-slate-500">
                      <span>{task.completed_steps}/{task.step_count} steps completed</span>
                      {task.blocked_steps > 0 && (
                        <span className="font-medium text-[#DC2626]">{task.blocked_steps} blocked</span>
                      )}
                      <span>{formatTime(task.created_at)}</span>
                    </div>
                  </div>
                  <StatusPill status={task.status} />
                </Link>
              ))
            )}
          </div>
        </Card>

        {/* Risk Distribution & Security Events */}
        <div className="lg:col-span-5 space-y-6">
          <Card>
            <CardHeader title="Risk Distribution" subtitle="Gateway evaluations across risk tiers" />
            <div className="p-5 space-y-3">
              {[
                { key: 'critical', label: 'Critical (85-100)', color: 'bg-[#DC2626]', count: summary.risk_distribution.critical },
                { key: 'high', label: 'High (65-84)', color: 'bg-orange-500', count: summary.risk_distribution.high },
                { key: 'medium', label: 'Medium (35-64)', color: 'bg-[#F59E0B]', count: summary.risk_distribution.medium },
                { key: 'low', label: 'Low (0-34)', color: 'bg-[#16A34A]', count: summary.risk_distribution.low },
              ].map((tier) => {
                const pct = totalRiskDecisions > 0 ? Math.round((tier.count / totalRiskDecisions) * 100) : 0
                return (
                  <div key={tier.key} className="space-y-1">
                    <div className="flex justify-between text-xs">
                      <span className="font-medium text-slate-700">{tier.label}</span>
                      <span className="text-slate-500">{tier.count} ({pct}%)</span>
                    </div>
                    <div className="h-2 w-full rounded-full bg-slate-100 overflow-hidden">
                      <div className={`h-full rounded-full ${tier.color}`} style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                )
              })}
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Recent Security & Execution Events"
              action={
                <Link to="/security" className="text-xs font-medium text-[#2563EB] hover:underline">
                  Security Center
                </Link>
              }
            />
            <div className="divide-y divide-slate-100 max-h-72 overflow-y-auto">
              {summary.recent_events.slice(0, 6).map((evt) => (
                <Link
                  key={evt.event_id}
                  to={`/tasks/${evt.task_id}`}
                  className="block px-5 py-3 hover:bg-slate-50 transition-colors"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-xs font-semibold text-slate-900">{evt.title}</span>
                    <SeverityBadge severity={evt.severity} />
                  </div>
                  <p className="mt-0.5 text-xs text-slate-500 line-clamp-1">{evt.message}</p>
                </Link>
              ))}
            </div>
          </Card>
        </div>
      </div>
    </div>
  )
}
